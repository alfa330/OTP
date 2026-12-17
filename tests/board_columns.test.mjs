import test from 'node:test';
import assert from 'node:assert/strict';

import {
  BOARD_COLUMNS,
  BOARD_COLUMN_STATE,
  columnOfTask,
  hasFiredParticipant,
  isTaskIrrelevant,
  lifecycleColumnOfTask,
  mergeBoardRows,
  overrideFromServer,
  resolveBoardDrop,
  sendBoardMove,
  transientColumnsKnown,
  visibleBoardColumns,
} from '../src/components/tasks/boardColumns.js';
import { BOARD_COLUMN_QUERY } from '../src/components/tasks/boardQuery.js';

const ids = (columns) => columns.map((column) => column.id);

const ASSIGNEE = 10;
const BOSS = 20;
const STRANGER = 30;

// Задачу поручил BOSS, делает ASSIGNEE.
const taskIn = (status, extra = {}) => ({
  id: 401,
  status,
  is_backlog: false,
  creator: { id: BOSS },
  assignees: [{ id: ASSIGNEE }],
  ...extra,
});
const as = (userId, extra = {}) => ({ currentUserId: userId, isAdmin: false, isSupervisor: false, ...extra });

test('колонки идут в порядке владельца, за «Готово» — только «Неактуальные»', () => {
  assert.deepEqual(
    BOARD_COLUMNS.map((column) => column.title),
    ['Новая', 'Бэклог', 'В работе', 'Возвращено на доработку', 'На проверке', 'Готово', 'Неактуальные'],
  );
});

test('запросы колонок идут в том же порядке, что и колонки', () => {
  assert.deepEqual(Object.keys(BOARD_COLUMN_QUERY), ids(BOARD_COLUMNS));
});

test('задача ложится в колонку по статусу, возвращённая — во временную', () => {
  assert.equal(columnOfTask({ status: 'assigned' }), 'todo');
  assert.equal(columnOfTask({ status: 'assigned', is_backlog: true }), 'backlog');
  assert.equal(columnOfTask({ status: 'in_progress' }), 'progress');
  assert.equal(columnOfTask({ status: 'returned' }), 'returned');
  assert.equal(columnOfTask({ status: 'completed' }), 'review');
  assert.equal(columnOfTask({ status: 'accepted' }), 'done');
});

test('сервер отдаёт задачу ровно той колонке, в которую её кладёт доска', () => {
  // Разъедься срез и раскладка — карточка пропала бы с доски или встала в двух местах.
  // Без параметра irrelevant сервер неактуальные отсекает (get_tasks_for_requester).
  const selects = (query, task) => {
    const irrelevant = query.irrelevant || 'exclude';
    if (irrelevant === 'only' && !task.irrelevant) return false;
    if (irrelevant === 'exclude' && task.irrelevant) return false;
    if (query.backlog === 'only' && !task.is_backlog) return false;
    if (query.backlog === 'exclude' && task.is_backlog) return false;
    return !query.status || query.status.split(',').includes(task.status);
  };
  const lifecycle = [
    { status: 'assigned', is_backlog: false },
    { status: 'assigned', is_backlog: true },
    { status: 'in_progress', is_backlog: false },
    { status: 'returned', is_backlog: false },
    { status: 'completed', is_backlog: false },
    { status: 'accepted', is_backlog: false },
  ];
  // Неактуальная — с любым статусом, и из бэклога тоже, — только в своей колонке.
  const irrelevant = lifecycle.map((task) => ({ ...task, irrelevant: { comment: 'Не нужна' } }));
  [...lifecycle, ...irrelevant].forEach((task) => {
    const holders = Object.entries(BOARD_COLUMN_QUERY)
      .filter(([, query]) => selects(query, task))
      .map(([columnId]) => columnId);
    assert.deepEqual(holders, [columnOfTask(task)], JSON.stringify(task));
  });
});

