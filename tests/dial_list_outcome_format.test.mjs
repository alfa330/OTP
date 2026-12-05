/*
 * Типы итогов звонка (запрос владельца 29.09.2026): подпись «Отказ · Дорого»,
 * сборка списка итогов с типами для PUT и для «есть несохранённые изменения»,
 * чипы типов в журнале. Логика — в src/components/dial_list/outcomeFormat.js
 * (без React), бейдж итога дополнительно отрисовывается через react-dom/server.
 *
 * Что защищаем:
 *   • формат подписи — тот же строит телефон, разойтись им нельзя;
 *   • типы уходят на сервер ВСЕГДА и целиком: для сервера список полный, и тип,
 *     которого в нём нет, выключается;
 *   • снимок «сохранено» и снимок рабочей копии совпадают сразу после загрузки,
 *     а любая правка типа делает список «изменённым»;
 *   • чип с нулём не показываем, выбранный — показываем, «Без типа» — отдельно.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';

import {
    SUBTYPES_MAX,
    SUBTYPE_NONE,
    SUBTYPE_SEP,
    activeSubtypeCount,
    applyIdMap,
    isNewId,
    savedIdMap,
    outcomeLabel,
    outcomeSubtypeName,
    outcomesSnapshot,
    remapExpanded,
    rowKey,
    serializeOutcomes,
    serverHasSubtypes,
    subtypeChips,
    subtypesOpen,
    subtypesToggleLabel,
    toEditable,
    validateOutcomes,
    OUTCOME_GROUPS_MAX,
    mainGroupKey,
    newGroupKey,
    outcomeGroupOf,
    serializeGroups,
    toEditableGroups,
    GROUP_OFF,
    GROUP_OPTIONAL,
    GROUP_REQUIRED,
    GROUP_STATE_HINT,
    GROUP_STATE_OPTIONS,
    groupState,
    groupTabLabel,
    groupsKnowEnabled,
    makeMainGroup,
    withGroupState,
} from '../src/components/dial_list/outcomeFormat.js';

const REFUSAL = { id: 'o-1', name: 'Отказ', color: '#FF3B30' };

/* То, что отдаёт GET /api/dial_list/departments/<id>/outcomes. */
const SERVER_OUTCOMES = [
    {
        id: 'o-1', name: 'Отказ', color: '#FF3B30', position: 1, requeue: false, is_active: true, used: 17,
        subtypes: [
            { id: 's-1', name: 'Дорого', position: 1, is_active: true, used: 5 },
            { id: 's-2', name: 'Уже работает в другом парке', position: 2, is_active: true, used: 2 },
            { id: 's-3', name: 'Не интересно', position: 3, is_active: false, used: 1 },
        ],
    },
    {
        id: 'o-2', name: 'Перезвонить позже', color: '#FF9F0A', position: 2, requeue: true, is_active: true, used: 3,
        subtypes: [],
    },
];

test('подпись: итог и тип через среднюю точку', () => {
    assert.equal(SUBTYPE_SEP, ' · ');
    assert.equal(outcomeLabel({ ...REFUSAL, subtype: { id: 's-1', name: 'Дорого' } }), 'Отказ · Дорого');
    assert.equal(outcomeLabel({ ...REFUSAL, subtype: null }), 'Отказ');
    assert.equal(outcomeLabel(REFUSAL), 'Отказ');
    assert.equal(outcomeLabel({ ...REFUSAL, subtype: { id: 's-1', name: '  ' } }), 'Отказ');
    assert.equal(outcomeLabel(null), '');
    assert.equal(outcomeLabel({ name: '' , subtype: { name: 'Дорого' } }), '');
    assert.equal(outcomeSubtypeName({ subtype: { name: ' Дорого ' } }), 'Дорого');
    assert.equal(outcomeSubtypeName({}), '');
});

test('новые строки редактора — по префиксу new-', () => {
    assert.equal(isNewId('new-1727600000000-0'), true);
    assert.equal(isNewId('b0f1c7de-0000-4000-8000-000000000000'), false);
    assert.equal(isNewId(undefined), false);
});

test('toEditable: у каждого итога свой массив типов, старый сервер — пустой', () => {
    const list = toEditable(SERVER_OUTCOMES);
    assert.notEqual(list[0].subtypes, SERVER_OUTCOMES[0].subtypes);
    assert.notEqual(list[0].subtypes[0], SERVER_OUTCOMES[0].subtypes[0]);
    assert.deepEqual(list[0].subtypes, SERVER_OUTCOMES[0].subtypes);
    const old = toEditable([{ id: 'o-1', name: 'Отказ', color: '#FF3B30', requeue: false, is_active: true }]);
    assert.deepEqual(old[0].subtypes, []);
    assert.deepEqual(toEditable(undefined), []);
});

test('старый сервер без типов: раскрывашку не предлагаем, иначе PUT молча их выбросит', () => {
    assert.equal(serverHasSubtypes(SERVER_OUTCOMES), true);
    assert.equal(serverHasSubtypes([{ ...SERVER_OUTCOMES[1], subtypes: [] }]), true);
    assert.equal(serverHasSubtypes([{ id: 'o-1', name: 'Отказ', color: '#FF3B30', requeue: false, is_active: true }]), false);
    assert.equal(serverHasSubtypes([]), true);
    assert.equal(serverHasSubtypes(undefined), true);
});

