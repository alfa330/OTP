import test, { mock } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

/*
 * «Перерывы в точное время» в настройке перерывов (04.12.2026).
 *
 * Владелец: «нужно чтобы можно было вручную устанавливать время перерыва и сохранить
 * данное правило» — у ночника перерывы в 23:00, 02:00 и 05:00. Сменам направления,
 * чьё начало попало в окно правила, перерывы ставятся ровно в заданное время, и их
 * не двигает ни равномерность, ни коллеги.
 *
 * Здесь — планировщик App.jsx: тест вынимает из исходника настоящие функции и гоняет
 * их на тех же примерах, что серверный и импортный движки в
 * tests/test_work_schedule_break_time_rules.py (SHARED_CASES).
 */

const APP = readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8');

function slice(source, start, end) {
    const from = source.indexOf(start);
    assert.notEqual(from, -1, `нет начала: ${start}`);
    const to = source.indexOf(end, from + start.length);
    assert.notEqual(to, -1, `нет конца: ${end}`);
    return source.slice(from, to);
}

const basics = slice(APP, 'const cpad = (n) => String(n).padStart(2, "0");', 'const intervalsOverlap = (a, b) =>');
const engine = slice(APP, 'function buildOccupiedIntervalsForDate(', 'function mergeSegments(');

const {
    adjustBreaksForOperatorOnDate,
    computeBreaksForShiftMinutes,
    planBreaksForShiftWithFrozen,
    plannerTimeRuleBreaksForSegment,
} = new Function(`
    ${basics}
    ${engine}
    return { adjustBreaksForOperatorOnDate, computeBreaksForShiftMinutes, planBreaksForShiftWithFrozen, plannerTimeRuleBreaksForSegment };
`)();

const H = 60;
const DAY = 24 * H;
const NIGHT_RULE = {
    shiftStartFromMinutes: 20 * H,
    shiftStartToMinutes: 22 * H,
    breaks: [
        { startMinutes: 2 * H, endMinutes: 2 * H + 30 },
        { startMinutes: 5 * H, endMinutes: 5 * H + 15 },
        { startMinutes: 23 * H, endMinutes: 23 * H + 15 },
    ],
};
const NIGHT_BREAKS = [
    { start: 23 * H, end: 23 * H + 15 },
    { start: DAY + 2 * H, end: DAY + 2 * H + 30 },
    { start: DAY + 5 * H, end: DAY + 5 * H + 15 },
];

// Те же примеры, что SHARED_CASES в tests/test_work_schedule_break_time_rules.py.
const SHARED_CASES = [
    ['ночь 20–08', 20 * H, DAY + 8 * H, [NIGHT_RULE], NIGHT_BREAKS],
    ['ночь 21–09 в том же окне', 21 * H, DAY + 9 * H, [NIGHT_RULE], NIGHT_BREAKS],
    ['начало ровно на границе окна', 22 * H, DAY + 8 * H, [NIGHT_RULE], NIGHT_BREAKS],
    ['половина ночи 20–02: только свои перерывы', 20 * H, DAY + 2 * H, [NIGHT_RULE], NIGHT_BREAKS.slice(0, 1)],
    ['смена в окне без единого своего перерыва', 21 * H, 22 * H + 30, [NIGHT_RULE], []],
    ['дневная смена мимо окна', 8 * H, 20 * H, [NIGHT_RULE], null],
    ['правил нет', 20 * H, DAY + 8 * H, [], null],
    [
        'окно через полночь и перерыв через полночь',
        30,
        9 * H,
        [{ shiftStartFromMinutes: 23 * H, shiftStartToMinutes: 1 * H, breaks: [{ startMinutes: 3 * H, endMinutes: 3 * H + 20 }] }],
        [{ start: 3 * H, end: 3 * H + 20 }],
    ],
    [
        'перерыв 23:50–00:10 у ночи',
        20 * H,
        DAY + 8 * H,
        [{ shiftStartFromMinutes: 20 * H, shiftStartToMinutes: 20 * H, breaks: [{ startMinutes: 23 * H + 50, endMinutes: DAY + 10 }] }],
        [{ start: 23 * H + 50, end: DAY + 10 }],
    ],
];

// Правила направления едут массивом с полями fixedBreak/timeRules — как их собирает раздел.
const withTimeRules = (rules, timeRules = [NIGHT_RULE]) => Object.assign(rules.slice(), { timeRules });

test('перерывы правила ставятся так же, как у сервера и импорта', () => {
    SHARED_CASES.forEach(([label, start, end, rules, expected]) => {
        assert.deepEqual(plannerTimeRuleBreaksForSegment(start, end, rules), expected, label);
    });
});