test('«Возвращено на доработку» и «Неактуальные» стоят на доске, только пока в них есть задачи', () => {
  assert.deepEqual(ids(visibleBoardColumns(() => 0)), ['todo', 'backlog', 'progress', 'review', 'done']);
  assert.deepEqual(
    ids(visibleBoardColumns((columnId) => (columnId === 'returned' ? 1 : 0))),
    ['todo', 'backlog', 'progress', 'returned', 'review', 'done'],
  );
  assert.deepEqual(
    ids(visibleBoardColumns((columnId) => (columnId === 'irrelevant' ? 2 : 0))),
    ['todo', 'backlog', 'progress', 'review', 'done', 'irrelevant'],
  );
  // Временные — только они: пустые постоянные колонки остаются на месте.
  assert.deepEqual(
    BOARD_COLUMNS.filter((column) => column.transient).map((column) => column.id),
    ['returned', 'irrelevant'],
  );
});

test('суперадмину «Неактуальные» стоят и пустыми — туда переносить первую карточку', () => {
  assert.deepEqual(
    ids(visibleBoardColumns(() => 0, { isSuperAdmin: true })),
    ['todo', 'backlog', 'progress', 'review', 'done', 'irrelevant'],
  );
  // Пустой возврат суперадмину не нужен: бросать туда переносом некуда и незачем.
  assert.equal(ids(visibleBoardColumns(() => 0, { isSuperAdmin: true })).includes('returned'), false);
});

test('после полной загрузки доска ждёт ответа по временной колонке — без сдвига соседей', () => {
  const reset = Object.fromEntries(BOARD_COLUMNS.map((column) => [
    column.id, { tasks: [], total: 0, loading: true, fetched: false },
  ]));
  assert.equal(transientColumnsKnown(reset), false);
  const answered = { tasks: [], total: 0, loading: false, fetched: true };
  // Ответили обе временные — пустые или нет, раскладка колонок уже известна.
  assert.equal(transientColumnsKnown({ ...reset, returned: answered, irrelevant: answered }), true);
  // Ответила одна — вторая ещё может появиться и сдвинуть соседей.
  assert.equal(transientColumnsKnown({ ...reset, returned: answered }), false);
  assert.equal(transientColumnsKnown({ ...reset, irrelevant: answered }), false);
  // Запрос сорвался — доску не держим вечным скелетоном.
  const failed = { tasks: [], total: 0, loading: false, fetched: false };
  assert.equal(transientColumnsKnown({ ...reset, returned: failed, irrelevant: failed }), true);
  // Перезагрузка после действия: ответ уже был, скелетон не нужен.
  const reloading = { tasks: [], total: 1, loading: true, fetched: true };
  assert.equal(transientColumnsKnown({ ...reset, returned: reloading, irrelevant: reloading }), true);
  // Постоянные колонки раскладку не меняют и доску не держат.
  assert.equal(transientColumnsKnown({ ...reset, todo: { tasks: [], total: 3, loading: false, fetched: true } }), false);
});

test('поручитель возвращает сданное или принятое переносом во временную колонку', () => {
  assert.deepEqual(resolveBoardDrop(taskIn('completed'), 'returned', as(BOSS)), { type: 'status', action: 'returned' });
  assert.deepEqual(resolveBoardDrop(taskIn('accepted'), 'returned', as(BOSS)), { type: 'status', action: 'returned' });
});

test('пока временной колонки нет, сданное, брошенное в «В работе», тоже уходит на доработку', () => {
  assert.deepEqual(resolveBoardDrop(taskIn('completed'), 'progress', as(BOSS)), { type: 'status', action: 'returned' });
  // А принятое оттуда же — возобновляется, как и раньше.
  assert.deepEqual(resolveBoardDrop(taskIn('accepted'), 'progress', as(BOSS)), { type: 'status', action: 'reopened' });
});

