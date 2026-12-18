/*
 * Отчёты вкладки «Отчёт» раздела «Запросы КЦ» (владелец, 18.12.2026: «нужно доработать отчёты — отчёт по
 * тематике в разбивке городов; для Даны — отчёт с данными…; отдельный отчёт по тому, как операторы
 * неправильно выбирают категории — для Анель; аккуратно и удобно в стиле ios/macos»). Настоящие
 * компоненты отрисовываются через react-dom/server: таблица «Тематика по городам» и строка «Реестра
 * запросов». Правила отчётов — в tests/client_cards.test.mjs, сервер — в tests/test_client_cards_postgres.py.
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

const { CityTable, RegistryRow } = await load('ClientCardsReportViews', '../src/components/client_cards/ReportViews.jsx');

const render = (Component, props = {}) => renderToStaticMarkup(React.createElement(Component, props));
const text = (html) => html.replace(/<[^>]+>/g, ' ').replace(/&#x27;/g, "'").replace(/\s+/g, ' ');

const TABLE = {
  total: 20,
  unknown: 0,
  cities: [{ city: 'Алматы', count: 12 }, { city: '', count: 3 }, { city: 'Шымкент', count: 5 }],
  tree: [
    { id: 1, title: 'Запрос', audience: 'driver', total: 14, cities: { Алматы: 9, Шымкент: 4, '': 1 },
      children: [{ id: 2, title: 'Разморозка баланса', audience: 'driver', total: 14, cities: { Алматы: 9, Шымкент: 4, '': 1 },
        children: [] }] },
    { id: 7, title: 'Консультация', audience: 'client', total: 6, cities: { Алматы: 3, Шымкент: 1, '': 2 }, children: [] },
  ],
};

test('тематика по городам: «Всего» за темой, «Не указан» последним, ветки под заголовками', () => {
  const html = render(CityTable, { table: TABLE, unit: 'cards', collapsed: new Set(), onToggle: () => {} });
  const head = text(html.slice(0, html.indexOf('</thead>')));
  assert.ok(head.indexOf('Всего') < head.indexOf('Алматы') && head.indexOf('Шымкент') < head.indexOf('Не указан'), head);
  const words = text(html);
  for (const part of ['Водитель', 'Запрос', 'Разморозка баланса', 'Клиент', 'Консультация']) assert.ok(words.includes(part), part);
  assert.ok(words.indexOf('Водитель') < words.indexOf('Разморозка баланса') && words.indexOf('Разморозка баланса') < words.indexOf('Клиент'));
  // Тон — у тем без подтем: самое большое число (9) — самая тёмная ступень; у раскрытой причины тона нет.
  assert.match(html, /title="Алматы: 9 из 12 обращений города — 75,0 %"[^>]*class="[^"]*bg-blue-300/);
  const parentRow = html.slice(html.indexOf('>Запрос<'), html.indexOf('Разморозка баланса'));
  assert.doesNotMatch(parentRow, /bg-blue-/);
  // «Город не указан» без тона; пустая ячейка — пустая, без прочерка.
  assert.doesNotMatch(html, /title="Город не указан[^"]*"[^>]*class="[^"]*bg-blue-/);
  assert.match(html, /<tfoot>.*Всего.*20.*12.*5.*3.*<\/tfoot>/s);
});

test('тематика по городам: свёрнутая причина прячет подтемы и сама получает тон', () => {
  const html = render(CityTable, { table: TABLE, unit: 'cards', collapsed: new Set([1]), onToggle: () => {} });
  assert.ok(!text(html).includes('Разморозка баланса'));
  assert.match(html, /aria-expanded="false"/);
  assert.match(html, /title="Алматы: 9 из 12 обращений города — 75,0 %"[^>]*class="[^"]*bg-blue-300/);
});

test('тематика по городам: за период пусто — понятная пустая карточка, а не таблица нулей', () => {
  const html = render(CityTable, { table: { total: 0, cities: [], tree: [] }, unit: 'requests', collapsed: new Set(), onToggle: () => {} });
  assert.ok(text(html).includes('За период запросов нет'));
  assert.doesNotMatch(html, /<table/);
});

test('строка реестра: ID в Тез ссылкой, отдел, категория и тематика, статус и номер, дата и время отдельно', () => {
  const item = {
    id: 93, kind: 'driver', kind_label: 'Водитель', tez_id: 70001,
    account_url: 'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A70001&view=overview',
    department: 'L2 (ООЗ)', category: 'Финансовые запросы', topic: 'Разморозка баланса', body: 'Баланс заморожен после проверки.',
    stage: 'resolved', stage_label: 'Решён', city: 'Алматы', date: '2026-12-18', time: '13:26',
    direction: 'out', source: 'tez_chat', phone: '+7 701 234-56-78',
  };
  const html = render(RegistryRow, { item, onOpen: () => {} });
  const words = text(html);
  for (const part of ['70001', 'Водитель', 'L2 (ООЗ)', 'Финансовые запросы', 'Разморозка баланса', 'Баланс заморожен после проверки.',
    'Решён', '№93', 'Алматы', '18.12.2026', '13:26', 'Исход', '+7 701 234-56-78']) {
    assert.ok(words.includes(part), part);
  }
  assert.match(html, /href="https:\/\/tez-admin\.tezapp\.org\/#\/show-driver\?detail=driver%3A70001&amp;view=overview"/);
  assert.match(html, /data-request-source="tez_chat"/);
  // Без аккаунта — прочерк вместо ID, строка всё равно открывает запрос.
  const lonely = render(RegistryRow, { item: { ...item, kind: null, kind_label: 'Без аккаунта', tez_id: null, account_url: null,
    direction: 'in', source: 'card' }, onOpen: () => {} });
  assert.ok(text(lonely).includes('Без аккаунта') && !text(lonely).includes('Исход'));
  // Номер (владелец, 18.12.2026: «в отчётах не имеется номеров телефонов») — у обращения без аккаунта он один
  // находит человека; нет номера — прочерк, колонки не съезжают.
  assert.ok(text(lonely).includes('+7 701 234-56-78'));
  const noPhone = render(RegistryRow, { item: { ...item, phone: '' } });
  assert.equal((noPhone.match(/role="cell"/g) || []).length, 11);
  // Категория без подтемы — прочерк в тематике, а не «Причина не указана».
  const flat = render(RegistryRow, { item: { ...item, topic: '', category: 'Возврат комиссии', department: 'Фин. отдел' } });
  assert.ok(text(flat).includes('Фин. отдел') && text(flat).includes('Возврат комиссии') && !text(flat).includes('Причина не указана'));
  assert.match(lonely, /role="row" tabindex="0"/);
});