test('serializeOutcomes: полный вложенный список, новые — без id', () => {
    const items = toEditable(SERVER_OUTCOMES);
    items[0].subtypes.push({ id: 'new-1-0', name: '  Далеко от дома  ', is_active: true, used: 0 });
    items.push({ id: 'new-2-1', name: ' Не дозвонились ', color: '#8E8E93', requeue: false, is_active: true, used: 0, subtypes: [] });
    const payload = serializeOutcomes(items);
    assert.deepEqual(payload[0], {
        id: 'o-1', name: 'Отказ', color: '#FF3B30', requeue: false, is_active: true,
        subtypes: [
            { id: 's-1', name: 'Дорого', is_active: true },
            { id: 's-2', name: 'Уже работает в другом парке', is_active: true },
            { id: 's-3', name: 'Не интересно', is_active: false },
            { id: undefined, name: 'Далеко от дома', is_active: true },
        ],
    });
    // У итога без типов ключ всё равно есть: пустой список, а не «не трогать».
    assert.deepEqual(payload[1].subtypes, []);
    assert.equal(payload[2].id, undefined);
    assert.equal(payload[2].name, 'Не дозвонились');
    // В JSON id новых строк пропадает вовсе — сервер их вставит.
    const json = JSON.parse(JSON.stringify({ items: payload }));
    assert.equal('id' in json.items[0].subtypes[3], false);
    assert.equal('id' in json.items[2], false);
    assert.ok(json.items.every((o) => Array.isArray(o.subtypes)));
    // Длинное название режется до 64, как на сервере.
    const long = serializeOutcomes([{ ...items[1], subtypes: [{ id: 'new-3', name: 'я'.repeat(80), is_active: true }] }]);
    assert.equal(long[0].subtypes[0].name.length, 64);
});

test('снимок: после загрузки чисто, любая правка типа — изменено', () => {
    const saved = outcomesSnapshot(toEditable(SERVER_OUTCOMES));
    const items = toEditable(SERVER_OUTCOMES);
    assert.equal(outcomesSnapshot(items), saved);
    // used в снимок не входит: число меняется от звонков, а не от правки.
    items[0].subtypes[0].used = 99;
    assert.equal(outcomesSnapshot(items), saved);

    const renamed = toEditable(SERVER_OUTCOMES);
    renamed[0].subtypes[0].name = 'Очень дорого';
    assert.notEqual(outcomesSnapshot(renamed), saved);

    const off = toEditable(SERVER_OUTCOMES);
    off[0].subtypes[1].is_active = false;
    assert.notEqual(outcomesSnapshot(off), saved);

    const moved = toEditable(SERVER_OUTCOMES);
    [moved[0].subtypes[0], moved[0].subtypes[1]] = [moved[0].subtypes[1], moved[0].subtypes[0]];
    assert.notEqual(outcomesSnapshot(moved), saved);

    // Пустая новая строка — черновик (20.11.2026, редактор сохраняет сам): правкой не считается и на
    // сервер не уходит; вписали название — правка.
    const draft = toEditable(SERVER_OUTCOMES);
    draft[1].subtypes.push({ id: 'new-9', name: '', is_active: true, used: 0 });
    assert.equal(outcomesSnapshot(draft), saved);
    const added = toEditable(SERVER_OUTCOMES);
    added[1].subtypes.push({ id: 'new-9', name: 'Позже', is_active: true, used: 0 });
    assert.notEqual(outcomesSnapshot(added), saved);
    const draftOutcome = toEditable(SERVER_OUTCOMES);
    draftOutcome.push({ id: 'new-8', name: ' ', color: '#8E8E93', requeue: false, is_active: true, subtypes: [] });
    assert.equal(outcomesSnapshot(draftOutcome), saved);

    // Прежние поля итога по-прежнему отслеживаются.
    const requeueOff = toEditable(SERVER_OUTCOMES);
    requeueOff[1].requeue = false;
    assert.notEqual(outcomesSnapshot(requeueOff), saved);
});

