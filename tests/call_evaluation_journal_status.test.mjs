/*
 * Статус строки «Журнала оценок» (src/call_evaluation/journalStatus.js): метка ИИ остаётся у оценки
 * ИИ, которую переоценил человек (владелец 03.12.2026), — со значком переоценки и подсказкой.
 * Сервер и выгрузка — tests/test_call_evaluation_ai_label_postgres.py.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { aiReevaluationTooltip, journalStatusMeta } from '../src/call_evaluation/journalStatus.js';

test('оценка ИИ, которую переоценил человек, остаётся «Оценён ИИ» со значком переоценки', () => {
    assert.deepEqual(journalStatusMeta({ isAi: false, aiOrigin: true }),
        { label: 'Оценён ИИ', tone: 'green', aiReevaluated: true });
});

test('прочие статусы — как были', () => {
    assert.deepEqual(journalStatusMeta({ isAi: true, aiOrigin: true }),
        { label: 'Оценён ИИ', tone: 'green', aiReevaluated: false });
    assert.deepEqual(journalStatusMeta({ isAi: false, aiOrigin: false }),
        { label: 'Оценён', tone: 'green', aiReevaluated: false });
    assert.deepEqual(journalStatusMeta({}), { label: 'Оценён', tone: 'green', aiReevaluated: false });
    // Черновик и не оценённый звонок важнее метки ИИ.
    assert.deepEqual(journalStatusMeta({ isDraft: true, aiOrigin: true }),
        { label: 'Черновик', tone: 'blue', aiReevaluated: false });
    assert.deepEqual(journalStatusMeta({ is_imported: true }),
        { label: 'Не оценён', tone: 'amber', aiReevaluated: false });
});

test('подсказка: балл ИИ, кто и когда переоценил, балл сейчас', () => {
    assert.equal(
        aiReevaluationTooltip({ aiScore: 50, evaluator: 'Иванова А.', evaluatedAt: '02 дек 2026 14:05', score: 85 }),
        'Оценка ИИ — 50\nПереоценка: Иванова А., 02 дек 2026 14:05 — 85');
    assert.equal(aiReevaluationTooltip({ aiScore: '66.67', score: 70.4 }), 'Оценка ИИ — 67\nПереоценка — 70');
    assert.equal(aiReevaluationTooltip({}), 'Сначала оценил ИИ\nПереоценка');
    assert.equal(aiReevaluationTooltip(), 'Сначала оценил ИИ\nПереоценка');
});

test('журнал берёт статус из journalStatus.js, а метку ИИ — из ответа сервера', () => {
    const source = readFileSync(new URL('../src/call_evaluation/main.jsx', import.meta.url), 'utf8');
    assert.match(source, /import \{ aiReevaluationTooltip, journalStatusMeta \} from '\.\/journalStatus';/);
    assert.match(source, /aiOrigin: Boolean\(ev\.is_ai \|\| ev\.ai_origin\),/);
    assert.match(source, /aiScore: ev\.ai_score \?\? null,/);
    assert.match(source, /<JournalStatusBadge\s+call=\{call\}/);
    // Прежней подписи прямо в строке таблицы больше нет — иначе переоценённая оценка ИИ снова «Оценён».
    assert.doesNotMatch(source, /call\.isAi \? 'Оценён ИИ' : 'Оценён'/);
});
