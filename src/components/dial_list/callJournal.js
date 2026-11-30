/* Журнал звонков Тез КЦ (задача #469, п. 2) — чистые помощники: какие параметры уходят серверу, как показать звонок
 * (вид, длительность, подпись), как разбить ленту по дням. Без React и без DOM — их читают тесты через node
 * (tests/dial_list_call_journal.test.mjs). Сам экран — TezCallJournal.jsx: сайт (вкладка «Звонки» раздела у Тез КЦ)
 * и страница tez_calls.html во вкладке «Журнал звонков» iCORE Phone.
 */

export const PAGE = 50;

/* Вид ленты одним переключателем: «Пропущенные» — звонки без разговора любого направления (у входящего — не взяли
   трубку, у исходящего — не дозвонились). */
export const VIEW_OPTIONS = [
    { value: '', label: 'Все' },
    { value: 'in', label: 'Входящие' },
    { value: 'out', label: 'Исходящие' },
    { value: 'missed', label: 'Без ответа' },
];

export const viewParams = (view) => {
    if (view === 'in' || view === 'out') return { direction: view };
    if (view === 'missed') return { status: 'missed' };
    return {};
};

/** Запрос страницы: только заданные фильтры; operators=1 — заодно список операторов для фильтра (первая страница). */
export const buildQuery = ({ q = '', view = '', operator = '', from = '', to = '', limit = PAGE, offset = 0,
    withOperators = false } = {}) => {
    const params = new URLSearchParams();
    const text = String(q || '').trim();
    if (text) params.set('q', text);
    Object.entries(viewParams(view)).forEach(([key, value]) => params.set(key, value));
    if (operator) params.set('operator', operator);
    if (from) params.set('date_from', from);
    if (to) params.set('date_to', to);
    params.set('limit', String(limit));
    if (offset) params.set('offset', String(offset));
    if (withOperators) params.set('operators', '1');
    return params;
};

const pad2 = (n) => String(n).padStart(2, '0');

/** 83 → «1:23», 3725 → «1:02:05»; 0 — ''. */
export const fmtDuration = (sec) => {
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    if (!s) return '';
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    return h ? `${h}:${pad2(m)}:${pad2(s % 60)}` : `${m}:${pad2(s % 60)}`;
};

/* Вид звонка — значок и цвет: in / out — разговор, missed — входящий без ответа, no-answer — исходящий без ответа. */
export const callKind = (item) => {
    if (item?.answered) return item.direction === 'in' ? 'in' : 'out';
    return item?.direction === 'in' ? 'missed' : 'no-answer';
};

export const KIND_TEXT = {
    in: 'Входящий',
    out: 'Исходящий',
    missed: 'Пропущенный',
    'no-answer': 'Не дозвонились',
};

/** Вторая строка звонка: «Ашимова Айгерим · 14:05 · 1:23» — у разговора длительность, без ответа — вид звонка. */
export const callLine = (item, clock) => {
    const parts = [];
    if (item?.operator) parts.push(item.operator);
    if (clock) parts.push(clock);
    parts.push(item?.answered ? fmtDuration(item.billsec) || '0:00' : KIND_TEXT[callKind(item)]);
    return parts.join(' · ');
};

const toDate = (iso) => {
    if (!iso) return null;
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? null : d;
};

export const fmtClock = (iso) => {
    const d = toDate(iso);
    return d ? `${pad2(d.getHours())}:${pad2(d.getMinutes())}` : '';
};

const MONTHS_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября',
    'ноября', 'декабря'];

const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

/** Заголовок дня ленты: «Сегодня», «Вчера», «28 ноября», у прошлого года — «28 ноября 2025». */
export const fmtDay = (iso, now = new Date()) => {
    const d = toDate(iso);
    if (!d) return 'Без даты';
    const ago = Math.round((startOfDay(now) - startOfDay(d)) / 86400000);
    if (ago === 0) return 'Сегодня';
    if (ago === 1) return 'Вчера';
    const year = d.getFullYear() !== now.getFullYear() ? ` ${d.getFullYear()}` : '';
    return `${d.getDate()} ${MONTHS_GEN[d.getMonth()]}${year}`;
};

/** Лента по дням в порядке звонков: [{key, title, items}]. */
export const groupByDay = (items, now = new Date()) => {
    const groups = [];
    (Array.isArray(items) ? items : []).forEach((item) => {
        const d = toDate(item?.at);
        const key = d ? `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}` : '';
        const last = groups[groups.length - 1];
        if (last && last.key === key) last.items.push(item);
        else groups.push({ key, title: fmtDay(item?.at, now), items: [item] });
    });
    return groups;
};

/** Цифры номера для буфера: «+7 701 234 56 78» → «77012345678»; хвост с точками — '' (копировать нечего). */
export const copyableDigits = (phone) => {
    const text = String(phone || '');
    if (!text || text.includes('•')) return '';
    return text.replace(/\D/g, '');
};

const plural = (n, one, few, many) => {
    const a = Math.abs(n) % 100;
    const b = a % 10;
    if (a > 10 && a < 20) return many;
    if (b === 1) return one;
    if (b >= 2 && b <= 4) return few;
    return many;
};

/** «Найдено 1 234 звонка» / «Звонков нет». */
export const totalText = (total) => {
    const n = Math.max(0, Number(total) || 0);
    if (!n) return 'Звонков нет';
    return `${n.toLocaleString('ru-RU')} ${plural(n, 'звонок', 'звонка', 'звонков')}`;
};

/** Отказ сервера — замок QR телефона Тез (dial_list/routes._operator_data: 403, error_kind 'qr_locked'). */
export const isQrLocked = (status, body) => Number(status) === 403 && body?.error_kind === 'qr_locked';
