/*
 * Окно «Добавить оператора»: стажёры отдела, которых ещё не оформили (владелец 17.12.2026: «в моменте когда СВ хотят открыть
 * ещё один аккаунт выходило окно с аккаунтами стажеров у данного отдела и что бы среди них можно было выбрать»).
 *
 * Правила окна (src/components/employees/traineeChoice.js) и само окно: что открывается, когда стажёров нет, ручки ещё нет
 * или сервер не ответил; что видно в строке; что уходит в форму. Чей стажёр — решает сервер, tests/test_trainee_settlement.py.
 */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import {
    TRAINEE_SEARCH_FROM, readTrainees, sameFacts, sectionOf, shortDay, traineeDraft, traineeFacts, traineeMatches, traineeSections,
} from '../src/components/employees/traineeChoice.js';

const NOW = new Date(2026, 11, 17);
const person = (id, section, extra = {}) => ({
    id, name: `Стажёр ${id}`, login: `trainee_${id}`, section, stage: 'on_training', training_group: 'ОАК 11:00', trainer_name: 'Сапарова Айгерим',
    training_day: '2026-12-14', line_started_at: null, days_present: 0, attestation: null, other_vacancy: false, vacancy_name: 'Оператор тех. поддержки',
    department_name: 'СЗоВ — Служба заботы о водителях', same: null, draft: { name: `Стажёр ${id}`, phone: '+77055550505' }, ...extra,
});

test('секции: кто ждёт оформления — первым, приглашённые свёрнуты', () => {
    const items = [person(1, 'passed'), person(2, 'training'), person(3, 'training'), person(4, 'invited'), person(5, 'other')];
    assert.deepEqual(traineeSections(items).map((section) => [section.label, section.items.map((item) => item.id), section.folded]), [
        ['Сдали аттестацию', [1], false], ['Учатся', [2, 3], false], ['Заведены вручную', [5], false], ['Приглашены на обучение', [4], true],
    ]);
    // Одни приглашённые — раскрыты сразу; незнакомая секция нового сервера не теряет людей.
    assert.deepEqual(traineeSections([person(4, 'invited')]).map((section) => section.folded), [false]);
    assert.deepEqual(traineeSections([person(6, 'probation')]).map((section) => [section.key, section.items.length]), [['other', 1]]);
    assert.deepEqual(traineeSections([]), []);
    assert.deepEqual(traineeSections(null), []);
});

test('сайт новее сервера: прежний «на линии» и сдавшие среди учащихся — это «Сдали аттестацию»', () => {
    // Владелец 17.12.2026: «Как они могут выйти на линию если операторского аккаунта ещё нет… поменять на сдал аттестацию».
    const items = [person(1, 'line', { line_started_at: '2026-12-16' }), person(2, 'training', { attestation: 'passed' }),
        person(3, 'training', { attestation: 'failed' }), person(4, 'training')];
    assert.deepEqual(traineeSections(items).map((section) => [section.key, section.items.map((item) => item.id)]), [['passed', [1, 2]], ['training', [3, 4]]]);
    assert.deepEqual(items.map(sectionOf), ['passed', 'passed', 'training', 'training']);
    assert.deepEqual([sectionOf(null), sectionOf({}), sectionOf({ section: 'invited', attestation: 'passed' })], ['other', 'other', 'invited']);
    // Дня ожидания прежний сервер не присылал — справа пусто, а не «undefined»; «на линии» не говорим.
    assert.deepEqual(items.slice(0, 2).map((item) => traineeFacts(item, { now: NOW }).when), ['', '']);
});

test('поиск: по словам ФИО, казахские буквы и «ё» не мешают; найденное раскрыто', () => {
    const items = [person(1, 'passed', { name: 'Дәрібаев Қайрат' }), person(2, 'invited', { name: 'Семёнова Алёна' })];
    assert.deepEqual(traineeSections(items, 'дарибаев').map((section) => section.items[0].id), [1]);
    assert.deepEqual(traineeSections(items, '  алена  семен').map((section) => [section.items[0].id, section.folded]), [[2, false]]);
    assert.equal(traineeMatches(items[0], 'кайрат дарибаев'), true);
    assert.equal(traineeMatches(items[0], 'trainee_1'), true);
    assert.equal(traineeMatches(items[0], '5550505'), true);
    assert.equal(traineeMatches(items[0], 'кайрат семенова'), false);
    assert.deepEqual(traineeSections(items, 'никого'), []);
    const both = [person(1, 'passed', { name: 'Ким Анна' }), person(2, 'invited', { name: 'Ким Олег' })];
    assert.deepEqual([traineeSections(both, 'ким'), traineeSections(both)].map((found) => found.map((section) => section.folded)),
        [[false, false], [false, true]], 'нашлись и приглашённые — видны сразу');
    assert.ok(TRAINEE_SEARCH_FROM >= 5 && TRAINEE_SEARCH_FROM <= 12, 'короткому списку поиск не нужен, длинному — да');
});

