import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
  TASKS_LINK_PARAMS,
  applyTasksLink,
  boardScopeFromLink,
  boardScopeToLink,
  projectFromLink,
  projectToLink,
  readTasksLink,
  sectionToLink,
} from '../src/components/tasks/taskBoardLink.js';

const PROJECTS = [
  { id: 3, code: 'HR', name: 'HR' },
  { id: 7, code: 'IT', name: 'IT-разработка' },
];

test('метки ссылки читаются из адреса как есть', () => {
  assert.deepEqual(
    readTasksLink('?view=tasks&tasks_tab=board&tasks_project=HR&tasks_section=12&tasks_board=55'),
    { tab: 'board', project: 'HR', section: '12', board: '55' }
  );
  assert.deepEqual(readTasksLink(''), { tab: '', project: '', section: '', board: '' });
});

test('«Моя доска» в ссылку не пишется — у каждого своя', () => {
  assert.equal(boardScopeToLink('my'), '');
  assert.equal(boardScopeFromLink(''), 'my');
  assert.equal(boardScopeToLink('assigned'), 'assigned');
  assert.equal(boardScopeToLink('all'), 'all');
  assert.equal(boardScopeFromLink('assigned'), 'assigned');
  assert.equal(boardScopeFromLink('all'), 'all');
});

test('доска сотрудника — номером и только тому, кто выбирает чужие доски', () => {
  assert.equal(boardScopeToLink('person:55'), '55');
  assert.equal(boardScopeFromLink('55', { canPickPerson: true, currentUserId: 1 }), 'person:55');
  // Рядовому ссылка на чужую доску открывает его собственную.
  assert.equal(boardScopeFromLink('55', { canPickPerson: false, currentUserId: 1 }), 'my');
  // Ссылка на свою же доску — «Моя доска»: себя в списке сотрудников нет.
  assert.equal(boardScopeFromLink('55', { canPickPerson: true, currentUserId: 55 }), 'my');
  assert.equal(boardScopeFromLink('person:55', { canPickPerson: true }), 'my');
  assert.equal(boardScopeFromLink('0', { canPickPerson: true }), 'my');
  assert.equal(boardScopeToLink('person:abc'), '');
});

test('проект — ключом доски, «все» и «без проекта» — словами', () => {
  assert.equal(projectToLink('3', PROJECTS), 'HR');
  assert.equal(projectToLink('all', PROJECTS), 'all');
  assert.equal(projectToLink('none', PROJECTS), 'none');
  // Доски нет в списке — пишем номер, ссылка всё равно однозначна.
  assert.equal(projectToLink('99', PROJECTS), '99');

  assert.equal(projectFromLink('HR', PROJECTS), '3');
  assert.equal(projectFromLink('hr', PROJECTS), '3');
  assert.equal(projectFromLink('7', PROJECTS), '7');
  assert.equal(projectFromLink('all', PROJECTS), 'all');
  assert.equal(projectFromLink('none', PROJECTS), 'none');
  // Доски человеку не видно — выбор как обычно (пустой ответ).
  assert.equal(projectFromLink('FIN', PROJECTS), '');
  assert.equal(projectFromLink('99', PROJECTS), '');
  assert.equal(projectFromLink('', PROJECTS), '');
  assert.equal(projectFromLink('HR', null), '');
});

test('раздел: «Все разделы» — без метки', () => {
  assert.equal(sectionToLink('all'), '');
  assert.equal(sectionToLink(''), '');
  assert.equal(sectionToLink('12'), '12');
  assert.equal(sectionToLink('none'), 'none');
});

test('запись в адрес ставит заполненные метки и снимает пустые, чужие не трогает', () => {
  const url = new URL('https://portal.example/?view=tasks&task=HR-5&tasks_board=55&tasks_section=12');
  applyTasksLink(url, { tab: 'board', project: 'HR', section: '', board: '' });
  assert.equal(url.searchParams.get('view'), 'tasks');
  assert.equal(url.searchParams.get('task'), 'HR-5');
  assert.equal(url.searchParams.get('tasks_tab'), 'board');
  assert.equal(url.searchParams.get('tasks_project'), 'HR');
  assert.equal(url.searchParams.has('tasks_section'), false);
  assert.equal(url.searchParams.has('tasks_board'), false);
});

test('уход из «Задач» снимает все метки ссылки (список в App.jsx совпадает)', () => {
  const app = readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8');
  const match = /const TASKS_LINK_QUERY_PARAMS = \[([^\]]*)\]/.exec(app);
  assert.ok(match, 'в App.jsx нет TASKS_LINK_QUERY_PARAMS');
  const names = match[1].split(',').map((item) => item.trim().replace(/^'|'$/g, '')).filter(Boolean);
  assert.deepEqual(names, TASKS_LINK_PARAMS);
  // Снятие стоит в обоих местах, где App переписывает адрес при смене раздела.
  const strips = app.match(/TASKS_LINK_QUERY_PARAMS\.forEach\(\(name\) => url\.searchParams\.delete\(name\)\)/g) || [];
  assert.equal(strips.length, 2);
});
