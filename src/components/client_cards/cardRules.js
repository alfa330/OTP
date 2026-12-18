/* Правила экранов «Карточки клиента» — чистые функции без React и DOM.
 *
 * Их читают страница карточки в iCORE Phone (src/client_card_embed) и раздел портала
 * (ClientCardsView.jsx), а тесты гоняют через node (tests/client_cards.test.mjs): что
 * решается в разметке, то не проверяется ничем — правило портала после мастера обращений.
 *
 * Время. Сервер отдаёт ISO со смещением +05:00 (время Алматы). Показываем его всегда
 * по Алматы, а не по часам компьютера: оператор в другом поясе должен видеть то же
 * время звонка, что и руководитель.
 */

export const ALMATY_TZ = 'Asia/Almaty';

const pad = (value) => String(value).padStart(2, '0');

const partsOf = (iso) => {
    if (!iso) return null;
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return null;
    const parts = {};
    new Intl.DateTimeFormat('ru-RU', {
        timeZone: ALMATY_TZ, year: 'numeric', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
    }).formatToParts(date).forEach((part) => { parts[part.type] = part.value; });
    return parts;
};

/** «14:05». */
export const fmtTime = (iso) => {
    const p = partsOf(iso);
    return p ? `${p.hour}:${p.minute}` : '';
};

/** «12.11.2026». */
export const fmtDate = (iso) => {
    const p = partsOf(iso);
    return p ? `${p.day}.${p.month}.${p.year}` : '';
};

/** Сегодняшнее — «14:05», вчерашнее — «вчера 14:05», остальное — «12.11 14:05»
 *  (год — только если он не текущий). `now` — для тестов. */
export const fmtWhen = (iso, now = new Date()) => {
    const p = partsOf(iso);
    if (!p) return '';
    const today = partsOf(now.toISOString());
    const yesterday = partsOf(new Date(now.getTime() - 86400000).toISOString());
    const time = `${p.hour}:${p.minute}`;
    if (p.year === today.year && p.month === today.month && p.day === today.day) return time;
    if (p.year === yesterday.year && p.month === yesterday.month && p.day === yesterday.day) return `вчера ${time}`;
    return p.year === today.year ? `${p.day}.${p.month} ${time}` : `${p.day}.${p.month}.${p.year} ${time}`;
};

/** Секунды → «1:05» (для отсчёта и длительности разговора); больше часа — «1:02:05». */
export const fmtClock = (seconds) => {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const rest = total % 60;
    return hours ? `${hours}:${pad(minutes)}:${pad(rest)}` : `${minutes}:${pad(rest)}`;
};

/** Секунды → «45 с», «1 мин 05 с» — для отчёта; null — прочерк. */
export const fmtSeconds = (seconds) => {
    if (seconds === null || seconds === undefined) return '—';
    const total = Math.round(Number(seconds) || 0);
    return total >= 60 ? `${Math.floor(total / 60)} мин ${pad(total % 60)} с` : `${total} с`;
};

/** Доля «37,5 %»; делить не на что — прочерк. */
export const fmtShare = (part, whole) => {
    if (!whole) return '—';
    return `${((Number(part) / Number(whole)) * 100).toFixed(1).replace('.', ',')} %`;
};

/** Размер файла: «840 КБ», «12,4 МБ». */
export const fmtSize = (bytes) => {
    const value = Number(bytes) || 0;
    if (value < 1024 * 1024) return `${Math.max(1, Math.round(value / 1024))} КБ`;
    return `${(value / (1024 * 1024)).toFixed(1).replace('.', ',')} МБ`;
};

// ─── Причины обращения ───────────────────────────────────────────────────────

// Причины — дерево любой глубины: основная причина → подтема 1-го уровня → подтема 2-го
// уровня → … (владелец, 13.11.2026). Оператор выбирает самый глубокий уровень своей ветки.
// Ветка здесь — массив узлов от основной причины до выбранной: [основная, …, выбранная].
// В карточке причина хранится парой: category_id — основная, subcategory_id — выбранная
// подтема любого уровня (null — выбрана сама основная причина, у которой подтем нет).

export const PATH_SEPARATOR = ' → ';

/** «Запрос → Проблема с заказом → Не может завершить заказ» или просто «Выплаты». */
export const topicLabel = (topic) => {
    if (Array.isArray(topic?.path) && topic.path.length) return topic.path.join(PATH_SEPARATOR);
    return topic?.sub_title ? `${topic.title}${PATH_SEPARATOR}${topic.sub_title}` : (topic?.title || '');
};

const sameTopic = (a, b) => (
    Number(a.category_id) === Number(b.category_id)
    && (a.subcategory_id ?? null) === (b.subcategory_id ?? null)
);

/** Ветка → причина карточки: идентификаторы для сервера и названия для экрана. */
export const branchTopic = (branch) => {
    const titles = branch.map((node) => node.title);
    return {
        category_id: branch[0].id,
        subcategory_id: branch.length > 1 ? branch[branch.length - 1].id : null,
        title: titles[0],
        sub_title: titles.slice(1).join(PATH_SEPARATOR) || null,
        path: titles,
    };
};

/** Выбрать причину или снять её повторным нажатием. Возвращает НОВЫЙ список; сверх
 *  предела причина не добавляется (кнопки при этом гаснут — см. canAddTopic). */
export const toggleTopic = (topics, branch, limit = 5) => {
    const next = branchTopic(branch);
    const list = topics || [];
    if (list.some((item) => sameTopic(item, next))) return list.filter((item) => !sameTopic(item, next));
    return list.length >= limit ? list : [...list, next];
};

export const isTopicPicked = (topics, branch) => {
    const next = branchTopic(branch);
    return (topics || []).some((item) => sameTopic(item, next));
};

export const canAddTopic = (topics, limit = 5) => (topics || []).length < limit;

/** id причины и всех её подтем любого уровня. */
export const branchIds = (node) => (
    [node.id, ...(node.children || []).flatMap(branchIds)]
);

/** Сколько причин выбрано в ветке — цифра на её строке, пока она свёрнута. */
export const pickedInBranch = (topics, node) => {
    const ids = new Set(branchIds(node));
    return (topics || []).filter((item) => ids.has(item.subcategory_id ?? item.category_id)).length;
};

/** То, что уходит серверу: только идентификаторы. */
export const topicsPayload = (topics) => (
    (topics || []).map((item) => ({ category_id: item.category_id, subcategory_id: item.subcategory_id ?? null }))
);

/** Причины по строке поиска: причина подходит названием (тогда со всей своей веткой)
 *  или чем-то в ветке (тогда только с подходящими подтемами). */
export const filterCategories = (categories, query) => {
    const needle = String(query || '').trim().toLowerCase();
    if (!needle) return categories || [];
    const pick = (nodes) => (nodes || []).flatMap((node) => {
        if (String(node.title || '').toLowerCase().includes(needle)) return [node];
        const children = pick(node.children);
        return children.length ? [{ ...node, children }] : [];
    });
    return pick(categories);
};

/** Сколько всего причин в дереве — всех уровней. */
export const countReasons = (categories) => (
    (categories || []).reduce((sum, node) => sum + 1 + countReasons(node.children), 0)
);

/** Дерево причин плоским списком для фильтра: [{id, label: полный путь, depth}]. */
export const flattenReasons = (categories, parents = []) => (
    (categories || []).flatMap((node) => {
        const titles = [...parents, node.title];
        return [{ id: node.id, label: titles.join(PATH_SEPARATOR), depth: titles.length },
            ...flattenReasons(node.children, titles)];
    })
);

// У водителей, клиентов и третьих лиц свои причины (владелец, 13.11.2026: «разделение по
// причинам обращений — Клиент/Водитель… собственную ветку для каждой», и следом: «в ветку
// Клиент, Водитель нужно добавить 3 лицо»). Основная причина несёт audience — 'driver',
// 'client' или 'third', подтемы — тот же.
//
// Третье лицо — звонит не сам водитель и не сам клиент: родственник, очевидец, другая
// служба. Своего аккаунта у него нет, но звонить он может по чужому — поэтому его ветка
// доступна и при выбранном аккаунте, и при отметке «Аккаунта нет».
export const AUDIENCE_THIRD = 'third';
// whose / many — падежи для подписей: «причина водителя», «причины для водителей».
export const AUDIENCES = [
    { value: 'driver', label: 'Водитель', whose: 'водителя', many: 'водителей' },
    { value: 'client', label: 'Клиент', whose: 'клиента', many: 'клиентов' },
    { value: AUDIENCE_THIRD, label: 'Третье лицо', whose: 'третьего лица', many: 'третьих лиц' },
];

export const audienceLabel = (value) => AUDIENCES.find((item) => item.value === value)?.label || '';

// Причина без признака — из ответа сервера, который веток ещё не знает: это ветка водителей.
const audienceOf = (node) => node?.audience || 'driver';

// ─── Направление звонка (18.12.2026) ──────────────────────────────────────────
// Входящие и исходящие звонки (18.12.2026): у исходящих своё дерево причин. Причина без признака —
// из ответа сервера, который направлений ещё не знает: это дерево входящих.
const directionOf = (node) => (node?.direction === 'out' ? 'out' : 'in');
const DIRECTION_NAMES = { in: 'Входящие', out: 'Исходящие' };