test('validateOutcomes: те же правила, что у сервера', () => {
    const ok = serializeOutcomes(toEditable(SERVER_OUTCOMES));
    assert.equal(validateOutcomes(ok), '');

    const noName = serializeOutcomes([{ ...SERVER_OUTCOMES[1], name: '  ' }]);
    assert.equal(validateOutcomes(noName), 'У каждого итога должно быть название');

    // Новый тип без названия — черновик: не уходит и сохранению не мешает. Стёрли название у
    // сохранённого — ошибка, как у сервера.
    const draftSub = serializeOutcomes([{ ...SERVER_OUTCOMES[0], subtypes: [{ id: 'new-1', name: ' ', is_active: true }] }]);
    assert.deepEqual(draftSub[0].subtypes, []);
    assert.equal(validateOutcomes(draftSub), '');
    const emptySub = serializeOutcomes([{ ...SERVER_OUTCOMES[0], subtypes: [{ id: 's-1', name: ' ', is_active: true }] }]);
    assert.match(validateOutcomes(emptySub), /Отказ/);
    assert.match(validateOutcomes(emptySub), /названи/);
    // Повтор названия итога и «все выключены» — до запроса, как у сервера.
    assert.equal(validateOutcomes(serializeOutcomes([SERVER_OUTCOMES[0], { ...SERVER_OUTCOMES[1], name: ' отказ' }])),
        'Итог «отказ» повторяется');
    assert.equal(validateOutcomes(serializeOutcomes(SERVER_OUTCOMES.map((o) => ({ ...o, is_active: false })))),
        'Хотя бы один итог должен быть включён');

    const dup = serializeOutcomes([{
        ...SERVER_OUTCOMES[0],
        subtypes: [{ id: 's-1', name: 'Дорого', is_active: true }, { id: 'new-1', name: 'ДОРОГО ', is_active: true }],
    }]);
    assert.equal(validateOutcomes(dup), 'Тип «ДОРОГО» у итога «Отказ» повторяется');

    // Одинаковые названия у разных итогов — можно.
    const sameAcross = serializeOutcomes([
        { ...SERVER_OUTCOMES[0], subtypes: [{ id: 'new-1', name: 'Другое', is_active: true }] },
        { ...SERVER_OUTCOMES[1], subtypes: [{ id: 'new-2', name: 'Другое', is_active: true }] },
    ]);
    assert.equal(validateOutcomes(sameAcross), '');

    const many = Array.from({ length: SUBTYPES_MAX + 1 }, (_, i) => ({ id: `new-${i}`, name: `Тип ${i}`, is_active: i % 2 === 0 }));
    assert.equal(validateOutcomes(serializeOutcomes([{ ...SERVER_OUTCOMES[0], subtypes: many }])), 'У итога «Отказ» не больше 20 типов');
    assert.equal(validateOutcomes(serializeOutcomes([{ ...SERVER_OUTCOMES[0], subtypes: many.slice(0, SUBTYPES_MAX) }])), '');
});

test('после автосохранения: временные id → настоящие, набранное во время запроса не пропадает', () => {
    // Ушло на сервер: новая причина «Дорого» у «Отказа», новый итог «Думает» с причиной, черновик.
    const sent = toEditable(SERVER_OUTCOMES);
    sent[0].subtypes.push({ id: 'new-1', name: 'Дорого ', is_active: true, used: 0 });
    sent[0].subtypes[0].name = 'Очень дорого';
    sent.push({ id: 'new-2', name: 'Думает', color: '#8E8E93', requeue: false, is_active: true, used: 0,
                subtypes: [{ id: 'new-3', name: 'Спросит жену', is_active: true, used: 0 },
                           { id: 'new-4', name: '', is_active: true, used: 0 }] });
    // Ответ сервера: выключенные — в конце, у новых — настоящие id.
    const server = [
        { ...SERVER_OUTCOMES[0], subtypes: [
            { id: 's-1', name: 'Очень дорого', is_active: true }, { id: 's-2', name: 'Уже работает в другом парке', is_active: true },
            { id: 's-9', name: 'Дорого', is_active: true }, { id: 's-3', name: 'Не интересно', is_active: false }] },
        SERVER_OUTCOMES[1],
        { id: 'o-7', name: 'Думает', color: '#8E8E93', requeue: false, is_active: true,
          subtypes: [{ id: 's-10', name: 'Спросит жену', is_active: true }] },
    ];
    const idMap = savedIdMap(sent, server);
    assert.deepEqual(idMap, { 'new-1': 's-9', 'new-2': 'o-7', 'new-3': 's-10' });
    // Пока шёл ответ, «Дорого» дописали до «Дорого для меня»: id настоящий, текст — набранный.
    const working = toEditable(sent);
    working[0].subtypes[3].name = 'Дорого для меня';
    const mapped = applyIdMap(working, idMap);
    assert.deepEqual(mapped[0].subtypes.map((s) => [s.id, s.name]), [
        ['s-1', 'Очень дорого'], ['s-2', 'Уже работает в другом парке'], ['s-3', 'Не интересно'],
        ['s-9', 'Дорого для меня']]);
    assert.deepEqual(mapped[2].subtypes.map((s) => s.id), ['s-10', 'new-4']);
    // Сохранённое = отправленное с настоящими id: без новой правки — чисто, с ней — изменено.
    const savedNow = outcomesSnapshot(applyIdMap(sent, idMap));
    assert.equal(outcomesSnapshot(applyIdMap(toEditable(sent), idMap)), savedNow);
    assert.notEqual(outcomesSnapshot(mapped), savedNow);
    // Повторное сохранение — уже без «new-»: сервер обновит, а не заведёт вторые «Дорого» и «Думает».
    assert.ok(serializeOutcomes(mapped).every((o) => o.id && o.subtypes.every((s) => s.id)));
});

