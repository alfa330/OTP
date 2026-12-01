/*
 * Оглавление витрины и путь в шапке статьи (01.12.2026).
 *
 * Пока открыта статья, панели оглавления нет на экране, поэтому раскрытые
 * разделы держит витрина (WikiLibrary: indexOpen) и отдаёт их сюда. По тем же
 * пропсам звено пути в шапке статьи раскрывает ветку раздела. Здесь — что
 * панель честно рисует состояние, пришедшее сверху, и что у строк есть метки,
 * по которым она находит раздел для прокрутки.
 *
 * Компонент настоящий, отрисовка — react-dom/server (как в
 * wiki_index_panel_published.test.mjs); JSX не используется, node --test гоняет
 * .mjs без сборки.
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

async function loadPanel() {
  const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
  mkdirSync(dir, { recursive: true });
  const outfile = join(dir, 'WikiIndexPanelReveal.mjs');
  buildSync({
    entryPoints: [fileURLToPath(new URL('../src/components/wiki/WikiIndexPanel.jsx',
                                        import.meta.url))],
    bundle: true,
    format: 'esm',
    target: 'node18',
    outfile,
    external: ['react', 'react-dom', 'axios', 'lucide-react'],
    loader: { '.jsx': 'jsx' },
    logLevel: 'silent',
  });
  const mod = await import(`file://${outfile.replace(/\\/g, '/')}`);
  return mod.default;
}

const WikiIndexPanel = await loadPanel();

const SPACE = { id: 1, name: 'Таксопарки' };
const GENERAL = { id: 7, space_id: 1, parent_section_id: null, name: 'Общий отдел' };
const EMPLOYEE = { id: 8, space_id: 1, parent_section_id: 7, name: 'Общий сотрудник' };
const TREE = [{ space: SPACE, rows: [{ section: GENERAL, depth: 0 }, { section: EMPLOYEE, depth: 1 }] }];
const ARTICLES = [{
  id: 1, slug: 'crm', title: 'Работа с обращениями в CRM ТаксиПро', summary: '',
  status: 'published', section_ids: [8],
}];

const render = (props = {}) => renderToStaticMarkup(
  React.createElement(WikiIndexPanel, {
    tree: TREE, articles: ARTICLES, onOpen: () => {}, loading: false, ...props,
  }),
);

test('без внешнего состояния разделы свёрнуты, как раньше', () => {
  const html = render();
  assert.ok(html.includes('Общий отдел'));
  assert.ok(!html.includes('Общий сотрудник'), 'подраздел свёрнутого раздела виден');
  assert.ok(!html.includes('Работа с обращениями'), 'статья свёрнутого раздела видна');
});

test('раскрытое витриной рисуется раскрытым — дерево переживает открытие статьи', () => {
  const html = render({
    openSections: new Set([7, 8]), onOpenSectionsChange: () => {},
  });
  assert.ok(html.includes('Общий сотрудник'));
  assert.ok(html.includes('Работа с обращениями в CRM ТаксиПро'));
});

test('свёрнутый витриной отдел свёрнут', () => {
  const html = render({
    openSections: new Set([7, 8]), onOpenSectionsChange: () => {},
    closedSpaces: new Set([1]), onClosedSpacesChange: () => {},
  });
  assert.ok(html.includes('Таксопарки'));
  assert.ok(!html.includes('Общий отдел'), 'свёрнутый отдел показал разделы');
});

test('у строк раздела и отдела есть метки для «показать раздел»', () => {
  const html = render({ openSections: new Set([7]), onOpenSectionsChange: () => {} });
  assert.ok(html.includes('data-reveal="s-7"'));
  assert.ok(html.includes('data-reveal="s-8"'));
  assert.ok(html.includes('data-reveal="sp-1"'));
});
