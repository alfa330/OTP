import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
  TASKS_LINK_PARAMS,
  applyTasksLink,
  boardScopeFromLink,
  boardScopeToLink,
  defaultBoardScope,
  linksToTask,
  projectFromLink,
  projectToLink,
  readTasksLink,
  sectionToLink,
  stripTasksLink,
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

test('без выбора в ссылке: суперадмину — «Все доски», остальным — «Моя доска»', () => {
  // Владелец 01.12.2026: «у суперадминов только сделать автовыбранным Все доски, у
  // остальных сотрудников автовыбранный это Моя доска».
  assert.equal(defaultBoardScope(true), 'all');
  assert.equal(defaultBoardScope(false), 'my');
  assert.equal(defaultBoardScope(), 'my');
  for (const empty of ['', undefined, null, 'что-то']) {
    assert.equal(boardScopeFromLink(empty, { isSuperAdmin: true }), 'all');
    assert.equal(boardScopeFromLink(empty, { isSuperAdmin: false }), 'my');
    assert.equal(boardScopeFromLink(empty), 'my');
  }
  // Выбор в ссылке — сильнее умолчания по роли.
  assert.equal(boardScopeFromLink('my', { isSuperAdmin: true }), 'my');
  assert.equal(boardScopeFromLink('MY', { isSuperAdmin: true }), 'my');
  assert.equal(boardScopeFromLink('all', { isSuperAdmin: false }), 'all');
  assert.equal(boardScopeFromLink('assigned', { isSuperAdmin: true }), 'assigned');
});

test('раздел выбирает доску по роли: суперадмин — по своей роли, не по «админу раздела»', () => {
  const view = readFileSync(new URL('../src/components/tasks/TasksView.jsx', import.meta.url), 'utf8');
  const call = view.slice(view.indexOf('boardScopeFromLink(initialLink.board, {'));
  const args = call.slice(0, call.indexOf('}));'));
  assert.match(args, /isSuperAdmin: normalizeRole\(currentUserRole\) === 'super_admin',/);
  assert.match(args, /canPickPerson: isAdminLikeRole\(currentUserRole\),/);
});

test('выбор доски пишется в ссылку всегда: умолчание у людей разное', () => {
  assert.equal(boardScopeToLink('my'), 'my');
  assert.equal(boardScopeToLink('all'), 'all');
  assert.equal(boardScopeToLink('assigned'), 'assigned');
  assert.equal(boardScopeToLink(''), '');
  // Ссылка открывает у коллеги тот же выбор, какая бы роль у него ни была.
  for (const scope of ['all', 'my', 'assigned']) {
    for (const isSuperAdmin of [true, false]) {
      assert.equal(boardScopeFromLink(boardScopeToLink(scope), { isSuperAdmin }), scope);
    }
  }
});

test('доска сотрудника — номером и только тому, кто выбирает чужие доски', () => {
  assert.equal(boardScopeToLink('person:55'), '55');
  assert.equal(boardScopeFromLink('55', { canPickPerson: true, currentUserId: 1 }), 'person:55');
  // Рядовому ссылка на чужую доску открывает его собственную.
  assert.equal(boardScopeFromLink('55', { canPickPerson: false, currentUserId: 1 }), 'my');
  // Ссылка на свою же доску — «Моя доска»: себя в списке сотрудников нет.
  assert.equal(boardScopeFromLink('55', { canPickPerson: true, currentUserId: 55 }), 'my');
  // Не номер и не известное слово — как без метки: умолчание по роли.
  assert.equal(boardScopeFromLink('person:55', { canPickPerson: true }), 'my');
  assert.equal(boardScopeFromLink('person:55', { canPickPerson: true, isSuperAdmin: true }), 'all');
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

test('ссылка на задачу — только задача, как до 30.11: метки доски не читаются и не пишутся', () => {
  // Ссылки, скопированные с меткой доски, открывают задачу, а доску — свою.
  const empty = { tab: '', project: '', section: '', board: '' };
  assert.deepEqual(readTasksLink('?view=tasks&tasks_tab=board&tasks_project=IT&tasks_board=55&task=HR-2'), empty);
  assert.deepEqual(readTasksLink('?view=tasks&tasks_project=IT&task_id=17'), empty);
  assert.equal(linksToTask(new URLSearchParams('?view=tasks&task=HR-2')), true);
  assert.equal(linksToTask(new URLSearchParams('?view=tasks&task_id=17')), true);
  assert.equal(linksToTask(new URLSearchParams('?view=tasks&tasks_project=HR')), false);

  const url = new URL('https://portal.example/?view=tasks&tasks_tab=board&tasks_project=HR&tasks_section=4&tasks_board=55&task=HR-2');
  stripTasksLink(url);
  assert.equal(url.search, '?view=tasks&task=HR-2');
});

test('«Скопировать ссылку» и адрес открытой карточки снимают метки доски (TasksView.jsx)', () => {
  const view = readFileSync(new URL('../src/components/tasks/TasksView.jsx', import.meta.url), 'utf8');
  const builder = /const buildTaskDeepLink = \(task\) => \{([\s\S]*?)\n\};/.exec(view);
  assert.ok(builder, 'buildTaskDeepLink не найден');
  // Короткая ссылка собирается с нуля: адрес портала и метка задачи (utils/taskLink.js).
  assert.match(builder[1], /buildShortTaskLink\(window\.location\.href, \{ key: taskKeyOf\(task\), id: normalizedTaskId \}\)/);
  // В адресной строке номер задачи — последней меткой: снять и поставить заново.
  const setter = /const setTaskInUrl = \(url, task\) => \{([\s\S]*?)\n\};/.exec(view);
  assert.ok(setter, 'setTaskInUrl не найден');
  assert.match(setter[1], /delete\(TASK_KEY_QUERY_PARAM\);\s*\n\s*url\.searchParams\.delete\(TASK_ID_QUERY_PARAM\);\s*\n\s*if \(key\) url\.searchParams\.set\(TASK_KEY_QUERY_PARAM, key\);/);
  // Эффект адреса: при задаче в адресе — только снять метки, и он перезапускается от карточки.
  assert.match(view, /if \(linksToTask\(url\.searchParams\)\) \{\s*\n\s*stripTasksLink\(url\);/);
  assert.match(view, /drawerTask\?\.id, drawerTask\?\.key, isMobileShell,\s*\n\s*\]\);/);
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

test('«Личная доска» в выборе над доской (IC-8) живёт в ссылке, как остальные', () => {
  assert.equal(boardScopeFromLink('personal'), 'personal');
  assert.equal(boardScopeToLink('personal'), 'personal');
});
