/* Фон учебной CRM: чужие обращения, тикеты и обращения в Яндекс.
 *
 * Владелец, 30.11.2026, со снимками рабочей CRM: «скопировать точь в точь».
 * В рабочей CRM у списка «Обращения» почти два миллиона строк, у «Тикетов» —
 * больше полумиллиона, у «Обращений в Яндекс» — семнадцать тысяч, и всё время
 * появляются новые. Учебный список из трёх строк узнаётся сразу и учит
 * неправде: что найти своё обращение легко и без поиска. Поэтому фон — живой:
 * строки идут каждые полминуты-полторы назад от «сейчас», у списка полное
 * число записей и постраничный переход, как в CRM.
 *
 * ВСЁ ВЫМЫШЛЕНО. ФИО операторов собраны из частей, телефоны — учебного
 * диапазона 555, номера В/У — случайные, тексты обращений в Яндекс — по
 * образцу типовых формулировок без имён. Репозиторий публичный.
 *
 * ДЕТЕРМИНИРОВАННО от дня и номера страницы: перерисовка не меняет список,
 * а завтра он другой. Чистый модуль без React — его гоняют тесты обычным node.
 */

import { categoryChildren, PARK_CITIES } from './crmCatalog.js';

const DAY = 24 * 3600 * 1000;
/* День, к которому привязаны счётчики: 30.11.2026 — день снимков владельца
   (обращения ~1 841 128, тикеты ~548 212, в Яндекс ~19 631). Дальше — по
   суточному приросту рабочей CRM. */
const ANCHOR_MS = new Date(2026, 10, 30).getTime();
const PER_DAY = { request: 1400, ticket: 350, ya: 120 };
const BASE = {
    requestId: 1841100, requestTotal: 1798800,
    ticketId: 548200, ticketTotal: 542400,
    yaId: 19620, yaTotal: 17350,
};

const two = (value) => String(value).padStart(2, '0');