test('ключ строки не меняется, когда автосохранение даёт настоящий id (курсор не выпадает из поля)', () => {
    // Новая строка: _key = временный id. После сохранения id настоящий, ключ — прежний.
    const working = toEditable(SERVER_OUTCOMES);
    working[0].subtypes.push({ id: 'new-7', _key: 'new-7', name: 'Хоч', is_active: true, used: 0 });
    working.push({ id: 'new-8', _key: 'new-8', name: 'Подумает', color: '#8E8E93', requeue: false, is_active: true,
                   used: 0, subtypes: [] });
    const mapped = applyIdMap(working, { 'new-7': 's-21', 'new-8': 'o-22' });
    assert.equal(mapped[0].subtypes[3].id, 's-21');
    assert.equal(rowKey(mapped[0].subtypes[3]), 'new-7');
    assert.equal(rowKey(mapped[2]), 'new-8');
    // Строки с сервера — ключ по id, как раньше.
    assert.equal(rowKey(mapped[0].subtypes[0]), 's-1');
    assert.equal(rowKey(mapped[0]), 'o-1');
    // На сервер и в снимок «сохранено» ключ не попадает.
    assert.ok(!JSON.stringify(serializeOutcomes(mapped)).includes('_key'));
    assert.equal(outcomesSnapshot(mapped), outcomesSnapshot(mapped.map((o) => ({
        ...o, _key: undefined, subtypes: o.subtypes.map((s) => ({ ...s, _key: undefined })) }))));
});

test('список типов раскрыт, если типы есть и его не сворачивали руками', () => {
    const refusal = SERVER_OUTCOMES[0];
    const empty = SERVER_OUTCOMES[1];
    assert.equal(subtypesOpen(refusal, {}), true);
    assert.equal(subtypesOpen(refusal, undefined), true);
    assert.equal(subtypesOpen(empty, {}), false);
    assert.equal(subtypesOpen(refusal, { 'o-1': false }), false);
    assert.equal(subtypesOpen(empty, { 'o-2': true }), true);
    assert.equal(subtypesOpen({ id: 'o-3' }, {}), false);
});

test('раскрывашка типов: «Типы · N» по включённым', () => {
    assert.equal(activeSubtypeCount(SERVER_OUTCOMES[0]), 2);
    assert.equal(subtypesToggleLabel(SERVER_OUTCOMES[0]), 'Типы · 2');
    assert.equal(subtypesToggleLabel(SERVER_OUTCOMES[1]), 'Добавить типы');
    assert.equal(subtypesToggleLabel(SERVER_OUTCOMES[1], false), '');
    const allOff = { subtypes: [{ id: 's-3', name: 'Не интересно', is_active: false }] };
    assert.equal(subtypesToggleLabel(allOff), 'Типы');
    assert.equal(subtypesToggleLabel(allOff, false), 'Типы');
    assert.equal(subtypesToggleLabel({}), 'Добавить типы');
});

test('раскрытый новый итог остаётся раскрытым после сохранения', () => {
    const before = [
        { id: 'o-1', name: 'Отказ' },
        { id: 'new-5', name: ' Думает ' },
        { id: 'o-2', name: 'Перезвонить позже' },
    ];
    const after = [
        { id: 'o-1', name: 'Отказ' },
        { id: 'o-9', name: 'Думает' },
        { id: 'o-2', name: 'Перезвонить позже' },
    ];
    assert.deepEqual(remapExpanded(before, { 'new-5': true, 'o-2': false }, after), { 'o-9': true });
    assert.deepEqual(remapExpanded(before, { 'o-1': true }, after), { 'o-1': true });
    assert.deepEqual(remapExpanded(before, {}, after), {});
});

/* Элемент by_outcome из GET …/leads. */
const BY_OUTCOME = {
    id: 'o-1', name: 'Отказ', color: '#FF3B30', is_active: true, count: 12,
    subtypes: [
        { id: 's-1', name: 'Дорого', is_active: true, count: 5 },
        { id: 's-2', name: 'Уже работает в другом парке', is_active: true, count: 0 },
        { id: 's-3', name: 'Не интересно', is_active: false, count: 3 },
    ],
    none_count: 4,
};

test('чипы типов: без нулей, выбранный остаётся, «Без типа» в конце', () => {
    assert.deepEqual(subtypeChips(BY_OUTCOME).map((c) => [c.id, c.count]), [['s-1', 5], ['s-3', 3], [SUBTYPE_NONE, 4]]);
    const none = subtypeChips(BY_OUTCOME).at(-1);
    assert.equal(none.name, 'Без типа');
    assert.equal(none.none, true);
    assert.equal(subtypeChips(BY_OUTCOME)[1].is_active, false);

    // Выбранный тип с нулём не пропадает — иначе фильтр не снять.
    assert.deepEqual(subtypeChips(BY_OUTCOME, 's-2').map((c) => c.id), ['s-1', 's-2', 's-3', SUBTYPE_NONE]);
    // Выбранный «Без типа» остаётся и при нуле.
    assert.deepEqual(subtypeChips({ ...BY_OUTCOME, none_count: 0 }, SUBTYPE_NONE).map((c) => [c.id, c.count]),
        [['s-1', 5], ['s-3', 3], [SUBTYPE_NONE, 0]]);
    assert.deepEqual(subtypeChips({ ...BY_OUTCOME, none_count: 0 }).map((c) => c.id), ['s-1', 's-3']);
});