test('вернуть на доработку нельзя ни своё, ни не сданное', () => {
  const own = resolveBoardDrop(taskIn('completed'), 'returned', as(ASSIGNEE));
  assert.equal(own.type, 'blocked');
  assert.match(own.reason, /кто поручил/);
  ['assigned', 'in_progress'].forEach((status) => {
    const decision = resolveBoardDrop(taskIn(status), 'returned', as(BOSS));
    assert.equal(decision.type, 'blocked', status);
    assert.match(decision.reason, /только сданную/);
  });
  assert.equal(resolveBoardDrop(taskIn('assigned', { is_backlog: true }), 'returned', as(BOSS)).type, 'blocked');
});

test('возвращённую исполнитель берёт в работу или сразу сдаёт', () => {
  assert.deepEqual(resolveBoardDrop(taskIn('returned'), 'progress', as(ASSIGNEE)), { type: 'status', action: 'in_progress' });
  assert.deepEqual(resolveBoardDrop(taskIn('returned'), 'review', as(ASSIGNEE)), { type: 'status', action: 'completed' });
  // Не исполнитель — ни то, ни другое.
  assert.equal(resolveBoardDrop(taskIn('returned'), 'progress', as(BOSS)).type, 'blocked');
  assert.equal(resolveBoardDrop(taskIn('returned'), 'review', as(STRANGER, { isAdmin: true })).type, 'blocked');
});

test('из временной колонки не уйти в «Новую», «Бэклог» и «Готово»', () => {
  ['todo', 'backlog', 'done'].forEach((column) => {
    assert.equal(resolveBoardDrop(taskIn('returned'), column, as(BOSS)).type, 'blocked', column);
    assert.equal(resolveBoardDrop(taskIn('returned'), column, as(ASSIGNEE)).type, 'blocked', column);
  });
  assert.deepEqual(resolveBoardDrop(taskIn('returned'), 'returned', as(ASSIGNEE)), { type: 'noop' });
});

test('«Новая» принимает задачу только из бэклога', () => {
  assert.deepEqual(
    resolveBoardDrop(taskIn('assigned', { is_backlog: true }), 'todo', as(ASSIGNEE)),
    { type: 'board', patch: { is_backlog: false } },
  );
  const started = resolveBoardDrop(taskIn('in_progress'), 'todo', as(BOSS, { isAdmin: true }));
  assert.equal(started.type, 'blocked');
  assert.match(started.reason, /возврат на доработку/);
  assert.deepEqual(
    resolveBoardDrop(taskIn('assigned'), 'backlog', as(BOSS)),
    { type: 'board', patch: { is_backlog: true } },
  );
});

test('на проверку — только из работы, и только исполнителем', () => {
  assert.deepEqual(resolveBoardDrop(taskIn('in_progress'), 'review', as(ASSIGNEE)), { type: 'status', action: 'completed' });
  assert.equal(resolveBoardDrop(taskIn('assigned'), 'review', as(ASSIGNEE)).type, 'blocked');
  assert.equal(resolveBoardDrop(taskIn('in_progress'), 'review', as(BOSS)).type, 'blocked');
});

test('задачу коллеги-СВ не двигают никуда, даже во временную колонку', () => {
  const observed = taskIn('completed', { viewer_is_observer: true });
  BOARD_COLUMNS.forEach((column) => {
    if (column.id === 'review') return;
    assert.equal(resolveBoardDrop(observed, column.id, as(BOSS)).type, 'blocked', column.id);
  });
});

/* Правка карточки после ответа сервера держится его значениями: задачу в ту же
   секунду могли взять в работу — балл записан, а в бэклог она не ушла. С догадкой
   фронта правка не сошлась бы со строкой доски и держала бы карточку в «Бэклоге». */
test('оптимистичная правка после ответа — значениями сервера', () => {
  const guess = { priority_score: 2, is_backlog: true };
  const server = { task_id: 7, priority_score: 2, is_backlog: false, status: 'in_progress', score_move: null };
  assert.deepEqual(overrideFromServer(guess, server), { priority_score: 2, is_backlog: false });
  // Карточка с такой правкой стоит там же, где задача на деле.
  assert.equal(columnOfTask({ status: 'in_progress', ...overrideFromServer(guess, server) }), 'progress');
  // Поля, которых сервер не вернул, остаются как были; лишних не добавляется.
  assert.deepEqual(overrideFromServer({ backlog_rank: 2.5 }, { task_id: 7 }), { backlog_rank: 2.5 });
  assert.deepEqual(overrideFromServer({ is_backlog: true }, { is_backlog: true, backlog_rank: 9 }), { is_backlog: true });
  // Нечего сверять — правка как есть.
  assert.deepEqual(overrideFromServer(guess, null), guess);
  assert.equal(overrideFromServer(null, server), null);
});