/** Генератор псевдослучайных чисел (mulberry32): одно зерно — одна последовательность. */
export const rng = (seed) => {
    let a = (seed >>> 0) || 1;
    return () => {
        a = (a + 0x6D2B79F5) >>> 0;
        let t = a;
        t = Math.imul(t ^ (t >>> 15), t | 1);
        t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
};

const hashText = (text) => {
    let h = 2166136261;
    for (const ch of String(text)) h = Math.imul(h ^ ch.charCodeAt(0), 16777619) >>> 0;
    return h;
};

const pick = (random, list) => list[Math.floor(random() * list.length) % list.length];

/** Сколько суток прошло от дня снимков; до него — меньше нуля (история дел
    уходит на недели назад, и номера там меньше сегодняшних). */
export const dayIndex = (nowMs) => Math.floor(((nowMs || ANCHOR_MS) - ANCHOR_MS) / DAY);

const startOfDay = (ms) => {
    const at = new Date(ms);
    return new Date(at.getFullYear(), at.getMonth(), at.getDate()).getTime();
};

/* Сколько записей набежало с начала суток: днём CRM пишет ~1 обращение в
   минуту, ночью — реже. Грубо, но номера растут с часами смены. */
const minutesToday = (nowMs) => Math.floor(((nowMs || ANCHOR_MS) - startOfDay(nowMs || ANCHOR_MS)) / 60000);

/** Счётчики CRM «сейчас»: верхний номер и полное число записей. */
export const crmCounters = (nowMs) => {
    const days = dayIndex(nowMs);
    const today = minutesToday(nowMs);
    return {
        requestId: BASE.requestId + days * PER_DAY.request + Math.floor(today * 0.95),
        requestTotal: BASE.requestTotal + days * PER_DAY.request + Math.floor(today * 0.94),
        ticketId: BASE.ticketId + days * PER_DAY.ticket + Math.floor(today * 0.24),
        ticketTotal: BASE.ticketTotal + days * PER_DAY.ticket + Math.floor(today * 0.24),
        yaId: BASE.yaId + days * PER_DAY.ya + Math.floor(today * 0.08),
        yaTotal: BASE.yaTotal + days * PER_DAY.ya + Math.floor(today * 0.08),
    };
};

/* ── Люди ─────────────────────────────────────────────────────────────────
   Операторы линии — вымышленные сочетания имени и фамилии. Как в живой CRM,
   у части учёток записано одно имя. */
export const OPERATORS = [
    'Жуматова Айгерим', 'Ахметова Динара', 'Сапаров Нурсултан', 'Касымова Алия', 'Ермеков Данияр',
    'Бекова Мадина', 'Тлеуова Жанна', 'Нургалиева Асель', 'Исаев Руслан', 'Каримова Камила',
    'Омаров Ерасыл', 'Рахметова Аружан', 'Сейткали Дана', 'Мухтарова Сабина', 'Байжанова Гульнара',
    'Абилов Тимур', 'Кенесова Айдана', 'Жаксыбеков Алихан', 'Утегенова Томирис', 'Серикбаев Арман',
    'Дильназ', 'Ержигит', 'Нурай', 'Бахтияр',
];
/* Исполнители тикетов — модераторы обращений и отдел обработки запросов. */
export const EXECUTORS = [
    'Ибраева Салтанат', 'Кожахметов Ильяс', 'Сулейменова Айжан', 'Тажибаев Мирас', 'Аманжолова Карина',
    'Досжанов Бекжан', 'Есенова Индира', 'Мусабеков Олжас',
];

/* Частые категории формы обращения: номер конечной категории и вес. Номера —
   из справочника CRM (crmCatalog.js), веса — на глаз по снимку списка смены:
   консультаций по заказу больше всего. */
const REQUEST_LEAVES = [
    [24, 30], [21, 6], [23, 6], [26, 5], [32, 5], [155, 3], [73, 7], [61, 4], [60, 6], [69, 5],
    [193, 3], [103, 3], [214, 2], [189, 2], [226, 4], [305, 2], [321, 3],
];
const SOURCES = [['Звонок', 56], ['Whatsapp', 36], ['Телеграм', 5], ['Электронная почта', 3]];
/* Категории, по которым в фоне уходят тикеты: самые частые конечные с тикетом. */
const TICKET_LEAVES = [[73, 26], [61, 10], [60, 12], [69, 8], [214, 6], [189, 5], [97, 5], [193, 4], [103, 4],
    [321, 6], [305, 4], [331, 3]];
const PHONE_CODES = ['700', '701', '702', '705', '707', '708', '747', '771', '775', '776', '777', '778'];

const weighted = (random, list) => {
    const total = list.reduce((sum, [, weight]) => sum + weight, 0);
    let roll = random() * total;
    for (const [value, weight] of list) {
        roll -= weight;
        if (roll < 0) return value;
    }
    return list[list.length - 1][0];
};

/* Номер конечной категории → путь от корня. Справочник строится один раз. */
const PATHS = new Map();
const collect = (id, path) => {
    for (const node of categoryChildren(id)) {
        const next = [...path, node];
        if (categoryChildren(node.id).length) collect(node.id, next);
        else PATHS.set(node.id, next);
    }
};
collect(0, []);
export const leafPath = (id) => PATHS.get(id) || [];

/** «Консультация - Консультация по Выполнению заказа» — как в списке CRM. */
export const leafLabel = (id) => {
    const path = leafPath(id);
    const leaf = path[path.length - 1];
    const parent = path[path.length - 2];
    return leaf ? `${parent ? `${parent.title} - ` : ''}${leaf.title}` : '';
};

const PARK_NAMES = Object.keys(PARK_CITIES);
/* Учебный номер: «7 7xx 555 xx xx». Последние четыре — от 2000: ниже лежат
   номера учебных водителей курса и аккаунтов звонков. */
const phoneOf = (random) => `7${pick(random, PHONE_CODES)}555${2000 + Math.floor(random() * 8000)}`;
const licenseOf = (random) => `${pick(random, ['AN', 'AB', 'AC', 'AE', 'KZ'])}${100000 + Math.floor(random() * 900000)}`;

export const isoLocal = (ms) => {
    const at = new Date(ms);
    return `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())} `
        + `${two(at.getHours())}:${two(at.getMinutes())}:${two(at.getSeconds())}`;
};

export const crmDate = (ms) => {
    const at = new Date(ms);
    return `${two(at.getDate())}.${two(at.getMonth() + 1)}.${at.getFullYear()} ${two(at.getHours())}:${two(at.getMinutes())}`;
};

/* Каждое TICKET_EVERY-е обращение фона формирует тикет: тикет фона и есть
   это обращение (те же номер, телефон, В/У, категория и время), поэтому
   «Номер тикета» в «Обращениях» и «Номер обращения» в «Тикетах» сходятся.
   В рабочей CRM тикетов примерно втрое меньше, чем обращений. */
export const TICKET_EVERY = 4;
const NO_TICKET_LEAVES = REQUEST_LEAVES.filter(([id]) => !leafPath(id).slice(-1)[0]?.ticket);

/* Одна строка фона «Обращений»: номер в общей нумерации CRM, оператор,
   источник, номер, «В/У» — как его на самом деле заполняют (в чатах туда
   ставят номер, на звонках — точку или пусто), парк, город, категория. */
const requestRow = (nowMs, position, top) => {
    const random = rng(hashText(`lr:${dayIndex(nowMs)}:${position}`));
    const at = nowMs - position * 47000 - Math.floor(random() * 30000);
    const source = weighted(random, SOURCES);
    const phone = phoneOf(random);
    const withTicket = position % TICKET_EVERY === 0;
    const leafId = weighted(random, withTicket ? TICKET_LEAVES : NO_TICKET_LEAVES);
    const license = source === 'Whatsapp' ? phone
        : weighted(random, [['', 30], ['.', 12], ['\\', 10], ['0', 6], [licenseOf(random), 42]]);
    const park = pick(random, PARK_NAMES);
    const cities = PARK_CITIES[park] || ['Алматы'];
    const city = cities.includes('Алматы') && random() < 0.6 ? 'Алматы' : pick(random, cities);
    return {
        id: top.requestId - position,
        at: isoLocal(at),
        atMs: at,
        leafId,
        operator: pick(random, OPERATORS),
        source,
        phone,
        license,
        park,
        city,
        category: leafLabel(leafId),
        promotion: '',
        ticket: withTicket ? top.ticketId - position / TICKET_EVERY : null,
        fields: [['Звонок/Чат', source], ['Номер телефона', phone], ['Номер В/У', license], ['Таксопарк', park],
            ['Город', city], ['Категория', leafPath(leafId).map((node) => node.title).join(' › ')]]
            .filter(([, value]) => value),
        background: true,
    };
};

/** Фон «Обращений» для страницы page (с 1): perPage строк сверху вниз. */
export const requestFeed = (nowMs, page = 1, perPage = 10, skip = 0) => {
    const top = crmCounters(nowMs);
    const start = Math.max(0, (page - 1) * perPage - skip);
    return Array.from({ length: perPage }, (_, index) => requestRow(nowMs, start + index, top));
};

/** Обращение фона по номеру (страница «Обращение» из ссылки в «Тикетах»). */
export const requestById = (nowMs, id) => {
    const top = crmCounters(nowMs);
    const position = top.requestId - Number(id);
    return Number.isInteger(position) && position >= 0 ? requestRow(nowMs, position, top) : null;
};

/* ── Тикеты ───────────────────────────────────────────────────────────────
   Статусы — как в рабочей CRM (снято 30.11.2026, list-tickets): номер, код,
   название. Код 4 и 6 в CRM не используется. */
export const TICKET_STATUSES = [
    { id: 1, title: 'Новый', code: 'new' },
    { id: 2, title: 'В работе', code: 'in_progress' },
    { id: 3, title: 'Ожидает предоставление ответа', code: 'waiting_response' },
    { id: 5, title: 'Закрыт', code: 'closed' },
    { id: 7, title: 'Отложен', code: 'postponed' },
    { id: 8, title: 'Модерация', code: 'moderation' },
];
export const ticketStatus = (code) => TICKET_STATUSES.find((item) => item.code === code) || TICKET_STATUSES[0];

/* Итог при закрытии тикета — те же пункты, что в окне «Тикет N». */
export const TICKET_RESOLUTIONS = [
    ['feedback_outcome', 'ОС — исход'],
    ['driver_called_back', 'Водитель перезвонил сам'],
    ['duplicate', 'Дубль'],
    ['wrong_ticket', 'Ошибочный тикет'],
];

/* Какие кнопки CRM даёт у тикета в списке — по статусу (на снимке: новый —
   «Взять в работу», в работе — «Обработан», ответ готов — «Модерация» и
   «Закрыть»). «transfer» и «note» — у всех, они живут на странице тикета. */
export const ticketActions = (code) => {
    if (code === 'new') return ['take_on', 'transfer', 'note'];
    if (code === 'in_progress') return ['process', 'transfer', 'note'];
    if (code === 'waiting_response') return ['moderate', 'close', 'transfer', 'note'];
    if (code === 'moderation') return ['return_back', 'close', 'note'];
    if (code === 'closed') return ['restore'];
    return ['transfer', 'note'];
};

/* Строка фона «Тикетов» — тикет k-го обращения фона с тикетом. Вид — как
   у API CRM (id, request, type, status, user, operator, actions…), чтобы
   страница рисовала свои и чужие тикеты одним кодом. */
const ticketRow = (nowMs, k, top) => {
    const request = requestRow(nowMs, k * TICKET_EVERY, top);
    const random = rng(hashText(`lt:${dayIndex(nowMs)}:${k}`));
    const path = leafPath(request.leafId);
    const roll = random();
    const code = k < 3 ? 'new'
        : roll < 0.7 ? 'new' : roll < 0.82 ? 'in_progress' : roll < 0.94 ? 'waiting_response' : 'closed';
    const created = request.atMs;
    const updated = code === 'new' ? created : created + Math.floor(random() * 600000);
    return {
        id: request.ticket,
        request_id: request.id,
        type_id: request.leafId,
        type: { id: request.leafId, title: path[path.length - 1]?.title || '', parent: path[path.length - 2] ? { title: path[path.length - 2].title } : null },
        status: ticketStatus(code),
        created_at: created,
        updated_at: Math.min(updated, nowMs),
        request: { phone: request.phone, driver_license: request.license },
        user: code === 'new' ? null : { full_name: pick(random, EXECUTORS) },
        operator: code === 'closed' ? { full_name: pick(random, EXECUTORS) } : null,
        solution_time: code === 'closed' ? 60 + Math.floor(random() * 900) : 0,
        sla_due_at: null,
        sla_overdue: false,
        actions: ticketActions(code),
        park: request.park,
        city: request.city,
        author: request.operator,
        notes: [],
        background: true,
    };
};

/** Тикет чужого обращения из списка «Обращения» (номер тикета в строке —
    ссылка, как в CRM): тот же тикет, что в «Тикетах». */
export const ticketFromRequestRow = (row, nowMs) => {
    const top = crmCounters(nowMs);
    const position = top.requestId - row.id;
    if (!row.ticket || position < 0 || position % TICKET_EVERY) return null;
    return ticketRow(nowMs, position / TICKET_EVERY, top);
};

/** Фон «Тикетов» для страницы page. */
export const ticketFeed = (nowMs, page = 1, perPage = 10, skip = 0) => {
    const top = crmCounters(nowMs);
    const start = Math.max(0, (page - 1) * perPage - skip);
    return Array.from({ length: perPage }, (_, index) => ticketRow(nowMs, start + index, top));
};

/* Счётчики вкладок «Тикетов» у оператора линии: очередь отдела большая
   (на снимке — 1086), своих в работе и готовых ответов нет. */
export const ticketQueueBase = (nowMs) => 1040 + (hashText(`queue:${dayIndex(nowMs)}`) % 90);

/* ── Обращения в Яндекс ───────────────────────────────────────────────────
   Формулировки — по образцу типовых обращений смены: «ДД!» (добрый день),
   без имён и номеров водителей. Тема и подтема — из справочника формы. */
const YA_TEXTS = [
    ['ДД! Прошу отвязать айди', 'Вопросы об исполнителе', 'Проблемы с Яндекс ID'],
    ['ДД! Водителю не поступают заказы, всё перезагрузил, телефон и приложение в порядке. Просим проверить', 'Вопросы об исполнителе', 'Не поступают заказы'],
    ['ДД! Клиент отменил заказ на половине пути, просим рассмотреть компенсацию водителю за проделанный путь', 'Вопрос по заказам и бонусам', 'Вопрос по оплате заказа'],
    ['ДД! Водитель прошёл фотоконтроль, но баллы приоритета не начислены. Просим проверить', 'Вопросы об исполнителе', 'Рейтинг и показатели'],
    ['Просим вернуть деньги за платное ожидание по заказу', 'Вопрос по заказам и бонусам', 'Вопрос по оплате заказа'],
    ['ДД! Клиент оплатил картой, но деньги на баланс водителя не поступили', 'Вопрос по заказам и бонусам', 'Вопрос по оплате заказа'],
    ['ДД! Заказ с опцией «Попутчик», попутчика не было, стоимость снизилась. Просим пересчитать', 'Вопросы об исполнителе', 'Ограничение доступа к сервису'],
    ['Водитель не может принять заказ: приложение зависает и заказ отменяется', 'Вопросы об исполнителе', 'Ограничение доступа к сервису'],
    ['ДД! Прошу ускорить проверку фотоконтроля, водитель ждёт больше часа', 'Вопросы о ТС', 'Фотоконтроль'],
    ['ДД! У автомобиля нет доступа к тарифу «Комфорт», хотя модель подходит', 'Вопросы о ТС', 'Отсутствует категория ТС'],
];
const YA_PARK_ROWS = [['Jana', 'Алматы'], ['iTaxi', 'Алматы'], ['iTaxi', 'Караганда'], ['iTaxi 2', 'Шымкент'],
    ['Global', 'Алматы'], ['Qazaq', 'Алматы'], ['Tenge', 'Астана'], ['Честный', 'Шымкент'], ['iTaxi (доставка)', 'Алматы'],
    ['Ноль такси', 'Алматы'], ['iTaxi', 'Уральск'], ['Global', 'Астана']];

const yaRow = (nowMs, position, top) => {
    const random = rng(hashText(`ya:${dayIndex(nowMs)}:${position}`));
    const updated = nowMs - position * 70000 - Math.floor(random() * 50000);
    const created = updated - (random() < 0.5 ? Math.floor(random() * 120000) : Math.floor(random() * 2 * DAY));
    const [text, topic, subtopic] = pick(random, YA_TEXTS);
    const [park, city] = pick(random, YA_PARK_ROWS);
    const roll = random();
    return {
        id: top.yaId - position,
        text,
        topicTitle: topic,
        subtopicTitle: subtopic,
        status: roll < 0.42 ? 'done' : roll < 0.72 ? 'in_work' : roll < 0.95 ? 'closed' : 'need_info',
        author: pick(random, OPERATORS),
        park,
        city,
        updatedMs: updated,
        createdMs: created,
        unread: random() < 0.55,
        background: true,
    };
};

/** Фон «Обращений в Яндекс» для страницы page (по 25, как в CRM). */
export const yaFeed = (nowMs, page = 1, perPage = 25, skip = 0) => {
    const top = crmCounters(nowMs);
    const start = Math.max(0, (page - 1) * perPage - skip);
    return Array.from({ length: perPage }, (_, index) => yaRow(nowMs, start + index, top));
};

/** Номера страниц, как у пагинации Laravel: 1…10, «…», две последние. */
export const laravelPages = (current, last) => {
    if (last <= 12) return Array.from({ length: last }, (_, index) => index + 1);
    const head = current <= 7 ? Array.from({ length: 10 }, (_, index) => index + 1)
        : [1, 2, null, ...Array.from({ length: 7 }, (_, index) => current - 3 + index)].filter((n) => n === null || n <= last);
    const tail = current >= last - 7 ? [] : [null, last - 1, last];
    return [...head.filter((n, index, all) => n === null || all.indexOf(n) === index), ...tail];
};

/** Пагинация Craftable (списки на Vue): « 1 2 3 4 5 6 7 » вокруг текущей. */
export const craftablePages = (current, last) => {
    const from = Math.max(1, Math.min(current - 3, last - 6));
    const to = Math.min(last, from + 6);
    return Array.from({ length: to - from + 1 }, (_, index) => from + index);
};

