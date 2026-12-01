/*
 * Плеер записи «Журнала оценок» (src/call_evaluation/EvaluationAudio.jsx) — серверный
 * рендер: браузерного окружения в проекте нет, а падение компонента при отрисовке
 * уронило бы всю страницу журнала. Логика «когда брать свежую ссылку» — чистыми
 * функциями в tests/call_evaluation_audio_links.test.mjs.
 *
 * 01.12.2026: в журнале стоял <audio><source>, и при протухшей ссылке (живёт 15 минут)
 * плеер молча оставался пустым. Теперь ссылка — в src самого <audio>, ошибка ловится им.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { build } = require('esbuild');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
mkdirSync(dir, { recursive: true });
const outfile = join(dir, 'call_evaluation_EvaluationAudio.mjs');
await build({
    entryPoints: [fileURLToPath(new URL('../src/call_evaluation/EvaluationAudio.jsx', import.meta.url))],
    bundle: true, format: 'esm', platform: 'node', target: 'node18', outfile,
    packages: 'external', loader: { '.js': 'jsx', '.jsx': 'jsx', '.css': 'empty' },
    logLevel: 'silent',
});
const { default: EvaluationAudio } = await import(`file://${outfile.replace(/\\/g, '/')}`);

const SIGNED = 'https://storage.googleapis.com/my-app-audio-uploads/uploads/a.mp3?X-Goog-Expires=900&X-Goog-Signature=ab';

test('ссылка стоит в src самого <audio>, с кнопками и подгрузкой только заголовка', () => {
    const html = renderToStaticMarkup(React.createElement(EvaluationAudio, {
        src: SIGNED, refresh: async () => SIGNED, style: { width: '100%' },
    }));
    assert.match(html, /^<audio /);
    assert.ok(html.includes('controls'), html);
    assert.ok(html.includes('preload="metadata"'), html);
    assert.ok(html.includes('src="' + SIGNED.replace(/&/g, '&amp;') + '"'), html);
    assert.ok(!html.includes('<source'), 'ошибку <source> браузер на <audio> не поднимает');
    assert.ok(!html.includes('Запись не загрузилась'), 'до первой ошибки — без предупреждения');
});

test('нет ссылки — нет и плеера', () => {
    assert.equal(renderToStaticMarkup(React.createElement(EvaluationAudio, { src: null })), '');
    assert.equal(renderToStaticMarkup(React.createElement(EvaluationAudio, { src: '' })), '');
});

test('локальный файл из формы рисуется так же', () => {
    const html = renderToStaticMarkup(React.createElement(EvaluationAudio, { src: 'blob:https://icorehub.kz/1' }));
    assert.ok(html.includes('src="blob:https://icorehub.kz/1"'), html);
});