/** Фильтр «Какие звонки» в «Запросах», «Обращениях», «Аналитике» и «Отчёте» (владелец, 18.12.2026:
 *  «без какого либо переключения, а просто пометка что это исход, так же фильтры нужные»). */
// «Все», а не «Все звонки»: в списке запросов есть и запросы из чата Тез — у них направление входящее.
/** Фильтр отчёта «Линия / Чаты» (владелец, 18.12.2026: «так же чаты/линия отдельно»): линия — звонки, чаты —
 *  переписки «Чатов Тез» и чата Тез. Рядом с «Входящие / Исходящие»; у чатов направления нет — они входящие. */
export const CHANNEL_FILTERS = [
    { value: '', label: 'Все' },
    { value: 'line', label: 'Линия' },
    { value: 'chat', label: 'Чаты' },
];

/** Плитки отчёта по веткам «кто обращается» (владелец, 18.12.2026: «деление между клиентами, водителями и
 *  посторонним обращением»): по ветке причины заполненной карточки, как в «Причинах обращений». */
export const AUDIENCE_GROUP_LABELS = { driver: 'Водители', client: 'Клиенты', third: 'Третьи лица' };

export const DIRECTION_FILTERS = [
    { value: '', label: 'Все' },
    { value: 'in', label: 'Входящие' },
    { value: 'out', label: 'Исходящие' },
];

/** Дерево причин одного направления — основные причины с этим direction. У исходящих, пока
 *  их дерево пустое, — причины входящих (fallback; редактор настроек берёт без подмены).
 *  direction пусто — оба дерева вместе (экран без деления на направления). */
export const categoriesOfDirection = (categories, rawDirection, { fallback = true } = {}) => {
    const list = categories || [];
    // Обращение из «Чатов Тез» (карточка вида 'chat', 18.12.2026) — входящее: клиент написал сам.
    const direction = rawDirection === 'chat' ? 'in' : rawDirection;
    if (direction !== 'in' && direction !== 'out') return list;
    const own = list.filter((node) => directionOf(node) === direction);
    if (own.length || !fallback || direction === 'in') return own;
    return list.filter((node) => directionOf(node) === 'in');
};

/** Причины из прошлого обращения — только из дерева этой карточки (у входящих и исходящих свои). */
export const topicsInTree = (topics, tree) => {
    const ids = new Set((tree || []).map((node) => node.id));
    return (topics || []).filter((topic) => ids.has(topic.category_id));
};

/** Деревья причин списком: одно, если причины одного направления (подпись не нужна), иначе
 *  входящие, потом исходящие — с подписью направления: названия в них повторяются. */
const directionTrees = (categories) => {
    const list = categories || [];
    const out = list.filter((node) => directionOf(node) === 'out');
    if (!out.length || out.length === list.length) {
        return [{ direction: out.length ? 'out' : 'in', prefix: '', tree: list }];
    }
    return [
        { direction: 'in', prefix: `${DIRECTION_NAMES.in} · `, tree: list.filter((node) => directionOf(node) === 'in') },
        { direction: 'out', prefix: `${DIRECTION_NAMES.out} · `, tree: out },
    ];
};

/** Основные причины одной ветки, в порядке справочника. */
export const reasonsOfAudience = (categories, audience) => (
    (categories || []).filter((node) => audienceOf(node) === audience)
);

/** В каких ветках есть причины — в постоянном порядке: водитель, клиент, третье лицо. */
export const reasonAudiences = (categories) => (
    AUDIENCES.map((item) => item.value).filter((value) => reasonsOfAudience(categories, value).length > 0)
);

/** Причины карточки без тех, что аккаунту вида kind не подходят: аккаунт сменили с
 *  водителя на клиента (или наоборот). Остаются причины его ветки и ветки «Третье лицо»;
 *  причина, которой в справочнике уже нет (скрыта), остаётся как была. */
export const topicsOfAudience = (topics, categories, kind) => {
    const foreign = new Set((categories || [])
        .filter((node) => audienceOf(node) !== kind && audienceOf(node) !== AUDIENCE_THIRD)
        .map((node) => node.id));
    return (topics || []).filter((topic) => !foreign.has(topic.category_id));
};

/** Чья ветка у выбранных причин — по первой из них; '' — причин нет или ветка неизвестна. */
export const audienceOfTopics = (topics, categories) => {
    const first = (topics || [])[0];
    const main = first ? (categories || []).find((node) => node.id === first.category_id) : null;
    return main ? audienceOf(main) : '';
};

/** Кого оператор может назвать звонящим — варианты переключателя «Кто звонит».
 *  С аккаунтом: он сам (водитель или клиент) либо третье лицо, если у третьих лиц заведены
 *  причины. Без аккаунта («Аккаунта нет»): любая ветка, в которой причины есть. */
export const callerOptions = (categories, accountKind = '') => {
    const filled = reasonAudiences(categories);
    return AUDIENCES.filter((item) => (accountKind
        ? item.value === accountKind || (item.value === AUDIENCE_THIRD && filled.includes(AUDIENCE_THIRD))
        : filled.includes(item.value)));
};

/** Чья ветка причин открыта в карточке: кого назвал оператор (picked; '' — ещё не называл),
 *  иначе ветка уже выбранной причины, иначе ветка аккаунта, иначе единственная возможная.
 *  '' — оператору ещё предстоит назвать, кто звонит. */
export const cardAudience = ({ options, picked = '', topics, categories, accountKind = '' }) => {
    const allowed = (options || []).map((item) => item.value);
    const byTopics = audienceOfTopics(topics, categories);
    if (allowed.includes(picked)) return picked;
    if (allowed.includes(byTopics)) return byTopics;
    if (accountKind) return accountKind;
    return allowed.length === 1 ? allowed[0] : '';
};

/** Причины для фильтра журнала: [{id, label}] — ветки подряд. Когда причины есть не в
 *  одной ветке, подпись начинается с «Водитель ·» / «Клиент ·»: названия в них повторяются. */
export const reasonFilterOptions = (categories) => directionTrees(categories).flatMap(({ prefix, tree }) => {
    const named = reasonAudiences(tree).length > 1;
    return AUDIENCES.flatMap(({ value, label }) => (
        flattenReasons(reasonsOfAudience(tree, value))
            .map((item) => ({ id: item.id, label: `${prefix}${named ? `${label} · ` : ''}${item.label}` }))
    ));
});

/** «Ветки причин» отдела и типа в «Настройках» (17.12.2026): все узлы дерева полными путями —
 *  [{value, label, name}]; label — для списка («Водитель · Запрос → L2 (ООЗ)»), name — коротко для
 *  поля («L2 (ООЗ) · водитель»): одинаковые названия у водителя и клиента так не путаются. */
export const reasonLinkOptions = (categories) => directionTrees(categories).flatMap(({ direction, prefix, tree }) => {
    const named = reasonAudiences(tree).length > 1;
    return AUDIENCES.flatMap(({ value, label }) => (
        flattenReasons(reasonsOfAudience(tree, value)).map((item) => {
            const last = String(item.label).split(PATH_SEPARATOR).pop();
            const short = named ? `${last} · ${label.toLowerCase()}` : last;
            return {
                value: String(item.id),
                label: `${prefix}${named ? `${label} · ` : ''}${item.label}`,
                // Исходящие рядом с входящими (18.12.2026): короткое имя в поле — с пометкой.
                name: prefix && direction === 'out' ? `${short} · исход` : short,
            };
        })
    ));
});

/** Причины отчёта по веткам: [{audience, label, categories}] — только ветки с обращениями. */
export const reportReasonGroups = (categories) => (
    AUDIENCES.map(({ value, label }) => ({ audience: value, label, categories: reasonsOfAudience(categories, value) }))
        .filter((group) => group.categories.length > 0)
);

/** Подпись уровня дерева: 1 — основная причина, дальше — подтемы по уровням. */
export const reasonLevelTitle = (level) => (
    level <= 1 ? 'Основная причина' : `Подтема ${level - 1}-го уровня`
);

/** Дерево причин отчёта → строки таблицы: [{key, title, count, depth, note, hasChildren, parentKey}].
 *  У причины с подтемами под ней идут её подтемы и, если выбирали её саму, строка
 *  «без подтемы» (own) — иначе числа подтем не сходились бы с числом причины. */
export const reportReasonRows = (categories, isOpen, depth = 0) => (
    (categories || []).flatMap((node) => {
        const children = node.children || [];
        const row = { key: String(node.id), id: node.id, title: node.title, count: node.count, depth,
            hasChildren: children.length > 0, open: children.length > 0 && isOpen(node.id) };
        if (!row.open) return [row];
        const rows = [row, ...reportReasonRows(children, isOpen, depth + 1)];
        if (node.own > 0) {
            rows.push({ key: `${node.id}:own`, id: null, title: 'без подтемы', count: node.own, depth: depth + 1,
                hasChildren: false, open: false, muted: true });
        }
        return rows;
    })
);

