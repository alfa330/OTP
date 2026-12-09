// «Тайный Санта»: чистые функции экрана — чистка пожелания (общие примеры с
// сервером), стадии, хоровод конвертов, снежная шапка. Сервер сверяет
// tests/test_secret_santa.py.

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    CAP_HEIGHT, GIFT_LIMIT_MAX, GIFT_LIMIT_MIN, LETTER_COLORS, RING_BRAKE_MS, RING_SPEED, RING_SPIN_UP_MS,
    SIGNATURE_HEIGHT, SIGNATURE_MAX_POINTS, SIGNATURE_MAX_STROKES, SIGNATURE_WIDTH, WISH_MAX_LENGTH, almatyMidnight,
    almatyMoment, formatWhen,
    blobErrorText, blockedText, cleanWish, clockOffset, countdownParts, counterVisible, easeOutCubic, exportFileName,
    formatDay, formatMoney, giftCounts, giftLimitProblem, groupDigits, normalizeStrokes, parseMoney, participantsView,
    phaseAfterRefresh, planStop, plural,
    ringFront, signatureFits, signatureReady, spinDistance, stageOf, stopPosition, snowCapLayout, strokesLength,
    wishLength, wishProblem,
} from '../src/components/secret_santa/santaModel.js';

const FIXTURE = JSON.parse(readFileSync(new URL('./fixtures/secret_santa_wishes.json', import.meta.url), 'utf8'));

test('чистка пожелания совпадает с сервером на общих примерах', () => {
    for (const [input, expected] of FIXTURE.clean) {
        assert.equal(cleanWish(input), expected, JSON.stringify(input));
    }
});

test('длина пожелания — в кодовых точках, как len() у сервера', () => {
    for (const [input, expected] of FIXTURE.length) {
        assert.equal(wishLength(input), expected, JSON.stringify(input).slice(0, 40));
    }
});

test('проблема пожелания: пусто, длинно или нет', () => {
    assert.equal(wishProblem('   '), 'empty');
    assert.equal(wishProblem('книга'), null);
    assert.equal(wishProblem('я'.repeat(WISH_MAX_LENGTH)), null);
    assert.equal(wishProblem('я'.repeat(WISH_MAX_LENGTH + 1)), 'too_long');
});

test('счётчик знаков — только у предела', () => {
    assert.equal(counterVisible('коротко'), false);
    assert.equal(counterVisible('я'.repeat(Math.floor(WISH_MAX_LENGTH * 0.8))), true);
});

const screen = (extra = {}) => ({
    season: 2026,
    capabilities: { plays: true, can_manage: false },
    phase: 'registration',
    can_join: true,
    joined: false,
    wish: null,
    pair: null,
    draw: { available: false, reason: 'not_joined' },
    ...extra,
});

test('стадия экрана по ответу сервера', () => {
    assert.equal(stageOf(null), 'loading');
    assert.equal(stageOf(screen({ capabilities: { plays: false, can_manage: true } })), 'manage_only');
    assert.equal(stageOf(screen()), 'intro');
    assert.equal(stageOf(screen(), { introSeen: true }), 'letter');
    // Пожелание записано без условий — письмо сразу открыто: остаётся подпись.
    assert.equal(stageOf(screen({ wish: { text: 'книга' } })), 'letter');
    // Срок прошёл, а вступить не успел.
    assert.equal(stageOf(screen({ phase: 'waiting', can_join: false })), 'closed');
    const joined = { joined: true, wish: { text: 'книга' } };
    assert.equal(stageOf(screen({ ...joined, phase: 'registration' })), 'waiting');
    assert.equal(stageOf(screen({ ...joined, phase: 'unscheduled' })), 'waiting');
    assert.equal(stageOf(screen({ ...joined, phase: 'waiting', can_join: false })), 'waiting');
    assert.equal(stageOf(screen({ ...joined, phase: 'draw', draw: { available: true } })), 'draw');
    assert.equal(stageOf(screen({ ...joined, phase: 'draw', draw: { available: false, reason: 'alone' } })), 'blocked');
    assert.equal(stageOf(screen({ ...joined, phase: 'draw', pair: { state: 'active' } })), 'result');
    assert.equal(stageOf(screen({ ...joined, phase: 'draw', pair: { state: 'gone' } })), 'gone');
    // Пара важнее всего остального: подопечный есть — показываем его.
    assert.equal(stageOf(screen({ pair: { state: 'active' } })), 'result');
});

