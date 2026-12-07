import axios from 'axios';

/*
 * Общее раздела «База данных»: запросы к серверу, числа, размеры, длительности, время по Алматы.
 *
 * Время с сервера — миллисекунды эпохи, показываем его по Алматы сами (Intl с timeZone): строка
 * TIMESTAMPTZ, разрезанная по символам, уже не раз показывала UTC вместо местного.
 */

export const PERIODS = [
    { value: '1h', label: 'Час' },
    { value: '6h', label: '6 часов' },
    { value: '24h', label: 'Сутки' },
    { value: '7d', label: 'Неделя' },
    { value: '30d', label: 'Месяц' },
];
/* Разрез по запросам хранится 8 суток — «Месяц» у вкладки «Запросы» не предлагается. */
export const QUERY_PERIODS = PERIODS.filter((item) => item.value !== '30d');
export const DEFAULT_PERIOD = '24h';
export const PERIOD_WORD = { '1h': 'за час', '6h': 'за 6 часов', '24h': 'за сутки', '7d': 'за неделю', '30d': 'за месяц' };

export const errorText = (error, fallback = 'Не получилось — попробуйте ещё раз') => {
    const message = error?.response?.data?.error;
    if (message) return message;
    if (error?.message === 'Network Error') return 'Нет связи с сервером — проверьте интернет';
    return fallback;
};

export function createApi(apiBaseUrl, headersRef) {
    const url = (path) => `${apiBaseUrl}/api/admin/db-monitor${path}`;
    return {
        url,
        get: (path, params) => axios.get(url(path), {
            params,
            headers: headersRef.current ? headersRef.current() : {},
        }),
    };
}

/* Есть ли раздел на сервере. Экран выкладывается пушем раньше сервера, а запрос с токеном к
   несуществующему пути браузер роняет на предзапросе (net::ERR_FAILED без ответа) — отличить
   «нет связи» от «ещё не выложено» можно только простым GET без входа: 404 — ручки нет, 401/403 —
   есть. Ответ помнится до перезагрузки страницы. */
let deployed = null;
export async function sectionDeployed(api) {
    if (deployed !== null) return deployed;
    try {
        const response = await fetch(api.url('/live'), { credentials: 'omit' });
        deployed = response.status !== 404;
    } catch {
        return true;     // сеть — не повод говорить «не выложено»
    }
    return deployed;
}

/* ── числа ──────────────────────────────────────────────────────────────── */

const NUMBER = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 0 });
const COMPACT = new Intl.NumberFormat('ru-RU', { notation: 'compact', maximumFractionDigits: 1 });

export const num = (value) => (value === null || value === undefined ? '—' : NUMBER.format(value));

/* Крупные — сокращённо: 9,4 млн; до десяти тысяч — целиком. */
export const compact = (value) => {
    if (value === null || value === undefined) return '—';
    return Math.abs(value) < 10000 ? NUMBER.format(value) : COMPACT.format(value);
};

/* Скорость «в секунду»: точность по величине — 153, 37,2, 0,42. */
export const rate = (value) => {
    if (value === null || value === undefined) return '—';
    const abs = Math.abs(value);
    const digits = abs >= 100 ? 0 : abs >= 10 ? 1 : 2;
    return new Intl.NumberFormat('ru-RU', { maximumFractionDigits: digits }).format(value);
};

export const percent = (share, digits = 1) => {
    if (share === null || share === undefined) return '—';
    /* Ненулевая доля, которая округлилась бы в «0 %», — «< 0,1 %»: четыре вызова из 47 тысяч — не ноль. */
    const smallest = 10 ** -digits;
    if (share > 0 && share * 100 < smallest / 2) {
        return `< ${new Intl.NumberFormat('ru-RU', { maximumFractionDigits: digits }).format(smallest)} %`;
    }
    return `${new Intl.NumberFormat('ru-RU', { maximumFractionDigits: digits }).format(share * 100)} %`;
};

/* Попадание в кэш почти всегда 99,9…: цифр после запятой — столько, чтобы разница была видна. */
export const hitPercent = (share) => {
    if (share === null || share === undefined) return '—';
    const miss = 1 - share;
    const digits = miss >= 0.01 ? 1 : miss >= 0.001 ? 2 : 3;
    return percent(share, digits);
};