test('строка: когда, где учится, чья вакансия', () => {
    const facts = (item, options = {}) => traineeFacts(item, { now: NOW, ...options });
    assert.equal(facts(person(1, 'passed', { passed_day: '2026-12-16' })).when, 'ждёт с 16.12');
    assert.equal(facts(person(1, 'passed')).when, '');
    assert.equal(facts(person(1, 'passed', { passed_day: '2025-12-30' })).when, 'ждёт с 30.12.2025');
    assert.equal(facts(person(1, 'training')).when, 'учится с 14.12');
    assert.deepEqual([1, 3, 5, 11, 21].map((days) => facts(person(1, 'training', { days_present: days })).when),
        ['1 день обучения', '3 дня обучения', '5 дней обучения', '11 дней обучения', '21 день обучения']);
    assert.equal(facts(person(1, 'invited', { training_day: '2026-12-21' })).when, 'обучение 21.12');
    assert.equal(facts(person(1, 'invited', { training_day: null })).when, '');
    assert.equal(facts(person(1, 'other')).when, '');
    assert.equal(facts(person(1, 'passed', { attestation: 'passed' })).place, 'ОАК 11:00 · тренер Сапарова Айгерим');       // о ней говорит секция
    assert.equal(facts(person(1, 'training', { attestation: 'failed' })).place, 'ОАК 11:00 · аттестация не сдана · тренер Сапарова Айгерим');
    assert.equal(facts(person(1, 'other', { training_group: null, trainer_name: null })).place, '');
    assert.equal(facts(person(1, 'training'), { withDepartment: true }).place, 'СЗоВ · ОАК 11:00 · тренер Сапарова Айгерим');
    assert.equal(facts(person(1, 'training')).note, '');
    assert.equal(facts(person(1, 'training', { other_vacancy: true })).note, 'вакансия — Оператор тех. поддержки');
    assert.equal(facts(person(1, 'training', { other_vacancy: true, vacancy_name: null })).note, '');
    assert.equal(shortDay('нет', NOW), '');
    assert.deepEqual(sameFacts({ name: 'Иванов Иван', login: 'user_1', group_name: 'Основа', hire_date: '2026-12-10', by: 'phone' }, NOW),
        { title: 'Иванов Иван', place: 'user_1 · Основа · с 10.12', why: 'совпал телефон' });
    assert.deepEqual(sameFacts({ name: 'Иванов Иван', login: 'user_1', group_name: null, hire_date: null, by: 'name' }, NOW),
        { title: 'Иванов Иван', place: 'user_1', why: 'совпали фамилия и имя' });
    assert.equal(sameFacts(null), null);
});

test('черновик формы: известное о стажёре поверх полей кнопки, без id', () => {
    const base = { name: '', rate: 1, direction_id: '', hire_date: '', supervisor_id: 5, status: 'working', role: 'operator' };
    const draft = traineeDraft(base, person(7, 'passed', {
        draft: { id: 7, name: 'Касымов Тимур', phone: '+77055550505', supervisor_id: null, email: '', hire_date: '2026-12-16', rate: 0.75, has_proxy: false },
    }));
    assert.deepEqual(draft, {
        name: 'Касымов Тимур', rate: 0.75, direction_id: '', hire_date: '2026-12-16', supervisor_id: 5, status: 'working', role: 'operator',
        phone: '+77055550505', has_proxy: false, trainee_user_id: 7, trainee_login: 'trainee_7',
    });
    assert.deepEqual(base.name, '', 'черновик кнопки не меняется: по нему же открывают пустую форму');
});