/* Карточки уволенных (владелец, 17.11.2026): двигать их по циклу некому — брать в
   работу и сдавать может только исполнитель, — поэтому суперадмин переносит их в
   любую колонку одним шагом, и карточка встаёт ровно туда, куда её бросили. */
const FIRED = 11;
const ACTIVE = 12;
const firedTaskIn = (status, extra = {}) => taskIn(status, {
  assignees: [{ id: FIRED, is_fired: true }],
  ...extra,
});
const superAdmin = (extra = {}) => as(STRANGER, { isAdmin: true, isSuperAdmin: true, ...extra });
const STARTS = [
  ['assigned', {}],
  ['assigned', { is_backlog: true }],
  ['in_progress', {}],
  ['returned', {}],
  ['completed', {}],
  ['accepted', {}],
];

// Колонки цикла — куда суперадмин переносит карточку уволенного. «Неактуальные» —
// не состояние задачи, а отметка поверх него: туда переносят своим путём.
const LIFECYCLE_COLUMNS = BOARD_COLUMNS.filter((column) => column.id !== 'irrelevant');

test('состояние колонки ставит карточку ровно в неё', () => {
  assert.deepEqual(Object.keys(BOARD_COLUMN_STATE), ids(LIFECYCLE_COLUMNS));
  LIFECYCLE_COLUMNS.forEach((column) => {
    assert.equal(columnOfTask(BOARD_COLUMN_STATE[column.id]), column.id, column.id);
    // И это тот же срез, что сервер отдаёт колонке.
    const query = BOARD_COLUMN_QUERY[column.id];
    const state = BOARD_COLUMN_STATE[column.id];
    assert.equal(query.backlog === 'only', state.is_backlog, column.id);
    if (query.status) assert.equal(query.status, state.status, column.id);
  });
});

test('карточка уволенного — уволен исполнитель, постановщик или поручитель', () => {
  assert.equal(hasFiredParticipant(firedTaskIn('assigned')), true);
  // Хватает одного из нескольких исполнителей.
  assert.equal(hasFiredParticipant(taskIn('assigned', {
    assignees: [{ id: ACTIVE }, { id: FIRED, is_fired: true }],
  })), true);
  // Уволенный постановщик держит задачу «На проверке» (задача 332).
  assert.equal(hasFiredParticipant(taskIn('completed', { creator: { id: BOSS, is_fired: true } })), true);
  assert.equal(hasFiredParticipant(taskIn('completed', { requested_by: { id: BOSS, is_fired: true } })), true);
  assert.equal(hasFiredParticipant(taskIn('assigned')), false);
  assert.equal(hasFiredParticipant(taskIn('assigned', { requested_by: { name: 'Клиент', source: 'external' } })), false);
  // Ответ без состава — по единственному исполнителю.
  assert.equal(hasFiredParticipant({ status: 'assigned', assignee: { id: FIRED, is_fired: true } }), true);
  assert.equal(hasFiredParticipant(null), false);
});

test('суперадмин переносит карточку уволенного из любой колонки в любую другую', () => {
  STARTS.forEach(([status, extra]) => {
    const task = firedTaskIn(status, extra);
    const from = columnOfTask(task);
    LIFECYCLE_COLUMNS.forEach((column) => {
      const decision = resolveBoardDrop(task, column.id, superAdmin());
      const label = `${from} → ${column.id}`;
      if (column.id === from) assert.deepEqual(decision, { type: 'noop' }, label);
      else assert.deepEqual(decision, { type: 'move', column: column.id }, label);
    });
  });
});

