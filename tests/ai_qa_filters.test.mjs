import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    EMPTY_FILTERS, NO_GROUP, countActiveFilters, hasActiveFilters, filtersToParams,
    filtersKey, clampScore, activeFilterChips, pullParamsFromFilters, operatorsMatching,
    scaleOnlyDirectionIds, sectionStripMode, periodOnlyFilters,
    DISPUTED_CONF_MAX, clampConf, disputedConfMax, doubtHighlightMax, filterGridColumns,
} from '../src/components/call_qa/filters.js';

/**
 * Фильтры раздела «ИИ-оценка».
 *
 * Проверяем чистый модуль, а не отрисовку: правила отбора нужны в трёх местах
 * сразу — панель, запросы обоих списков и подбор «оценить из отбора», — и
 * разъехаться они могут молча. Разъезд виден не как ошибка, а как «на вкладке
 * „Очередь ревью“ фильтр работает, а на „Звонках“ почему-то нет».
 */

/* Читаем с нормализацией переводов строк: на Windows core.autocrlf=true отдаёт
   файлы с CRLF, и проверки подстрок краснели бы от переводов строк. */
const readLf = (name) => readFileSync(new URL(`../${name}`, import.meta.url), 'utf8')
    .split('\r\n').join('\n');

test('пустой отбор не отправляет ни одного параметра', () => {
    assert.deepEqual(filtersToParams(EMPTY_FILTERS), {});
    assert.equal(countActiveFilters(EMPTY_FILTERS), 0);
    assert.equal(hasActiveFilters(EMPTY_FILTERS), false);
    // Незаданный отбор вообще не должен ломать вызывающего.
    assert.deepEqual(filtersToParams(null), {});
    assert.equal(countActiveFilters(undefined), 0);
});

test('пустая строка — это «фильтра нет», а не значение', () => {
    // Сервер отличает «нет фильтра» от значения: отправленный пустой q дал бы
    // поиск по пустой строке вместо полного списка.
    const params = filtersToParams({ ...EMPTY_FILTERS, q: '', operator_id: null, score_min: '' });
    assert.deepEqual(params, {});
});

test('период считается ОДНИМ фильтром, а не двумя', () => {
    // Иначе на кнопке стояло бы «2» за один выбранный диапазон.
    assert.equal(countActiveFilters({ ...EMPTY_FILTERS, date_from: '2026-05-01', date_to: '2026-05-31' }), 1);
    assert.equal(countActiveFilters({ ...EMPTY_FILTERS, date_from: '2026-05-01' }), 1);
});

test('балл ИИ тоже считается одним фильтром', () => {
    assert.equal(countActiveFilters({ ...EMPTY_FILTERS, score_min: '0', score_max: '60' }), 1);
});

test('счётчик складывает разные оси', () => {
    const filters = {
        ...EMPTY_FILTERS, date_from: '2026-05-01', direction_id: 7, group_id: 3,
        operator_id: 42, reviewed: 'no', score_max: '60', q: 'иванов',
    };
    assert.equal(countActiveFilters(filters), 7);
});

test('в параметры уходит ровно отобранное', () => {
    const params = filtersToParams({
        ...EMPTY_FILTERS, date_from: '2026-05-01', date_to: '2026-05-31',
        operator_id: 42, reviewed: 'yes', q: '  иванов  ',
    });
    assert.deepEqual(params, {
        date_from: '2026-05-01', date_to: '2026-05-31',
        operator_id: 42, reviewed: 'yes', q: 'иванов',
    });
});

test('«без группы» доезжает до сервера как значение, а не теряется', () => {
    // Корзина — отдельный фильтр: у части звонков из АТС учётной записи нет
    // вовсе, и без неё такие строки пропадали бы из любого разреза по группам.
    const params = filtersToParams({ ...EMPTY_FILTERS, group_id: NO_GROUP });
    assert.equal(params.group_id, 'none');
    assert.equal(countActiveFilters({ ...EMPTY_FILTERS, group_id: NO_GROUP }), 1);
});

test('ключ отбора сравнивается по значению, а не по ссылке', () => {
    // Объект фильтров пересоздаётся на каждом рендере; положи его в зависимости
    // эффекта — получишь бесконечный перезапрос списка.
    const a = { ...EMPTY_FILTERS, operator_id: 42 };
    const b = { ...EMPTY_FILTERS, operator_id: 42 };
    assert.notEqual(a, b);
    assert.equal(filtersKey(a), filtersKey(b));
    assert.notEqual(filtersKey(a), filtersKey({ ...EMPTY_FILTERS, operator_id: 43 }));
});

