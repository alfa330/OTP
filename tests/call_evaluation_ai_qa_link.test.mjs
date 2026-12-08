import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    OPEN_AI_QA_MESSAGE, aiQaTargetOf, openInAiQa, requestAwaitsAiQaReevaluation,
} from '../src/call_evaluation/aiQaLink.js';
import { readEvalLink } from '../src/components/call_qa/evalLink.js';

/**
 * IC-361: «В ИИ-оценке» — из «Журнала оценок» к разговору в разделе «ИИ-оценка», переоценить
 * его там. Постановка (СВ СЗоВ, 07.12.2026): «При отправке звонка на переоценку должна быть
 * возможность сразу перейти к нему в разделе «ИИ-оценка» и выставить новую оценку, без
 * необходимости вручную искать этот звонок».
 */

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

test('разговор строки: только у оценки ИИ, вид и номер — как в ссылке раздела', () => {
    assert.deepEqual(aiQaTargetOf({ is_ai: true, ai_subject_kind: 'imported_call', ai_subject_id: 8930 }),
        { subject: 'imported_call', id: 8930 });
    assert.deepEqual(aiQaTargetOf({ is_ai: true, ai_subject_kind: 'c2d_snapshot', ai_subject_id: '41' }),
        { subject: 'c2d_snapshot', id: 41 });
    // Человек уже переоценил — балл его, строку переоценивают в журнале.
    assert.equal(aiQaTargetOf({ is_ai: false, ai_subject_kind: null, ai_subject_id: null }), null);
    // Старый сервер: признак ИИ есть, разговора нет — кнопки нет, а не битая ссылка.
    assert.equal(aiQaTargetOf({ is_ai: true }), null);
    assert.equal(aiQaTargetOf({ is_ai: true, ai_subject_kind: 'cdr_touch', ai_subject_id: 5 }), null);
    assert.equal(aiQaTargetOf({ is_ai: true, ai_subject_kind: 'imported_call', ai_subject_id: 0 }), null);
    assert.equal(aiQaTargetOf(null), null);
});

test('«Журнал запросов»: кнопка у одобренного запроса, пока переоценки нет', () => {
    assert.equal(requestAwaitsAiQaReevaluation({ sv_request_approved: true }), true);
    assert.equal(requestAwaitsAiQaReevaluation({ sv_request_approved: true, correction_call_id: 77 }), false);
    assert.equal(requestAwaitsAiQaReevaluation({ sv_request_approved: false }), false, 'на рассмотрении');
    assert.equal(requestAwaitsAiQaReevaluation({ sv_request_rejected: true }), false);
    assert.equal(requestAwaitsAiQaReevaluation(null), false);
});

const frameWindow = () => {
    const posted = [];
    const win = { location: new URL('https://icorehub.kz/call_evaluation.html?theme=dark') };
    win.parent = { postMessage: (data, origin) => posted.push({ data, origin }) };
    return { win, posted };
};

const tabWindow = (href) => {
    const assigned = [];
    const win = { location: { href, origin: new URL(href).origin, assign: (next) => assigned.push(next) } };
    win.parent = win;
    return { win, assigned };
};

test('во фрейме портала — просьба к порталу своего источника', () => {
    const { win, posted } = frameWindow();
    assert.equal(openInAiQa({ subject: 'imported_call', id: 8930 }, win), true);
    assert.deepEqual(posted, [{
        data: { type: OPEN_AI_QA_MESSAGE, subject: 'imported_call', id: 8930 },
        origin: 'https://icorehub.kz',
    }]);
    assert.equal(openInAiQa({ subject: 'cdr_touch', id: 1 }, win), false);
    assert.equal(openInAiQa(null, win), false);
    assert.equal(posted.length, 1, 'битая цель ничего не шлёт');
});

test('журнал отдельной вкладкой — уходит в портал той же папки, с меткой переоценки', () => {
    for (const [href, base] of [
        ['https://icorehub.kz/call_evaluation.html?theme=dark', 'https://icorehub.kz/'],
        ['https://alfa330.github.io/OTP/call_evaluation.html', 'https://alfa330.github.io/OTP/'],
    ]) {
        const { win, assigned } = tabWindow(href);
        assert.equal(openInAiQa({ subject: 'wz_episode', id: 512 }, win), true);
        const url = new URL(assigned[0]);
        assert.equal(url.origin + url.pathname, base);
        assert.deepEqual(readEvalLink(url.search), { subject: 'wz_episode', id: 512, reeval: true });
    }
    const { win, assigned } = tabWindow('https://icorehub.kz/call_evaluation.html');
    assert.equal(openInAiQa({ subject: 'call', id: -1 }, win), false);
    assert.equal(assigned.length, 0);
    assert.equal(openInAiQa({ subject: 'call', id: 1 }, null), false, 'без окна — перехода нет');
});

