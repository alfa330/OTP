/*
 * Вкладка «Запросы» раздела «Запросы КЦ» — список строками (владелец, 07.12.2026: «переделать в
 * формате строк (сейчас колонки) с запросами и статусами с основной информацией, фильтрацией
 * всей нужной»). Настоящие компоненты отрисовываются через react-dom/server: строка запроса,
 * строка статусов и первый кадр вкладки. Правила списка (параметры, порции, опрос, перенос) —
 * в tests/client_cards.test.mjs, сервер — в tests/test_client_cards_postgres.py.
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

const {
  default: RequestsList, RequestRow, StageStrip,
} = await load('ClientCardsRequestsList', '../src/components/client_cards/RequestsList.jsx');
const { stageFilters } = await import('../src/components/client_cards/cardRules.js');

const render = (Component, props = {}) => renderToStaticMarkup(React.createElement(Component, props));
const text = (html) => html.replace(/<[^>]+>/g, ' ').replace(/&#x27;/g, "'").replace(/\s+/g, ' ');

const STAGES = [
  ['new', 'Новое обращение'], ['in_work', 'В работе'], ['needs_info', 'Требует информацию'],
  ['developers', 'Передано разработчикам'], ['analysts', 'Передано аналитикам'], ['two_gis', 'Передано в 2ГИС'],
  ['failed', 'Сделка провалена'], ['resolved', 'Решено'],
].map(([value, label]) => ({ value, label }));

const REQUEST = {
  id: 15, stage: 'developers', stage_label: 'Передано разработчикам', created_by: 30, created_by_name: 'Анна Оператор',
  created_at: '2026-12-07T09:15:00+05:00', last_message_at: '2026-12-07T09:40:00+05:00',
  stage_changed_by_name: 'Дина Ведущая', stage_changed_at: '2026-12-07T09:40:00+05:00',
  topic_title: 'Запрос → Проблема с заказом → Не может завершить заказ',
  body: 'Водитель не может завершить заказ: кнопка «Завершить» серая.',
  phone_text: '+7 701 000-10-00', destination_title: 'Финансы', delivery_status: 'sent', unread: 1,
  account: { kind: 'driver', kind_label: 'Водитель', tez_id: 81234, full_name: 'Сапаров Ерлан' },
};

const noop = () => {};

test('строка запроса у ведущего: номер, причина, текст, кто обращался, оператор, группа и статус-кнопка', () => {
  const html = render(RequestRow, {
    request: REQUEST, userId: 60, staff: true, canMove: true, onOpen: noop, onOpenMenu: noop,
  });
  const words = text(html);
  for (const part of ['№15', 'Проблема с заказом → Не может завершить заказ', 'кнопка «Завершить» серая',
    'Сапаров Ерлан', 'Водитель · ID 81234 · +7 701 000-10-00', 'Анна Оператор', 'Финансы',
    'Передано разработчикам', 'Ждёт принятия']) {
    assert.ok(words.includes(part), part);
  }
  // Под статусом — таймер (17.12.2026); кто поставил статус — в подсказке над ним.
  assert.match(html, /data-request-timer/);
  assert.match(html, /title="[^"]*Статус поставил\(а\): Дина Ведущая/);
  // Путь причины целиком — в подсказке, в строке — два последних уровня.
  assert.match(html, /title="Запрос → Проблема с заказом → Не может завершить заказ"/);
  // Статус меняет тот, кто ведёт запросы: у него статус — кнопка с меню (в строке и на телефоне).
  assert.equal((html.match(/aria-haspopup="menu"/g) || []).length, 2);
  // Чужая точка «есть новое» ведущему ни к чему.
  assert.doesNotMatch(html, /aria-label="Есть новое"/);
});

test('строка запроса у оператора: свой запрос с точкой «есть новое», без колонки оператора и без меню статуса', () => {
  const html = render(RequestRow, {
    request: REQUEST, userId: 30, staff: false, canMove: false, onOpen: noop, onOpenMenu: noop,
  });
  assert.doesNotMatch(html, /aria-haspopup="menu"/);
  assert.match(html, /aria-label="Есть новое"/);
  // Имени автора в строке нет — это его собственный запрос; отдел-получатель виден (IC-370, п. 3:
  // «тип запроса и отдел-получатель» — оператор видит, куда ушёл его запрос).
  assert.doesNotMatch(text(html), /Анна Оператор/);
  assert.match(text(html), /Финансы/);
  assert.ok(text(html).includes('Передано разработчикам'));
});

test('строка запроса из чата Тез — значок источника у номера (в двух раскладках), у запроса из звонка его нет', () => {
  const chat = render(RequestRow, {
    request: { ...REQUEST, source: 'tez_chat', source_label: 'Чат Тез' },
    userId: 60, staff: true, canMove: true, onOpen: noop, onOpenMenu: noop,
  });
  assert.equal((chat.match(/data-request-source="tez_chat"/g) || []).length, 2);
  assert.match(chat, /title="Из чата Тез"/);
  const call = render(RequestRow, {
    request: { ...REQUEST, source: 'card', source_label: 'Звонок' },
    userId: 60, staff: true, canMove: true, onOpen: noop, onOpenMenu: noop,
  });
  assert.doesNotMatch(call, /data-request-source/);
});

test('строка без аккаунта и с недоставленным запросом', () => {
  const html = render(RequestRow, {
    request: { ...REQUEST, account: null, delivery_status: 'failed', stage: 'new', stage_label: 'Новое обращение', topic_title: '' },
    userId: 60, staff: true, canMove: true, onOpen: noop, onOpenMenu: noop,
  });
  const words = text(html);
  assert.ok(words.includes('Без аккаунта') && words.includes('+7 701 000-10-00'));
  assert.ok(words.includes('Не доставлен в группу'));
  assert.ok(words.includes('Причина не указана'));
});

test('строка статусов: «Все», «Открытые», стадии со счётчиками; выбранный — отмечен', () => {
  const counts = { new: 2, in_work: 1, needs_info: 0, developers: 4, analysts: 0, two_gis: 0, failed: 3, resolved: 10 };
  const html = render(StageStrip, { items: stageFilters(STAGES, counts), value: 'open', onChange: noop });
  const tabs = [...html.matchAll(/<button[^>]*role="tab"[^>]*aria-selected="(true|false)"[^>]*>(.*?)<\/button>/g)]
    .map((match) => [match[1], text(match[2]).trim()]);
  assert.deepEqual(tabs, [
    ['false', 'Все 20'], ['true', 'Открытые 7'], ['false', 'Новое обращение 2'], ['false', 'В работе 1'],
    ['false', 'Требует информацию 0'], ['false', 'Передано разработчикам 4'], ['false', 'Передано аналитикам 0'],
    ['false', 'Передано в 2ГИС 0'], ['false', 'Сделка провалена 3'], ['false', 'Решено 10'],
  ]);
  // Сервер без счётчиков — подписи без чисел.
  const bare = render(StageStrip, { items: stageFilters(STAGES, null), value: '', onChange: noop });
  assert.doesNotMatch(bare, /data-count/);
});

test('первый кадр вкладки: статусы, поиск и «загружаем», фильтров до ответа сервера нет', () => {
  const html = render(RequestsList, {
    api: { requests: () => new Promise(noop) }, toast: noop, departmentId: 560, canMove: true, userId: 60,
    stages: STAGES, categories: [], destinations: [{ id: 1, title: 'Финансы' }],
  });
  assert.match(html, /role="tablist" aria-label="Статус запросов"/);
  assert.match(html, /aria-selected="true"[^>]*>.*?Открытые/);
  assert.match(html, /placeholder="Номер, телефон, ID, текст"/);
  assert.ok(text(html).includes('Загружаем запросы…'));
  // Знает ли сервер фильтры, выяснится по его ответу: до него — ни периода, ни выпадашек.
  assert.doesNotMatch(html, /aria-label="Кто обращался"|aria-label="Порядок строк"|aria-label="Telegram-группа"/);
});

test('18.12: запросы обоих направлений в одном списке — у исходящего пометка «Исход»', () => {
  const props = { userId: 60, staff: true, canMove: true, onOpen: noop, onOpenMenu: noop };
  assert.match(text(render(RequestRow, { ...props, request: { ...REQUEST, direction: 'out' } })), /Исход/);
  assert.doesNotMatch(text(render(RequestRow, { ...props, request: { ...REQUEST, direction: 'in' } })), /Исход/);
  assert.doesNotMatch(text(render(RequestRow, { ...props, request: REQUEST })), /Исход/);
});