test('ключ не меняется от полей, которые никуда не уходят', () => {
    assert.equal(filtersKey(EMPTY_FILTERS), filtersKey({ ...EMPTY_FILTERS, q: '' }));
});

test('балл зажимается в 0…100 и целые', () => {
    assert.equal(clampScore('120'), '100');
    assert.equal(clampScore('-5'), '0');
    assert.equal(clampScore('72.6'), '73');
    assert.equal(clampScore(''), '');
    assert.equal(clampScore('  '), '');
    assert.equal(clampScore('abc'), '');
});

test('чипы называют отобранное словами, а не идентификаторами', () => {
    const chips = activeFilterChips({
        ...EMPTY_FILTERS, direction_id: 7, group_id: 3, operator_id: 42,
    }, {
        directions: [{ id: 7, name: 'ТП линия' }],
        groups: [{ id: 3, name: 'Группа 1' }],
        operators: [{ id: 42, name: 'Иванов И.' }],
    });
    assert.deepEqual(chips.map((chip) => chip.label), ['ТП линия', 'Группа 1', 'Иванов И.']);
});

test('чип снимает СВОЙ фильтр и не трогает соседние', () => {
    const filters = { ...EMPTY_FILTERS, direction_id: 7, operator_id: 42, q: 'иванов' };
    const chips = activeFilterChips(filters, {});
    const operatorChip = chips.find((chip) => chip.key === 'operator');
    assert.equal(operatorChip.next.operator_id, null);
    assert.equal(operatorChip.next.direction_id, 7);
    assert.equal(operatorChip.next.q, 'иванов');
});

test('чип не дублирует имя фильтра, когда значение с него и начинается', () => {
    // В портале группы называются «Группа Тестбаевой», и выходило «Группа
    // Группа Тестбаевой». Имя опускаем — значение говорит само за себя.
    const [dup] = activeFilterChips({ ...EMPTY_FILTERS, group_id: 3 },
        { groups: [{ id: 3, name: 'Группа Тестбаевой' }] });
    assert.equal(dup.name, '');
    assert.equal(dup.label, 'Группа Тестбаевой');
    // А когда не дублирует — имя остаётся: без него «Ночная смена» не читается.
    const [plain] = activeFilterChips({ ...EMPTY_FILTERS, group_id: 5 },
        { groups: [{ id: 5, name: 'Ночная смена' }] });
    assert.equal(plain.name, 'Группа');
});

test('чип «без группы» подписан словами', () => {
    const [chip] = activeFilterChips({ ...EMPTY_FILTERS, group_id: NO_GROUP }, {});
    assert.equal(chip.label, 'без группы');
});

test('чип периода читается и когда задана одна граница', () => {
    const [only] = activeFilterChips({ ...EMPTY_FILTERS, date_from: '2026-05-01' }, {});
    assert.equal(only.label, 'с 01.05');
    const [both] = activeFilterChips({ ...EMPTY_FILTERS, date_from: '2026-05-01', date_to: '2026-05-31' }, {});
    assert.equal(both.label, '01.05 — 31.05');
});

test('в АТС уходят сотрудник, период и то, что сужает круг людей', () => {
    // Балл и наличие оценки человека к ещё НЕ подтянутому звонку отношения не
    // имеют вовсе, а поиск по имени заменяет селектор сотрудника.
    const params = pullParamsFromFilters({
        ...EMPTY_FILTERS, operator_id: 42, date_from: '2026-05-01', date_to: '2026-05-07',
        direction_id: 7, group_id: 3, score_min: '10', reviewed: 'no', q: 'иванов',
    });
    assert.deepEqual(params, { operator_id: 42, date_from: '2026-05-01', date_to: '2026-05-07',
                               direction_id: 7, group_id: 3 });
});

