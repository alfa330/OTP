import test from 'node:test';
import assert from 'node:assert/strict';

import {
  buildNewsLink,
  copyNewsLink,
  isPlainClick,
  normalizeNewsId,
  readNewsIdFromSearch,
  syncNewsDeepLink,
} from '../src/components/wiki/newsLink.js';
import { syncWikiTabLink, WIKI_NEWS_QUERY_PARAM } from '../src/components/wiki/tabLink.js';

/* Адрес новости (просьба владельца 15.12.2026: «сделать ссылки на каждую
   новость») — ?view=wiki&tab=news&news=<id> поверх адреса портала на Pages. */
const PORTAL = 'https://alfa330.github.io/OTP?view=wiki';

const replaced = [];

const useLocation = (href) => {
  const url = new URL(href);
  globalThis.window = {
    location: {
      href: url.toString(),
      origin: url.origin,
      pathname: url.pathname,
      search: url.search,
      hash: url.hash,
    },
    history: {
      state: { key: 'portal' },
      replaceState: (state, title, next) => replaced.push({ state, next }),
    },
  };
  replaced.length = 0;
};

test('номер новости — только целое больше нуля', () => {
  assert.equal(normalizeNewsId('42'), 42);
  assert.equal(normalizeNewsId(' 7 '), 7);
  assert.equal(normalizeNewsId(15), 15);
  for (const bad of ['', '0', '-1', '5/report', '5?x', '1e3', '1.5', 'abc', null, undefined, '99999999999']) {
    assert.equal(normalizeNewsId(bad), 0, String(bad));
  }
});

test('номер читается из строки запроса', () => {
  assert.equal(readNewsIdFromSearch('?view=wiki&tab=news&news=42'), 42);
  assert.equal(readNewsIdFromSearch('?view=wiki&tab=news'), 0);
  assert.equal(readNewsIdFromSearch('?news=../5'), 0);
});

test('ссылка строится поверх адреса портала и несёт пространство', () => {
  useLocation(`${PORTAL}&space=11`);
  assert.equal(buildNewsLink(42), 'https://alfa330.github.io/OTP?view=wiki&space=11&tab=news&news=42');
});

test('метки статьи и перезагрузки в ссылку на новость не уезжают', () => {
  /* Ссылка на статью сильнее ссылки на вкладку: забытый article= увёл бы в
     статью вместо новости. */
  useLocation(`${PORTAL}&article=тарифы&heading=h-1&v=1786951163258&auth_reload=1`);
  assert.equal(buildNewsLink(5), 'https://alfa330.github.io/OTP?view=wiki&tab=news&news=5');
});

test('битый номер ссылки не даёт', () => {
  useLocation(PORTAL);
  assert.equal(buildNewsLink('5/report'), '');
  assert.equal(buildNewsLink(0), '');
});

test('открытая новость встаёт в адрес и снимается при закрытии', () => {
  useLocation(`${PORTAL}&tab=news`);
  syncNewsDeepLink(42);
  assert.equal(replaced.at(-1).next, '/OTP?view=wiki&tab=news&news=42');
  assert.deepEqual(replaced.at(-1).state, { key: 'portal' });
  useLocation(`${PORTAL}&tab=news&news=42`);
  syncNewsDeepLink(0);
  assert.equal(replaced.at(-1).next, '/OTP?view=wiki&tab=news');
});

test('тот же адрес историю не трогает', () => {
  useLocation(`${PORTAL}&tab=news&news=42`);
  syncNewsDeepLink(42);
  assert.equal(replaced.length, 0);
  useLocation(`${PORTAL}&tab=news`);
  syncNewsDeepLink(null);
  assert.equal(replaced.length, 0);
});

test('метка новости живёт только с вкладкой «Новости»', () => {
  useLocation(`${PORTAL}&tab=news&news=42`);
  syncWikiTabLink('offices');
  assert.equal(replaced.at(-1).next, '/OTP?view=wiki&tab=offices');
  useLocation(`${PORTAL}&tab=news&news=42`);
  syncWikiTabLink('news');
  assert.equal(replaced.at(-1).next, '/OTP?view=wiki&tab=news&news=42');
  assert.equal(WIKI_NEWS_QUERY_PARAM, 'news');
});

test('Ctrl/⌘/Shift-щелчок и средняя кнопка — дело браузера', () => {
  assert.equal(isPlainClick({ button: 0 }), true);
  assert.equal(isPlainClick({}), true);
  for (const event of [{ button: 1 }, { button: 0, metaKey: true }, { button: 0, ctrlKey: true },
    { button: 0, shiftKey: true }, { button: 0, altKey: true }, { button: 0, defaultPrevented: true }]) {
    assert.equal(isPlainClick(event), false, JSON.stringify(event));
  }
});

test('«Скопировать ссылку» кладёт в буфер тот же адрес', async () => {
  useLocation(`${PORTAL}&tab=news&space=12`);
  const written = [];
  const previous = globalThis.navigator;
  Object.defineProperty(globalThis, 'navigator', {
    value: { clipboard: { writeText: async (text) => { written.push(text); } } },
    configurable: true,
  });
  try {
    assert.equal(await copyNewsLink(7), true);
    assert.deepEqual(written, ['https://alfa330.github.io/OTP?view=wiki&tab=news&space=12&news=7']);
    assert.equal(await copyNewsLink('x'), false);
  } finally {
    Object.defineProperty(globalThis, 'navigator', { value: previous, configurable: true });
  }
});