test('стажёров нет или ручки ещё нет — сразу форма; сервер не ответил — ошибка, а не тихая пустая форма', async () => {
    const people = [person(1, 'passed')];
    const failing = (error) => async () => { throw error; };
    const answered = (status) => Object.assign(new Error('x'), { response: { status } });
    const probe = (status) => async () => ({ status });
    const never = async () => { throw new Error('лишний запрос'); };
    const asked = [];
    assert.deepEqual(await readTrainees({ load: async (id) => { asked.push(id); return people; }, probe: never, departmentId: 367 }), { phase: 'ready', items: people });
    assert.deepEqual(asked, [367]);
    assert.equal((await readTrainees({ load: async () => [], probe: never })).phase, 'blank');
    // Сайт новее сервера: предзапрос обрывается без ответа, а простой запрос видит 404.
    assert.equal((await readTrainees({ load: failing(new Error('Network Error')), probe: probe(404) })).phase, 'blank');
    assert.equal((await readTrainees({ load: failing(answered(404)), probe: never })).phase, 'blank');
    assert.equal((await readTrainees({ load: failing(answered(403)), probe: never })).phase, 'blank');
    assert.equal((await readTrainees({ load: failing(new Error('Network Error')), probe: probe(401) })).phase, 'failed');
    assert.equal((await readTrainees({ load: failing(new Error('Network Error')), probe: never })).phase, 'failed');
    // Сервер ответил ошибкой — ручка на месте, проверять её незачем.
    for (const check of [never, probe(404)]) {
        assert.equal((await readTrainees({ load: failing(answered(500)), probe: check })).phase, 'failed');
    }
});

// ─── само окно ────────────────────────────────────────────────────────────────

const require = createRequire(import.meta.url);
const React = require('react');
const compiled = await build({
    entryPoints: [fileURLToPath(new URL('../src/components/employees/TraineePicker.jsx', import.meta.url))],
    bundle: true, write: false, format: 'cjs', platform: 'node', packages: 'external', jsx: 'automatic', loader: { '.css': 'empty' },
});
const pickerModule = { exports: {} };
new Function('require', 'module', 'exports', compiled.outputFiles[0].text)(require, pickerModule, pickerModule.exports);
const TraineePicker = pickerModule.exports.default;

/* Настоящее окно со своими состояниями: эффекты выполняются после каждой отрисовки, дочерние части разворачиваются. */
function openWindow(props) {
    const state = [];
    const effects = [];
    let cursor = 0;
    let effectCursor = 0;
    const same = (a, b) => a && b && a.length === b.length && a.every((value, index) => Object.is(value, b[index]));
    const dispatcher = {
        useState(initial) {
            const slot = cursor++;
            if (!(slot in state)) state[slot] = typeof initial === 'function' ? initial() : initial;
            return [state[slot], (next) => { state[slot] = typeof next === 'function' ? next(state[slot]) : next; }];
        },
        useRef(initial) { return this.useState(() => ({ current: initial }))[0]; },
        useCallback(callback, deps) {
            const [memo] = this.useState(() => ({ deps: null, value: null }));
            if (!same(memo.deps, deps)) Object.assign(memo, { deps, value: callback });
            return memo.value;
        },
        useMemo(factory) { return factory(); },
        useEffect(effect, deps) {
            const slot = effectCursor++;
            if (!effects[slot] || !same(effects[slot].deps, deps)) effects[slot] = { deps, run: effect };
        },
    };
    const internals = React.__SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED.ReactCurrentDispatcher;
    const ui = { props };
    ui.render = () => {
        for (;;) {
            cursor = 0; effectCursor = 0;
            const previous = internals.current;
            internals.current = dispatcher;
            let tree;
            try { tree = TraineePicker(ui.props); } finally { internals.current = previous; }
            const pending = effects.filter((effect) => effect.run);
            if (!pending.length) return tree;
            pending.forEach((effect) => { const { run } = effect; effect.run = null; run(); });
        }
    };
    const expand = (node) => {
        if (Array.isArray(node)) return node.flatMap(expand);
        if (!node || typeof node !== 'object') return node === null || node === undefined || typeof node === 'boolean' ? [] : [String(node)];
        if (typeof node.type === 'function' && node.type.name !== 'IosModal' && node.type.name !== 'IosHint') return expand(node.type(node.props));
        return [{ type: node.type, props: node.props, children: expand([node.props?.children, node.props?.footer]) }];
    };
    const text = (nodes) => nodes.map((node) => (typeof node === 'string' ? node : text(node.children))).join(' ');
    const flat = (nodes) => nodes.flatMap((node) => (typeof node === 'string' ? [] : [node, ...flat(node.children)]));
    ui.modal = () => ui.render();
    ui.text = () => text(expand(ui.render())).replace(/\s+/g, ' ');
    ui.click = async (label) => {
        const button = flat(expand(ui.render())).find((node) => node.type === 'button' && text(node.children).includes(label));
        assert.ok(button, `кнопка «${label}» есть в: ${ui.text()}`);
        await button.props.onClick();
    };
    ui.settle = async () => { ui.render(); for (let i = 0; i < 12; i += 1) await Promise.resolve(); return ui.render(); };
    return ui;
}