test('список сотрудников сужается уже выбранными направлением и группой', () => {
    const people = [
        { id: 1, name: 'А', direction_id: 7, group_id: 3 },
        { id: 2, name: 'Б', direction_id: 7, group_id: null },
        { id: 3, name: 'В', direction_id: 9, group_id: 3 },
    ];
    assert.deepEqual(operatorsMatching(people, { ...EMPTY_FILTERS, direction_id: 7 })
        .map((person) => person.id), [1, 2]);
    assert.deepEqual(operatorsMatching(people, { ...EMPTY_FILTERS, group_id: 3 })
        .map((person) => person.id), [1, 3]);
    assert.deepEqual(operatorsMatching(people, { ...EMPTY_FILTERS, group_id: NO_GROUP })
        .map((person) => person.id), [2]);
});

test('шкала без своих людей (scale_only) список сотрудников не сужает', () => {
    // Звонки обзвона оцениваются по своей шкале, а операторы числятся в «Основе»:
    // выбор такой шкалы не должен оставлять пустой список сотрудников.
    const people = [
        { id: 1, name: 'А', direction_id: 70, group_id: 3 },
        { id: 2, name: 'Б', direction_id: 70, group_id: null },
    ];
    const scaleOnly = scaleOnlyDirectionIds([
        { id: 70, name: 'Основа' }, { id: 90, name: 'Обзвон — подписание АВР', scale_only: true },
    ]);
    assert.deepEqual([...scaleOnly], ['90']);
    assert.deepEqual(operatorsMatching(people, { ...EMPTY_FILTERS, direction_id: 90 }, scaleOnly)
        .map((person) => person.id), [1, 2]);
    // Группа по-прежнему сужает.
    assert.deepEqual(operatorsMatching(people, { ...EMPTY_FILTERS, direction_id: 90, group_id: 3 }, scaleOnly)
        .map((person) => person.id), [1]);
    // Без пометки — прежнее поведение.
    assert.deepEqual(operatorsMatching(people, { ...EMPTY_FILTERS, direction_id: 90 })
        .map((person) => person.id), []);
});

test('фронт и бэкенд знают ОДИН набор фильтров', () => {
    // Ось, которую фронт отправляет, а сервер не разбирает, просто не работает —
    // и виновата в этом на глаз панель, а не пропущенное имя в списке.
    const api = readLf('call_qa/api.py');
    // Маркетинговые оси (ТЗ #317) normalise_list_filters отдаёт своему модулю,
    // поэтому «объявлено на сервере» — это разбор раздела ПЛЮС разбор модуля.
    // Проверка, что делегирование действительно стоит, — ниже отдельно: без неё
    // модуль мог бы знать ось, которую никто не зовёт.
    assert.ok(api.includes('mkt.normalise('), 'normalise_list_filters не зовёт маркетинговый разбор');
    const declared = api.slice(api.indexOf('def normalise_list_filters'),
                              api.indexOf('def _like_pattern'))
        + readLf('call_qa/marketing/filters.py');
    for (const key of Object.keys(EMPTY_FILTERS)) {
        assert.ok(declared.includes(`'${key}'`), `сервер не разбирает фильтр ${key}`);
    }
    // И ручка обязана прочитать их из query-строки — иначе разбор не позовут.
    const routes = readLf('bot_schedule2.py');
    const reader = routes.slice(routes.indexOf('def _ai_qa_list_filters'),
                               routes.indexOf('def api_ai_qa_filter_options'));
    for (const key of Object.keys(EMPTY_FILTERS)) {
        assert.ok(reader.includes(`'${key}'`), `ручка не читает фильтр ${key} из запроса`);
    }
});

test('оба списка и оба подбора получают отбор, а не только один из них', () => {
    // Фильтр, доехавший до списка, но не до кнопки подбора, выглядит как
    // «кнопка игнорирует настройку рядом с собой».
    const view = readLf('src/components/call_qa/CallQaView.jsx');
    assert.ok(view.includes('...filtersToParams(filters)'), 'очередь ревью без отбора');
    assert.ok(view.includes('<QaFilters'), 'панель не подключена');

    const list = readLf('src/components/call_qa/EvaluationsList.jsx');
    // Во вкладке — подбор случайного и подтяжка из АТС…
    assert.equal((list.match(/filtersToParams\(filters\)/g) || []).length, 1);
    assert.ok(list.includes('pullParamsFromFilters(filters)'), 'подтяжка из АТС без отбора');
    // …а сам список — дни и строки дня — в общем хуке «по дням» (useDayList):
    // «Звонки» и «Чаты» разложены по дням, как очередь, и оба запроса обязаны
    // нести отбор, иначе строка дня обещала бы одно, а экран дня показывал другое.
    const days = readLf('src/components/call_qa/useDayList.js');
    assert.equal((days.match(/filtersToParams\(filtersRef\.current\)/g) || []).length, 2,
        'список дней или экран дня без отбора');

    const chats = readLf('src/components/call_qa/ChatQueue.jsx');
    assert.ok(chats.includes('...filtersToParams(filters)'), 'подбор переписки без отбора');
});

