/*
 * Шкала карточки уехала на другое направление уже после оценки ИИ.
 *
 * Так было с imported_call-23569 (18.12.2026): ИИ оценил звонок по «Поток», днём оператора
 * перевели в «Основа ОП», и «Моя оценка», заполненная целиком, падала 409 «Шкала карточки не
 * совпадает с действующей». Перевод сотрудника шкалу оценённого разговора больше не меняет
 * (subjects.scale_direction_id), но она всё ещё может уехать — звонку после оценки задали
 * свою шкалу. Тогда сервер присылает scale_changed + scale_moved: панель закрыта для своей
 * оценки сразу и называет обе шкалы, а подтвердить или исправить ИИ позволяет. Панель —
 * настоящий компонент через react-dom/server, как ai_qa_reeval_quality_preset.test.mjs.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { buildSync } = require('esbuild');

async function load(relative) {
    const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
    mkdirSync(dir, { recursive: true });
    const outfile = join(dir, `${relative.replace(/[\\/]/g, '_')}.scale-moved.mjs`);
    buildSync({
        entryPoints: [fileURLToPath(new URL(`../src/components/${relative}`, import.meta.url))],
        bundle: true, format: 'esm', platform: 'node', target: 'node18', outfile,
        packages: 'external', loader: { '.js': 'jsx', '.jsx': 'jsx', '.css': 'empty' },
        logLevel: 'silent',
    });
    const mod = await import(`file://${outfile.replace(/\\/g, '/')}`);
    return mod.default;
}

const CriteriaReviewPanel = await load('call_qa/CriteriaReviewPanel.jsx');

const criteria = [
    { idx: 0, criterion_id: 'c0', name: 'Приветствие', is_critical: false, weight: 7,
      source: 'transcript', ai: 'Correct', conf: 0.95, comment: '', evidence: '' },
    { idx: 1, criterion_id: 'c1', name: 'Отработка возражений', is_critical: false, weight: 12,
      source: 'transcript', ai: 'Incorrect', conf: 0.7, comment: 'Не отработал «дорого»', evidence: '' },
];

// Непроверенный прогон по одной шкале, когда действующая для звонка — уже другая.
const card = (patch = {}) => ({
    id: 23569, subject_kind: 'imported_call', direction_id: 74, criteria,
    transcript: [{ speaker: 'operator', seg: [{ t: 'Здравствуйте, меня зовут Тимур.' }] }],
    my_review: null, human_review: null, ai_in_quality: null, ai_review: null,
    rag_now: { mode: 'active', auto_activation: true },
    scale_direction_id: 73, scale_direction: 'Основа ОП',
    scale_changed: true, scale_moved: { from: 'Поток', to: 'Основа ОП' },
    ...patch,
});

const render = (call, props = {}) => renderToStaticMarkup(React.createElement(CriteriaReviewPanel, {
    call, transcriptText: 'Здравствуйте, меня зовут Тимур.',
    onSave() {}, onSkip() {}, onRefine() {}, onInteractionChange() {}, ...props,
}));

const notice = (html) => {
    const match = html.match(/<div[^>]*role="alert"[^>]*>(?:(?!<\/div>).)*<\/div>/);
    return match ? match[0].replace(/<[^>]+>/g, '') : null;
};

const qualityToggle = (html) => {
    const match = html.match(/<button type="button" role="switch" aria-checked="(true|false)"([^>]*)>(?:(?!<\/button>).)*<\/button><span[^>]*>Учитывать в качестве/);
    assert.ok(match, 'переключатель «Учитывать в качестве» на месте');
    return { on: match[1] === 'true', disabled: /\sdisabled=""/.test(match[2]) };
};

test('шкала уехала — панель сразу называет обе шкалы и ведёт в «Переоценить»', () => {
    const html = render(card());
    const text = notice(html);
    assert.ok(text, 'предупреждение на месте до заполнения');
    assert.match(text, /ИИ оценивал по шкале «Поток», а действующая шкала — «Основа ОП»/);
    assert.match(text, /свою оценку и журнал можно заполнить после «Переоценить»/);
    // Прогон ещё не разобран — разбор ИИ доступен и сейчас.
    assert.match(text, /Подтвердить или исправить ИИ можно и сейчас/);
    assert.doesNotMatch(text, /Шкала сотрудника изменилась/);
});

test('шкала уехала — своя оценка и журнал закрыты, разбор ИИ открыт', () => {
    const html = render(card());
    assert.deepEqual(qualityToggle(html), { on: false, disabled: true });
    // Кнопка — подтверждение ИИ, а не «Сохранить оценку»: своя оценка не уйдёт на 409.
    assert.match(html, /Подтвердить оценку ИИ/);
    assert.doesNotMatch(html, /Сохранить оценку|Сохранить и учесть/);
    // Из журнала (IC-361) переключатель тоже не включается.
    assert.deepEqual(qualityToggle(render(card(), { preferQuality: true })), { on: false, disabled: true });
});

test('та же шкала — панель открыта, предупреждения нет', () => {
    const html = render(card({ direction_id: 73, scale_changed: false, scale_moved: null }));
    assert.equal(notice(html), null);
    assert.deepEqual(qualityToggle(html), { on: false, disabled: false });
});

test('шкалу правили на месте — прежний текст про изменившуюся шкалу', () => {
    const text = notice(render(card({ direction_id: 73, scale_moved: null })));
    assert.match(text, /Шкала сотрудника изменилась после этой оценки ИИ/);
    assert.doesNotMatch(text, /действующая шкала/);
});