test('суперадмин переносит и свою задачу с уволенным соисполнителем, и любую чужую', () => {
  const shared = taskIn('in_progress', { assignees: [{ id: STRANGER }, { id: FIRED, is_fired: true }] });
  assert.deepEqual(resolveBoardDrop(shared, 'done', superAdmin()), { type: 'move', column: 'done' });
  assert.deepEqual(resolveBoardDrop(firedTaskIn('assigned'), 'review', superAdmin({ currentUserId: BOSS })),
    { type: 'move', column: 'review' });
});

test('без суперадмина и без уволенного — прежние правила цикла', () => {
  // Админ, не суперадмин: карточка уволенного по-прежнему ждёт исполнителя.
  const admin = as(STRANGER, { isAdmin: true });
  assert.equal(resolveBoardDrop(firedTaskIn('assigned'), 'progress', admin).type, 'blocked');
  assert.equal(resolveBoardDrop(firedTaskIn('in_progress'), 'review', admin).type, 'blocked');
  assert.equal(resolveBoardDrop(firedTaskIn('assigned'), 'done', admin).type, 'blocked');
  // Приёмка админом — как была: это его право и без увольнения.
  assert.deepEqual(resolveBoardDrop(firedTaskIn('completed'), 'done', admin), { type: 'status', action: 'accepted' });
  // Суперадмин и работающий исполнитель: цикл двигает исполнитель.
  assert.equal(resolveBoardDrop(taskIn('assigned'), 'progress', superAdmin()).type, 'blocked');
  assert.equal(resolveBoardDrop(taskIn('assigned'), 'done', superAdmin()).type, 'blocked');
  assert.deepEqual(resolveBoardDrop(taskIn('completed'), 'done', superAdmin()), { type: 'status', action: 'accepted' });
  // Уволен постановщик, но переносит не суперадмин — цикл: админ-исполнитель свою
  // работу не принимает, админ со стороны принимает как раньше.
  const firedBoss = taskIn('completed', { creator: { id: BOSS, is_fired: true } });
  assert.equal(resolveBoardDrop(firedBoss, 'done', as(ASSIGNEE, { isAdmin: true })).type, 'blocked');
  assert.deepEqual(resolveBoardDrop(firedBoss, 'done', admin), { type: 'status', action: 'accepted' });
  // Неизвестная колонка — не перенос.
  assert.equal(resolveBoardDrop(firedTaskIn('assigned'), 'archive', superAdmin()).type, 'blocked');
});

test('задача коллеги-СВ остаётся только на просмотр', () => {
  const observed = firedTaskIn('assigned', { viewer_is_observer: true });
  assert.equal(resolveBoardDrop(observed, 'done', superAdmin()).type, 'blocked');
});

/* Колонки после действия перечитываются каждая своим запросом. Замер на стенде
   (17.11.2026): перенесённая карточка уходила из ответа старой колонки на 10–33 мс
   раньше, чем приходила в ответе новой, и на кадр-два пропадала с доски. */
test('карточка с правкой не пропадает с доски, пока колонки дочитываются', () => {
  const stale = { id: 906, status: 'in_progress', is_backlog: false };
  const other = { id: 5, status: 'in_progress', is_backlog: false };
  const kept = new Map([['906', stale]]);
  const overrides = { 906: { status: 'completed', is_backlog: false } };
  const state = (progress, review, reviewLoading) => ({
    todo: { tasks: [], loading: false },
    progress: { tasks: progress, loading: false },
    review: { tasks: review, loading: reviewLoading },
  });
  const ids906 = (rows) => rows.filter((row) => row.id === 906);

  // «В работе» уже перечитана без неё, «На проверке» ещё в пути — строка держится.
  assert.deepEqual(ids906(mergeBoardRows(state([other], [], true), overrides, kept)), [stale]);
  // Пришла и «На проверке» — на доске свежая строка сервера, прежняя не нужна.
  const fresh = { id: 906, status: 'completed', is_backlog: false };
  assert.deepEqual(ids906(mergeBoardRows(state([other], [fresh], false), overrides, kept)), [fresh]);
  // Пока свежая строка есть хоть в одной колонке, прежняя её не заменяет.
  assert.deepEqual(ids906(mergeBoardRows(state([other], [fresh], true), overrides, kept)), [fresh]);
  // Все колонки дочитаны, а её нет — ушла за порцию колонки: не показываем.
  assert.deepEqual(ids906(mergeBoardRows(state([other], [], false), overrides, kept)), []);
  // Без правки прежняя строка не нужна — даже пока колонки грузятся.
  assert.deepEqual(ids906(mergeBoardRows(state([other], [], true), {}, kept)), []);
  // Без запомненных строк — просто объединение колонок.
  assert.deepEqual(mergeBoardRows(state([other], [], true), overrides, null), [other]);
});

