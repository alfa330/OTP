/**
 * Вкладка «Телефоны» раздела «Сессии» — чистые помощники без импортов (их проверяет node --test).
 *
 * Журнал iCORE Phone телефон присылает сам (phone_diag/ на сервере); здесь — поиск по списку, подписи
 * дней и размеров и разбор имени файла из ответа ручки скачивания.
 */

/** Поиск: часть ФИО или логина без учёта регистра, номер SIP — по началу (как matches_query сервера). */
export const phoneMatches = (item, query) => {
    const text = String(query ?? '').trim().toLocaleLowerCase('ru');
    if (!text) return true;
    const name = String(item?.name ?? '').toLocaleLowerCase('ru');
    const login = String(item?.login ?? '').toLocaleLowerCase('ru');
    const sip = String(item?.sip_number ?? '');
    if (/^\d+$/.test(text)) return sip.startsWith(text) || login.includes(text);
    return name.includes(text) || login.includes(text);
};

/** «512 Б», «171 КБ», «1,9 МБ» — как размеры пишет сервер (logtext.human_bytes). */
export const formatBytes = (value) => {
    const count = Math.max(0, Number(value) || 0);
    if (count < 1024) return `${count} Б`;
    if (count < 1024 * 1024) return `${Math.round(count / 1024)} КБ`;
    return `${(count / 1024 / 1024).toFixed(1).replace('.', ',')} МБ`;
};

const MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября',
    'октября', 'ноября', 'декабря'];
const WEEKDAYS = ['Вс', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб'];

/** '2026-11-29' → «Вс, 29 ноября». Год — только если он не текущий (журнал живёт неделю, но на стыке лет). */
export const dayLabel = (isoDate, now = new Date()) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(isoDate ?? ''));
    if (!match) return String(isoDate ?? '');
    const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])];
    const weekday = WEEKDAYS[new Date(Date.UTC(year, month - 1, day)).getUTCDay()];
    const yearPart = year !== now.getFullYear() ? ` ${year}` : '';
    return `${weekday}, ${day} ${MONTHS[month - 1]}${yearPart}`;
};

/**
 * Время строки журнала без пояса: '2026-11-29T12:34:32.235000' → «12:34». Журнал пишет часы компьютера
 * оператора, и показывать их надо как есть — без пересчёта в пояс браузера.
 */
export const clockOf = (isoNaive) => {
    const match = /T(\d{2}):(\d{2})/.exec(String(isoNaive ?? ''));
    return match ? `${match[1]}:${match[2]}` : '';
};

/** «12:34–15:10»; одно время, если начало и конец в одну минуту. */
export const timeRange = (firstIso, lastIso) => {
    const first = clockOf(firstIso);
    const last = clockOf(lastIso);
    if (!first) return last;
    if (!last || last === first) return first;
    return `${first}–${last}`;
};

/** Имя файла из Content-Disposition ответа ручки (attachment; filename="icore-diag-6766-2026-11-29.log"). */
export const fileNameFromDisposition = (header, fallback = 'icore-diag.log') => {
    const match = /filename\s*=\s*"([^"]+)"/i.exec(String(header ?? ''));
    return match ? match[1] : fallback;
};

/** Параметры ручки скачивания журнала за день: view=phone — без дампов SIP. */
export const logQuery = ({ userId, date, withoutSip = false }) => {
    const params = new URLSearchParams({ user_id: String(userId), date: String(date) });
    if (withoutSip) params.set('view', 'phone');
    return params.toString();
};