// ─── Отчёты 18.12.2026: «Тематика по городам», «Реестр запросов», «Ошибки в категориях» ──────

/* Тон ячейки «Тематики по городам» — сколько обращений: четыре ступени одного цвета, чем больше, тем
   темнее; самая тёмная — числа рядом с самым большим в таблице (peak). Ступени — по корню из доли от
   peak: иначе одно большое число оставило бы всю таблицу в самой светлой ступени. Доля от обращений
   города тону не подходит — в городе с тремя звонками один звонок уже треть. Те же ступени — в
   выгрузке (client_cards/rules.py: heat_level). 0 — тона нет. */
export const HEAT_LEVELS = 4;
export const heatLevel = (count, peak) => {
    if (!(count > 0) || !(peak > 0)) return 0;
    const ratio = Math.min(1, Number(count) / Number(peak));
    return Math.max(1, Math.min(HEAT_LEVELS, Math.ceil(HEAT_LEVELS * Math.sqrt(ratio) - 1e-9)));
};

/** Города колонками: от частых к редким, «Город не указан» ('') — последним: он не город. */
export const cityColumns = (table) => {
    const cities = (table?.cities || []).map((item) => item.city);
    return [...cities.filter(Boolean), ...cities.filter((city) => !city)];
};

/** Дерево «тематика × город» → строки таблицы по веткам «кто обратился»: заголовок ветки
 *  ({kind: 'section'}) — только когда веток больше одной, под ним её причины ({kind: 'topic'}) в
 *  порядке дерева; подтемы — у раскрытых (isOpen). */
export const cityTableRows = (tree, isOpen) => {
    const nodes = tree || [];
    const present = AUDIENCES.map((item) => item.value).filter((value) => nodes.some((node) => audienceOf(node) === value));
    const walk = (list, depth) => list.flatMap((node) => {
        const children = node.children || [];
        const row = { kind: 'topic', key: String(node.id), node, depth, hasChildren: children.length > 0,
            open: children.length > 0 && isOpen(node.id) };
        return row.open ? [row, ...walk(children, depth + 1)] : [row];
    });
    return present.flatMap((audience) => [
        ...(present.length > 1 ? [{ kind: 'section', key: `section:${audience}`, label: audienceLabel(audience) }] : []),
        ...walk(nodes.filter((node) => audienceOf(node) === audience), 0),
    ]);
};

/** id причин дерева, у которых есть подтемы, — что сворачивает «Свернуть всё». */
export const parentIds = (tree) => (tree || []).flatMap((node) => (
    (node.children || []).length ? [node.id, ...parentIds(node.children)] : []
));

/** Что именно исправили в причине: {context, from, to} — общее начало пути и что после него выбрал
 *  оператор / на что исправили. «Запрос → L2 (ООЗ) → Изменение статуса заказа → Завершение заказа» и
 *  «… → Отмена заказа» → context [Запрос, L2 (ООЗ), Изменение статуса заказа], from [Завершение заказа],
 *  to [Отмена заказа]. Последний уровень в общее начало не уходит. Как client_cards/rules.py: topic_diff. */
export const topicDiff = (fromTitle, toTitle) => {
    const split = (text) => String(text || '').split(PATH_SEPARATOR).map((part) => part.trim())
        .filter((part) => part && part !== '…');
    const before = split(fromTitle);
    const after = split(toTitle);
    let common = 0;
    while (common < Math.min(before.length, after.length) - 1 && before[common] === after[common]) common += 1;
    return { context: before.slice(0, common), from: before.slice(common), to: after.slice(common) };
};

/** Исправления одного оператора — для его раскрытой строки в «Ошибках в категориях». */
export const correctionsOf = (items, operatorId) => (items || [])
    .filter((item) => (item.operator_id ?? null) === (operatorId ?? null));

/** Страница реестра: {rows, page, pageCount, from, to} — page приводится к существующей. */
export const pageOf = (items, page, size) => {
    const total = (items || []).length;
    const pageCount = Math.max(1, Math.ceil(total / size));
    const current = Math.min(Math.max(1, page), pageCount);
    const start = (current - 1) * size;
    return { rows: (items || []).slice(start, start + size), page: current, pageCount,
        from: total ? start + 1 : 0, to: Math.min(start + size, total) };
};

// ─── Аккаунт ─────────────────────────────────────────────────────────────────

/** Подпись аккаунта одной строкой: «Иванов Иван · ID 12345» или «ID 12345», пока имени нет. */
export const accountTitle = (account) => {
    if (!account) return '';
    const name = String(account.full_name || '').trim();
    return name ? `${name} · ID ${account.tez_id}` : `ID ${account.tez_id}`;
};

/** Похоже ли вставленное на ссылку из админки Тез — чтобы подсказать раньше сервера.
 *  Новая админка (с 18.12.2026): tez-admin.tezapp.org/#/show-driver?detail=driver%3A70001&view=overview,
 *  …/#/passengers?detail=passenger%3A300001&view=overview; прежняя — admin.tezapp.org/admin/drivers/<id>,
 *  …/admin/clients/<id>. Окончательно ссылку разбирает сервер (client_cards/rules.py: parse_account_link). */
