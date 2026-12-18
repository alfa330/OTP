/*
 * Карточка запроса на месте списка (владелец, 18.12.2026: «при нажатии на сам запрос в данной части экрана
 * открывается сама задача и чат с перепиской, так же с правой стороны вся информация»; «фотки… видны без
 * нажатия, при нажатии — модальное окно»). Настоящие компоненты через react-dom/server: правая панель запроса
 * и альбом фото в переписке. Правила — tests/client_cards.test.mjs, сервер — tests/test_client_cards_postgres.py.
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

const { default: RequestInfo } = await load('ClientCardsRequestInfo', '../src/components/client_cards/RequestInfo.jsx');
const { PhotoAlbum } = await load('ClientCardsRequestPhotos', '../src/components/client_cards/RequestPhotos.jsx');

const render = (Component, props = {}) => renderToStaticMarkup(React.createElement(Component, props));
const text = (html) => html.replace(/<[^>]+>/g, ' ').replace(/&#x27;/g, "'").replace(/\s+/g, ' ');
const noop = () => {};

const REQUEST = {
  id: 15, stage: 'needs_info', stage_label: 'Требуется информация', closed: false, direction: 'out',
  topic_title: 'Запрос в другие отделы → L2 (ООЗ) → Админ. панель → Смена номера',
  account: { kind: 'driver', kind_label: 'Водитель', tez_id: 70001, full_name: 'Иванов Иван', url: 'https://tez-admin.example/driver' },
  phone_text: '+7 701 000-00-01', city: 'Туркестан', order_number: '0042', created_by_name: 'Анна Оператор',
  created_at: '2026-12-18T16:31:00+05:00', assignee_name: 'Ольга Петрова', fields: [{ label: 'Сумма', kind: 'number', value: '1500' }],
};

test('правая панель запроса: статус, клиент, сам запрос, кто занимается и действия — по группам', () => {
  const html = render(RequestInfo, {
    request: REQUEST, detail: { can_move: false, can_take: false, can_assign: false, can_join: true, joined: false,
      can_transfer: false, targets: [], participants: [{ user_id: 31, name: 'Борис' }] },
    timers: [{ key: 'work', label: 'В работе', text: '40 мин', tone: '' }], due: null, source: null,
    stageOptions: [], memberOptions: [], canCorrectTopic: true, onStage: noop, onTake: noop, onAssign: noop,
    onTransfer: noop, onTopic: noop, onJoin: noop, onLeave: noop, onCopyLink: noop,
  });
  const words = text(html);
  for (const part of ['Статус', 'Требуется информация', 'В работе 40 мин', 'Клиент', 'Иванов Иван', 'Водитель · ID 70001',
    '+7 701 000-00-01', 'Туркестан', 'Запрос', 'Заказ', '0042', 'Сумма', '1500', 'Исход',
    'Кто занимается', 'Ольга Петрова', 'Участники', 'Борис', 'Присоединиться', 'Исправить причину', 'Скопировать ссылку']) {
    assert.ok(words.includes(part), part);
  }
  // Путь причины — под заголовком запроса, в панели не повторяется (шум).
  assert.ok(!words.includes('Смена номера'));
  // Ссылка на аккаунт — в админку Тез, в новой вкладке; «Передать» без отделов не показывается.
  assert.match(html, /href="https:\/\/tez-admin\.example\/driver" target="_blank"/);
  assert.ok(!words.includes('Передать в другой отдел'));
});

test('правая панель закрытого запроса — итог и кто закрыл; «Принять в работу» — только кому можно', () => {
  const closed = render(RequestInfo, {
    request: { ...REQUEST, closed: true, stage: 'resolved', stage_label: 'Решён', resolution: 'Номер сменили',
      resolved_by_name: 'Ольга Петрова', resolved_at: '2026-12-18T17:00:00+05:00' },
    detail: { can_move: true, can_take: true, participants: [], targets: [] }, stageOptions: [{ value: 'resolved', label: 'Решён' }],
    onStage: noop, onTake: noop, onCopyLink: noop,
  });
  assert.ok(text(closed).includes('Номер сменили'));
  assert.ok(!text(closed).includes('Принять в работу'));
  const open = render(RequestInfo, { request: REQUEST, detail: { can_take: true, participants: [], targets: [] }, onTake: noop, onCopyLink: noop });
  assert.ok(text(open).includes('Принять в работу'));
});

test('карточка клиента в правой панели — строкой-раскрытием; обращение читается только по нажатию', () => {
  let asked = 0;
  const api = { card: () => { asked += 1; return new Promise(() => {}); } };
  const html = render(RequestInfo, {
    api, request: { ...REQUEST, card_id: 77 }, detail: { participants: [], targets: [] }, onCopyLink: noop,
  });
  assert.match(html, /data-client-card="77"/);
  assert.match(html, /aria-expanded="false"[^>]*>[\s\S]*?Карточка клиента/);
  // Свёрнута — содержимого обращения нет, и на сервер за ним не ходили.
  assert.ok(!text(html).includes('Обращение №'));
  assert.equal(asked, 0);
  // Без карточки у запроса — строки нет.
  const none = render(RequestInfo, { api, request: REQUEST, detail: { participants: [], targets: [] }, onCopyLink: noop });
  assert.ok(!text(none).includes('Карточка клиента'));
});

test('альбом в переписке: одно фото — по своим пропорциям, несколько — сеткой; до загрузки держится место', () => {
  const urls = new Map([[2, 'https://storage.example/a.webp'], [3, 'https://storage.example/b.webp']]);
  const single = render(PhotoAlbum, { messages: [{ id: 2, file: { kind: 'photo', name: 'a.webp', width: 2560, height: 1440 } }],
    urls, onOpen: noop, maxWidth: 300 });
  assert.match(single, /style="width:300px;height:169px"/);
  assert.match(single, /src="https:\/\/storage\.example\/a\.webp"/);
  assert.match(single, /loading="lazy"/);
  const grid = render(PhotoAlbum, { messages: [2, 3, 4].map((id) => ({ id, file: { kind: 'photo', name: `${id}.webp` } })),
    urls, onOpen: noop, maxWidth: 300 });
  assert.match(grid, /grid-template-columns:repeat\(3, minmax\(0, 1fr\)\)/);
  assert.equal((grid.match(/data-photo=/g) || []).length, 3);
  // У третьего фото ссылки ещё нет — серая подложка вместо пустой картинки.
  assert.equal((grid.match(/<img /g) || []).length, 2);
});