test('перенос уходит на сервер с той колонкой, куда бросили; отказ снимает правку', async () => {
  const calls = [];
  const item = { task_id: 401, status: 'accepted', is_backlog: false };
  const task = firedTaskIn('assigned');
  assert.deepEqual(await sendBoardMove(async (...args) => { calls.push(args); return item; }, task, 'done'), [item]);
  assert.deepEqual(calls, [[task, 'done']]);
  // Ручка вернула false (сервер отказал) — для доски это отказ, а не «записано».
  assert.equal(await sendBoardMove(async () => false, task, 'done'), false);
  assert.equal(await sendBoardMove(async () => null, task, 'done'), false);
});

/* Задача 332 (18.11.2026): её поставила уволенная СВ, исполнители — два суперадмина,
   задача сдана. Принять итог может только постановщик, а исполнитель свою работу
   себе не принимает — карточка стояла «На проверке» навсегда. */
test('суперадмин-исполнитель закрывает сданную задачу уволенного постановщика', () => {
  const SECOND_SUPER = 40;
  const task332 = taskIn('completed', {
    creator: { id: BOSS, is_fired: true },
    assignees: [{ id: STRANGER }, { id: SECOND_SUPER }],
  });
  // По циклу — отказ: это своя работа.
  assert.equal(resolveBoardDrop(task332, 'done', as(STRANGER, { isAdmin: true })).type, 'blocked');
  // Суперадмин переносит в любую колонку.
  ['done', 'progress', 'todo', 'backlog'].forEach((column) => {
    assert.deepEqual(resolveBoardDrop(task332, column, superAdmin()), { type: 'move', column }, column);
  });
  // Уволенный поручитель — то же самое.
  const firedRequester = taskIn('completed', { requested_by: { id: BOSS, is_fired: true }, assignees: [{ id: STRANGER }] });
  assert.deepEqual(resolveBoardDrop(firedRequester, 'done', superAdmin()), { type: 'move', column: 'done' });
});

test('чужую личную задачу (IC-8) не переносят — она только для просмотра', () => {
  const personal = taskIn('assigned', { viewer_is_observer: true, project: { id: 9, board_type: 'personal' } });
  const decision = resolveBoardDrop(personal, 'progress', as(BOSS, { isSuperAdmin: true }));
  assert.equal(decision.type, 'blocked');
  assert.match(decision.reason, /личная задача сотрудника/);
  // Задача коллеги — прежние слова.
  const colleague = resolveBoardDrop(taskIn('assigned', { viewer_is_observer: true }), 'progress', as(BOSS));
  assert.match(colleague.reason, /задача коллеги/);
});

/* «Неактуальные» (владелец 17.12.2026: «колонку неактуальные, чтобы суперадмины могли
   их туда переносить с комментарием»). Отметка поверх статуса: статус хранится, и
   вернувшаяся задача встаёт туда, откуда ушла. */
const irrelevantTaskIn = (status, extra = {}) => taskIn(status, {
  irrelevant: { at: '2026-12-17T10:00:00', by: { id: STRANGER, name: 'Суперадмин' }, comment: 'Не нужна' },
  ...extra,
});
const markingSuperAdmin = (extra = {}) => superAdmin({ canMarkIrrelevant: true, ...extra });