export const looksLikeAccountLink = (text) => {
    const value = String(text || '').trim();
    const host = /^(https?:\/\/)?(tez-)?admin\.tezapp\.org(?=[/?#]|$)/i.exec(value);
    if (!host || /\s/.test(value)) return false;
    const rest = value.slice(host[0].length);
    return /^\/?#[^?#]*\?([^#]*&)?detail=(driver|passenger)(%3A|:)\d{1,12}(&|$)/i.test(rest)
        || /^\/admin\/(drivers|clients)\/\d{1,12}([/?#].*)?$/i.test(rest);
};

/** Отметка оператора «у звонившего нет аккаунта в Тез» (client_cards/rules.py: KIND_NONE). */
export const NO_ACCOUNT_LABEL = 'Аккаунта нет';

/** Аккаунт карточки одной строкой для списков: «Водитель · Иванов Иван · ID 12345»,
 *  «Аккаунта нет» по отметке оператора, иначе fallback (карточку ещё не заполнили). */
export const cardAccountText = (card, fallback = '') => {
    if (card?.account) return `${card.account.kind_label} · ${accountTitle(card.account)}`;
    return card?.no_account ? NO_ACCOUNT_LABEL : fallback;
};

/** Номер из профиля аккаунта, когда он не тот, с которого звонят: человек звонит с другого
 *  номера (аккаунт привязан ссылкой) или сменил номер в Тез, а нашёлся по прежнему.
 *  '' — номер тот же или в профиле его нет. */
export const accountOtherPhone = (account, cardPhone) => {
    const phone = String(account?.phone || '');
    return phone && cardPhone && phone !== String(cardPhone) ? (account.phone_text || `+${phone}`) : '';
};

/** Статус аккаунта для строки: подпись из Тез («Проверен», «Заблокирован»); у удалённого —
 *  с датой удаления. */
export const accountStatusText = (account) => {
    const text = String(account?.status_text || '').trim();
    return account?.status === 'deleted' && account.deleted_at
        ? `${text || 'Удалён'} ${fmtDate(account.deleted_at)}` : text;
};

/** Цвет статуса: красным — с чем человек в Тез работать не может (удалён, заблокирован,
 *  отклонён), жёлтым — может не полностью или ждёт проверки. Норма не подсвечивается.
 *  Тон считает сервер (client_cards/rules.py: account_status_tone). */
export const ACCOUNT_STATUS_CLASSES = { red: 'font-medium text-rose-600', amber: 'text-amber-700' };

/** Статус аккаунта в Тез, каким он был, когда карточку сохранили (снимок сервера), — для окна
 *  обращения: { text, tone }. Нынешний статус аккаунта сюда не подходит: он мог смениться. */
export const cardAccountStatus = (card) => ({
    text: accountStatusText({
        status: card?.account_status, status_text: card?.account_status_text, deleted_at: card?.account_deleted_at,
    }),
    tone: card?.account_status_tone || 'slate',
});

/** Регистрация и последняя поездка — под выбранным аккаунтом. Частями: в узком окне строка
 *  переносится между ними, а не обрезается посреди даты. Пусто, пока профиль не пришёл из
 *  Тез (аккаунт известен только по ссылке оператора). */
export const accountDates = (account) => {
    if (!account?.known) return [];
    const parts = [];
    if (account.registered_at) parts.push(`Регистрация ${fmtDate(account.registered_at)}`);
    if (account.last_order_at) {
        parts.push(`${parts.length ? 'последняя' : 'Последняя'} поездка ${fmtDate(account.last_order_at)}`);
    } else if (account.registered_at) {
        parts.push('поездок не было');
    }
    return parts;
};

/** Строки под именем аккаунта: город и статус (с тоном), номер из профиля, если звонят не с
 *  него, регистрация и последняя поездка — только у выбранного: остальным строкам они не
 *  помогают выбрать. */
export const accountRowLines = (account, cardPhone, picked = false) => ({
    city: account?.city || '',
    status: accountStatusText(account),
    tone: account?.status_tone || 'slate',
    otherPhone: accountOtherPhone(account, cardPhone),
    dates: picked ? accountDates(account) : [],
});

/** Откуда аккаунт у этого номера — текст подсказки «i» в строке аккаунта. */
export const accountOriginHint = (account, cardPhone) => {
    const link = account?.link;
    if (!link) return '';
    if (link.origin === 'manual') {
        return `Привязан по ссылке оператора${link.created_by_name ? `: ${link.created_by_name}` : ''}${link.created_at ? `, ${fmtDate(link.created_at)}` : ''}`;
    }
    return accountOtherPhone(account, cardPhone)
        ? 'Найден в Тез по прежнему номеру: раньше этот номер был в профиле, сейчас там другой'
        : 'Найден в Тез по этому номеру';
};

/** Какой аккаунт подставить самому: единственный привязанный к номеру. Несколько —
 *  выбирает оператор (задача #335, п. 2), уже выбранный не трогаем. Отметку «Аккаунта нет»
 *  тоже: оператор сказал своё, и запоздавший ответ TEZ APP не должен её перебить (сервер к
 *  тому же подставляет только в пустую карточку — auto). Найденный Тез по прежнему номеру
 *  (в профиле уже другой) сам не подставляется никогда: номер мог перейти другому человеку,
 *  и даже прошлые обращения с этого номера могли быть до смены номера. */
export const autoAccountId = (card, accounts) => {
    if (!card || card.account_id || card.no_account || card.status !== 'open') return null;
    if ((accounts || []).length !== 1) return null;
    const only = accounts[0];
    if (only.link?.origin === 'tez' && accountOtherPhone(only, card.phone)) return null;
    return only.id;
};

/** Что сказать под списком аккаунтов про ответ Тез:
 *  'failed' — Тез не ответил: показаны аккаунты, привязанные к номеру раньше;
 *  'empty'  — поиск отработал, на номере аккаунтов нет, а оператор ещё не решил: выбранный, но
 *             от номера отвязанный аккаунт показан отдельной строкой («нет» было бы неправдой),
 *             а отметка «Аккаунта нет» — уже решение, подсказывать нечего;
 *  'driver' — поиск выключен, но по датам водителя на номере есть водитель, которого нет среди привязок;
 *  null — сказать нечего. */
export const tezNotice = (tez, accounts, account = null, noAccount = false) => {
    if (!tez) return null;
    if (!tez.ok && tez.error) return 'failed';
    const list = accounts || [];
    if (tez.ok && tez.source === 'accounts' && !list.length) return account || noAccount ? null : 'empty';
    if (tez.driver_hint?.exists && !list.some((item) => item.kind === 'driver')) return 'driver';
    return null;
};

/** Ждать ли ответа Тез, прежде чем подставлять единственный аккаунт. При включённом поиске
 *  аккаунтов — да: ответ может поменять список (на номере появился второй аккаунт — выбирать
 *  оператору; прежний с номера ушёл — подставлять нечего), а подставленный заранее держал бы
 *  на номере привязку, которую Тез уже не подтверждает. Поиска нет — ждать нечего. */
export const autoPickWaitsForTez = (boot) => boot?.tez?.source === 'accounts';

/** Какой аккаунт подставить сразу при открытии карточки, до ответа Тез: при включённом поиске —
 *  никакой (ждём ответа), иначе — по привязкам номера. */
export const pickBeforeTez = (boot, card, accounts) => (autoPickWaitsForTez(boot) ? null : autoAccountId(card, accounts));

// ─── Состояние карточки ──────────────────────────────────────────────────────

export const STATE_TONES = {
    ringing: 'amber', talking: 'blue', wrapup: 'amber', overdue: 'red', done: 'green', void: 'slate',
    // Обращение по переписке «Чатов Тез»: идёт, пока оператор не сохранит.
    chat: 'blue',
};

/** Сколько секунд осталось постобработки сейчас: сервер прислал остаток на момент ответа,
 *  дальше считаем от момента получения — часы компьютера оператора не участвуют. */
export const wrapupLeft = (card, receivedAtMs, nowMs = Date.now()) => {
    if (!card || card.state !== 'wrapup' || card.wrapup_left_sec === null || card.wrapup_left_sec === undefined) {
        return null;
    }
    return Math.max(0, Math.ceil(Number(card.wrapup_left_sec) - (nowMs - receivedAtMs) / 1000));
};

/** Что написать на главной кнопке карточки. */
export const saveLabel = (card) => (card?.status === 'done' ? 'Сохранить изменения' : 'Сохранить карточку');

// ─── Мост с телефоном ────────────────────────────────────────────────────────

/* Сообщения телефона о звонке (microsip-src/ClientCard.cpp):
 *   { type: 'call:start', call_key, phone, direction: 'in' | 'out' }
 *   { type: 'call:answered', call_key }
 *   { type: 'call:ended', call_key }
 * Возвращает событие в виде страницы или null — сообщение не про звонок. */
export const parseCallMessage = (data) => {
    let payload = data;
    if (typeof payload === 'string') {
        try { payload = JSON.parse(payload); } catch { return null; }
    }
    if (!payload || typeof payload !== 'object') return null;
    const callKey = String(payload.call_key || '').trim();
    if (payload.type === 'call:start') {
        const phone = String(payload.phone || '').trim();
        if (!phone) return null;
        return { kind: 'start', callKey, phone, direction: payload.direction === 'out' ? 'out' : 'in' };
    }
    if (payload.type === 'call:answered') return { kind: 'answered', callKey };
    if (payload.type === 'call:ended') return { kind: 'ended', callKey };
    return null;
};

/** Относится ли событие звонка к карточке на экране: по идентификатору звонка, а если
 *  телефон его не прислал — к текущей карточке. */
export const eventIsForCall = (event, currentCallKey) => (
    !event.callKey || !currentCallKey || event.callKey === currentCallKey
);

// ─── Запросы ─────────────────────────────────────────────────────────────────

/* Стадии доски «Запросы» (подписи присылает сервер — client_cards/rules.py). Цвет — только
   там, где он что-то значит: новый запрос ждёт, кто его возьмёт; от оператора ждут
   информацию; запрос закрыт хорошо или плохо. Остальные стадии — нейтральные. */
export const STAGE_TONES = { new: 'blue', needs_info: 'amber', failed: 'red', resolved: 'green' };
export const CLOSED_STAGES = ['failed', 'resolved'];

/** Бейдж запроса: стадия доски, а запрос, не дошедший до своей Telegram-группы, — красным. */
export const requestBadge = (request) => {
    if (request?.delivery_status === 'failed' || request?.delivery_status === 'pending') {
        return { tone: 'red', label: 'Не доставлен' };
    }
    return { tone: STAGE_TONES[request?.stage] || 'slate', label: request?.stage_label || '' };
};

/** Как запрос называется в списках: «Запрос №12» и группа, если он ушёл в Telegram. */
export const requestTitle = (request) => (
    request?.destination_title ? `Запрос №${request.id} · ${request.destination_title}` : `Запрос №${request?.id}`
);

export const REQUEST_FILTERS = [
    { value: 'active', label: 'Открытые' },
    { value: 'resolved', label: 'Решённые' },
    { value: '', label: 'Все' },
];

/** Цвет имени в переписке — по id в Telegram или учётке портала, а не по имени: имя он может
 *  сменить, и цвет не должен переехать посреди переписки (как в «Обращениях»). */
const NAME_COLORS = ['text-rose-600', 'text-orange-600', 'text-amber-600', 'text-emerald-600',
    'text-cyan-600', 'text-blue-600', 'text-violet-600'];
export const senderColor = (message) => {
    const seed = Number(message?.tg_from_id) || Number(message?.author_user_id) || 0;
    return NAME_COLORS[Math.abs(seed) % NAME_COLORS.length];
};

/** Моё ли сообщение (справа, без имени): написанное мной из портала. Без учётки (ответ из
 *  группы) и без известного «я» — по направлению, как было до доски. */
export const isMine = (message, userId) => {
    if (userId && message?.author_user_id) return Number(message.author_user_id) === Number(userId);
    return message?.direction === 'out';
};

// ─── Список «Запросы» ────────────────────────────────────────────────────────

/* Вкладка «Запросы» раздела — список строками вместо доски (владелец, 07.12.2026: «Раздел
   запросы надо переделать в формате строк (сейчас колонки) с запросами и статусами с основной
   информацией, фильтрацией всей нужной»). Над списком — строка статусов: «Все», «Открытые» и
   каждая стадия со своим числом — то, что раньше показывали заголовки колонок доски. */
export const STAGE_ALL = '';
export const STAGE_OPEN = 'open';

/** Строка статусов: [{value, label, count, tone}]. counts нет (сервер, который ещё не умеет
 *  список строками) — без чисел: count = null. Стадию, которую отдел у себя скрыл (IC-370),
 *  показываем, только пока в ней остались запросы — иначе их было бы не найти. */
export const stageFilters = (stages, counts = null) => {
    const known = Boolean(counts) && typeof counts === 'object';
    const list = (Array.isArray(stages) ? stages : [])
        .filter((item) => !item.hidden || (known && Number(counts[item.value]) > 0));
    const countOf = (stage) => (known ? Number(counts[stage]) || 0 : null);
    const sum = (items) => (known ? items.reduce((total, item) => total + countOf(item.value), 0) : null);
    return [
        { value: STAGE_ALL, label: 'Все', count: sum(list), tone: null },
        { value: STAGE_OPEN, label: 'Открытые', count: sum(list.filter((item) => !CLOSED_STAGES.includes(item.value))), tone: null },
        ...list.map((item) => ({ value: item.value, label: item.label, count: countOf(item.value), tone: STAGE_TONES[item.value] || null })),
    ];
};

/** Выбранный статус — параметрами сервера: «Открытые» — status=active, стадия — stage. */
export const stageParams = (value) => {
    if (value === STAGE_OPEN) return { status: 'active' };
    if (value) return { stage: value };
    return {};
};

/** Подходит ли запрос под выбранный статус. Перенесённый в другую стадию уходит из списка
 *  этой стадии сразу, как письмо из папки, — список всегда равен своему фильтру. */
export const matchesStage = (request, value) => {
    if (!request) return false;
    if (value === STAGE_OPEN) return !CLOSED_STAGES.includes(request.stage);
    if (value) return request.stage === value;
    return true;
};

/** Перенос в счётчиках статусов до ответа сервера: минус в старой стадии, плюс в новой. */
export const shiftCounts = (counts, from, to) => {
    if (!counts || !from || !to || from === to) return counts;
    return { ...counts, [from]: Math.max(0, (Number(counts[from]) || 0) - 1), [to]: (Number(counts[to]) || 0) + 1 };
};

/* Порядок строк (client_cards/rules.py: REQUEST_SORTS). По умолчанию — сначала новые: строка
   не прыгает от каждого ответа и переноса, а новый запрос встаёт наверх. */
export const REQUEST_SORT_CREATED = 'created';
export const REQUEST_SORT_OLDEST = 'oldest';
export const REQUEST_SORT_UPDATED = 'updated';
export const REQUEST_SORTS = [
    { value: REQUEST_SORT_CREATED, label: 'Сначала новые' },
    { value: REQUEST_SORT_OLDEST, label: 'Сначала старые' },
    { value: REQUEST_SORT_UPDATED, label: 'Недавние изменения' },
];

/* Фильтры списка. kind — вид аккаунта обратившегося, destinationId — Telegram-группа
   (DESTINATION_NONE — запрос только в портале), from/to — день создания включительно, fromTime/toTime —
   точное время у границ периода, 'ЧЧ:ММ' (18.12.2026: «выбрать день и точное время, от этого до этого»). */
export const DESTINATION_NONE = 'none';
// Исполнитель: «me» — мои, «none» — ещё не приняты (client_cards/rules.py: ASSIGNEE_NONE).
export const ASSIGNEE_ME = 'me';
export const ASSIGNEE_NONE = 'none';
export const EMPTY_REQUEST_FILTERS = Object.freeze({
    from: '', to: '', fromTime: '', toTime: '', authorId: '', categoryId: '', kind: '', destinationId: '',
    typeId: '', assignee: '', city: '', overdue: false, source: '', direction: '',
});
export const KIND_FILTERS = [
    { value: '', label: 'Все аккаунты' },
    { value: 'driver', label: 'Водители' },
    { value: 'client', label: 'Клиенты' },
    { value: 'none', label: 'Без аккаунта' },
];

/* Источник запроса (18.12.2026, client_cards/rules.py: SOURCES): из карточки звонка или из чата
   Тез через API партнёра. Владелец: «в самих запросах указывать, что источник». */
export const SOURCE_CARD = 'card';
export const SOURCE_TEZ_CHAT = 'tez_chat';
// «WhatsApp» — запрос из карточки переписки «Чатов Тез» (18.12.2026): в базе он тоже из карточки,
// сервер различает его по виду карточки (client_cards/rules.py: SOURCE_WHATSAPP).
export const SOURCE_WHATSAPP = 'whatsapp';
export const SOURCE_FILTERS = [
    { value: '', label: 'Все источники' },
    { value: SOURCE_CARD, label: 'Звонок' },
    { value: SOURCE_WHATSAPP, label: 'WhatsApp' },
    { value: SOURCE_TEZ_CHAT, label: 'Чат Тез' },
];

/** Пункты фильтра «Источник», которые понимает сервер (state.request_sources): «WhatsApp» — только у
 *  сервера, который его знает; прежний молча показал бы под ним все запросы. */
export const sourceFilterOptions = (sources) => SOURCE_FILTERS.filter((item) => item.value !== SOURCE_WHATSAPP
    || (Array.isArray(sources) && sources.includes(SOURCE_WHATSAPP)));

/** Запрос пришёл из чата Тез — у строки списка значок, у окна запроса строка «Чат Тез». */
export const isChatRequest = (request) => request?.source === SOURCE_TEZ_CHAT;

/** Откуда запрос — для окна: {label, title, url} у запроса из чата, null у запроса из звонка
 *  (звонок — обычный случай, его не подписываем: лишняя строка — шум). Ссылка на чат — только
 *  https (сервер и так пропускает лишь домены Тез). */
export const sourceLine = (request) => {
    if (!isChatRequest(request)) return null;
    const chat = request.source_chat || {};
    const url = /^https:\/\//i.test(String(chat.url || '')) ? chat.url : '';
    return { label: request.source_label || 'Чат Тез', title: chat.title || '', url, author: chat.author || '' };
};

const CLOCK_RE = /^([01]\d|2[0-3]):[0-5]\d$/;
const MONTHS_SHORT = ['янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
const shortDay = (iso, withYear) => {
    const [y, m, d] = String(iso).split('-').map(Number);
    return `${d} ${MONTHS_SHORT[m - 1]}${withYear ? ` ${y}` : ''}`;
};

/** Подпись периода с временем для чипа списка: «18 дек 2026, 09:00–13:00», «15 дек, 09:00 — 18 дек 2026, 13:00».
 *  Без времени — null: чип подписывает период как раньше (rangeLabel календаря). */
export const periodTimeLabel = ({ from = '', to = '', fromTime = '', toTime = '' } = {}) => {
    const start = from && CLOCK_RE.test(fromTime || '') ? fromTime : '';
    const end = to && CLOCK_RE.test(toTime || '') ? toTime : '';
    if (!start && !end) return null;
    if (from && to && from === to) {
        const day = shortDay(from, true);
        if (start && end) return `${day}, ${start}–${end}`;
        return start ? `${day}, с ${start}` : `${day}, до ${end}`;
    }
    const sameYear = from && to && from.slice(0, 4) === to.slice(0, 4);
    const left = from ? `${shortDay(from, !to || !sameYear)}${start ? `, ${start}` : ''}` : '';
    const right = to ? `${shortDay(to, true)}${end ? `, ${end}` : ''}` : '';
    if (left && right) return `${left} — ${right}`;
    return left ? `с ${left}` : `по ${right}`;
};

/** Время «по» раньше времени «с» того же дня — так выбрать нельзя (поле «По» краснеет). */
export const periodTimeInverted = ({ from = '', to = '', fromTime = '', toTime = '' } = {}) => Boolean(
    from && to && from === to && CLOCK_RE.test(fromTime || '') && CLOCK_RE.test(toTime || '') && toTime < fromTime);

/** Параметры запроса списка: только заданное, пустое серверу не уходит. */
export const requestListParams = ({ departmentId = null, stage = STAGE_ALL, search = '', sort = '', filters = null } = {}) => {
    const params = { ...stageParams(stage) };
    if (departmentId) params.department_id = departmentId;
    if (search) params.q = search;
    if (sort) params.sort = sort;
    const picked = { ...EMPTY_REQUEST_FILTERS, ...(filters || {}) };
    if (picked.from) params.from = picked.from;
    if (picked.to) params.to = picked.to;
    // Время — только у заданного дня: «с 09:00» без дня серверу ни о чём не говорит.
    if (picked.from && CLOCK_RE.test(picked.fromTime || '')) params.from_time = picked.fromTime;
    if (picked.to && CLOCK_RE.test(picked.toTime || '')) params.to_time = picked.toTime;
    if (picked.authorId) params.author_id = picked.authorId;
    if (picked.categoryId) params.category_id = picked.categoryId;
    if (picked.kind) params.kind = picked.kind;
    if (picked.destinationId) params.destination_id = picked.destinationId;
    if (picked.typeId) params.type_id = picked.typeId;
    if (picked.assignee) params.assignee = picked.assignee;
    if (picked.city) params.city = picked.city;
    if (picked.overdue) params.overdue = 1;
    if (picked.source) params.source = picked.source;
    if (picked.direction === 'in' || picked.direction === 'out') params.direction = picked.direction;
    return params;
};

/** Сколько фильтров выбрано (статус, поиск и порядок — не в счёт): есть ли что сбрасывать. */
export const activeFilterCount = (filters) => {
    const picked = { ...EMPTY_REQUEST_FILTERS, ...(filters || {}) };
    return [picked.from || picked.to, picked.authorId, picked.categoryId, picked.kind, picked.destinationId,
        picked.typeId, picked.assignee, picked.city, picked.overdue, picked.source, picked.direction]
        .filter(Boolean).length;
};

/** Сколько выбрано из фильтров под «Ещё фильтры» — число на самой кнопке, чтобы скрытый
 *  фильтр не забылся (на виду — период, отдел, исполнитель и «Просроченные»). */
export const moreFilterCount = (filters) => {
    const picked = { ...EMPTY_REQUEST_FILTERS, ...(filters || {}) };
    return [picked.authorId, picked.categoryId, picked.kind, picked.typeId, picked.city, picked.source]
        .filter(Boolean).length;
};

/** «Показать ещё»: порция после последней строки. При порядке по свежести переписки серверу
 *  нужно и её время, при порядке по номеру — только номер. */
export const pageCursor = (row, sort) => {
    if (!row) return {};
    if (sort === REQUEST_SORT_CREATED || sort === REQUEST_SORT_OLDEST) return { before_id: row.id };
    return { before_at: row.last_message_at, before_id: row.id };
};

/** Меньше нуля — a стоит в списке выше b. */
const compareRows = (a, b, sort) => {
    if (sort === REQUEST_SORT_OLDEST) return a.id - b.id;
    if (sort === REQUEST_SORT_CREATED) return b.id - a.id;
    const at = (Date.parse(b.last_message_at || '') || 0) - (Date.parse(a.last_message_at || '') || 0);
    return at || b.id - a.id;
};

/** Свежая первая порция фонового опроса поверх того, что на экране. Догруженное «Показать
 *  ещё» не пропадает: строки ниже последней строки свежей порции остаются хвостом. Строка
 *  выше неё, которой в свежей порции нет, из выборки ушла (перенесли в другую стадию) — с
 *  экрана тоже. freshHasMore=false — свежая порция и есть весь список. */
export const mergeRows = (current, fresh, { sort = REQUEST_SORT_UPDATED, freshHasMore = false } = {}) => {
    const next = Array.isArray(fresh) ? fresh : [];
    if (!Array.isArray(current) || !current.length || !freshHasMore || !next.length) return next;
    const last = next[next.length - 1];
    const seen = new Set(next.map((row) => row.id));
    const tail = current.filter((row) => !seen.has(row.id) && compareRows(last, row, sort) < 0);
    return tail.length ? [...next, ...tail] : next;
};

/** Следующая порция «Показать ещё» под строками без повторов (строку мог уже принести опрос). */
export const appendRows = (current, more) => {
    const list = Array.isArray(current) ? current : [];
    const seen = new Set(list.map((row) => row.id));
    return [...list, ...(more || []).filter((row) => !seen.has(row.id))];
};

/** Запрос поменялся (перенос, ответ, «прочитано»): свежие поля поверх строки. Под выбранный
 *  статус больше не подходит — строка уходит. Строки нет на экране — список как был. */
export const applyRequest = (rows, request, stage = STAGE_ALL) => {
    if (!request || !Array.isArray(rows) || !rows.some((row) => row.id === request.id)) return rows;
    if (!matchesStage(request, stage)) return rows.filter((row) => row.id !== request.id);
    return rows.map((row) => (row.id === request.id ? { ...row, ...request } : row));
};

/** Кто обращался — для строки списка: имя (или ID аккаунта), под ним — «Водитель · ID … ·
 *  номер». Аккаунта нет — номер и «Без аккаунта». */
export const requestPerson = (request) => {
    const account = request?.account;
    const city = request?.city || account?.city || '';
    if (account) {
        return {
            title: account.full_name || `ID ${account.tez_id}`,
            sub: [account.kind_label, account.full_name ? `ID ${account.tez_id}` : '', request.phone_text, city]
                .filter(Boolean).join(' · '),
        };
    }
    return { title: request?.phone_text || '—', sub: ['Без аккаунта', city].filter(Boolean).join(' · ') };
};

/** Причина в строке: путь «Запрос → Проблема с заказом → Не может завершить заказ» длинный, а
 *  самое точное — в конце; в строке — два последних уровня, целиком — в подсказке. */
export const shortTopic = (title) => {
    const parts = String(title || '').split(PATH_SEPARATOR).map((part) => part.trim()).filter(Boolean);
    return parts.slice(-2).join(PATH_SEPARATOR);
};

/** Цитата сообщения, на которое ответили: ищем в уже загруженной нити. */
export const quoteOf = (message, messages) => {
    const target = message?.reply_to_tg_message_id;
    if (!target) return null;
    const found = (messages || []).find((item) => item.tg_message_id === target);
    if (!found || found.id === message.id) return null;
    // Реплай на сам запрос (первое сообщение нити) цитатой не показываем: вся нить — о нём.
    if (messages[0] && found.id === messages[0].id) return null;
    return { author: found.author_name || '', text: found.body || (found.file ? found.file.name || 'Файл' : '') };
};

/** Проверка файлов до отправки: (ошибка | null). Пределы приходят с сервера. */
export const uploadsProblem = (fileList, limits) => {
    const list = Array.from(fileList || []);
    const maxFiles = Number(limits?.request_files) || 6;
    const maxBytes = Number(limits?.request_file_bytes) || 50 * 1024 * 1024;
    if (list.length > maxFiles) return `Не больше ${maxFiles} файлов`;
    const big = list.find((file) => file.size > maxBytes);
    if (big) return `Файл «${big.name}» больше ${Math.round(maxBytes / (1024 * 1024))} МБ`;
    return null;
};

// ─── Период отчёта ───────────────────────────────────────────────────────────

const isoDay = (date) => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;

/** Готовые периоды отчёта от «сегодня» по Алматы: {from, to} днями включительно. */
export const periodPreset = (key, todayIso) => {
    const [year, month, day] = String(todayIso).split('-').map(Number);
    const today = new Date(year, month - 1, day);
    const shift = (days) => new Date(year, month - 1, day + days);
    switch (key) {
        case 'today': return { from: isoDay(today), to: isoDay(today) };
        case 'yesterday': return { from: isoDay(shift(-1)), to: isoDay(shift(-1)) };
        case 'week': return { from: isoDay(shift(-6)), to: isoDay(today) };
        case 'prev_month': {
            const first = new Date(year, month - 2, 1);
            const last = new Date(year, month - 1, 0);
            return { from: isoDay(first), to: isoDay(last) };
        }
        default: return { from: isoDay(new Date(year, month - 1, 1)), to: isoDay(today) };
    }
};

/** «Сегодня» по Алматы в виде ГГГГ-ММ-ДД. */
export const almatyToday = (now = new Date()) => {
    const p = partsOf(now.toISOString());
    return `${p.year}-${p.month}-${p.day}`;
};

/** Текст ошибки сервера для человека; английское «Network Error» axios — по-русски. */
export const errorText = (error, fallback = 'Не получилось — попробуйте ещё раз') => {
    const data = error?.response?.data;
    if (data && typeof data === 'object' && typeof data.error === 'string' && data.error.trim()) return data.error;
    if (!error?.response) return 'Нет связи с порталом';
    return fallback;
};


// ─── Запросы между отделами (IC-370) ─────────────────────────────────────────

/** Минуты → «15 мин», «2 ч», «1 д 4 ч», «1 ч 30 мин». Пусто — '' (срока нет). */
export const fmtMinutes = (minutes) => {
    const total = Math.round(Number(minutes) || 0);
    if (total <= 0) return '';
    const days = Math.floor(total / 1440);
    const hours = Math.floor((total % 1440) / 60);
    const rest = total % 60;
    return [days ? `${days} д` : '', hours ? `${hours} ч` : '', rest ? `${rest} мин` : ''].filter(Boolean).join(' ');
};

/** Секунды медианы → «12 мин», «3 ч 10 мин»; нет данных — прочерк. */
export const fmtDuration = (seconds) => {
    if (seconds === null || seconds === undefined) return '—';
    const total = Math.round(Number(seconds) || 0);
    if (total < 60) return `${total} с`;
    return fmtMinutes(Math.round(total / 60)) || '0 мин';
};

/* Срок в настройках задают числом и единицей: «15 минут», «2 часа», «3 дня». Хранится он в
   минутах (client_cards/rules.py: normalize_sla_minutes). */
export const SLA_UNITS = [
    { value: 'min', label: 'мин', minutes: 1 },
    { value: 'hour', label: 'ч', minutes: 60 },
    { value: 'day', label: 'дн', minutes: 1440 },
];

/** Минуты → {value, unit} в самой крупной единице, где число целое. null — срока нет. */
export const splitMinutes = (minutes) => {
    const total = Math.round(Number(minutes) || 0);
    if (total <= 0) return { value: '', unit: 'hour' };
    const unit = [...SLA_UNITS].reverse().find((item) => total % item.minutes === 0) || SLA_UNITS[0];
    return { value: String(total / unit.minutes), unit: unit.value };
};

/** {value, unit} → минуты; пусто, ноль или не число — null (без срока). */
export const joinMinutes = (value, unit) => {
    const number = Number(String(value ?? '').replace(',', '.'));
    if (!Number.isFinite(number) || number <= 0) return null;
    const step = SLA_UNITS.find((item) => item.value === unit) || SLA_UNITS[0];
    return Math.round(number * step.minutes);
};

/** Срок запроса одной строкой для списка и окна: что просрочено, на паузе или до когда.
 *  {text, tone}: tone 'red' — просрочен, 'amber' — меньше часа до срока, '' — спокойно. */
export const dueInfo = (request, now = new Date()) => {
    if (!request || request.closed) return null;
    if (request.overdue) {
        const due = request.overdue === 'accept' ? request.accept_due_at : request.resolve_due_at;
        return { text: `${request.overdue_label || 'Просрочен'}${due ? ` · срок ${fmtWhen(due, now)}` : ''}`, tone: 'red' };
    }
    if (request.paused) return { text: 'Срок на паузе — ждём автора', tone: '' };
    const accept = request.accept_due_at;
    const resolve = request.resolve_due_at;
    const due = accept || resolve;
    if (!due) return null;
    const left = Date.parse(due) - now.getTime();
    const label = accept ? 'Принять до' : 'Решить до';
    return { text: `${label} ${fmtWhen(due, now)}`, tone: left >= 0 && left < 3600000 ? 'amber' : '' };
};

/** Длительность словами: «40 с», «12 мин», «2 ч 05 мин», «3 д 4 ч». */
export const fmtSpan = (ms) => {
    const total = Math.max(0, Math.round(Number(ms) / 1000) || 0);
    if (total < 60) return `${total} с`;
    const minutes = Math.floor(total / 60);
    if (minutes < 60) return `${minutes} мин`;
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours} ч ${String(minutes % 60).padStart(2, '0')} мин`;
    const days = Math.floor(hours / 24);
    return `${days} д ${hours % 24} ч`;
};

/** Таймеры запроса (владелец, 17.12.2026: «таймеры, чтобы можно было отслеживать время и скорость
 *  обработки»): [{key, label, text, tone}] — открытый: сколько ждёт принятия или сколько в работе и
 *  сколько до срока (просрочен — на сколько); закрытый: за сколько принят и решён. Экран тикает
 *  ими сам, сервер присылает только моменты (created_at, accepted_at, resolved_at, сроки). */
export const requestTimers = (request, now = new Date()) => {
    if (!request?.created_at) return [];
    const at = now instanceof Date ? now.getTime() : Number(now);
    const created = Date.parse(request.created_at);
    const accepted = request.accepted_at ? Date.parse(request.accepted_at) : null;
    const resolved = request.resolved_at ? Date.parse(request.resolved_at) : null;
    const items = [];
    if (request.closed) {
        if (accepted) items.push({ key: 'accept', label: 'Принят за', text: fmtSpan(accepted - created), tone: '' });
        if (resolved) {
            items.push({ key: 'total', label: request.stage === 'resolved' ? 'Решён за' : 'Закрыт за',
                text: fmtSpan(resolved - created), tone: '' });
        }
        return items;
    }
    if (!accepted) {
        items.push({ key: 'wait', label: 'Ждёт принятия', text: fmtSpan(at - created),
            tone: request.overdue === 'accept' ? 'red' : '' });
    } else {
        items.push({ key: 'accept', label: 'Принят за', text: fmtSpan(accepted - created), tone: '' });
        items.push({ key: 'work', label: 'В работе', text: fmtSpan(at - accepted), tone: '' });
    }
    const due = accepted ? request.resolve_due_at : request.accept_due_at;
    if (request.paused) {
        items.push({ key: 'due', label: 'Срок', text: 'на паузе', tone: '' });
    } else if (due) {
        const left = Date.parse(due) - at;
        items.push({ key: 'due', label: left >= 0 ? 'До срока' : 'Просрочен на', text: fmtSpan(Math.abs(left)),
            tone: left < 0 ? 'red' : left < 3600000 ? 'amber' : '' });
    }
    return items;
};

/** Таймеры одной строкой для списка: открытый — главный («Ждёт 12 мин» или «В работе 1 ч 05 мин») и
 *  срок («до срока 25 мин» / «просрочен на 10 мин»), закрытый — «Решён за 2 ч 10 мин».
 *  {text, tone} или null. */
export const timerLine = (timers) => {
    const items = timers || [];
    const total = items.find((item) => item.key === 'total');
    if (total) return { text: `${total.label} ${total.text}`, tone: '' };
    const main = items.find((item) => item.key === 'wait' || item.key === 'work');
    const due = items.find((item) => item.key === 'due');
    if (!main && !due) return null;
    const parts = [];
    if (main) parts.push(`${main.label} ${main.text}`);
    if (due) parts.push(`${due.label.toLowerCase()} ${due.text}`);
    const tone = [main?.tone, due?.tone].includes('red') ? 'red' : [main?.tone, due?.tone].includes('amber') ? 'amber' : '';
    return { text: parts.join(' · '), tone };
};

/** Ссылка на запрос в портале (владелец, 17.12.2026: «возможность делиться ссылкой»): открывает
 *  раздел «Запросы КЦ» сразу на этом запросе — у того, кому он виден. */
export const requestLink = (id, origin = '', base = '/') => {
    const root = `${String(origin || '').replace(/\/$/, '')}${base && base.startsWith('/') ? base : `/${base || ''}`}`;
    return `${root}?view=client_cards&cc_request=${encodeURIComponent(id)}`;
};

/** Причины для исправления категории запроса: только самый глубокий уровень — [{value, label}],
 *  value «основная:подтема» (подтемы нет — «основная:»); label — путь с веткой «кто звонит». */
export const reasonLeafOptions = (categories) => {
    const named = reasonAudiences(categories).length > 1;
    const result = [];
    AUDIENCES.forEach(({ value: audience, label }) => {
        const walk = (nodes, rootId, titles) => (nodes || []).forEach((node) => {
            if (node.is_active === false) return;
            const path = [...titles, node.title];
            const root = rootId ?? node.id;
            const children = (node.children || []).filter((child) => child.is_active !== false);
            if (children.length) { walk(children, root, path); return; }
            const text = path.join(PATH_SEPARATOR);
            result.push({ value: `${root}:${rootId === null ? '' : node.id}`, label: named ? `${label} · ${text}` : text });
        });
        walk(reasonsOfAudience(categories, audience), null, []);
    });
    return result;
};

/** «основная:подтема» → тело запроса на исправление причины. */
export const topicFromValue = (value) => {
    const [main, sub] = String(value || '').split(':');
    return { category_id: Number(main) || null, subcategory_id: sub ? Number(sub) : null };
};

/** Отделы, которые оператор может выбрать: активные, по порядку настроек. */
export const requestDestinations = (destinations) => (destinations || []).filter((item) => item.is_active !== false);

/** Типы запросов отдела, которые предлагаются оператору. */
export const destinationTypes = (destination) => (destination?.types || []).filter((item) => item.is_active !== false);

/** Отделы для фильтра списка запросов. Кто видит все запросы отдела — все отделы и «Без отдела»;
 *  человек отдела-получателя видит запросы только своих отделов, и фильтр — только по ним: с одним
 *  своим отделом фильтровать нечего, фильтра нет (IC-370). */
export const listDestinationFilter = (destinations, { seesAll = true, myQueueIds = [] } = {}) => {
    const mine = new Set((myQueueIds || []).map(Number));
    const options = (destinations || []).filter((item) => seesAll || mine.has(Number(item.id)));
    return { options, withNone: Boolean(seesAll), shown: seesAll ? options.length > 0 : options.length > 1 };
};

/** Чего не хватает в форме запроса — {поле: текст}, как у сервера (client_cards/service.py:
 *  _request_form). Экран красит эти поля сразу, сервер всё равно проверит сам. */
export const requestFormProblems = ({
    destinations = [], destinationRequired = false, destinationId = null, typeId = null, values = {},
    orderNumber = '', files = [], body = '',
} = {}) => {
    const problems = {};
    if (String(body || '').trim().length < 3) problems.body = 'Напишите, что нужно от отдела';
    const active = requestDestinations(destinations);
    const destination = active.find((item) => item.id === destinationId) || null;
    if (!destination && destinationRequired && active.length) {
        problems.destination = 'Выберите отдел, которому адресован запрос';
    }
    const types = destinationTypes(destination);
    const type = types.find((item) => item.id === typeId) || null;
    if (destination && types.length && !type) problems.type = 'Выберите тип запроса';
    if (type) {
        (type.fields || []).forEach((field) => {
            const value = String(values?.[field.key] ?? '').trim();
            if (field.required && !value) problems[`field:${field.key}`] = `Заполните поле «${field.label}»`;
            else if (value && field.kind === 'number' && !Number.isFinite(Number(value.replace(/\s/g, '').replace(',', '.')))) {
                problems[`field:${field.key}`] = `В поле «${field.label}» нужно число`;
            }
        });
        if (type.order_required && !String(orderNumber || '').trim()) problems.order_number = 'Укажите номер заказа';
        if (type.files_required && !(files || []).length) problems.files = 'Приложите файл или скриншот';
    }
    return problems;
};

/** Ключи полей формы в порядке на экране — к первому из незаполненных окно и подводит. */
export const REQUEST_FORM_ORDER = ['destination', 'type', 'fields', 'order_number', 'body', 'files'];
export const firstProblem = (problems, fieldKeys = []) => {
    const order = ['destination', 'type', ...fieldKeys.map((key) => `field:${key}`), 'order_number', 'body', 'files'];
    return order.find((key) => problems?.[key]) || Object.keys(problems || {})[0] || null;
};

/* ── Запрос на каждую причину (владелец, 17.12.2026: «отдельный запрос на каждую причину») ──
   В окне — по блоку на причину карточки: свои отдел, тип, поля и номер заказа; «Что нужно» и
   файлы — общие. Без причин — один блок, как раньше. Ключи ошибок блока — с его номером
   («0:destination», «1:field:f1»), общие — «body» и «files». */

/** Блоки окна запроса: [{ key, topic, destinationId, typeId, values, orderNumber, routedBy }]. */
export const composerBlocks = ({ destinations = [], defaultDestinationId = null, topics = [], categories = [] } = {}) => {
    const list = (topics || []).length ? topics : [null];
    return list.map((topic) => {
        const start = composerStart({ destinations, defaultDestinationId, topics: topic ? [topic] : [], categories });
        return {
            key: topic ? `${topic.category_id}:${topic.subcategory_id ?? 0}` : 'none',
            topic,
            destinationId: start.destinationId,
            typeId: start.typeId,
            routedBy: start.routedBy,
            values: {},
            orderNumber: '',
        };
    });
};

/** Чего не хватает во всём окне: ошибки блоков с номером блока, общие — без него. */
export const composerProblems = ({ blocks = [], destinations = [], destinationRequired = false, files = [], body = '' } = {}) => {
    const result = {};
    (blocks || []).forEach((block, index) => {
        const found = requestFormProblems({
            destinations, destinationRequired, destinationId: block.destinationId, typeId: block.typeId,
            values: block.values, orderNumber: block.orderNumber, files, body,
        });
        Object.entries(found).forEach(([key, message]) => {
            if (key === 'body' || key === 'files') result[key] = message;
            else result[`${index}:${key}`] = message;
        });
    });
    return result;
};

/** Порядок незаполненного на экране: блок за блоком (отдел, тип, поля, заказ), затем текст и файлы. */
export const composerProblemOrder = (blocks = [], destinations = [], problems = {}) => {
    const order = [];
    (blocks || []).forEach((block, index) => {
        const destination = requestDestinations(destinations).find((item) => item.id === block.destinationId) || null;
        const type = destinationTypes(destination).find((item) => item.id === block.typeId) || null;
        ['destination', 'type', ...(type?.fields || []).map((field) => `field:${field.key}`), 'order_number']
            .forEach((key) => order.push(`${index}:${key}`));
    });
    order.push('body', 'files');
    const known = order.filter((key) => problems?.[key]);
    const rest = Object.keys(problems || {}).filter((key) => !order.includes(key));
    return [...known, ...rest];
};

const plural = (count, one, few, many) => {
    const n = Math.abs(Number(count)) % 100;
    const last = n % 10;
    if (n > 10 && n < 20) return many;
    if (last === 1) return one;
    if (last >= 2 && last <= 4) return few;
    return many;
};
export const pluralRequests = (count) => plural(count, 'запрос', 'запроса', 'запросов');
export const pluralReasons = (count) => plural(count, 'причина', 'причины', 'причин');

/** Строка истории в переписке: что сделали и с какой подробностью. */
export const historyLine = (message) => {
    if (!message) return null;
    if (message.direction === 'stage') return { what: message.stage_label, note: message.note || '' };
    if (message.direction === 'event') return { what: message.event_label, note: message.note || '' };
    return null;
};

/** Варианты фильтра «Исполнитель»: «Мои», «Не приняты», дальше люди по имени. */
export const assigneeOptions = (people = [], { mine = true } = {}) => [
    { value: '', label: 'Все исполнители' },
    ...(mine ? [{ value: ASSIGNEE_ME, label: 'Мои' }] : []),
    { value: ASSIGNEE_NONE, label: 'Не приняты' },
    ...(people || []).map((item) => ({ value: String(item.id), label: item.name })),
];

/** Выбранные в закрытом селекторе — именами в порядке списка: «А, Б, В и ещё 2» (правило
 *  портала для выбора нескольких: не «Выбрано: N»). names — {value: имя}. */
export const pickedNames = (values, options, names = {}, limit = 3) => {
    const picked = new Set((values || []).map(String));
    const ordered = (options || []).filter((item) => picked.has(String(item.value)))
        .map((item) => names[String(item.value)] || item.label);
    if (!ordered.length) return '';
    const shown = ordered.slice(0, limit).join(', ');
    return ordered.length > limit ? `${shown} и ещё ${ordered.length - limit}` : shown;
};

/** Значение поля типа для глаз: дата — «14.12.2026», остальное как есть. */
export const fieldValueText = (field) => {
    const value = String(field?.value ?? '');
    if (field?.kind === 'date' && /^\d{4}-\d{2}-\d{2}$/.test(value)) {
        const [year, month, day] = value.split('-');
        return `${day}.${month}.${year}`;
    }
    return value;
};

/** С чего начинается окно запроса из карточки звонка (владелец, 17.12.2026: «запросы в L2 сразу
 *  составлялись там же и отправлялись»): отдел по умолчанию из настроек уже выбран, если он есть
 *  среди предлагаемых, а «Что нужно» — комментарий карточки (его можно поправить). */
/** Отдел и тип запроса по причине карточки (владелец, 17.12.2026: «сделай выбор категорий более
 *  удобным»). В дереве причин отдел и тип уже названы: «Запрос → L2 (ООЗ) → Финансовые запросы →
 *  Разморозка баланса». Руководитель привязывает к веткам отдел («L2 (ООЗ)») и тип («Финансовые
 *  запросы») — в «Настройках», полем «Ветки причин». Отсюда — от выбранной причины вверх по
 *  дереву: первая привязанная ветка решает; на одной ветке тип сильнее отдела (тип и есть отдел).
 *  Причины перебираются по порядку карточки. Нашлось — {destinationId, typeId, categoryId, title},
 *  нет — null. Скрытые отделы и типы не подставляются. */
export const requestRoute = (topics, categories, destinations) => {
    const parents = new Map();
    const titles = new Map();
    const walk = (nodes, parent) => (nodes || []).forEach((node) => {
        const id = Number(node.id);
        parents.set(id, parent);
        titles.set(id, node.title || '');
        walk(node.children, id);
    });
    walk(categories, null);
    const active = requestDestinations(destinations);
    const linked = (item, node) => (item?.category_ids || []).some((id) => Number(id) === node);
    for (const topic of topics || []) {
        let node = Number(topic?.subcategory_id ?? topic?.category_id);
        const seen = new Set();
        while (Number.isInteger(node) && node > 0 && !seen.has(node)) {
            seen.add(node);
            for (const destination of active) {
                const type = destinationTypes(destination).find((item) => linked(item, node));
                if (type) return { destinationId: destination.id, typeId: type.id, categoryId: node, title: titles.get(node) || '' };
            }
            const destination = active.find((item) => linked(item, node));
            if (destination) return { destinationId: destination.id, typeId: null, categoryId: node, title: titles.get(node) || '' };
            node = parents.get(node);
        }
    }
    return null;
};

/** С чего окно запроса начинает. Отдел и тип — по причине карточки (requestRoute), иначе — отдел
 *  по умолчанию из настроек. «Что нужно» — комментарий карточки. routedBy — ветка причин, по
 *  которой подставлено: окно так и пишет, чтобы оператор видел, откуда выбор. */
export const composerStart = ({ destinations = [], defaultDestinationId = null, comment = '', topics = [],
    categories = [] } = {}) => {
    const text = String(comment || '').trim();
    const route = requestRoute(topics, categories, destinations);
    if (route) return { destinationId: route.destinationId, typeId: route.typeId, text, routedBy: route.title };
    const destination = requestDestinations(destinations).find((item) => item.id === defaultDestinationId) || null;
    return { destinationId: destination ? destination.id : null, typeId: null, text, routedBy: '' };
};

/** Подпись кнопки запроса в карточке: отдел — если его подставит причина («Запрос в Фин. отдел»),
 *  иначе «Создать запрос». Владелец, 17.12.2026, о прежней «Запрос в L2» по отделу из настроек:
 *  «есть запросы только в л2?» — кнопка не должна называть один отдел, когда отделов несколько. */
export const composerButtonLabel = (destinations, route = null, reasons = 1) => {
    if (Number(reasons) > 1) return `Создать запросы: ${reasons}`;
    const destination = route ? requestDestinations(destinations).find((item) => item.id === route.destinationId) : null;
    return destination ? `Запрос в ${destination.title}` : 'Создать запрос';
};

/** «Есть новое» для смотрящего: сервер присылает fresh (автору — ответ или статус, получателю —
 *  его уведомление). Старый сервер без fresh — по счётчику автора, но только у своего запроса:
 *  видны все запросы отдела, и чужой счётчик точку не зажигает. */
export const isFreshFor = (request, userId) => {
    if (typeof request?.fresh === 'boolean') return request.fresh;
    return Number(request?.unread) > 0 && Number(request?.created_by) === Number(userId);
};
