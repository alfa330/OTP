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
export const reasonFilterOptions = (categories) => {
    const named = reasonAudiences(categories).length > 1;
    return AUDIENCES.flatMap(({ value, label }) => (
        flattenReasons(reasonsOfAudience(categories, value))
            .map((item) => ({ id: item.id, label: named ? `${label} · ${item.label}` : item.label }))
    ));
};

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

// ─── Аккаунт ─────────────────────────────────────────────────────────────────

/** Подпись аккаунта одной строкой: «Иванов Иван · ID 12345» или «ID 12345», пока имени нет. */
export const accountTitle = (account) => {
    if (!account) return '';
    const name = String(account.full_name || '').trim();
    return name ? `${name} · ID ${account.tez_id}` : `ID ${account.tez_id}`;
};

/** Похоже ли вставленное на ссылку из админки Тез — чтобы подсказать раньше сервера.
 *  Окончательно ссылку разбирает сервер (client_cards/rules.py: parse_account_link). */
export const looksLikeAccountLink = (text) => (
    /^(https?:\/\/)?admin\.tezapp\.org\/admin\/(drivers|clients)\/\d{1,12}([/?#].*)?$/i.test(String(text || '').trim())
);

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
 *  список строками) — без чисел: count = null. */
export const stageFilters = (stages, counts = null) => {
    const list = Array.isArray(stages) ? stages : [];
    const known = Boolean(counts) && typeof counts === 'object';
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
   (DESTINATION_NONE — запрос только в портале), from/to — день создания включительно. */
export const DESTINATION_NONE = 'none';
export const EMPTY_REQUEST_FILTERS = Object.freeze({
    from: '', to: '', authorId: '', categoryId: '', kind: '', destinationId: '',
});
export const KIND_FILTERS = [
    { value: '', label: 'Все аккаунты' },
    { value: 'driver', label: 'Водители' },
    { value: 'client', label: 'Клиенты' },
    { value: 'none', label: 'Без аккаунта' },
];

/** Параметры запроса списка: только заданное, пустое серверу не уходит. */
export const requestListParams = ({ departmentId = null, stage = STAGE_ALL, search = '', sort = '', filters = null } = {}) => {
    const params = { ...stageParams(stage) };
    if (departmentId) params.department_id = departmentId;
    if (search) params.q = search;
    if (sort) params.sort = sort;
    const picked = { ...EMPTY_REQUEST_FILTERS, ...(filters || {}) };
    if (picked.from) params.from = picked.from;
    if (picked.to) params.to = picked.to;
    if (picked.authorId) params.author_id = picked.authorId;
    if (picked.categoryId) params.category_id = picked.categoryId;
    if (picked.kind) params.kind = picked.kind;
    if (picked.destinationId) params.destination_id = picked.destinationId;
    return params;
};

/** Сколько фильтров выбрано (статус, поиск и порядок — не в счёт): есть ли что сбрасывать. */
export const activeFilterCount = (filters) => {
    const picked = { ...EMPTY_REQUEST_FILTERS, ...(filters || {}) };
    return [picked.from || picked.to, picked.authorId, picked.categoryId, picked.kind, picked.destinationId]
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
    if (account) {
        return {
            title: account.full_name || `ID ${account.tez_id}`,
            sub: [account.kind_label, account.full_name ? `ID ${account.tez_id}` : '', request.phone_text]
                .filter(Boolean).join(' · '),
        };
    }
    return { title: request?.phone_text || '—', sub: 'Без аккаунта' };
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