test('портал: просьбу журнала исполняет только тому, кому раздел открыт, и отдаёт журналу флаг', () => {
    const app = read('../src/App.jsx');
    assert.match(app, /import \{ OPEN_AI_QA_MESSAGE \} from '\.\/call_evaluation\/aiQaLink';/);
    assert.match(app, /event\.data\?\.type === OPEN_AI_QA_MESSAGE\) \{[\s\S]{0,400}?if \(!canAccessAiQaSection\) return;\s*if \(!writeEvalLink\(\{ subject: event\.data\.subject, id: Number\(event\.data\.id\) \}, \{ reeval: true \}\)\) return;\s*navigateToView\('ai_qa'\);/);
    // Флаг журналу — во фрейм и в отдельную вкладку.
    assert.match(app, /ai_qa_access: canAccessAiQaSection\s*\} : null,\s*initialSelection: callEvaluationContext \|\| null/);
    assert.match(app, /\}\), \[user, callEvaluationContext, canAccessAiQaSection\]\);/);
    assert.match(app, /ai_qa_access: canAccessAiQaForUser\(user\)\s*\} : null,\s*initialSelection: nextSelection/);
});

test('возврат в загруженный журнал освежает строки — переоценка из «ИИ-оценки» видна сразу', () => {
    // Фрейм журнала живёт скрытым до выхода, второго READY не бывает, а пункт меню сбрасывает
    // готовность: без отдельного FOCUS журнал показывал строки, какими они были до ухода.
    const app = read('../src/App.jsx');
    assert.match(app, /setCallEvaluationFrameReady\(true\);\s*callEvaluationReadyWindowRef\.current = event\.source \|\| null;/);
    assert.match(app, /if \(view !== 'call_evaluation' \|\| callEvaluationFrameReady\) return;\s*const frameWindow = callEvaluationFrameRef\.current\?\.contentWindow;\s*if \(!frameWindow \|\| frameWindow !== callEvaluationReadyWindowRef\.current\) return;\s*frameWindow\.postMessage\(\{ type: 'CALL_EVALUATION_FOCUS' \}, window\.location\.origin\);\s*\}, \[view, callEvaluationFrameReady\]\);/);
    // Журнал по FOCUS перечитывает строки, не трогая вкладку и оператора.
    const journal = read('../src/call_evaluation/main.jsx');
    assert.match(journal, /window\.__callEvaluationFocus = \(\) => \{\s*callsCacheRef\.current\.clear\(\);[\s\S]{0,200}?fetchEvaluations\(\{ force: true \}\);/);
});

test('журнал: кнопка рядом с «Переоценить» и у одобренного запроса, только с доступом к разделу', () => {
    const journal = read('../src/call_evaluation/main.jsx');
    assert.match(journal, /const canOpenAiQa = Boolean\(user\?\.ai_qa_access\);/);
    assert.equal(journal.match(/<AiQaReevaluateButton target=/g)?.length, 3, 'СВ по запросу, админ и глава, «Журнал запросов»');
    // СВ — в ветке одобренного запроса после своего «Переоценить»; админу и главе отдела её рисует их собственное
    // «Переоценить» в строке, второй раз — нет (глава с ролью СВ попадает в обе ветки).
    assert.match(journal, /onReevaluate\(\); \}\}>Переоценить<\/button>[\s\S]{0,200}?\{aiQaTarget && !isAdmin \? <AiQaReevaluateButton target=\{aiQaTarget\} \/> : null\}/);
    // Разговор строки считается один раз — при разборе ответа сервера, как остальные поля строки.
    assert.match(journal, /aiQaTarget: aiQaTargetOf\(ev\),\s*_rawEvaluation: ev/);
    assert.match(journal, /aiQaTarget=\{canOpenAiQa \? call\.aiQaTarget : null\}/);
    assert.match(journal, /<FaIcon className="fas fa-redo" \/> Переоценить\s*<\/button>\s*\{canOpenAiQa && call\.aiQaTarget && \(/);
    assert.match(journal, /const aiQaTarget = canOpenAiQa && requestAwaitsAiQaReevaluation\(requestItem\)\s*\? aiQaTargetOf\(requestItem\) : null;/);
    assert.match(journal, /\{aiQaTarget && <AiQaReevaluateButton target=\{aiQaTarget\} \/>\}\s*<button\s*className="btn btn-secondary btn-sm"\s*onClick=\{\(\) => openRequestInJournal\(requestItem\)\}/);
});

test('сервер отдаёт разговор и в журнале, и в списке запросов', () => {
    const calls = read('../db/calls.py');
    assert.match(calls, /"ai_subject_kind": row\[59\] if is_ai else None,\s*"ai_subject_id": row\[60\] if is_ai else None,/);
    assert.match(calls, /c\.ai_subject_kind,\s*c\.ai_subject_id\s*FROM calls c\s*JOIN users op ON op\.id = c\.operator_id/);
    assert.match(calls, /"ai_subject_kind": row\[34\],\s*"ai_subject_id": row\[35\] if row\[34\] is not None else None,/);
});

test('раздел: карточка, открытая переходом из журнала, — с «Учитывать в качестве»', () => {
    const view = read('../src/components/call_qa/CallQaView.jsx');
    assert.match(view, /useState\(\(\) => \(linkTarget\.current\?\.reeval \? itemKey\(linkTarget\.current\) : null\)\)/);
    assert.match(view, /preferQuality=\{reevalFor !== null && reevalFor === itemKey\(selected\)\}/);
    assert.match(view, /adoptFor\.current = null;\s*setReevalFor\(null\);/, 'закрыли карточку — флаг снят');
    const card = read('../src/components/call_qa/CallReviewCard.jsx');
    assert.match(card, /canCorrectJournal=\{canCorrectJournal\} preferQuality=\{preferQuality\}/);
});
