/* План прослушки сотрудника за месяц в журнале оценок — разбор ответа сервера
 * (evaluation_target) и подпись расчёта. Считает сервер (db/calls.py): засчитанные
 * часы ÷ норма полной ставки × база по стажу, вверх до целого; у отдела продаж —
 * не меньше 10, если человек в месяце работал (IC-363, с декабря 2026). Разбор
 * общий у «Аналитики» журнала (main.jsx) и экрана СВ (App.jsx). Проверяет
 * tests/call_evaluation_plan.test.mjs. */

const finiteOr = (value, fallback) => (Number.isFinite(value) ? value : fallback);

/** evaluation_target → { requiredCalls, workedHoursUsed, normHours, baseCallTarget,
    requiredCallsRaw, formulaCalls, minCalls }; null — плана нет. */
export const evaluationPlanMeta = (target) => {
    if (!target || typeof target !== 'object') return null;
    const requiredCalls = Number(target.required_calls);
    if (!Number.isFinite(requiredCalls) || requiredCalls < 0) return null;
    return {
        requiredCalls,
        workedHoursUsed: finiteOr(Number(target.worked_hours_used ?? target.accounted_hours ?? 0), 0),
        normHours: finiteOr(Number(target.full_rate_norm_hours ?? target.norm_hours ?? 0), 0),
        baseCallTarget: finiteOr(Number(target.base_call_target ?? 0), 0),
        requiredCallsRaw: finiteOr(Number(target.required_calls_raw ?? requiredCalls), requiredCalls),
        // Ответ без этих полей (сервер до IC-363): итог и есть формула, границы нет.
        formulaCalls: finiteOr(Number(target.formula_required_calls ?? requiredCalls), requiredCalls),
        minCalls: finiteOr(Number(target.min_required_calls ?? 0), 0),
    };
};

/** Подпись расчёта. Граница отдела названа, только когда итог дала она: формула
    не меньше — подпись прежняя, без лишнего. */
export const evaluationPlanFormulaText = (meta) => {
    if (!meta) return '';
    const formula = `Расчет: (${meta.workedHoursUsed.toFixed(2)} ч / ${meta.normHours.toFixed(2)} ч полной ставки)`
        + ` × ${meta.baseCallTarget} = ${meta.requiredCallsRaw.toFixed(2)}`;
    return meta.minCalls > meta.formulaCalls
        ? `${formula}, минимум по отделу — ${meta.minCalls}, итог ${meta.requiredCalls}`
        : `${formula}, итог ${meta.requiredCalls}`;
};