test('чипы типов: у итога без типов второго ряда нет; старый сервер — тоже', () => {
    assert.deepEqual(subtypeChips({ id: 'o-2', count: 7, subtypes: [], none_count: 7 }), []);
    assert.deepEqual(subtypeChips({ id: 'o-2', count: 7 }), []);
    assert.deepEqual(subtypeChips(undefined), []);
    // Типы есть, но никто их не выбирал: остаётся один «Без типа» — это правда.
    const onlyNone = subtypeChips({ ...BY_OUTCOME, subtypes: BY_OUTCOME.subtypes.map((s) => ({ ...s, count: 0 })) });
    assert.deepEqual(onlyNone.map((c) => c.id), [SUBTYPE_NONE]);
    // Ничего нет — ряда нет.
    assert.deepEqual(subtypeChips({ ...BY_OUTCOME, none_count: 0, subtypes: BY_OUTCOME.subtypes.map((s) => ({ ...s, count: 0 })) }), []);
});

/* ─── бейдж итога: настоящий компонент через react-dom/server ─────────── */

const require = createRequire(import.meta.url);
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { buildSync } = require('esbuild');
const { mkdirSync } = require('node:fs');
const { join } = require('node:path');

async function loadPanelModule() {
    /* Панель тянет FaIcon и UI-кит — собираем её одним бандлом, React и иконки
       оставляем внешними. Бандл кладём внутрь проекта: из системной временной
       папки `import 'react'` не разрешается (так же сделан custom_select_render). */
    const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
    mkdirSync(dir, { recursive: true });
    const file = join(dir, 'DialListOutcomesPanel.mjs');
    buildSync({
        entryPoints: [new URL('../src/components/dial_list/DialListOutcomesPanel.jsx', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')],
        bundle: true,
        format: 'esm',
        platform: 'node',
        target: 'node18',
        outfile: file,
        loader: { '.js': 'jsx', '.jsx': 'jsx' },
        jsx: 'transform',
        external: ['react', 'react-dom', 'react-dom/*', 'lucide-react'],
        logLevel: 'silent',
    });
    return import(`file://${file.replace(/\\/g, '/')}`);
}

const { OutcomeBadge } = await loadPanelModule();
const render = (props) => renderToStaticMarkup(React.createElement(OutcomeBadge, props));

test('OutcomeBadge: «Отказ · Дорого», полная подпись в title', () => {
    const html = render({ outcome: { ...REFUSAL, subtype: { id: 's-1', name: 'Дорого' } }, small: true });
    assert.match(html, /title="Отказ · Дорого"/);
    assert.match(html, />Отказ<span class="opacity-75"> · Дорого<\/span>/);
});

test('OutcomeBadge: без типа — как раньше', () => {
    const html = render({ outcome: { ...REFUSAL, subtype: null } });
    assert.match(html, /title="Отказ"/);
    assert.doesNotMatch(html, /·/);
    assert.equal(render({ outcome: null }), '');
});

test('«в счёт попыток» (24.11.2026): ключ — только когда сервер его прислал, без «перезвонить» — false, у Тез нет', () => {
    const items = toEditable([
        { id: 'o-1', name: 'Сброс', color: '#FF3B30', requeue: true, requeue_counts: true, is_active: true, subtypes: [] },
        { id: 'o-2', name: 'Отказ', color: '#FF3B30', requeue: false, requeue_counts: true, is_active: true, subtypes: [] },
        { id: 'o-3', name: 'Перезвонить позже', color: '#FF9F0A', requeue: true, is_active: true, subtypes: [] },
    ]);
    const payload = serializeOutcomes(items);
    assert.equal(payload[0].requeue_counts, true);
    assert.equal(payload[1].requeue_counts, false);
    assert.equal('requeue_counts' in payload[2], false);
    assert.equal('requeue_counts' in serializeOutcomes(items, { dueKinds: true })[0], false);
    // Снимок видит правку флага: «изменено» и автосохранение.
    const saved = outcomesSnapshot(items);
    items[0].requeue_counts = false;
    assert.notEqual(outcomesSnapshot(items), saved);
    const panel = readFileSync(new URL('../src/components/dial_list/DialListOutcomesPanel.jsx', import.meta.url), 'utf8');
    // drivesDial — итог главной вкладки (вкладки итогов, 27.11.2026); без вкладок — любой итог.
    assert.match(panel, /\{drivesDial && \(!dueKinds \|\| requeueCounts\) && !requeueForced && 'requeue_counts' in o && !!o\.requeue && \(/);
    assert.match(panel, /onChange=\{\(v\) => patch\(idx, \{ requeue_counts: v \}\)\}/);
    assert.match(panel, /в счёт попыток/);
});

/* Вкладки итогов (владелец 27.11.2026, «Активация водителей»): у звонка три цели — вкладки «Поездки», «Провайдер
   ЭДО», «Акции». Вкладки — содержимое справочника: они в снимке «сохранено», в запросе и в проверке; у отдела без
   вкладок запрос прежний до байта. */
const TABS = [
    { key: 'trips', name: 'Поездки', required: true },
    { key: 'provider', name: 'Провайдер ЭДО', required: true },
    { key: 'promo', name: 'Акции', required: true },
];
const TAB_OUTCOMES = [
    { id: 'o-1', name: 'Отказ', color: '#FF3B30', requeue: false, is_active: true, group: 'trips', subtypes: [] },
    { id: 'o-2', name: 'Перейдёт на Sapar', color: '#007AFF', requeue: false, is_active: true, group: 'provider', subtypes: [] },
    { id: 'o-3', name: 'Отказ', color: '#FF3B30', requeue: false, is_active: true, group: 'promo', subtypes: [] },
];

test('вкладки: из ответа сервера, старый сервер — null, главная — первая, новый ключ — свободный', () => {
    assert.equal(toEditableGroups(undefined), null);
    assert.deepEqual(toEditableGroups([]), []);
    assert.deepEqual(toEditableGroups([{ key: 'trips', name: 'Поездки' }, { key: 'promo', name: 'Акции', required: false }, 'x']),
        [{ key: 'trips', name: 'Поездки', required: true, enabled: true },
            { key: 'promo', name: 'Акции', required: false, enabled: true }]);
    assert.equal(toEditableGroups([{ key: 'promo', name: 'Акции', enabled: false }])[0].enabled, false);
    assert.equal(mainGroupKey(TABS), 'trips');
    assert.equal(mainGroupKey([]), '');
    assert.equal(newGroupKey(TABS), 'tab2');
    assert.equal(newGroupKey([...TABS, { key: 'tab2', name: 'x' }]), 'tab3');
    // Итог без вкладки или с исчезнувшей — на главной.
    assert.equal(outcomeGroupOf({ group: 'promo' }, TABS), 'promo');
    assert.equal(outcomeGroupOf({}, TABS), 'trips');
    assert.equal(outcomeGroupOf({ group: 'gone' }, TABS), 'trips');
    assert.deepEqual(serializeGroups([{ key: 'promo', name: '  Акции  ', required: false }]),
        [{ key: 'promo', name: 'Акции', required: false, enabled: true }]);
    assert.deepEqual(serializeGroups([{ key: 'promo', name: 'Акции', required: false, enabled: false }]),
        [{ key: 'promo', name: 'Акции', required: false, enabled: false }]);
});

/* Владелец 05.12.2026: «в настройках причин добавь возможность обозначить не не обязательным другие типо итогов а просто
   их выключить что бы у операторов не отображалось и так же сделать любую ветку итогов основной». */
test('вкладки: три состояния, выключение, «сделать основной», подписи и знание сервера', () => {
    assert.deepEqual(GROUP_STATE_OPTIONS.map((o) => [o.value, o.label]),
        [[GROUP_REQUIRED, 'Обязательная'], [GROUP_OPTIONAL, 'Необязательная'], [GROUP_OFF, 'Выключена']]);
    // Подсказка «i» называет ровно варианты сегмента.
    for (const option of GROUP_STATE_OPTIONS) assert.ok(GROUP_STATE_HINT.includes(`«${option.label}»`), option.label);
    assert.equal(groupState({ required: true }), GROUP_REQUIRED);
    assert.equal(groupState({ required: false }), GROUP_OPTIONAL);
    assert.equal(groupState({ required: true, enabled: false }), GROUP_OFF);
    assert.deepEqual(withGroupState({ key: 'promo', required: true, enabled: true }, GROUP_OFF),
        { key: 'promo', required: false, enabled: false });
    assert.deepEqual(withGroupState({ key: 'promo', required: false, enabled: false }, GROUP_REQUIRED),
        { key: 'promo', required: true, enabled: true });
    assert.deepEqual(withGroupState({ key: 'promo', required: true, enabled: true }, GROUP_OPTIONAL),
        { key: 'promo', required: false, enabled: true });
    // Основная — первая: «сделать основной» ставит вкладку первой, включённой и обязательной; прочие — в своём порядке.
    const off = TABS.map((g) => (g.key === 'provider' ? { ...g, enabled: false, required: false } : g));
    assert.deepEqual(makeMainGroup(off, 'provider').map((g) => [g.key, g.required, g.enabled !== false]),
        [['provider', true, true], ['trips', true, true], ['promo', true, true]]);
    assert.equal(makeMainGroup(TABS, 'trips'), TABS);
    assert.equal(makeMainGroup(TABS, 'gone'), TABS);
    assert.equal(mainGroupKey(makeMainGroup(TABS, 'promo')), 'promo');
    assert.equal(groupTabLabel({ name: 'Акции', enabled: false }), 'Акции · выкл.');
    assert.equal(groupTabLabel({ name: ' ', enabled: true }), 'Без названия');
    // До выкладки сервера ключа enabled в ответе нет — редактор показывает прежний переключатель «обязательна».
    assert.equal(groupsKnowEnabled([{ key: 'trips', name: 'Поездки', required: true }]), false);
    assert.equal(groupsKnowEnabled([{ key: 'trips', name: 'Поездки', required: true, enabled: true }]), true);
    assert.equal(groupsKnowEnabled(null), false);
});

test('вкладки: выключенной итог не нужен, основную выключить нельзя', () => {
    const payload = (items, groups = TABS) => serializeOutcomes(toEditable(items), { dueKinds: true, groups });
    const noPromo = TAB_OUTCOMES.map((o) => (o.group === 'promo' ? { ...o, is_active: false } : o));
    const promoOff = TABS.map((g) => (g.key === 'promo' ? { ...g, required: true, enabled: false } : g));
    assert.equal(validateOutcomes(payload(noPromo, promoOff), promoOff), '');
    const mainOff = TABS.map((g) => (g.key === 'trips' ? { ...g, enabled: false } : g));
    assert.equal(validateOutcomes(payload(TAB_OUTCOMES, mainOff), mainOff),
        'Основную вкладку выключить нельзя — сначала сделайте основной другую');
    // Новая основная без включённых итогов — отказ, как у любой основной.
    const noProvider = TAB_OUTCOMES.map((o) => (o.group === 'provider' ? { ...o, is_active: false } : o));
    const providerMain = makeMainGroup(TABS, 'provider');
    assert.equal(validateOutcomes(payload(noProvider, providerMain), providerMain),
        'На вкладке «Провайдер ЭДО» нет ни одного включённого итога');
});

test('вкладки: проводка редактора — сегменты состояний только у знающего сервера, «Сделать основной»', () => {
    const panel = readFileSync(new URL('../src/components/dial_list/DialListOutcomesPanel.jsx', import.meta.url), 'utf8')
        .split('\r\n').join('\n');
    assert.match(panel, /setTabStatesSupported\(groupsKnowEnabled\(data\.groups\)\);/);
    assert.match(panel, /\) : tabStatesSupported \? \(/);
    assert.match(panel, /options=\{GROUP_STATE_OPTIONS\}/);
    assert.match(panel, /<IosHint text=\{GROUP_STATE_HINT\} \/>/);
    assert.match(panel, /withGroupState\(g, v\)/);
    assert.match(panel, /setGroups\(\(list\) => makeMainGroup\(list, key\)\);/);
    assert.match(panel, /Сделать основной/);
    assert.match(panel, /label: groupTabLabel\(g\)/);
});

test('вкладки: группа у каждого итога в запросе; без вкладок — ключа нет, запрос прежний', () => {
    const items = toEditable(TAB_OUTCOMES);
    assert.deepEqual(serializeOutcomes(items, { dueKinds: true, groups: TABS }).map((o) => o.group),
        ['trips', 'provider', 'promo']);
    assert.equal('group' in serializeOutcomes(items, { dueKinds: true, groups: [] })[0], false);
    assert.equal('group' in serializeOutcomes(items, { dueKinds: true })[0], false);
    // Снимок без вкладок — прежний (строка списка), с вкладками — и правка вкладки «изменено».
    assert.equal(outcomesSnapshot(items, { dueKinds: true, groups: [] }), outcomesSnapshot(items, { dueKinds: true }));
    const saved = outcomesSnapshot(items, { dueKinds: true, groups: TABS });
    assert.equal(outcomesSnapshot(toEditable(TAB_OUTCOMES), { dueKinds: true, groups: TABS }), saved);
    const renamed = TABS.map((g) => (g.key === 'promo' ? { ...g, name: 'Акции месяца' } : g));
    assert.notEqual(outcomesSnapshot(items, { dueKinds: true, groups: renamed }), saved);
    const optional = TABS.map((g) => (g.key === 'promo' ? { ...g, required: false } : g));
    assert.notEqual(outcomesSnapshot(items, { dueKinds: true, groups: optional }), saved);
    const moved = items.map((o) => (o.id === 'o-2' ? { ...o, group: 'promo' } : o));
    assert.notEqual(outcomesSnapshot(moved, { dueKinds: true, groups: TABS }), saved);
});

test('вкладки: проверка — повтор названия внутри вкладки, пустая обязательная и главная, ключи и название', () => {
    const payload = (items, groups = TABS) => serializeOutcomes(toEditable(items), { dueKinds: true, groups });
    // «Отказ» на «Поездках» и на «Акциях» — можно.
    assert.equal(validateOutcomes(payload(TAB_OUTCOMES), TABS), '');
    const twice = [...TAB_OUTCOMES, { id: 'new-1', name: 'отказ', color: '#FF3B30', group: 'promo', subtypes: [] }];
    assert.equal(validateOutcomes(payload(twice), TABS), 'Итог «отказ» повторяется');
    // Без вкладок те же два «Отказа» — повтор, как и было.
    assert.equal(validateOutcomes(serializeOutcomes(toEditable(TAB_OUTCOMES))), 'Итог «Отказ» повторяется');
    const noPromo = TAB_OUTCOMES.map((o) => (o.group === 'promo' ? { ...o, is_active: false } : o));
    assert.equal(validateOutcomes(payload(noPromo), TABS), 'На вкладке «Акции» нет ни одного включённого итога');
    const optional = TABS.map((g) => (g.key === 'promo' ? { ...g, required: false } : g));
    assert.equal(validateOutcomes(payload(noPromo, optional), optional), '');
    // Главная без включённых — отказ, даже «необязательная».
    const noMain = TAB_OUTCOMES.map((o) => (o.group === 'trips' ? { ...o, is_active: false } : o));
    const allOptional = TABS.map((g) => ({ ...g, required: false }));
    assert.equal(validateOutcomes(payload(noMain, allOptional), allOptional),
        'На вкладке «Поездки» нет ни одного включённого итога');
    const unnamed = TABS.map((g) => (g.key === 'promo' ? { ...g, name: '  ' } : g));
    assert.equal(validateOutcomes(payload(TAB_OUTCOMES, unnamed), unnamed), 'У вкладки итогов должно быть название');
    const badKey = [...TABS, { key: 'Акции', name: 'x', required: false }];
    assert.equal(validateOutcomes(payload(TAB_OUTCOMES, badKey), badKey), 'Ключ вкладки — латиница и цифры, с буквы');
    const many = Array.from({ length: OUTCOME_GROUPS_MAX + 1 }, (_, n) => ({ key: `t${n}`, name: `В${n}`, required: false }));
    assert.equal(validateOutcomes([], many), `Вкладок итогов не больше ${OUTCOME_GROUPS_MAX}`);
});

test('вкладки: новый итог получает id своего двойника по вкладке и названию', () => {
    const sent = [
        { id: 'new-a', name: 'Не дозвонились', group: 'trips', subtypes: [] },
        { id: 'new-b', name: 'Не дозвонились', group: 'promo', subtypes: [] },
    ];
    const server = [
        { id: 'r-1', name: 'Не дозвонились', group: 'trips', subtypes: [] },
        { id: 'r-2', name: 'Не дозвонились', group: 'promo', subtypes: [] },
    ];
    assert.deepEqual(savedIdMap(sent, server, TABS), { 'new-a': 'r-1', 'new-b': 'r-2' });
    // Без вкладок — по названию, как было.
    assert.deepEqual(savedIdMap([{ id: 'new-a', name: 'Отказ', subtypes: [] }], [{ id: 'r-1', name: 'отказ', subtypes: [] }]),
        { 'new-a': 'r-1' });
});

test('вкладки в редакторе: полоса вкладок, «обязательна», перенос итога, «перезвонить» и дата — у главной', () => {
    const panel = readFileSync(new URL('../src/components/dial_list/DialListOutcomesPanel.jsx', import.meta.url), 'utf8');
    assert.match(panel, /ariaLabel="Вкладки итогов"/);
    assert.match(panel, /обязательна/);
    assert.match(panel, /title="Перенести итог на другую вкладку"/);
    assert.match(panel, /\{dueKinds && drivesDial && \(/);
    assert.match(panel, /\{drivesDial && \(\s*<label className="flex shrink-0 items-center gap-2 text-\[12px\] text-slate-600" title=\{requeueTitle\}>/);
    // Вкладки уходят только у отдела с вкладками.
    assert.match(panel, /\.\.\.\(tabsNow \? \{ groups: serializeGroups\(gs\) \} : \{\}\)/);
});

/* «Активация водителей» (владелец, 30.11.2026: «Сброс звонка» и «Отказался выходить на линию» — в счёт 3 попыток):
   у отдела с датами итогов переключатель «в счёт попыток» есть, но только у «перезвонить» без даты — итог с датой ведёт
   водителя к сроку своего оператора, и счёт попыток его сломал бы. У Тез (без requeueCounts) — как было. */
test('«в счёт попыток» у «Активации»: ключ уходит, у итога с датой и без «перезвонить» — false, у Тез ключа нет', () => {
    const items = toEditable([
        { id: 'o-1', name: 'Сброс звонка', color: '#FF3B30', requeue: true, requeue_counts: true, due_kind: '', is_active: true, subtypes: [] },
        { id: 'o-2', name: 'Перезвон', color: '#FF9F0A', requeue: true, requeue_counts: true, due_kind: 'callback', is_active: true, subtypes: [] },
        { id: 'o-3', name: 'Отказ', color: '#FF3B30', requeue: false, requeue_counts: true, due_kind: '', is_active: true, subtypes: [] },
        { id: 'o-4', name: 'Отказался выходить на линию', color: '#FF3B30', requeue: true, requeue_counts: false, due_kind: '', is_active: true, subtypes: [] },
    ]);
    const payload = serializeOutcomes(items, { dueKinds: true, requeueCounts: true });
    assert.deepEqual(payload.map((o) => o.requeue_counts), [true, false, false, false]);
    assert.deepEqual(payload.map((o) => o.due_kind), ['', 'callback', '', '']);
    assert.equal(serializeOutcomes(items, { dueKinds: true }).some((o) => 'requeue_counts' in o), false);
    // Удалённый КЦ — как было: ключ есть, решает «перезвонить».
    assert.deepEqual(serializeOutcomes(items).map((o) => o.requeue_counts), [true, true, false, false]);
    // Снимок видит переключение: «изменено» и автосохранение.
    const saved = outcomesSnapshot(items, { dueKinds: true, requeueCounts: true });
    items[3].requeue_counts = true;
    assert.notEqual(outcomesSnapshot(items, { dueKinds: true, requeueCounts: true }), saved);
    const view = readFileSync(new URL('../src/components/dial_list/DialListView.jsx', import.meta.url), 'utf8');
    assert.match(view, /dueKinds=\{tez\}\s*requeueCounts=\{activation\}/);
    const panel = readFileSync(new URL('../src/components/dial_list/DialListOutcomesPanel.jsx', import.meta.url), 'utf8');
    // Запрос и снимок «сохранено» — с той же опцией, иначе вечное «изменено».
    assert.equal((panel.match(/requeueCounts: rc \}/g) || []).length, 4);
    assert.match(panel, /setSaved\(outcomesSnapshot\(list, \{ dueKinds, groups: tabs, requeueCounts \}\)\)/);
});
