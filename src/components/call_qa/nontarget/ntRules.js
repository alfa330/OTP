/* Правила вкладки «Маркетинг» — разбор нецелевых заявок Syntony (IC-365).
 *
 * Коды вердиктов и пунктов чек-листа — те же, что у сервера (call_qa/nontarget/rules.py);
 * tests/test_ai_qa_nontarget_rules.py сверяет порядок и коды буквально. Подписи приходят и с
 * сервера (/days → verdicts), но экран не ждёт их, чтобы нарисовать список.
 *
 * Цвет у вердикта — статус, а не украшение: красный «вернуть в работу», оранжевый «неверная
 * причина», жёлтый «нарушение SLA», зелёный «подтверждён», серый «нет данных». Рядом с цветом
 * всегда значок и слово — цвет один ничего не значит (и два красных статуса различаются только
 * подписью).
 */

export const VERDICT_ORDER = ['wrong_nontarget', 'no_contact', 'wrong_reason', 'sla_violation', 'confirmed', 'no_data'];

export const VERDICTS = {
    wrong_nontarget: { emoji: '🔴', label: 'Ошибочно нецелевой', short: 'Ошибочно нецелевой', tone: 'red', urgent: true },
    no_contact: { emoji: '🔴', label: 'Закрыт без контакта', short: 'Без контакта', tone: 'red', urgent: true },
    wrong_reason: { emoji: '🟠', label: 'Неверная причина', short: 'Неверная причина', tone: 'orange', urgent: false },
    sla_violation: { emoji: '🟡', label: 'Подтверждён с нарушением SLA', short: 'С нарушением SLA', tone: 'yellow', urgent: false },
    confirmed: { emoji: '🟢', label: 'Нецелевой подтверждён', short: 'Подтверждён', tone: 'green', urgent: false },
    no_data: { emoji: '⚪', label: 'Недостаточно данных', short: 'Нет данных', tone: 'gray', urgent: false },
};

export const URGENT_VERDICTS = VERDICT_ORDER.filter((code) => VERDICTS[code].urgent);