test('перечитанный экран пересчитывает стадию в покое, но не посреди движения', () => {
    const joined = { joined: true, wish: { text: 'x' }, phase: 'draw' };
    const gone = screen({ ...joined, pair: { state: 'gone', receiver: { id: 2, name: 'Б', wish: null } },
        draw: { available: true } });
    assert.equal(phaseAfterRefresh('result', gone), 'gone');
    assert.equal(phaseAfterRefresh('draw', screen({ ...joined, draw: { available: false, reason: 'no_one_left' } })), 'blocked');
    // Отсчёт дошёл до дня жеребьёвки — экран перечитан, стадия «тянем».
    assert.equal(phaseAfterRefresh('waiting', screen({ ...joined, draw: { available: true } })), 'draw');
    for (const moving of ['intro', 'sending', 'spinning', 'opening']) {
        assert.equal(phaseAfterRefresh(moving, gone), moving);
    }
    assert.equal(phaseAfterRefresh('result', null), 'result');
});

test('даты и обратный отсчёт по часам сервера', () => {
    assert.equal(formatDay('2026-12-25'), '25 декабря');
    assert.equal(formatDay('2027-01-05', { withYear: true }), '5 января 2027');
    assert.equal(formatDay(''), '');
    assert.equal(almatyMidnight('2026-12-15'), Date.parse('2026-12-14T19:00:00Z'));
    assert.ok(Number.isNaN(almatyMidnight(null)));
    assert.equal(clockOffset('2026-12-02T12:00:00+05:00', Date.parse('2026-12-02T06:59:50Z')), 10000);
    assert.equal(clockOffset('мусор', 123), 0);
    const target = almatyMidnight('2026-12-15');
    const parts = countdownParts(target, target - ((2 * 86400 + 3 * 3600 + 4 * 60 + 5) * 1000 + 300));
    assert.deepEqual(parts, { done: false, days: 2, hours: 3, minutes: 4, seconds: 5 });
    assert.equal(countdownParts(target, target).done, true);
    assert.equal(countdownParts(target, target + 5000).seconds, 0);
    assert.equal(countdownParts(NaN, 0).done, true);
});

test('склонение по числу', () => {
    const days = (n) => plural(n, 'день', 'дня', 'дней');
    assert.deepEqual([0, 1, 2, 4, 5, 11, 12, 14, 21, 22, 25, 101, 111].map(days),
        ['дней', 'день', 'дня', 'дня', 'дней', 'дней', 'дней', 'дней', 'день', 'дня', 'дней', 'день', 'дней']);
});

test('подпись: поле сервера, длина и пределы — как у rules.validate_signature', () => {
    assert.equal(SIGNATURE_WIDTH, 1000);
    assert.equal(SIGNATURE_HEIGHT, 300);
    // Доли поля (поле «1×1») → поле сервера, без повторов подряд, пустые штрихи выпадают.
    const normalized = normalizeStrokes([[[0.1, 0.5], [0.1, 0.5], [0.35, 0.55]], []], 1, 1);
    assert.deepEqual(normalized, [[[100, 150], [350, 165]]]);
    // Пиксели поля на экране → то же поле сервера.
    assert.deepEqual(normalizeStrokes([[[50, 60], [500, 70]]], 500, 120), [[[100, 150], [1000, 175]]]);
    assert.deepEqual(normalizeStrokes([[[-20, 500]]], 500, 120), [[[0, 300]]]);
    assert.equal(Math.round(strokesLength([[[0, 0], [30, 40]], [[0, 0], [0, 10]]])), 60);
    assert.equal(signatureReady([[[0, 0], [70, 0]]]), false);
    assert.equal(signatureReady([[[0, 0], [90, 0]]]), true);
    assert.equal(signatureFits([[[0, 0], [90, 0]]]), true);
    assert.equal(signatureFits(Array.from({ length: SIGNATURE_MAX_STROKES + 1 }, () => [[0, 0], [9, 0]])), false);
    assert.equal(signatureFits([Array.from({ length: SIGNATURE_MAX_POINTS + 1 }, (_v, i) => [i % 1000, 0])]), false);
});