test('ночь получает перерывы правила, а не время перерыва и не перерывы по длительности', () => {
    const hourly = [{ minMinutes: 300, maxMinutes: 780, breakDurations: [60] }];
    const ranges = Object.assign(withTimeRules(hourly), { fixedBreak: { start: 1 * H, end: 2 * H } });
    assert.deepEqual(computeBreaksForShiftMinutes(20 * H, DAY + 8 * H, 'Основа', ranges), NIGHT_BREAKS);
    // Дневная смена мимо окна — как без правила.
    assert.deepEqual(
        computeBreaksForShiftMinutes(9 * H, 18 * H, 'Основа', withTimeRules(hourly)),
        computeBreaksForShiftMinutes(9 * H, 18 * H, 'Основа', hourly),
    );
    // Окно смены предлагает те же перерывы (будущая дата — прошлого нет).
    const plan = planBreaksForShiftWithFrozen(20 * H, DAY + 8 * H, 'Основа', withTimeRules([]), [], '2099-01-05');
    assert.deepEqual(plan.breaks, NIGHT_BREAKS);
    assert.deepEqual(plan.frozen, []);
});

test('идущая ночь: прошедший перерыв остаётся, его место правило не занимает', (t) => {
    const DATE = '2026-12-10';
    mock.timers.enable({ apis: ['Date'], now: Date.parse('2026-12-11T00:30:00+05:00') });
    t.after(() => mock.timers.reset());
    const plan = (dayBreaks) => planBreaksForShiftWithFrozen(20 * H, DAY + 8 * H, 'Основа', withTimeRules([]), dayBreaks, DATE);
    // 23:00–23:15 уже прошёл и стоит в графике — второго поверх нет.
    const taken = plan([{ start: 23 * H, end: 23 * H + 15 }]);
    assert.deepEqual(taken.frozen, [{ start: 23 * H, end: 23 * H + 15 }]);
    assert.deepEqual(taken.breaks, NIGHT_BREAKS.slice(1));
    // Прошедший стоял в другое время — правило ставит все свои, и в наступившей части ночи тоже.
    const other = plan([{ start: 22 * H, end: 22 * H + 15 }]);
    assert.deepEqual(other.frozen, [{ start: 22 * H, end: 22 * H + 15 }]);
    assert.deepEqual(other.breaks, NIGHT_BREAKS);
});

const DATE = '2026-12-10';
const perDirection = (value) => `dir:${String(value ?? '').trim().toLowerCase()}`;
const noGap = () => 0;
const nobodyOverlaps = () => false;
const night = (id, breaks = NIGHT_BREAKS) => ({
    id,
    direction: 'Основа',
    shifts: {
        [DATE]: [{
            start: '20:00',
            end: '08:00',
            __startMin: 20 * H,
            __endMin: DAY + 8 * H,
            breaks: breaks.map(b => ({ ...b })),
        }],
    },
});

test('раскладка не двигает перерывы в точное время даже без галочки и при толпе коллег', () => {
    const crowd = [10, 11, 12].map(id => night(id));
    const layout = (ranges) => {
        const target = night(1);
        adjustBreaksForOperatorOnDate(target, DATE, [target, ...crowd], perDirection, () => ranges, noGap, null, null, nobodyOverlaps);
        return target.shifts[DATE][0].breaks.map(b => ({ start: b.start, end: b.end }));
    };
    assert.deepEqual(layout(withTimeRules([])), NIGHT_BREAKS);
    // Без правила те же перерывы уезжают от трёх коллег — держит именно правило.
    assert.notDeepEqual(layout([]), NIGHT_BREAKS);
});

test('пустую ночную смену раскладка заполняет перерывами правила', () => {
    const op = { id: 2, direction: 'Основа', shifts: { [DATE]: [{ start: '21:00', end: '09:00', __startMin: 21 * H, __endMin: DAY + 9 * H }] } };
    adjustBreaksForOperatorOnDate(op, DATE, [op], perDirection, () => withTimeRules([]), noGap, null, null, nobodyOverlaps);
    assert.deepEqual(op.shifts[DATE][0].breaks.map(b => ({ start: b.start, end: b.end })), NIGHT_BREAKS);
});

test('перерыв, поправленный руками в окне ночной смены, остаётся где поставили', () => {
    const hand = [{ start: 23 * H + 30, end: 23 * H + 45 }, ...NIGHT_BREAKS.slice(1)];
    const op = night(1, hand);
    adjustBreaksForOperatorOnDate(op, DATE, [op], perDirection, () => withTimeRules([]), noGap, null, null, nobodyOverlaps, true);
    assert.deepEqual(op.shifts[DATE][0].breaks.map(b => ({ start: b.start, end: b.end })), hand);
});
