/* «Ставка по месяцам» в истории сотрудника (задача IC-359, 05.12.2026:
 * «ставки по месяцам видны в истории»).
 *
 * Сервер отдаёт rate_by_month рядом с историей: [{ month: 'YYYY-MM', rate }],
 * новые сверху, — ту ставку, что видит «Учёт часов» каждого месяца. Здесь только
 * подписи и разметка месяцев, где ставка сменилась. Модуль без JSX и импортов:
 * тест исполняет его напрямую.
 */

const MONTHS_SHORT = ['янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];

/** 1 → '1.0', 0.75 → '0.75', 0.5 → '0.5' — как в выборе ставки. */
export const formatRate = (value) => {
    const number = Number(value);
    if (value === null || value === undefined || value === '' || !Number.isFinite(number)) return '—';
    return Number.isInteger(number) ? number.toFixed(1) : String(number);
};

/** '2026-12' → 'дек 2026'. */
export const formatRateMonth = (month) => {
    const match = /^(\d{4})-(\d{2})$/.exec(String(month || ''));
    if (!match) return String(month || '');
    const index = Number(match[2]) - 1;
    return `${MONTHS_SHORT[index] || match[2]} ${match[1]}`;
};

/** Строки для показа: новые сверху, changed — ставка не та, что месяцем раньше.
 *  Самый старый показанный месяц сменой не считается: до него мы не смотрим. */
export const rateByMonthRows = (list) => {
    const rows = (Array.isArray(list) ? list : [])
        .filter((item) => item && /^\d{4}-\d{2}$/.test(String(item.month || '')))
        .filter((item) => Number.isFinite(Number(item.rate)))
        .map((item) => ({ month: String(item.month), rate: Number(item.rate) }))
        .sort((a, b) => (a.month < b.month ? 1 : a.month > b.month ? -1 : 0));
    return rows.map((row, index) => {
        const older = rows[index + 1];
        return {
            ...row,
            label: formatRateMonth(row.month),
            rateLabel: formatRate(row.rate),
            changed: Boolean(older) && older.rate !== row.rate,
        };
    });
};

/** История приходит массивом (его ждут оба окна истории), ставка по месяцам —
 *  свойством этого же массива: так её не нужно протаскивать отдельным
 *  состоянием через кэш карточки сотрудника. */
export const withRateByMonth = (history, rateByMonth) => {
    const list = Array.isArray(history) ? history : [];
    list.rateByMonth = Array.isArray(rateByMonth) ? rateByMonth : [];
    return list;
};

export const rateByMonthOf = (history) => (
    Array.isArray(history) && Array.isArray(history.rateByMonth) ? history.rateByMonth : []
);
