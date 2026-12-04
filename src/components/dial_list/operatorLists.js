/* «Сбросить список» во вкладке «Операторы» (владелец, 04.12.2026: «я подключил им декабрь, но список всё ещё
 * ноябрьский отображается, надо добавить возможность сбросить операторам их текущий список»).
 *
 * Сервер: GET …/operators/lists — у кого сколько водителей отдела на руках сейчас (то, что показывает телефон);
 * POST …/operators/lists/reset {user_ids} | {all: true} — водители снова в общем списке, строка с идущим звонком
 * остаётся у оператора. Следующий список оператор получает «Ещё» или автообзвоном — из того, что обзванивается
 * сейчас (месяц, файлы «в работу»).
 *
 * Здесь — чистая логика экрана: число «на руках» у строки сводки, строки тех, кто держит список, но сегодня ещё не
 * звонил, и тексты подтверждения, подсказки и итога. */
import { plural } from './batchFocus.js';

const count = (value) => {
    const n = Math.floor(Number(value));
    return Number.isFinite(n) && n > 0 ? n : 0;
};

const drivers = (n) => `${n} ${plural(n, 'водитель', 'водителя', 'водителей')}`;
const comeBack = (n) => plural(n, 'вернётся', 'вернутся', 'вернутся');

// Строка сводки для того, кто держит список, но за день не звонил: нули — как у включённых без звонков (сервер).
const ZERO_ROW = {
    issued: 0, done: 0, attempts: 0, answered: 0, talk_sec: 0, failed: 0, cancelled: 0, successes: 0,
    auto_attempts: 0, agreements: 0, callbacks: 0, wrapup_expired: 0, sapar_successes: 0,
};

/** Строки сводки дня с числом «на руках» (in_hand). Только за сегодня: «на руках» — это сейчас, а не тот день.
 *  Тот, кто держит список, но за день ещё не звонил, — строкой с нулями в конце: иначе вчерашний список не увидеть
 *  и не сбросить. held — ответ GET …/operators/lists (null — не загружен: строки как есть). */
export const withHeldLists = (rows, held, { today = false } = {}) => {
    const list = Array.isArray(rows) ? rows : [];
    if (!today || !held || !Array.isArray(held.operators)) return list;
    const byId = new Map(held.operators.map((o) => [String(o.operator_id), count(o.in_hand)]));
    const seen = new Set(list.map((r) => String(r.operator_id)));
    const extra = held.operators
        .filter((o) => count(o.in_hand) > 0 && !seen.has(String(o.operator_id)))
        .map((o) => ({ ...ZERO_ROW, operator_id: o.operator_id, operator_name: o.operator_name || '',
            in_hand: count(o.in_hand) }));
    return [...list.map((r) => ({ ...r, in_hand: byId.get(String(r.operator_id)) || 0 })), ...extra];
};

/** Сколько водителей у скольких операторов на руках: { operators, drivers }. */
export const heldSummary = (held) => {
    const ops = (Array.isArray(held?.operators) ? held.operators : []).filter((o) => count(o.in_hand) > 0);
    return { operators: ops.length, drivers: ops.reduce((sum, o) => sum + count(o.in_hand), 0) };
};

/** Подсказка кнопки у строки оператора. */
export const resetButtonTitle = (n) => `На руках ${drivers(count(n))} — сбросить список`;

/** Подтверждение «Сбросить список» одному оператору. */
export const resetOneConfirm = (row) => {
    const n = count(row?.in_hand);
    const name = row?.operator_name || `#${row?.operator_id ?? ''}`;
    return `Сбросить список: ${name}? ${drivers(n)} ${comeBack(n)} в общий список, следующий список оператор получит`
        + ' «Ещё» или автообзвоном — из того, что обзванивается сейчас. Идущий звонок не прервётся.';
};

/** Подтверждение «Сбросить списки» всем, у кого водители на руках. */
export const resetAllConfirm = (held) => {
    const { operators, drivers: n } = heldSummary(held);
    return `Сбросить списки всем операторам? ${drivers(n)} у ${operators} ${plural(operators, 'оператора', 'операторов',
        'операторов')} ${comeBack(n)} в общий список, следующие списки придут из того, что обзванивается сейчас.`
        + ' Идущие звонки не прервутся.';
};

/** Итог сброса для тоста. Сайт красит красным всё, кроме success, — итог без ошибки всегда success. */
export const resetResultText = (result, { all = false } = {}) => {
    const released = count(result?.released_rows);
    const kept = count(result?.kept_rows);
    if (!released && !kept) return all ? 'Сбрасывать нечего: списки уже пусты' : 'Сбрасывать нечего: список уже пуст';
    const parts = [];
    if (released) {
        parts.push(`${drivers(released)} ${plural(released, 'вернулся', 'вернулись', 'вернулись')} в общий список`);
    }
    if (kept) parts.push(`${kept} — у ${all ? 'операторов' : 'оператора'} до конца идущего звонка`);
    return `${all ? 'Списки сброшены' : 'Список сброшен'}: ${parts.join('; ')}`;
};
