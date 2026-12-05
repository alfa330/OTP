/* Ставка человека за месяц — та, что действовала в этом месяце, а не сегодняшняя
 * из карточки (задача IC-359, 05.12.2026: «смена ставки в декабре не меняет ноябрь»).
 *
 * «Графики работы» получают с сервера rateByMonth — ставку по каждому месяцу
 * загруженного периода — и rate, ставку месяца середины периода. Строка сетки
 * подписывается ставкой открытого месяца, окно дня и телефон — месяцем своего дня.
 * Ответ без rateByMonth (старый сервер) оставляет прежнюю rate.
 *
 * Модуль без JSX и импортов: тест исполняет его напрямую.
 */

const MONTH_RE = /^\d{4}-\d{2}$/;

/** Ставка человека на день 'YYYY-MM-DD' (или месяц 'YYYY-MM'). */
export const rateForDay = (op, dayKey) => {
    const month = String(dayKey || '').slice(0, 7);
    const byMonth = op && typeof op.rateByMonth === 'object' ? op.rateByMonth : null;
    if (byMonth && MONTH_RE.test(month) && Object.prototype.hasOwnProperty.call(byMonth, month)) {
        const value = byMonth[month];
        if (value !== null && value !== undefined && value !== '') return value;
    }
    return op ? op.rate : undefined;
};

/** День, по которому подписывать ставкой весь период: середина списка дней.
 *  У недели на стыке месяцев это четверг — месяц, где у неё больше дней. */
export const rateDayOfRange = (dayKeys) => {
    const list = Array.isArray(dayKeys) ? dayKeys.filter(Boolean) : [];
    if (!list.length) return '';
    return String(list[Math.floor((list.length - 1) / 2)]);
};

/** Слить ставки по месяцам из двух ответов: месяцы грузятся по отдельности,
 *  и ответ за декабрь не должен стирать уже известный ноябрь. Свежее — сильнее. */
export const mergeRateByMonth = (previous, next) => {
    const prev = previous && typeof previous === 'object' ? previous : null;
    const fresh = next && typeof next === 'object' ? next : null;
    if (!prev && !fresh) return undefined;
    return { ...(prev || {}), ...(fresh || {}) };
};
