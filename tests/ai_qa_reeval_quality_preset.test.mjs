/*
 * IC-361: переоценка из «Журнала оценок» в карточке «ИИ-оценки».
 *
 * Кнопка «В ИИ-оценке» у строки журнала с оценкой ИИ открывает карточку разговора с
 * меткой переоценки (CallQaView → preferQuality). Панель тогда начинает с включённым
 * «Учитывать в качестве»: без него сохранённая оценка осталась бы сравнением с ИИ, в
 * журнал не ушла бы, и запрос на переоценку висел бы невыполненным. Включаем только там,
 * где переключатель и так доступен. Панель отрисовывается настоящим компонентом через
 * react-dom/server, как ai_qa_rereview.test.mjs.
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
    const outfile = join(dir, `${relative.replace(/[\\/]/g, '_')}.reeval.mjs`);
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
    { idx: 0, criterion_id: 'c0', name: 'Приветствие', is_critical: false, weight: 40,
      source: 'transcript', ai: 'Correct', conf: 0.95, comment: '', evidence: '' },
    { idx: 1, criterion_id: 'c1', name: 'Решение вопроса', is_critical: false, weight: 60,
      source: 'transcript', ai: 'Incorrect', conf: 0.7, comment: 'Не уточнил номер заказа', evidence: '' },
];

// Звонок из АТС, оценка ИИ которого уже в качестве сотрудника (SZOV-7), — своей оценки нет.
const card = (patch = {}) => ({
    id: 8930, subject_kind: 'imported_call', direction_id: 73, criteria,
    transcript: [{ speaker: 'operator', seg: [{ t: 'Здравствуйте, служба поддержки водителей.' }] }],
    my_review: null, human_review: null, ai_in_quality: { call_id: 501, score: 40 },
    ai_review: { outcome: 'confirmed', reviewed_at: '07.12.2026 10:00', reviewer: 'Проверяющий', corrections: [] },
    rag_now: { mode: 'active', auto_activation: true }, scale_changed: false,
    ...patch,
});

const render = (call, props = {}) => renderToStaticMarkup(React.createElement(CriteriaReviewPanel, {
    call, transcriptText: 'Здравствуйте, служба поддержки водителей.',
    onSave() {}, onSkip() {}, onRefine() {}, onInteractionChange() {}, ...props,
}));

// Главный переключатель — тот, за которым подпись «Учитывать в качестве».
const qualityToggle = (html) => {
    const match = html.match(/<button type="button" role="switch" aria-checked="(true|false)"[^>]*>(?:(?!<\/button>).)*<\/button><span[^>]*>Учитывать в качестве/);
    assert.ok(match, 'переключатель «Учитывать в качестве» на месте');
    return match[1] === 'true';
};

test('без перехода из журнала — как раньше: оценка сравнивается с ИИ', () => {
    const html = render(card());
    assert.equal(qualityToggle(html), false);
    assert.match(html, /Сохранить оценку/);
    assert.doesNotMatch(html, /Показывать комментарии оператору/);
});

test('переход из журнала — «Учитывать в качестве» включён, кнопка сохраняет в журнал', () => {
    const html = render(card(), { preferQuality: true });
    assert.equal(qualityToggle(html), true);
    assert.match(html, /Сохранить и учесть/);
    // Отметки строки журнала — те же, что при ручном включении.
    assert.match(html, /Показывать комментарии оператору/);
    assert.match(html, /Вопрос решён/);
    // Непроверенный прогон: подтверждение ИИ и журнал — одной кнопкой.
    const pending = render(card({ ai_review: null }), { preferQuality: true });
    assert.equal(qualityToggle(pending), true);
    assert.match(pending, /Подтвердить и учесть/);
});

test('своя оценка, ещё не в журнале, — переключатель включён поверх неё', () => {
    const mine = { scores: ['Correct', 'Correct'], criterion_comments: ['', 'Номер уточнил в конце'], comment: '',
                   counted_in_quality: false, comment_visible_to_operator: true };
    const html = render(card({ my_review: mine }), { preferQuality: true });
    assert.equal(qualityToggle(html), true);
    assert.match(html, /Сохранить и учесть/);
});

test('там, где переключатель закрыт, переход из журнала ничего не включает', () => {
    // Шкала сотрудника изменилась — в журнал только после «Переоценить».
    assert.equal(qualityToggle(render(card({ scale_changed: true }), { preferQuality: true })), false);
    // Журнал уже оценил другой человек: СВ — только для сравнения, админ и глава — переоценкой.
    const other = { human_review: { call_id: 600, evaluator_id: 9, evaluator: 'Другой СВ', datetime: '06.12.2026 12:00',
                                    score: 70, is_mine: false }, ai_in_quality: null };
    assert.equal(qualityToggle(render(card(other), { preferQuality: true })), false);
    assert.equal(qualityToggle(render(card(other), { preferQuality: true, canCorrectJournal: true })), true);
    // Своя оценка уже в журнале — переключатель и так включён и закрыт.
    const counted = { scores: ['Correct', 'Correct'], criterion_comments: ['', ''], comment: '',
                      counted_in_quality: true, journal_call_id: 777, comment_visible_to_operator: true };
    const html = render(card({ my_review: counted }), { preferQuality: true });
    assert.equal(qualityToggle(html), true);
    assert.match(html, /Оценка уже учтена в журнале \(№777\)/);
});
