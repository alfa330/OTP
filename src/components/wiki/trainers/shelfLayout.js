/* Раскладка витрины тренажёров у стажёра (WikiTrainerShelf).
 *
 * Колонки — от ИЗМЕРЕННОЙ ширины блока и числа карточек, а не от брейкпоинтов
 * экрана: при сайдбаре и окне приложения брейкпоинт врёт о месте, а сетка на 4
 * при 3 карточках в ряду оставляет дыру справа. Ряды выровнены и стоят по
 * центру: 7 → 4 + 3, в три колонки — 3 + 2 + 2, а не 3 + 3 + 1 с одной
 * карточкой-сиротой (владелец 06.11.2026 про доску почёта: «сделай чтобы
 * отображалось всё симметрично»).
 *
 * Модуль без React: его читают тесты через node.
 */

export const SHELF_GAP = 12;          // px между карточками — и в ряду, и между рядами
export const SHELF_MIN_CARD = 300;    // уже этого описание и кнопка ломаются в столбик
export const SHELF_MAX_COLUMNS = 4;   // шире — строка описания длиннее, чем читается

/**
 * Ряды витрины: { columns, rows } — сколько колонок задаёт ширину карточки и
 * сколько карточек в каждом ряду (сверху вниз; полные ряды — первыми).
 * Ширина 0 (ещё не измерена) — одна колонка.
 */
export const shelfLayout = (count, width, {
    minCard = SHELF_MIN_CARD, gap = SHELF_GAP, maxColumns = SHELF_MAX_COLUMNS,
} = {}) => {
    const total = Math.max(0, Math.floor(Number(count) || 0));
    if (!total) return { columns: 1, rows: [] };
    const room = Math.max(0, Number(width) || 0);
    const fit = Math.max(1, Math.floor((room + gap) / (minCard + gap)));
    const cap = Math.min(total, fit, maxColumns);
    const rowCount = Math.ceil(total / cap);
    const base = Math.floor(total / rowCount);
    const extra = total % rowCount;
    const rows = Array.from({ length: rowCount }, (_, index) => base + (index < extra ? 1 : 0));
    return { columns: rows[0], rows };
};

/** Ширина карточки — доля ряда в `columns` колонок за вычетом промежутков. */
export const shelfCardWidth = (columns, gap = SHELF_GAP) => (
    columns <= 1 ? '100%' : `calc((100% - ${(columns - 1) * gap}px) / ${columns})`
);