test('тексты «не из кого тянуть»', () => {
    assert.match(blockedText('alone').title, /не из кого/i);
    assert.match(blockedText('no_one_left').title, /разобраны/);
});

test('хоровод: шесть разных цветов, перед зрителем — конверт по месту, по кругу', () => {
    const keys = LETTER_COLORS.map((c) => c.key);
    assert.equal(new Set(keys).size, 6);
    assert.equal(new Set(LETTER_COLORS.map((c) => c.hex)).size, 6);
    for (const color of LETTER_COLORS) assert.match(color.hex, /^#[0-9a-f]{6}$/);
    assert.equal(ringFront(0), 0);
    assert.equal(ringFront(5), 5);
    assert.equal(ringFront(6), 0);
    assert.equal(ringFront(13.4), 1);
    assert.equal(ringFront(-1), 5);
    assert.equal(ringFront(-7), 5);
});

test('хоровод: торможение без рывка и ровно на конверте', () => {
    const plan = planStop({ position: 12.37, speed: RING_SPEED });
    assert.ok(Number.isInteger(plan.index));
    assert.ok(plan.index - 12.37 >= (RING_SPEED * RING_BRAKE_MS) / 1000 / 3 - 1e-9);
    // Начальная скорость торможения — текущая скорость хоровода.
    const dt = 1;
    const v0 = ((stopPosition(plan, dt) - stopPosition(plan, 0)) / dt) * 1000;
    assert.ok(Math.abs(v0 - RING_SPEED) < 0.05, String(v0));
    assert.equal(stopPosition(plan, plan.durationMs), plan.index);
    assert.equal(stopPosition(plan, plan.durationMs * 3), plan.index);
    // Монотонно: назад хоровод не крутится.
    let prev = -Infinity;
    for (let t = 0; t <= plan.durationMs; t += plan.durationMs / 50) {
        const p = stopPosition(plan, t);
        assert.ok(p >= prev - 1e-9);
        prev = p;
    }
});

test('хоровод: разгон плавный, потом ровная скорость', () => {
    assert.equal(spinDistance(0), 0);
    const ramp = spinDistance(RING_SPIN_UP_MS);
    assert.ok(Math.abs(ramp - (RING_SPEED * RING_SPIN_UP_MS) / 2000) < 1e-9);
    const later = spinDistance(RING_SPIN_UP_MS + 1000);
    assert.ok(Math.abs(later - ramp - RING_SPEED) < 1e-9);
    assert.equal(easeOutCubic(0), 0);
    assert.equal(easeOutCubic(1), 1);
});

test('снежная шапка: замкнутый контур по ширине карточки, своя форма у каждого зерна', () => {
    for (const width of [180, 354, 614, 734]) {
        for (const seed of [1, 11, 23, 41]) {
            const { d, drips } = snowCapLayout(width, seed);
            assert.match(d, /^M 0 [\d.]+ /);
            assert.match(d, / Z$/);
            const numbers = d.match(/-?\d+(?:\.\d+)?/g).map(Number);
            const xs = numbers.filter((_, i) => i % 2 === 0);
            const ys = numbers.filter((_, i) => i % 2 === 1);
            // Внутри своего SVG: не шире карточки с напуском и не ниже холста.
            assert.ok(Math.min(...xs) >= 0 && Math.max(...xs) <= width, `${width}/${seed}: x вне ширины`);
            assert.ok(Math.min(...ys) >= 0 && Math.max(...ys) <= CAP_HEIGHT, `${width}/${seed}: y вне высоты`);
            assert.ok(drips >= 1, `${width}/${seed}: без подтёков`);
            assert.ok(!/NaN|undefined/.test(d));
        }
    }
    assert.equal(snowCapLayout(600, 7).d, snowCapLayout(600, 7).d);
    assert.notEqual(snowCapLayout(600, 7).d, snowCapLayout(600, 8).d);
    assert.deepEqual(snowCapLayout(0, 1), { d: '', drips: 0 });
});

test('сумма подарка: формат как у сервера, ввод с пробелами, границы те же', () => {
    const NB = '\u00a0';
    assert.equal(formatMoney(10000), `10${NB}000${NB}₸`);
    assert.equal(formatMoney(1250000), `1${NB}250${NB}000${NB}₸`);
    assert.equal(formatMoney(null), '');
    assert.equal(groupDigits('10000'), `10${NB}000`);
    assert.equal(groupDigits('10 0a00'), `10${NB}000`);
    assert.equal(parseMoney(`10${NB}000 ₸`), 10000);
    assert.equal(parseMoney('12,5'), null);
    assert.equal(parseMoney(''), null);
    assert.equal(giftLimitProblem(''), 'required');
    assert.equal(giftLimitProblem('десять'), 'invalid');
    assert.equal(giftLimitProblem('99'), 'range');
    assert.equal(giftLimitProblem('100'), null);
    assert.equal(giftLimitProblem('10 000 001'), 'range');
    // Границы — те же, что в secret_santa/rules.py.
    const rules = readFileSync(new URL('../secret_santa/rules.py', import.meta.url), 'utf8');
    assert.equal(Number(/GIFT_LIMIT_MIN = ([\d_]+)/.exec(rules)[1].replace(/_/g, '')), GIFT_LIMIT_MIN);
    assert.equal(Number(/GIFT_LIMIT_MAX = ([\d_]+)/.exec(rules)[1].replace(/_/g, '')), GIFT_LIMIT_MAX);
});

test('«Принёс подарок»: считаются только вытянувшие, отмеченные — из них', () => {
    const people = [
        { id: 1, receiver: { id: 2 }, gift: { at: '2026-12-26T10:00:00', by_name: 'Руководитель' } },
        { id: 2, receiver: { id: 3 }, gift: null },
        { id: 3, receiver: null, gift: null },                 // ещё не вытянул — отмечать нечего
        { id: 4, joined: false },
    ];
    assert.deepEqual(giftCounts(people), { brought: 1, of: 2 });
    assert.deepEqual(giftCounts([]), { brought: 0, of: 0 });
    assert.deepEqual(giftCounts(), { brought: 0, of: 0 });
});

test('имя файла выгрузки — как у сервера (report_filename)', () => {
    const day = new Date(2026, 11, 7, 15, 30);
    assert.equal(exportFileName(2026, 'СЗоВ', day), 'Тайный Санта 2026 — СЗоВ — 07.12.2026.xlsx');
    assert.equal(exportFileName(2026, ' А/Б: "В" ', day), 'Тайный Санта 2026 — А Б В — 07.12.2026.xlsx');
    assert.equal(exportFileName(2026, '', day), 'Тайный Санта 2026 — отдел — 07.12.2026.xlsx');
    assert.equal(exportFileName(2026, `Отдел${String.fromCharCode(7)}1`, day), 'Тайный Санта 2026 — Отдел 1 — 07.12.2026.xlsx');
});

test('ошибка выгрузки: JSON сервера из Blob, иначе — общая фраза', async () => {
    const asBlob = (text) => ({ response: { status: 403, data: new Blob([text], { type: 'application/json' }) } });
    assert.equal(await blobErrorText(asBlob('{"error":"Выгрузка учёта — у руководителя СЗоВ и супер-админов"}'), 'общая'),
        'Выгрузка учёта — у руководителя СЗоВ и супер-админов');
    assert.equal(await blobErrorText(asBlob('<html>502</html>'), 'общая'), 'общая');
    assert.equal(await blobErrorText({ response: { status: 500, data: { error: 'Текст' } } }, 'общая'), 'Текст');
    assert.match(await blobErrorText(new Error('Network Error'), 'общая'), /Нет связи с сервером/);
});

test('момент по Алматы и подпись — с точным временем (08.12.2026)', () => {
    assert.equal(almatyMoment('2026-12-15', '15:00'), Date.parse('2026-12-15T10:00:00Z'));
    assert.equal(almatyMoment('2026-12-15', null), almatyMidnight('2026-12-15'));    // без времени — полночь
    assert.equal(almatyMoment('2026-12-15', '25:00'), almatyMidnight('2026-12-15'));  // мусор — как без времени
    assert.ok(Number.isNaN(almatyMoment(null, '15:00')));
    assert.equal(formatWhen('2026-12-25', '17:30'), '25 декабря в 17:30');
    assert.equal(formatWhen('2026-12-25', null), '25 декабря');
    assert.equal(formatWhen('', '17:30'), '');
});

// ─────────────────────────────────────────────────────────────────────────
// Игра без жеребьёвки (владелец 09.12.2026, СЗоВ: «жеребьёвки нет, сотрудник будет
// видеть весь список участвующих и их пожелания»)
// ─────────────────────────────────────────────────────────────────────────

test('без жеребьёвки: вступил — список, не вступил — письмо или «приём закрыт», хоровода нет', () => {
    const base = { capabilities: { plays: true }, mode: 'list', phase: 'draw', draw: { available: false, reason: 'no_draw' } };
    assert.equal(stageOf({ ...base, joined: true, participants: [] }), 'list');
    // Пара, оставшаяся от старого сервера, стадию не меняет: жеребьёвки нет.
    assert.equal(stageOf({ ...base, joined: true, pair: { state: 'active', receiver: { id: 2 } } }), 'list');
    assert.equal(stageOf({ ...base, joined: false, can_join: false }), 'closed');
    assert.equal(stageOf({ ...base, joined: false, can_join: true }), 'intro');
    assert.equal(stageOf({ ...base, joined: false, can_join: true }, { introSeen: true }), 'letter');
    assert.equal(phaseAfterRefresh('list', { ...base, joined: true }), 'list');
    // Обычная игра — как была.
    assert.equal(stageOf({ ...base, mode: 'draw', joined: true, draw: { available: true } }), 'draw');
});

test('без жеребьёвки: «подарки принесли N из M» — из вступивших, пар не нужно', () => {
    const people = [
        { id: 1, joined: true, receiver: null, gift: { at: '2026-12-19T10:00:00' } },
        { id: 2, joined: true, receiver: null, gift: null },
        { id: 3, joined: false, receiver: null, gift: null },
    ];
    assert.deepEqual(giftCounts(people, { noDraw: true }), { brought: 1, of: 2 });
    assert.deepEqual(giftCounts(people), { brought: 0, of: 0 });                 // в обычной игре отметка — на паре
});

test('список участников: он сам — первым, остальные — как прислал сервер; поиск по ФИО и пожеланию', () => {
    const people = [
        { id: 1, name: 'Арманова Айгерим', wish: 'Плед', me: false },
        { id: 2, name: 'Бекова Дана', wish: 'Настольную игру', me: true },
        { id: 3, name: 'Ветров Илья', wish: 'Книгу про космос', me: false },
    ];
    assert.deepEqual(participantsView(people).map((p) => p.id), [2, 1, 3]);
    assert.deepEqual(participantsView(people, '  ветров ').map((p) => p.id), [3]);
    assert.deepEqual(participantsView(people, 'ИГРУ').map((p) => p.id), [2]);
    assert.deepEqual(participantsView(people, 'Дана Настольную').map((p) => p.id), []);   // имя и пожелание не склеиваются
    assert.deepEqual(participantsView(people, 'самолёт'), []);
    assert.deepEqual(participantsView(undefined), []);
});