const request = (extra = {}) => ({ open: true, draft: { name: '', role: 'operator', supervisor_id: 5 }, departmentId: '', title: 'Добавить оператора', ...extra });
const handlers = (log, items) => ({
    load: async () => items, probe: async () => ({ status: 401 }),
    onForm: (draft) => log.push(['form', draft]), onClose: () => log.push(['close']),
    confirmSame: async (trainee, operator) => log.push(['same', trainee.id, operator.id]),
});

test('окно: стажёры есть — список; выбор ведёт в форму, «Нет в списке» — в пустую', async () => {
    const log = [];
    const ui = openWindow({ request: request(), ...handlers(log, [person(1, 'passed', { attestation: 'passed', passed_day: '2026-12-16' }), person(2, 'invited')]) });
    const modal = await ui.settle();
    assert.equal(modal.props.open, true);
    assert.equal(modal.props.title, 'Добавить оператора');
    assert.match(ui.text(), /Сдали аттестацию 1 Стажёр 1 ждёт с 16\.12 /);
    assert.ok(!ui.text().includes('Стажёр 2'), 'приглашённые свёрнуты');
    await ui.click('Показать');
    assert.ok(ui.text().includes('Стажёр 2'));
    await ui.click('Стажёр 1');
    await ui.click('Нет в списке');
    assert.equal(log[0][1].trainee_user_id, 1);
    assert.equal(log[0][1].supervisor_id, 5);
    assert.equal(log[1][1], ui.props.request.draft);
});

test('окно: стажёров нет — сразу форма, окна не видно', async () => {
    const log = [];
    const ui = openWindow({ request: request(), ...handlers(log, []) });
    const modal = await ui.settle();
    assert.equal(modal.props.open, false);
    assert.deepEqual(log, [['form', ui.props.request.draft]]);
});

test('окно: похоже, аккаунт уже есть — сначала спрашивает', async () => {
    const log = [];
    const same = { id: 900, name: 'Иванов Иван Петрович', login: 'user_900', group_name: 'Основа', hire_date: '2026-12-10', by: 'phone' };
    const ui = openWindow({ request: request(), ...handlers(log, [person(1, 'training', { same }), person(2, 'training')]) });
    await ui.settle();
    assert.match(ui.text(), /Похоже, уже есть аккаунт — user_900/);
    await ui.click('Стажёр 1');
    assert.deepEqual(log, [], 'форма сама не открылась');
    assert.match(ui.text(), /Иванов Иван Петрович .*совпал телефон/);
    await ui.click('Другой человек');
    assert.equal(log[0][1].trainee_user_id, 1);
    await ui.click('Один человек');
    assert.deepEqual(log[1], ['same', 1, 900]);
    assert.ok(!ui.text().includes('Стажёр 1'), 'закрытого стажёра в списке больше нет');
    assert.ok(ui.text().includes('Стажёр 2'));
});

test('окно: последний закрытый стажёр закрывает и окно; отказ сервера виден', async () => {
    const same = { id: 900, name: 'Иванов', login: 'user_900', by: 'name' };
    const log = [];
    const last = openWindow({ request: request(), ...handlers(log, [person(1, 'training', { same })]) });
    await last.settle();
    await last.click('Стажёр 1');
    await last.click('Один человек');
    assert.deepEqual(log, [['same', 1, 900], ['close']]);
    const refused = openWindow({ request: request(), ...handlers([], [person(1, 'training', { same })]),
        confirmSame: async () => { throw Object.assign(new Error('x'), { response: { data: { error: 'Список изменился — откройте окно заново' } } }); } });
    await refused.settle();
    await refused.click('Стажёр 1');
    await refused.click('Один человек');
    assert.match(refused.text(), /Список изменился/);
});

test('окно: сервер не ответил — «Повторить» читает список снова', async () => {
    let calls = 0;
    const log = [];
    const ui = openWindow({ request: request(), ...handlers(log, []),
        load: async () => { calls += 1; if (calls === 1) throw Object.assign(new Error('x'), { response: { status: 500 } }); return [person(3, 'passed')]; } });
    await ui.settle();
    assert.match(ui.text(), /Не удалось загрузить стажёров/);
    assert.deepEqual(log, []);
    await ui.click('Повторить');
    await ui.settle();
    assert.ok(ui.text().includes('Стажёр 3'));
});

test('окно: закрыли, пока список шёл, — ответ ничего не открывает', async () => {
    const log = [];
    let answer;
    const ui = openWindow({ request: request(), ...handlers(log, []), load: () => new Promise((resolve) => { answer = resolve; }) });
    ui.render();
    ui.props = { ...ui.props, request: { ...ui.props.request, open: false } };
    ui.render();
    answer([]);
    await ui.settle();
    assert.deepEqual(log, []);
});