test('неактуальная задача стоит в «Неактуальных» с любым статусом, а помнит свою колонку', () => {
  STARTS.forEach(([status, extra]) => {
    const task = irrelevantTaskIn(status, extra);
    assert.equal(isTaskIrrelevant(task), true);
    assert.equal(columnOfTask(task), 'irrelevant');
    assert.equal(lifecycleColumnOfTask(task), columnOfTask(taskIn(status, extra)));
  });
  assert.equal(isTaskIrrelevant(taskIn('assigned', { irrelevant: null })), false);
  assert.equal(columnOfTask(taskIn('assigned', { irrelevant: null })), 'todo');
});

test('суперадмин переносит в «Неактуальные» задачу из любой колонки — через окно комментария', () => {
  STARTS.forEach(([status, extra]) => {
    assert.deepEqual(resolveBoardDrop(taskIn(status, extra), 'irrelevant', markingSuperAdmin()), { type: 'irrelevant' });
  });
  // И карточку уволенного — тоже своим путём, а не переносом уволенного.
  assert.deepEqual(resolveBoardDrop(firedTaskIn('in_progress'), 'irrelevant', markingSuperAdmin()), { type: 'irrelevant' });
});

test('обратно — только в ту колонку, где задача стояла', () => {
  STARTS.forEach(([status, extra]) => {
    const task = irrelevantTaskIn(status, extra);
    const home = lifecycleColumnOfTask(task);
    BOARD_COLUMNS.forEach((column) => {
      const decision = resolveBoardDrop(task, column.id, markingSuperAdmin());
      const label = `irrelevant(${status}) → ${column.id}`;
      if (column.id === 'irrelevant') assert.deepEqual(decision, { type: 'noop' }, label);
      else if (column.id === home) assert.deepEqual(decision, { type: 'restore' }, label);
      else {
        assert.equal(decision.type, 'blocked', label);
        assert.match(decision.reason, new RegExp(BOARD_COLUMNS.find((c) => c.id === home).title), label);
      }
    });
  });
  // Карточку уволенного из «Неактуальных» не разбрасывают по колонкам: сначала вернуть.
  const fired = irrelevantTaskIn('in_progress', { assignees: [{ id: FIRED, is_fired: true }] });
  assert.equal(resolveBoardDrop(fired, 'done', markingSuperAdmin()).type, 'blocked');
});

test('кроме суперадмина в «Неактуальные» и обратно не переносит никто', () => {
  const people = [
    as(ASSIGNEE),
    as(BOSS),
    as(STRANGER, { isAdmin: true }),
    as(STRANGER, { isSupervisor: true }),
    // Суперадмин без обработчика переноса (раздел его не подключил) — тоже нет.
    superAdmin(),
  ];
  people.forEach((ctx) => {
    const into = resolveBoardDrop(taskIn('in_progress'), 'irrelevant', ctx);
    assert.equal(into.type, 'blocked', JSON.stringify(ctx));
    assert.match(into.reason, /только суперадмин/);
    const back = resolveBoardDrop(irrelevantTaskIn('in_progress'), 'progress', ctx);
    assert.equal(back.type, 'blocked', JSON.stringify(ctx));
  });
});

test('задачу коллеги и чужую личную в «Неактуальные» не переносят — они только для просмотра', () => {
  const observed = taskIn('in_progress', { viewer_is_observer: true });
  assert.equal(resolveBoardDrop(observed, 'irrelevant', markingSuperAdmin()).type, 'blocked');
});

test('возврат правкой { irrelevant: null } ставит карточку в её колонку сразу', () => {
  const task = irrelevantTaskIn('completed');
  assert.equal(columnOfTask({ ...task, ...{ irrelevant: null } }), 'review');
  // Сервер вернул записанное — правка держится его значением.
  assert.deepEqual(overrideFromServer({ irrelevant: null }, { task_id: 401, irrelevant: null, status: 'completed' }),
    { irrelevant: null });
});
