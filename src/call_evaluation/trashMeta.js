/* «Недавно удалённые» журнала оценок — подписи срока.
 *
 * Удалённая руководителем оценка лежит копией 15 дней (call_evaluation/trash.py) и в показателях
 * не участвует; потом удаляется насовсем. Здесь — сколько дней осталось и как это сказать.
 */

const DAY_MS = 24 * 60 * 60 * 1000;

/** Сколько суток осталось до окончательного удаления, с округлением вверх: сразу после удаления —
 *  15, в последние сутки — 1, срок вышел (задание ещё не прошло) — 0. null — срока нет. */
export const trashDaysLeft = (purgeAfter, now = Date.now()) => {
    const at = Date.parse(String(purgeAfter || ''));
    if (!Number.isFinite(at)) return null;
    return Math.max(0, Math.ceil((at - now) / DAY_MS));
};

const plural = (n, one, few, many) => {
    const mod10 = n % 10;
    const mod100 = n % 100;
    if (mod10 === 1 && mod100 !== 11) return one;
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
    return many;
};

/** «удалится сегодня» / «через 1 день» / «через 3 дня» / «через 14 дней». */
export const trashDaysLabel = (daysLeft) => {
    if (daysLeft === null || daysLeft === undefined) return '—';
    if (daysLeft <= 0) return 'сегодня';
    return `через ${daysLeft} ${plural(daysLeft, 'день', 'дня', 'дней')}`;
};

/** Короткая дата-время для таблицы: «01.12 18:40». */
export const trashShortDateTime = (value) => {
    const at = new Date(String(value || ''));
    if (Number.isNaN(at.getTime())) return '—';
    const pad = (n) => String(n).padStart(2, '0');
    return `${pad(at.getDate())}.${pad(at.getMonth() + 1)} ${pad(at.getHours())}:${pad(at.getMinutes())}`;
};

/** Дата обращения как в журнале: «19.11.2026 10:00». */
export const trashAppealDate = (value) => {
    const text = String(value || '');
    const m = text.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
    if (!m) return text || '—';
    return `${m[3]}.${m[2]}.${m[1]} ${m[4]}:${m[5]}`;
};

export const TRASH_CONFIRM_TEXT = 'Удалить оценку?\n\n'
    + 'Она сразу перестанет учитываться в показателях и качестве оператора и 15 дней '
    + 'пролежит в «Недавно удалённых» — оттуда её можно вернуть. Потом удалится насовсем.';