/* ── Период раздела (задача #389) ─────────────────────────────────────────
 * Что стоит под вкладками: полная панель, «Отбор по сделке» или одно поле
 * периода — правило в filters.js, а не в разметке CallQaView. */
test('под вкладками: панель у списков, один период у «Обзора», «Сводки» и «Базы разборов»', () => {
    for (const tab of ['queue', 'chats', 'evals']) assert.equal(sectionStripMode({ tab }), 'filters', tab);
    for (const tab of ['overview', 'digest', 'rag']) assert.equal(sectionStripMode({ tab }), 'period', tab);
    assert.equal(sectionStripMode({ tab: 'settings' }), null);
});

test('модуль маркетинга: «Обзор» — вся панель, «База разборов» — «Отбор по сделке» с периодом', () => {
    assert.equal(sectionStripMode({ tab: 'overview', marketingAccess: true }), 'filters');
    assert.equal(sectionStripMode({ tab: 'rag', marketingAccess: true }), 'deal');
    assert.equal(sectionStripMode({ tab: 'digest', marketingAccess: true }), 'period');
});

test('открытый разговор, экран дня и экран периода «Сводки» — без поля: у них своя навигация', () => {
    assert.equal(sectionStripMode({ tab: 'evals', selected: true }), null);
    assert.equal(sectionStripMode({ tab: 'digest', digestSubscreen: true }), null);
    assert.equal(sectionStripMode({ tab: 'overview', digestSubscreen: true }), 'period',
        'экран «Сводки» не прячет поле на других вкладках');
});

test('только период: «Обзору» без модуля и при смене отдела уходят одни даты', () => {
    const full = { ...EMPTY_FILTERS, date_from: '2026-11-04', date_to: '2026-11-10', group_id: 7, operator_id: 42,
                   q: 'Иванов', channels: ['youtube'] };
    assert.deepEqual(periodOnlyFilters(full), { ...EMPTY_FILTERS, date_from: '2026-11-04', date_to: '2026-11-10' });
    assert.deepEqual(periodOnlyFilters(null), EMPTY_FILTERS);
    assert.deepEqual(periodOnlyFilters({ ...EMPTY_FILTERS, operator_id: 42 }), EMPTY_FILTERS);
});


/* ── «Спорные» (IC-351) ────────────────────────────────────────────────────
 * Владелец 04.12.2026: «переключаешь на спорное, потом можно ввести процент
 * уверенности, ниже которого будут выходить результаты». Включённые «Спорные» без
 * числа — порог самой метки «Спорное» (60%), число — свой порог, но не выше 60. */
test('«Спорные» без числа уходят с порогом метки, число — своим порогом', () => {
    assert.deepEqual(filtersToParams({ ...EMPTY_FILTERS, disputed: 'yes' }),
        { disputed: 'yes', conf_max: String(DISPUTED_CONF_MAX) });
    assert.deepEqual(filtersToParams({ ...EMPTY_FILTERS, disputed: 'yes', conf_max: '45' }),
        { disputed: 'yes', conf_max: '45' });
    // Выше порога метки не поднимается: «спорные до 70%» спорили бы с самой меткой.
    assert.equal(filtersToParams({ ...EMPTY_FILTERS, disputed: 'yes', conf_max: '75' }).conf_max, '60');
});

test('порог без включённых «Спорных» никуда не уходит и не считается фильтром', () => {
    const stale = { ...EMPTY_FILTERS, conf_max: '45' };
    assert.deepEqual(filtersToParams(stale), {});
    assert.equal(countActiveFilters(stale), 0);
    assert.equal(filtersKey(stale), filtersKey(EMPTY_FILTERS), 'лишний перезапрос списка');
    assert.equal(disputedConfMax(stale), null);
});