const UNITS = ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ'];
export const bytes = (value) => {
    if (value === null || value === undefined) return '—';
    let size = Math.abs(value);
    let unit = 0;
    while (size >= 1024 && unit < UNITS.length - 1) {
        size /= 1024;
        unit += 1;
    }
    const digits = unit === 0 || size >= 100 ? 0 : 1;
    const text = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: digits }).format(size);
    return `${value < 0 ? '−' : ''}${text} ${UNITS[unit]}`;
};

/* Длительность из миллисекунд: 0,42 мс · 12 мс · 1,4 с · 3 мин 12 с · 1 ч 5 мин. */
export const duration = (ms) => {
    if (ms === null || ms === undefined) return '—';
    if (ms < 1) return `${new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 }).format(ms)} мс`;
    if (ms < 1000) return `${new Intl.NumberFormat('ru-RU', { maximumFractionDigits: ms < 10 ? 1 : 0 }).format(ms)} мс`;
    const seconds = ms / 1000;
    if (seconds < 60) return `${new Intl.NumberFormat('ru-RU', { maximumFractionDigits: seconds < 10 ? 1 : 0 }).format(seconds)} с`;
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `${minutes} мин${seconds % 60 >= 1 ? ` ${Math.floor(seconds % 60)} с` : ''}`;
    const hours = Math.floor(minutes / 60);
    return `${hours} ч${minutes % 60 ? ` ${minutes % 60} мин` : ''}`;
};

export const seconds = (value) => (value === null || value === undefined ? '—' : duration(value * 1000));

/* ── время по Алматы ────────────────────────────────────────────────────── */

const ZONE = 'Asia/Almaty';
const TIME = new Intl.DateTimeFormat('ru-RU', { timeZone: ZONE, hour: '2-digit', minute: '2-digit' });
const DAY = new Intl.DateTimeFormat('ru-RU', { timeZone: ZONE, day: 'numeric', month: 'short' });
const DAY_NUM = new Intl.DateTimeFormat('ru-RU', { timeZone: ZONE, day: '2-digit', month: '2-digit' });

export const clock = (ms) => (ms ? TIME.format(new Date(ms)) : '—');
export const dayShort = (ms) => (ms ? DAY.format(new Date(ms)).replace('.', '') : '—');
export const dayNum = (ms) => (ms ? DAY_NUM.format(new Date(ms)) : '—');

const sameDay = (a, b) => DAY_NUM.format(new Date(a)) === DAY_NUM.format(new Date(b));

/* «13:40» сегодня, «6 дек, 13:40» — раньше. */
export const moment = (ms, now = Date.now()) => {
    if (!ms) return '—';
    return sameDay(ms, now) ? clock(ms) : `${dayShort(ms)}, ${clock(ms)}`;
};

/* Подпись оси: в периодах до суток — часы, длиннее — дни. */
export const axisTick = (period) => (ms) => (period === '7d' || period === '30d' ? dayNum(ms) : clock(ms));

/* Подпись точки в подсказке: «7 дек, 13:40–13:45». */
export const pointRange = (ms, stepSeconds) => {
    if (!ms) return '';
    const end = ms + stepSeconds * 1000;
    const tail = sameDay(ms, end - 1) ? clock(end) : `${dayShort(end)}, ${clock(end)}`;
    return `${dayShort(ms)}, ${clock(ms)}–${tail}`;
};

/* Возраст: «2 мин назад» — для «данные на …» и «чистилась». */
export const ago = (ms, now = Date.now()) => {
    if (!ms) return '—';
    const minutes = Math.max(0, Math.floor((now - ms) / 60000));
    if (minutes < 1) return 'только что';
    if (minutes < 60) return `${minutes} мин назад`;
    const hours = Math.round(minutes / 60);
    if (hours < 48) return `${hours} ч назад`;
    return `${Math.round(hours / 24)} дн назад`;
};

/* ── сеансы ─────────────────────────────────────────────────────────────── */

export const APP_LABEL = { api: 'API', realtime: 'Потоки', worker: 'Воркер', all: 'Портал', other: 'Другая программа' };

export const holderLabel = (holder) => {
    if (!holder?.app) return holder?.host ? `Узел ${holder.host}` : 'Без подписи';
    return APP_LABEL[holder.app] || holder.app;
};

export const STATE_LABEL = {
    active: 'Выполняется',
    'idle in transaction': 'Транзакция открыта',
    'idle in transaction (aborted)': 'Транзакция с ошибкой',
    fastpath: 'Выполняется',
    disabled: 'Без учёта',
};
