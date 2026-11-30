import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { buildShortTaskLink, viewFromSearchParams } from '../src/utils/taskLink.js';

test('ссылка на задачу короткая, номер — в самом конце', () => {
  const href = 'https://icorehub.kz/?view=tasks&tasks_tab=board&tasks_project=HR&tasks_board=55&v=17&task=HR-2#top';
  assert.equal(buildShortTaskLink(href, { key: 'HR-2', id: 41 }), 'https://icorehub.kz/?task=HR-2');
  // Задача без проекта — по номеру.
  assert.equal(buildShortTaskLink(href, { key: '', id: 41 }), 'https://icorehub.kz/?task_id=41');
  // Сайт под подпапкой (Pages /OTP/) — путь сохраняется.
  assert.equal(
    buildShortTaskLink('https://alfa330.github.io/OTP/?view=tasks', { key: 'IT-7' }),
    'https://alfa330.github.io/OTP/?task=IT-7'
  );
});

test('без view ссылка на задачу открывает «Задачи», view важнее', () => {
  assert.equal(viewFromSearchParams(new URLSearchParams('?task=HR-2')), 'tasks');
  assert.equal(viewFromSearchParams(new URLSearchParams('?task_id=41')), 'tasks');
  assert.equal(viewFromSearchParams(new URLSearchParams('?view=tasks&task=HR-2')), 'tasks');
  assert.equal(viewFromSearchParams(new URLSearchParams('?view=wiki&task=HR-2')), 'wiki');
  assert.equal(viewFromSearchParams(new URLSearchParams('')), '');
  assert.equal(viewFromSearchParams(new URLSearchParams('?task=')), '');
});

test('App читает раздел через viewFromSearchParams — короткая ссылка ведёт в «Задачи»', () => {
  const app = readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8');
  const reader = /const readAppViewFromUrl = \(locationLike = null\) => \{([\s\S]*?)\n\};/.exec(app);
  assert.ok(reader, 'readAppViewFromUrl не найден');
  assert.match(reader[1], /return viewFromSearchParams\(searchParams\);/);
  assert.match(app, /import \{ viewFromSearchParams \} from '\.\/utils\/taskLink';/);
});
