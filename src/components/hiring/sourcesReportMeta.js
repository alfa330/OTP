/*
 * «Отчёты → Источники» (просьба HR 10.12.2026: эффективность источников кандидатов): чистая логика экрана — без React и
 * без запросов, её проверяет node --test (tests/hiring_sources_report.test.mjs). Цифры считает сервер
 * (hiring/source_report.py); здесь — период (день, неделя, месяц или свои даты), его подпись, запрос, столбцы и ключи
 * цифр для списка карточек.
 */

/* Сервер с этим отчётом говорит о нём отметкой в мете раздела: без неё вида «Источники» нет. */
export const sourcesViewReady = (boot) => Boolean(boot?.meta?.reports_sources);

export const PERIOD_MODES = [
    { value: 'day', label: 'День' },
    { value: 'week', label: 'Неделя' },
    { value: 'month', label: 'Месяц' },
    { value: 'period', label: 'Период' },
];
const MODE_CODES = PERIOD_MODES.map((item) => item.value);
export const DEFAULT_MODE = 'month';
export const pickMode = (value) => (MODE_CODES.includes(value) ? value : DEFAULT_MODE);

const MONTHS_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];
const MONTHS_NOM = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];
const WEEKDAYS = ['вс', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'];

/* Даты — строками «ГГГГ-ММ-ДД» и арифметикой в UTC: пояс браузера и переход на летнее время даты не сдвигают. */
const toUtc = (iso) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
    return match ? new Date(Date.UTC(+match[1], +match[2] - 1, +match[3])) : null;
};
const toIso = (date) => `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, '0')}-${String(date.getUTCDate()).padStart(2, '0')}`;
const plusDays = (iso, days) => {
    const date = toUtc(iso);
    if (!date) return '';
    date.setUTCDate(date.getUTCDate() + days);
    return toIso(date);
};

/** Дни периода { from, to } по якорному дню: день — он сам, неделя — с понедельника по воскресенье, месяц — с 1-го по
 *  последнее число. */
export const periodRange = (mode, anchor) => {
    const date = toUtc(anchor);
    if (!date) return { from: '', to: '' };
    if (mode === 'week') {
        const shift = (date.getUTCDay() + 6) % 7;
        const from = plusDays(anchor, -shift);
        return { from, to: plusDays(from, 6) };
    }
    if (mode === 'month') {
        const first = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), 1));
        const last = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 0));
        return { from: toIso(first), to: toIso(last) };
    }
    return { from: toIso(date), to: toIso(date) };
};

/** Якорь соседнего периода: день, неделя или месяц назад (delta −1) или вперёд (+1). Месяц — с 1-го числа: из 31 января
 *  «вперёд» — февраль, а не 3 марта. */
export const shiftAnchor = (mode, anchor, delta) => {
    const date = toUtc(anchor);
    if (!date) return anchor;
    if (mode === 'week') return plusDays(anchor, 7 * delta);
    if (mode === 'month') return toIso(new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + delta, 1)));
    return plusDays(anchor, delta);
};

/** Можно ли вперёд: следующий период начинается не позже сегодняшнего дня. */
export const canGoNext = (mode, anchor, today) => {
    const next = periodRange(mode, shiftAnchor(mode, anchor, 1));
    return Boolean(next.from) && next.from <= String(today || '');
};

/** Дни, которые уходят на сервер: «по» не позже сегодня и не раньше «с». Будущего в отчёте нет — кандидатов там ещё не
 *  брали; неделя и месяц, которые ещё идут, — по сегодня. */
export const clampRange = (range, today) => {
    const limit = String(today || '');
    let from = String(range?.from || '');
    let to = String(range?.to || '');
    if (limit && to > limit) to = limit;
    if (limit && from > limit) from = limit;
    if (from && to && to < from) [from, to] = [to, from];
    return { from, to };
};

const sameYear = (iso, today) => String(iso).slice(0, 4) === String(today || '').slice(0, 4);
const dayMonth = (iso) => {
    const date = toUtc(iso);
    return date ? `${date.getUTCDate()} ${MONTHS_GEN[date.getUTCMonth()]}` : '';
};

/** Подпись периода в переключателе: «10 декабря, чт» · «8 — 14 декабря» · «29 декабря — 4 января» · «Декабрь 2026». Год —
 *  у дня и недели не этого года. */
export const periodLabel = (mode, anchor, today) => {
    const range = periodRange(mode, anchor);
    if (!range.from) return '';
    if (mode === 'month') {
        const date = toUtc(range.from);
        return `${MONTHS_NOM[date.getUTCMonth()]} ${date.getUTCFullYear()}`;
    }
    if (mode === 'week') {
        const from = toUtc(range.from);
        const to = toUtc(range.to);
        const year = sameYear(range.to, today) ? '' : ` ${to.getUTCFullYear()}`;
        if (from.getUTCMonth() === to.getUTCMonth()) return `${from.getUTCDate()} — ${dayMonth(range.to)}${year}`;
        return `${dayMonth(range.from)} — ${dayMonth(range.to)}${year}`;
    }
    const date = toUtc(range.from);
    return `${dayMonth(range.from)}${sameYear(range.from, today) ? '' : ` ${date.getUTCFullYear()}`}, ${WEEKDAYS[date.getUTCDay()]}`;
};

/** Запрос отчёта: дни «с — по» и отобранные источники (пусто — все). */
export const sourcesQuery = (range, sources) => {
    const params = {
        from: range?.from || undefined,
        to: range?.to || undefined,
        sources: Array.isArray(sources) && sources.length ? sources.map(String).join(',') : undefined,
    };
    return Object.fromEntries(Object.entries(params).filter(([, value]) => value !== undefined));
};

/** Столбцы таблицы: источники (сервер уже упорядочил их по числу взятых в работу) и «Итого» — когда источников больше
 *  одного; один источник — его столбец и есть итог. */
export const reportColumns = (data) => {
    const columns = Array.isArray(data?.columns) ? data.columns : [];
    return columns.length > 1 && data?.total ? [...columns, { ...data.total, total: true }] : columns;
};

/** Ключ цифры для списка карточек — тот же, что у сервера (source_report.cell_key / reason_key). */
export const cellKey = (column, code) => `${column?.key}:${code}`;
export const reasonKey = (column, kind, reason) => `${column?.key}:reason:${kind}:${reason}`;
export const REASON_GROUP_ALL = '*';

/** Ширина полоски в клетке — доля взятых в работу этого столбца, в процентах; ненулевое число не тоньше 3 %. */
export const barWidth = (count, taken) => {
    const value = Number(count) || 0;
    const base = Number(taken) || 0;
    if (value <= 0 || base <= 0) return 0;
    return Math.max(3, Math.min(100, Math.round((value / base) * 1000) / 10));
};

/** Подсказка строки: как считается и от чего процент. */
export const rowHint = (row) => [row?.hint, row?.base_label ? `Процент — ${row.base_label}.` : ''].filter(Boolean).join(' ');

/** «12 кандидатов» — сколько взяли в работу за период. */
export const candidatesText = (count) => {
    const n = Math.abs(Number(count) || 0);
    const tail = n % 10;
    const tens = n % 100;
    const word = tail === 1 && tens !== 11 ? 'кандидат' : tail >= 2 && tail <= 4 && (tens < 12 || tens > 14) ? 'кандидата' : 'кандидатов';
    return `${Number(count) || 0} ${word}`;
};
