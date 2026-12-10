/*
 * План прослушки в журнале оценок — разбор ответа сервера и подпись расчёта
 * (src/call_evaluation/evaluationPlan.js). IC-363: у отдела продаж план не меньше
 * 10 звонков у того, кто в месяце работал; подпись называет минимум, только когда
 * итог дал он. Разбор общий у «Аналитики» журнала (main.jsx) и экрана СВ (App.jsx).
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { evaluationPlanFormulaText, evaluationPlanMeta } from '../src/call_evaluation/evaluationPlan.js';

// Ответ сервера (db/calls.py) за декабрь 2026: стаж 6+, 40 ч из 176 — формула 2, итог 10.
const SALES_MINIMUM = {
    base_call_target: 5, worked_hours_used: 40, accounted_hours: 40, full_rate_norm_hours: 176,
    norm_hours: 176, required_calls_raw: 1.14, formula_required_calls: 2, min_required_calls: 10,
    required_calls: 10,
};

test('итог дал минимум отдела — подпись его называет', () => {
    const meta = evaluationPlanMeta(SALES_MINIMUM);
    assert.equal(meta.requiredCalls, 10);
    assert.equal(meta.formulaCalls, 2);
    assert.equal(meta.minCalls, 10);
    assert.equal(evaluationPlanFormulaText(meta),
        'Расчет: (40.00 ч / 176.00 ч полной ставки) × 5 = 1.14, минимум по отделу — 10, итог 10');
});

test('формула больше минимума или равна ему — подпись прежняя, без минимума', () => {
    const above = evaluationPlanMeta({ ...SALES_MINIMUM, base_call_target: 20, worked_hours_used: 176,
        required_calls_raw: 20, formula_required_calls: 20, required_calls: 20 });
    assert.equal(evaluationPlanFormulaText(above),
        'Расчет: (176.00 ч / 176.00 ч полной ставки) × 20 = 20.00, итог 20');
    const equal = evaluationPlanMeta({ ...SALES_MINIMUM, base_call_target: 20, worked_hours_used: 88,
        required_calls_raw: 10, formula_required_calls: 10, required_calls: 10 });
    assert.doesNotMatch(evaluationPlanFormulaText(equal), /минимум/);
});

test('другой отдел и месяцы до правила — минимума нет, подпись прежняя', () => {
    const meta = evaluationPlanMeta({ ...SALES_MINIMUM, min_required_calls: 0, required_calls: 2 });
    assert.equal(meta.requiredCalls, 2);
    assert.equal(evaluationPlanFormulaText(meta),
        'Расчет: (40.00 ч / 176.00 ч полной ставки) × 5 = 1.14, итог 2');
});

test('ответ сервера до IC-363 (без новых полей) читается как раньше', () => {
    const meta = evaluationPlanMeta({ base_call_target: 5, accounted_hours: 40, norm_hours: 176,
        required_calls_raw: 1.14, required_calls: 2 });
    assert.deepEqual(meta, { requiredCalls: 2, workedHoursUsed: 40, normHours: 176, baseCallTarget: 5,
        requiredCallsRaw: 1.14, formulaCalls: 2, minCalls: 0 });
    assert.equal(evaluationPlanFormulaText(meta),
        'Расчет: (40.00 ч / 176.00 ч полной ставки) × 5 = 1.14, итог 2');
});

test('без плана — null и пустая подпись', () => {
    for (const target of [null, undefined, 'x', {}, { required_calls: -1 }, { required_calls: 'много' }]) {
        assert.equal(evaluationPlanMeta(target), null);
    }
    assert.equal(evaluationPlanFormulaText(null), '');
    // Ноль — тоже план («не работал в месяце»), а не его отсутствие.
    assert.equal(evaluationPlanMeta({ required_calls: 0 }).requiredCalls, 0);
});

test('оба экрана берут разбор отсюда, а не свою копию', () => {
    const main = readFileSync(new URL('../src/call_evaluation/main.jsx', import.meta.url), 'utf8');
    const app = readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8');
    for (const source of [main, app]) {
        assert.match(source, /import \{ evaluationPlanFormulaText, evaluationPlanMeta \} from '\.\/(call_evaluation\/)?evaluationPlan';/);
        assert.doesNotMatch(source, /ч полной ставки\) [x×] \$\{/, 'подпись расчёта собрана в самом экране');
    }
    assert.match(main, /const getAnalyticsEvaluationPlanMeta = \(op\) => evaluationPlanMeta\(op\?\.evaluation_target\);/);
    assert.match(main, /const formula = evaluationPlanFormulaText\(meta\);/);
    assert.match(app, /return evaluationPlanMeta\(operatorRow\?\.evaluation_target\);/);
    assert.match(app, /return evaluationPlanFormulaText\(getEvaluationPlanMeta\(operatorRow\)\);/);
});
