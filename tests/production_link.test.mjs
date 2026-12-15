import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

import {
  PRODUCTION_QUERY_PARAMS,
  applyProductionMarks,
  productionLinkUrl,
  readProductionLink,
  shareProductionLink,
  shareToast,
  stripProductionParams,
} from '../src/components/production/productionLink.js';
import { LIBRARY_CATEGORIES } from '../src/components/production/productionMeta.js';

const FILE = '0f8fad5b-d9cb-469f-a165-70867728950e';

test('ссылка «Продакшна»: читается то, что положил раздел, и только своё', () => {
  assert.deepEqual(readProductionLink('?view=production'), { tab: 'board', task: null, category: '', file: '' });
  assert.deepEqual(readProductionLink(`?view=production&prod_tab=media&prod_cat=reels&prod_file=${FILE.toUpperCase()}&prod_task=35`),
    { tab: 'media', task: 35, category: 'reels', file: FILE });
  // Категория и файл без вкладки «Медиатека» — не наши метки.
  assert.deepEqual(readProductionLink(`?view=production&prod_tab=done&prod_cat=reels&prod_file=${FILE}`),
    { tab: 'done', task: null, category: '', file: '' });
  // Чужой раздел, мусор и чужие вкладки — пусто.
  assert.deepEqual(readProductionLink('?view=tasks&prod_task=35'), { tab: 'board', task: null, category: '', file: '' });
  assert.deepEqual(readProductionLink('?view=production&prod_tab=hack&prod_task=0&prod_cat=<b>&prod_file=1'),
    { tab: 'board', task: null, category: '', file: '' });
  assert.equal(readProductionLink('?view=production&prod_task=12abc').task, null);
});

test('ссылка «Продакшна»: адрес собирается в одном порядке и без лишних меток', () => {
  const url = new URL('https://icorehub.kz/?view=production&q=1');
  applyProductionMarks(url, { tab: 'media', category: 'instagram', file: FILE, task: 7 });
  assert.equal(url.search, `?view=production&q=1&prod_tab=media&prod_cat=instagram&prod_file=${FILE}&prod_task=7`);
  // Доска — без метки вкладки; категория и файл вне «Медиатеки» не пишутся.
  applyProductionMarks(url, { tab: 'board', category: 'reels', file: FILE, task: null });
  assert.equal(url.search, '?view=production&q=1');
  stripProductionParams(applyProductionMarks(url, { tab: 'done', task: 3 }));
  assert.equal(url.search, '?view=production&q=1');
  // Ссылка для отправки — без чужих меток адреса.
  assert.equal(productionLinkUrl({ tab: 'board', task: 35 }, 'https://icorehub.kz/?view=production&task_id=9&tab=offices#x'),
    'https://icorehub.kz/?view=production&prod_task=35');
  assert.equal(productionLinkUrl({ tab: 'media', category: 'bloggers', file: FILE }, 'https://icorehub.kz/'),
    `https://icorehub.kz/?view=production&prod_tab=media&prod_cat=bloggers&prod_file=${FILE}`);
  assert.deepEqual(PRODUCTION_QUERY_PARAMS, ['prod_tab', 'prod_cat', 'prod_file', 'prod_task']);
});

test('ссылка «Продакшна»: все категории «Медиатеки» проходят в адрес', () => {
  for (const { value } of LIBRARY_CATEGORIES) {
    assert.equal(readProductionLink(`?view=production&prod_tab=media&prod_cat=${value}`).category, value, value);
  }
});

test('отправка ссылки: на телефоне — «Поделиться», отмена — не ошибка', async () => {
  const shared = [];
  const phone = (share) => ({ navigator: { share }, matchMedia: () => ({ matches: true }) });
  assert.equal(await shareProductionLink({ url: 'https://x/?view=production', title: 'Рилс' },
    phone(async (data) => { shared.push(data); })), 'shared');
  assert.deepEqual(shared, [{ title: 'Рилс', url: 'https://x/?view=production' }]);
  const abort = Object.assign(new Error('отменил'), { name: 'AbortError' });
  assert.equal(await shareProductionLink({ url: 'https://x/' }, phone(async () => { throw abort; })), 'canceled');
  // Без буфера обмена (node) копирование честно не удаётся.
  assert.equal(await shareProductionLink({ url: 'https://x/' }, { navigator: {}, matchMedia: () => ({ matches: false }) }), 'failed');
  assert.deepEqual(shareToast('copied'), ['Ссылка скопирована', 'success']);
  assert.equal(shareToast('shared'), null);
  assert.equal(shareToast('canceled'), null);
});

test('портал снимает метки «Продакшна» при уходе из раздела и ведёт ссылку на задачу в «Задачи»', () => {
  const app = fs.readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8');
  assert.equal(app.split("if (nextView !== 'production') stripProductionParams(url);").length - 1, 2);
  assert.ok(app.includes("if (requestedViewFromUrl === 'production' && requestedProductionTaskFromLocation) {"));
});