// Тон → классы. Заливка точки/сегмента, бейдж и текст числа.
export const TONE = {
    red: { dot: 'bg-rose-500', badge: 'bg-rose-50 text-rose-700 ring-1 ring-rose-100', text: 'text-rose-600' },
    orange: { dot: 'bg-orange-400', badge: 'bg-orange-50 text-orange-700 ring-1 ring-orange-100', text: 'text-orange-600' },
    yellow: { dot: 'bg-amber-400', badge: 'bg-amber-50 text-amber-700 ring-1 ring-amber-100', text: 'text-amber-600' },
    green: { dot: 'bg-emerald-500', badge: 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-100', text: 'text-emerald-600' },
    gray: { dot: 'bg-slate-300', badge: 'bg-slate-100 text-slate-600', text: 'text-slate-500' },
};

export const verdictInfo = (code) => VERDICTS[code] || null;
export const toneOf = (code) => TONE[VERDICTS[code]?.tone] || TONE.gray;

/* Сегменты полосы дня и графика недели: оба красных — одним «Вернуть в работу» (по цвету их
   всё равно не различить), остальные — как есть. Порядок — приоритет, слева направо. */
export const BAR_GROUPS = [
    { key: 'red', codes: ['wrong_nontarget', 'no_contact'], label: 'Вернуть в работу', emoji: '🔴', tone: 'red' },
    { key: 'orange', codes: ['wrong_reason'], label: 'Неверная причина', emoji: '🟠', tone: 'orange' },
    { key: 'yellow', codes: ['sla_violation'], label: 'С нарушением SLA', emoji: '🟡', tone: 'yellow' },
    { key: 'green', codes: ['confirmed'], label: 'Подтверждён', emoji: '🟢', tone: 'green' },
    { key: 'gray', codes: ['no_data'], label: 'Нет данных', emoji: '⚪', tone: 'gray' },
];

export const barSegments = (verdicts = {}) => BAR_GROUPS
    .map((group) => ({ ...group, count: group.codes.reduce((sum, code) => sum + (Number(verdicts[code]) || 0), 0) }));

export const redCount = (verdicts = {}) => URGENT_VERDICTS.reduce((sum, code) => sum + (Number(verdicts[code]) || 0), 0);

export const CRITERIA_STATUS = {
    met: { label: 'Выполнен', tone: 'green' },
    violated: { label: 'Нарушен', tone: 'red' },
    na: { label: 'Не применимо', tone: 'gray' },
    no_data: { label: 'Нет данных', tone: 'gray' },
};

export const CRITERIA_CODES = ['first_touch', 'attempts', 'profession', 'reason_confirmed', 'alternative',
    'no_extra_questions', 'documents', 'reason_match', 'communication', 'promotions'];

export const REACTIONS = {
    returned: { label: 'Вернули в работу', emoji: '✅' },
    disputed: { label: 'Оспорили', emoji: '⚖️' },
};

export const REACTION_VIA = { telegram: 'в Telegram', portal: 'в iCORE', syntony: 'заявка снова в работе в Syntony' };

export const CHANNEL_LABELS = {
    phone: 'Звонок', web_form: 'Форма сайта', lead_ads: 'Лид-форма', mcp: 'WhatsApp',
    yandex_garage: 'Яндекс Гараж', olx: 'OLX', ui: 'Вручную', cron: 'Рассылка',
};

export const PHONE_SOURCES = {
    api: 'из Syntony', chat: 'по переписке Syntony', call: 'по звонку, которым заведена заявка',
    manager_call: 'по звонку ответственного',
};

/* «13.12 10:42» из ISO без пояса (стенные часы Алматы, как отдаёт сервер). */
export const fmtDateTime = (iso) => {
    const text = String(iso || '');
    if (text.length < 16) return '';
    return `${text.slice(8, 10)}.${text.slice(5, 7)} ${text.slice(11, 16)}`;
};

export const fmtTime = (iso) => {
    const text = String(iso || '');
    return text.length >= 16 ? text.slice(11, 16) : '';
};

export const fmtDuration = (seconds) => {
    const value = Math.max(0, Math.round(Number(seconds) || 0));
    if (value < 60) return `${value} с`;
    const minutes = Math.floor(value / 60);
    const rest = value % 60;
    return rest ? `${minutes} мин ${rest} с` : `${minutes} мин`;
};

export const fmtMinutes = (value) => {
    if (value == null || Number.isNaN(Number(value))) return '—';
    const minutes = Math.round(Number(value));
    if (minutes < 60) return `${minutes} мин`;
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    if (hours < 48) return rest ? `${hours} ч ${rest} мин` : `${hours} ч`;
    return `${Math.floor(hours / 24)} дн`;
};

/* Таймкод реплики звонка: мм:сс. */
export const fmtClock = (ms) => {
    if (ms == null) return '';
    const seconds = Math.floor(Number(ms) / 1000);
    return `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;
};

export const pct = (value) => (value == null ? '—' : `${Math.round(value * 100)}%`);

/* «Нецелевой: Нет авто» → «Нет авто» — в тесных местах группа причины лишняя. */
export const reasonShort = (reason) => {
    const text = String(reason || '');
    const at = text.indexOf(': ');
    return at > 0 ? text.slice(at + 2) : text;
};

const pad = (n) => String(n).padStart(2, '0');
export const isoDay = (date) => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;

export const addDays = (day, delta) => {
    const [y, m, d] = String(day).split('-').map(Number);
    return isoDay(new Date(y, m - 1, d + delta));
};

/* Неделя с понедельника по воскресенье, в которую попадает день. */
export const weekOf = (day) => {
    const [y, m, d] = String(day).split('-').map(Number);
    const date = new Date(y, m - 1, d);
    const shift = (date.getDay() + 6) % 7;
    const monday = isoDay(new Date(y, m - 1, d - shift));
    return { from: monday, to: addDays(monday, 6) };
};

const MONTHS_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября',
    'октября', 'ноября', 'декабря'];

export const weekTitle = ({ from, to }) => {
    const [, fm, fd] = String(from).split('-').map(Number);
    const [, tm, td] = String(to).split('-').map(Number);
    return fm === tm ? `${fd}–${td} ${MONTHS_GEN[tm - 1]}` : `${fd} ${MONTHS_GEN[fm - 1]} – ${td} ${MONTHS_GEN[tm - 1]}`;
};

/* Фильтр списка дня по вердикту: 'all' | 'red' | код вердикта | 'pending'. */
export const matchesFilter = (row, filter) => {
    if (!filter || filter === 'all') return true;
    if (filter === 'red') return URGENT_VERDICTS.includes(row.verdict);
    if (filter === 'pending') return row.state !== 'done';
    return row.verdict === filter;
};

/* Реакция ОП на 🔴 просрочена: прошёл час «реагировать до» дня отбивки, а реакции нет. */
export const reactionOverdue = (row, reportDay, reactUntil = '14:00', now = new Date()) => {
    if (!URGENT_VERDICTS.includes(row?.verdict) || row?.reaction) return false;
    const [hh, mm] = String(reactUntil || '14:00').split(':').map(Number);
    const [y, m, d] = String(reportDay || '').split('-').map(Number);
    if (!y) return false;
    const deadline = new Date(y, m - 1, d + 1, hh || 14, mm || 0);
    return now > deadline;
};
