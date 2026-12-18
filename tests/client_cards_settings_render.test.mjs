/*
 * «Запросы КЦ → Настройки»: поле «новая причина / подтема / отдел» (владелец, 18.12.2026: «пока не
 * пропишешь нужную тему и не нажмешь + новый, он не сохраняется… чтобы все сохранялось автоматом»).
 * Настоящий компонент отрисовывается через react-dom/server: кнопки «Добавить» нет, справа — отметка
 * «Сохраняем… / Сохранено». Что поле сохраняется по Enter и когда его покинули, проверяет
 * tests/client_cards.test.mjs по исходнику (здесь нет DOM, чтобы покинуть поле).
 *
 * JSX здесь не используется намеренно: node --test гоняет .mjs без сборки.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { buildSync } = require('esbuild');
const { mkdirSync } = require('node:fs');
const { join } = require('node:path');
const { fileURLToPath } = require('node:url');

async function load(name, file) {
  // Собранный модуль — внутри проекта: из системной временной папки `import 'react'` не найдётся.
  const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
  mkdirSync(dir, { recursive: true });
  const outfile = join(dir, `${name}.mjs`);
  buildSync({
    entryPoints: [fileURLToPath(new URL(file, import.meta.url))],
    bundle: true,
    format: 'esm',
    target: 'node18',
    outfile,
    external: ['react', 'react-dom', 'axios', 'lucide-react', 'framer-motion'],
    loader: { '.jsx': 'jsx', '.css': 'empty' },
    logLevel: 'silent',
  });
  return import(`file://${outfile.replace(/\\/g, '/')}`);
}

const { AddLine } = await load('ClientCardsSettingsTab', '../src/components/client_cards/SettingsTab.jsx');
const render = (props) => renderToStaticMarkup(React.createElement(AddLine, props));
const text = (html) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();

test('новая подтема: поле с подсказкой, без кнопки «Добавить», справа — место под отметку сохранения', () => {
  const html = render({ placeholder: 'Новая подтема в «Акции и цели»', busy: false, onAdd: () => Promise.resolve(true), depth: 1 });
  assert.match(html, /<textarea[^>]*placeholder="Новая подтема в «Акции и цели»"/);
  assert.match(html, /<textarea[^>]*aria-label="Новая подтема в «Акции и цели»"/);
  assert.doesNotMatch(html, /<button/);
  assert.doesNotMatch(text(html), /Добавить/);
  // Отметка пуста, пока ничего не сохраняли; место под неё — внутри поля у правого края (pr-28): поле во всю
  // ширину, как строки над ним, и не прыгает, когда отметка появится.
  assert.match(html, /role="status" aria-live="polite"><\/span>/);
  assert.match(html, /<textarea[^>]*class="[^"]*w-full[^"]*pr-28/);
});

test('пока идёт другое сохранение, поле открыто: набранное уйдёт следом', () => {
  const html = render({ placeholder: 'Новая основная причина водителей', busy: true, onAdd: () => Promise.resolve(true) });
  assert.doesNotMatch(html, /<textarea[^>]*disabled/);
  assert.doesNotMatch(html, /<textarea[^>]*readonly/i);
});