test('«Спорные» — один фильтр и один чип, чип снимает и порог', () => {
    const filters = { ...EMPTY_FILTERS, disputed: 'yes', conf_max: '45', operator_id: 42 };
    assert.equal(countActiveFilters(filters), 2);
    const chip = activeFilterChips(filters).find((item) => item.key === 'disputed');
    assert.equal(chip.name, 'Спорные');
    assert.equal(chip.label, 'до 45%');
    assert.deepEqual(chip.next, { ...filters, disputed: '', conf_max: '' });
    assert.equal(activeFilterChips({ ...EMPTY_FILTERS, disputed: 'yes' })
        .find((item) => item.key === 'disputed').label, 'до 60%');
});

test('порог зажимается в 0…60 и целые, пустое поле — порог метки', () => {
    assert.equal(clampConf(''), '');
    assert.equal(clampConf('  '), '');
    assert.equal(clampConf('45'), '45');
    assert.equal(clampConf('44.6'), '45');
    assert.equal(clampConf('65'), '60');
    assert.equal(clampConf('-5'), '0');
    assert.equal(clampConf('abc'), '');
    assert.equal(disputedConfMax({ ...EMPTY_FILTERS, disputed: 'yes', conf_max: '' }), 60);
    assert.equal(disputedConfMax({ ...EMPTY_FILTERS, disputed: 'yes', conf_max: '0' }), 0);
});

test('карточка подсвечивает до порога «Спорных», без фильтра — до порога метки', () => {
    assert.equal(doubtHighlightMax(EMPTY_FILTERS), 60);
    assert.equal(doubtHighlightMax({ ...EMPTY_FILTERS, disputed: 'yes', conf_max: '40' }), 40);
    const panel = readLf('src/components/call_qa/CriteriaReviewPanel.jsx');
    assert.ok(panel.includes('Number(c.conf) <= doubtMax / 100'),
        'жёлтый в карточке обязан считать тем же правилом, что метка «Спорное» (<=, сырое число)');
    assert.ok(!panel.includes('conf < 60'), 'старый порог «< 60» остался');
    const view = readLf('src/components/call_qa/CallQaView.jsx');
    assert.ok(view.includes('doubtMax={doubtHighlightMax(filters)}'), 'карточка не знает порог отбора');
});

test('порог метки один на фронт и сервер: DISPUTED_CONF_MAX = REVIEW_MODEL_CONF × 100', () => {
    const config = readLf('call_qa/config.py');
    const match = /^REVIEW_MODEL_CONF\s*=\s*([0-9.]+)/m.exec(config);
    assert.ok(match, 'REVIEW_MODEL_CONF не найден в call_qa/config.py');
    assert.equal(DISPUTED_CONF_MAX, Math.round(Number(match[1]) * 100));
});

test('«Уверенность ИИ» — только в очереди ревью, и там ровно один ряд из четырёх полей', () => {
    const view = readLf('src/components/call_qa/CallQaView.jsx');
    assert.ok(view.includes("showConfidenceFilter={tab === 'queue'}"), 'поле не привязано к очереди');
    // Очередь: кто (3) + «Уверенность ИИ» — четыре колонки, без одинокого поля во втором ряду.
    assert.equal(filterGridColumns({ showReviewed: false, showScore: false, showConfidence: true }), 'lg:grid-cols-4');
    // «Звонки» и «Чаты»: пять полей — по три (3 + 2), как было.
    assert.equal(filterGridColumns({ showReviewed: true, showScore: true, showConfidence: false }), 'lg:grid-cols-3');
    // Очередь без нового поля (старый вызов) — прежние три в ряд.
    assert.equal(filterGridColumns({ showReviewed: false, showScore: false }), 'lg:grid-cols-3');
    const panel = readLf('src/components/call_qa/QaFilters.jsx');
    assert.ok(panel.includes("'col-span-full rounded-2xl"), 'блок сделки не во всю ширину четырёх колонок');
});

test('набранное число ложится на отбор момента срабатывания, а «Все» гасит и ещё не ушедшее', () => {
    // Задержка 350 мс: за это время человек успевает нажать «Все» или выбрать
    // сотрудника. Отбор из замыкания вернул бы снятые «Спорные» и откатил выбранное.
    const panel = readLf('src/components/call_qa/QaFilters.jsx');
    assert.ok(panel.includes('onChange?.({ ...(filtersRef.current || EMPTY_FILTERS), ...next })'),
        'задержка набора берёт отбор из замыкания');
    assert.ok(panel.includes("setDraft((state) => ({ ...state, conf_max: '' }));"),
        '«Все» не чистит набранный порог — он вернётся через 350 мс');
});
