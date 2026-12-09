import test from 'node:test';
import assert from 'node:assert/strict';

import {
  TASK_PROJECT_ALL,
  TASK_PROJECT_NONE,
  buildProjectOptions,
  creatableProjects,
  hasProjectBoards,
  isOwnPersonalBoard,
  isPersonalBoard,
  onlyOwnPersonalBoard,
  requiresProjectChoice,
  sortPersonalBoards,
  boardLeadLabel,
  isLeadOnlyProject,
  joinRequestState,
  joinRowNote,
  joinableBoards,
  manageableProjects,
  mergeSelectedProject,
  pendingJoinRequests,
  normalizeProjectValue,
  TASK_SECTION_ALL,
  TASK_SECTION_NONE,
  TASK_SECTION_PERSONAL,
  isPersonalSectionView,
  normalizeSectionValue,
  buildSectionOptions,
  resolveSectionFilter,
  sectionQueryParams,
  normalizeTaskKey,
  projectLabel,
  projectQueryParams,
  PROJECT_CODE_RE,
  projectCodeIssue,
  resolveComposerProject,
  resolveInitialProject,
  taskKeyOf,
  watcherCandidates,
} from '../src/components/tasks/taskProjects.js';
import { boardQueryParams, scopeQueryParams } from '../src/components/tasks/boardQuery.js';
import { findFocusTask, planTaskFocus, taskBellFocus } from '../src/components/tasks/taskFocus.js';

const HR = {
  id: 1, code: 'HR', name: 'HR отдел', can_create: true, is_archived: false, task_count: 3,
  members: [
    { id: 98, name: 'Кадрова Камила', access_level: 'member' },
    { id: 99, name: 'Кадров Кайрат', access_level: 'board' },
    { id: 7, name: 'Бухов Борис', access_level: 'board' },
  ],
};
const ACC = { id: 3, code: 'ACC', name: 'Бухгалтерия', can_create: true, is_archived: false, members: [] };
// Видна только потому, что в ней лежит моя задача: ставить туда нельзя.
const FIN = { id: 2, code: 'FIN', name: 'Фин отдел', can_create: false, is_archived: false, access: null };
const OLD = { id: 9, code: 'MKT', name: 'Маркетинг', can_create: false, is_archived: true, members: [] };
// Архивная, но с задачами — её доску надо где-то смотреть.
const ARCHIVED_WITH_TASKS = { id: 8, code: 'ITH', name: 'IT Helpdesk', can_create: false, is_archived: true, task_count: 4 };
const PROJECTS = [HR, ACC, FIN, OLD];

test('«Все проекты» — это отсутствие фильтра, а не значение для сервера', () => {
  assert.deepEqual(projectQueryParams(TASK_PROJECT_ALL), {});
  assert.deepEqual(projectQueryParams(null), {});
  assert.deepEqual(projectQueryParams(''), {});
});

test('проект и «без проекта» уходят в project_id', () => {
  assert.deepEqual(projectQueryParams(1), { project_id: '1' });
  assert.deepEqual(projectQueryParams('1'), { project_id: '1' });
  assert.deepEqual(projectQueryParams(TASK_PROJECT_NONE), { project_id: 'none' });
});

test('мусор из localStorage не уезжает в запрос', () => {
  assert.equal(normalizeProjectValue('чепуха'), TASK_PROJECT_ALL);
  assert.equal(normalizeProjectValue('-4'), TASK_PROJECT_ALL);
  assert.equal(normalizeProjectValue('1.5'), TASK_PROJECT_ALL);
  assert.deepEqual(projectQueryParams('0'), {});
});

test('доска и выгрузка несут проект одним и тем же правилом', () => {
  assert.deepEqual(scopeQueryParams('all', '3'), { project_id: '3' });
  assert.deepEqual(scopeQueryParams('my', '3'), { project_id: '3', mine: 'any' });
  const column = boardQueryParams({ scope: 'all', mode: 'board', column: 'todo', limit: 20, offset: 0, projectId: 'none' });
  assert.equal(column.project_id, 'none');
  assert.equal(column.status, 'assigned');
  assert.equal(boardQueryParams({ scope: 'all', mode: 'board', limit: 20, offset: 0 }).project_id, undefined);
});

test('варианты: «Все» сверху, «Без проекта» снизу, архив скрыт, порядок и подпись — по ключу', () => {
  const options = buildProjectOptions(PROJECTS, 2, TASK_PROJECT_ALL);
  assert.deepEqual(options.map((option) => option.value), [TASK_PROJECT_ALL, '3', '2', '1', TASK_PROJECT_NONE]);
  assert.equal(options[1].label, 'ACC · Бухгалтерия');
  assert.equal(projectLabel({ id: 5 }), 'Проект №5');
});

test('выбранный архивный проект и выбранное «Без проекта» не пропадают из списка', () => {
  assert.ok(buildProjectOptions(PROJECTS, 0, '9').some((option) => option.value === '9'));
  assert.ok(buildProjectOptions(PROJECTS, 0, TASK_PROJECT_NONE).some((option) => option.value === TASK_PROJECT_NONE));
  assert.equal(buildProjectOptions(PROJECTS, 0, TASK_PROJECT_ALL).some((option) => option.value === TASK_PROJECT_NONE), false);
});

test('переключатель нужен, только когда есть живая доска', () => {
  assert.equal(hasProjectBoards([]), false);
  assert.equal(hasProjectBoards([OLD]), false);
  assert.equal(hasProjectBoards(PROJECTS), true);
});

test('на входе: сохранённый выбор → доска своего отдела → все', () => {
  assert.equal(resolveInitialProject(PROJECTS, 1, ''), '1');
  assert.equal(resolveInitialProject(PROJECTS, 1, '3'), '3');
  assert.equal(resolveInitialProject(PROJECTS, 1, TASK_PROJECT_ALL), TASK_PROJECT_ALL);
  // Устаревший выбор (проект в архиве, человека сняли с доски) раздел не сужает.
  assert.equal(resolveInitialProject(PROJECTS, 1, '9'), '1');
  assert.equal(resolveInitialProject(PROJECTS, null, '777'), TASK_PROJECT_ALL);
  assert.equal(resolveInitialProject([], 1, '1'), TASK_PROJECT_ALL);
  // «Без проекта» помним, только пока такие задачи есть.
  assert.equal(resolveInitialProject(PROJECTS, null, TASK_PROJECT_NONE, 4), TASK_PROJECT_NONE);
  assert.equal(resolveInitialProject(PROJECTS, null, TASK_PROJECT_NONE, 0), TASK_PROJECT_ALL);
});

test('в форму — только доски, куда можно ставить, и подставляется открытая', () => {
  assert.deepEqual(creatableProjects(PROJECTS).map((project) => project.code), ['ACC', 'HR']);
  assert.equal(resolveComposerProject(PROJECTS, { boardValue: '1' }), '1');
  // Открыта доска, куда ставить нельзя, — берём последнюю, куда ставили.
  assert.equal(resolveComposerProject(PROJECTS, { boardValue: '2', lastUsed: '3' }), '3');
  assert.equal(resolveComposerProject(PROJECTS, { boardValue: 'all', lastUsed: '9', defaultProjectId: 1 }), '1');
  assert.equal(resolveComposerProject(PROJECTS, { boardValue: 'all' }), '');
  assert.equal(resolveComposerProject([], { boardValue: '1' }), '');
});

// Все, кому открыт раздел «Задачи» (candidates с сервера), — из них зовут наблюдателей.
const SECTION_PEOPLE = [
  { id: 98, name: 'Кадрова Камила', department: 'HR' },
  { id: 99, name: 'Кадров Кайрат', department: 'HR' },
  { id: 7, name: 'Бухов Борис', department: 'Бухгалтерия' },
  { id: 55, name: 'Сервисов Самат', department: 'СЗоВ' },
];

test('наблюдатель (01.12.2026) — любой из людей раздела, кроме исполнителей и себя', () => {
  // Человек не из доски HR (55, СЗоВ) — тоже кандидат: наблюдение открывает задачу само.
  assert.deepEqual(watcherCandidates(SECTION_PEOPLE).map((person) => person.id), [98, 99, 7, 55]);
  assert.deepEqual(watcherCandidates(SECTION_PEOPLE, ['98', 7]).map((person) => person.id), [99, 55]);
  assert.deepEqual(watcherCandidates(null), []);
  // Состав доски больше не источник: уровень «доска» ничего не решает.
  assert.deepEqual(watcherCandidates(HR).map((person) => person.id), []);
});

test('доска, которую ведёшь как руководитель, но где тебя нет, — в переключателе, но не в форме', () => {
  // Владелец 01.12.2026: «руководитель отдела должна видеть все задачи по своему проекту».
  const LEAD_ONLY = { id: 12, code: 'SALES', name: 'ОП', access: 'lead', can_create: false, is_archived: false };
  assert.equal(isLeadOnlyProject(LEAD_ONLY), true);
  assert.equal(isLeadOnlyProject(HR), false);
  assert.deepEqual(buildProjectOptions([HR, LEAD_ONLY]).map((option) => option.value), ['all', '1', '12']);
  // Только такие доски — переключатель всё равно нужен: на доске видны все задачи.
  assert.equal(hasProjectBoards([LEAD_ONLY]), true);
  // Доска своего отдела с сервера открывается на входе и у руководителя вне состава.
  assert.equal(resolveInitialProject([LEAD_ONLY], 12, ''), '12');
  assert.equal(resolveInitialProject([LEAD_ONLY], null, '12'), '12');
  // Ставить задачи на неё он не может — это решает состав.
  assert.deepEqual(creatableProjects([LEAD_ONLY]), []);
  // Пустая архивная доска руководителя — пункт в никуда, как у всех.
  const LEAD_ARCHIVED = { ...LEAD_ONLY, id: 13, is_archived: true, task_count: 0 };
  assert.deepEqual(buildProjectOptions([LEAD_ARCHIVED]).map((option) => option.value), ['all']);
});

test('окно «Доски»: что человек ведёт, ждущие заявки очередью, судьба своих заявок', () => {
  const led = { id: 4, code: 'SALES', name: 'ОП', can_manage_members: true, pending_requests: [
    { id: 31, created_at: '2026-12-01T10:00:00', user: { id: 5, name: 'Пятый' } },
  ] };
  const admin = { id: 1, code: 'HR', name: 'HR отдел', can_manage_members: true, pending_requests: [
    { id: 30, created_at: '2026-11-30T09:00:00', user: { id: 6, name: 'Шестой' } },
    { id: 32, created_at: '2026-12-01T10:00:00', user: { id: 7, name: 'Седьмой' } },
  ] };
  const member = { id: 2, code: 'ACC', name: 'Бухгалтерия', can_manage_members: false,
    pending_requests: [{ id: 99, created_at: '2026-11-01T00:00:00', user: { id: 8 } }] };
  assert.deepEqual(manageableProjects([led, member, admin]).map((project) => project.code), ['HR', 'SALES']);
  // Давние первыми; при равном времени — по номеру; чужие доски не попадают.
  assert.deepEqual(pendingJoinRequests([led, member, admin]).map((request) => request.id), [30, 31, 32]);
  assert.deepEqual(pendingJoinRequests([led])[0].project, { id: 4, code: 'SALES', name: 'ОП' });

  assert.equal(joinRequestState({ request: { status: 'pending' } }), 'pending');
  assert.equal(joinRequestState({ request: { status: 'declined' } }), 'declined');
  assert.equal(joinRequestState({ request: { status: 'cancelled' } }), 'none');
  assert.equal(joinRequestState({ request: null }), 'none');
  assert.equal(boardLeadLabel({ lead: { id: 3, name: 'Главов Глеб' } }), 'Руководитель: Главов Глеб');
  assert.match(boardLeadLabel({ lead: null }), /администратор/);
  // Подпись строки «Попросить доступ» — только когда она что-то говорит.
  const LEAD = { id: 3, name: 'Главов Глеб' };
  assert.equal(joinRowNote({ lead: LEAD, request: null }), 'Руководитель: Главов Глеб');
  assert.equal(joinRowNote({ lead: null, request: null }), '');
  assert.equal(joinRowNote({ lead: LEAD, request: { status: 'pending' } }), 'Заявка отправлена · решит Главов Глеб');
  assert.equal(joinRowNote({ lead: null, request: { status: 'pending' } }), 'Заявка отправлена · решат администраторы');
  assert.equal(joinRowNote({ lead: LEAD, request: { status: 'declined' } }), 'Заявку отклонили');
  assert.deepEqual(joinableBoards([{ id: 2, code: 'SZOV' }, { id: 0, code: 'X' }, { id: 1, code: 'HR' }])
    .map((board) => board.code), ['HR', 'SZOV']);
});

test('колокол ведёт в «Доски»: заявки, «попросить доступ» или открытая доска', () => {
  assert.deepEqual(taskBellFocus('boards:requests'), { boards: 'manage' });
  assert.deepEqual(taskBellFocus('boards:join'), { boards: 'join' });
  assert.deepEqual(taskBellFocus('project:12'), { projectId: 12 });
  // Номер задачи и мусор — не про доски.
  for (const target of [116, '116', 'project:0', 'project:x', 'boards', '', null, undefined]) {
    assert.equal(taskBellFocus(target), null, String(target));
  }
});

test('ключ задачи: регистр и решётка не важны, мусор — пусто', () => {
  assert.equal(normalizeTaskKey('hr-125'), 'HR-125');
  assert.equal(normalizeTaskKey(' #SZOV-7 '), 'SZOV-7');
  assert.equal(normalizeTaskKey('HR-007'), 'HR-7');
  assert.equal(normalizeTaskKey('HR-0'), '');
  assert.equal(normalizeTaskKey('ХР-1'), '');
  assert.equal(normalizeTaskKey('1HR-1'), '');
  assert.equal(normalizeTaskKey('125'), '');
  assert.equal(taskKeyOf({ key: 'acc-4' }), 'ACC-4');
  assert.equal(taskKeyOf({ id: 5 }), '');
});

test('ссылка по ключу: открываем из набора, а нет — идём на сервер по task_key', () => {
  const pools = [[{ id: 401, key: 'HR-1' }, { id: 402, key: null }]];
  assert.equal(findFocusTask(0, pools, 'hr-1')?.id, 401);
  const open = planTaskFocus({ request: { requestId: 3, taskKey: 'hr-1' }, pools });
  assert.equal(open.kind, 'open');
  assert.equal(open.taskId, 401);
  const fetch = planTaskFocus({ request: { requestId: 4, taskKey: 'ACC-9' }, pools });
  assert.deepEqual([fetch.kind, fetch.taskKey, fetch.taskId], ['fetch', 'ACC-9', 0]);
  // Номер точнее ключа: пришли оба — ищем по номеру.
  const both = planTaskFocus({ request: { requestId: 5, taskId: 402, taskKey: 'HR-1' }, pools });
  assert.equal(both.task?.id, 402);
  assert.equal(planTaskFocus({ request: { requestId: 6, taskKey: 'мусор' }, pools }).kind, 'idle');
});

test('архивная доска с задачами остаётся в переключателе с пометкой, пустая — нет', () => {
  const options = buildProjectOptions([...PROJECTS, ARCHIVED_WITH_TASKS], 0, TASK_PROJECT_ALL);
  const archived = options.find((option) => option.value === '8');
  assert.equal(archived?.label, 'ITH · IT Helpdesk · архив');
  assert.equal(options.some((option) => option.value === '9'), false);
  // На такую доску можно и войти по сохранённому выбору.
  assert.equal(resolveInitialProject([...PROJECTS, ARCHIVED_WITH_TASKS], null, '8'), '8');
  assert.equal(resolveInitialProject(PROJECTS, null, '9'), TASK_PROJECT_ALL);
});

test('выбранная доска не пропадает из списка, когда человека сняли с неё', () => {
  const refreshed = PROJECTS.filter((project) => project.id !== 1);
  const merged = mergeSelectedProject(refreshed, PROJECTS, '1');
  const kept = merged.find((project) => project.id === 1);
  assert.ok(kept);
  // Ставить туда больше нельзя и состава в ней не видно.
  assert.equal(kept.can_create, false);
  assert.equal(kept.members, undefined);
  assert.equal(mergeSelectedProject(refreshed, PROJECTS, TASK_PROJECT_ALL), refreshed);
  assert.equal(mergeSelectedProject(refreshed, PROJECTS, TASK_PROJECT_NONE), refreshed);
  assert.equal(mergeSelectedProject(refreshed, [], '1'), refreshed);
});

const HR_WITH_SECTIONS = {
  ...HR, unsectioned_count: 2,
  sections: [{ id: 11, name: 'Подбор', task_count: 3 }, { id: 12, name: 'Адаптация', task_count: 0 }],
};

test('разделы доски: «Все» сверху, «Без раздела» — только когда такие задачи есть', () => {
  const options = buildSectionOptions(HR_WITH_SECTIONS, TASK_SECTION_ALL);
  assert.deepEqual(options.map((option) => option.label), ['Все разделы', 'Подбор', 'Адаптация', 'Без раздела']);
  const noLoose = buildSectionOptions({ ...HR_WITH_SECTIONS, unsectioned_count: 0 }, TASK_SECTION_ALL);
  assert.equal(noLoose.some((option) => option.value === TASK_SECTION_NONE), false);
  // Выбранное «Без раздела» не пропадает, даже когда такие задачи кончились.
  const kept = buildSectionOptions({ ...HR_WITH_SECTIONS, unsectioned_count: 0 }, TASK_SECTION_NONE);
  assert.equal(kept.at(-1).value, TASK_SECTION_NONE);
});

test('фильтр раздела уходит в section_id, «Все» — без параметра', () => {
  assert.deepEqual(sectionQueryParams(TASK_SECTION_ALL), {});
  assert.deepEqual(sectionQueryParams('11'), { section_id: '11' });
  assert.deepEqual(sectionQueryParams(TASK_SECTION_NONE), { section_id: 'none' });
  assert.deepEqual(sectionQueryParams('чепуха'), {});
  const params = boardQueryParams({ scope: 'all', mode: 'board', column: 'todo', limit: 20, offset: 0, projectId: '1', sectionId: '11' });
  assert.equal(params.project_id, '1');
  assert.equal(params.section_id, '11');
});

test('удалённый раздел возвращает фильтр на «Все разделы»', () => {
  assert.equal(resolveSectionFilter(HR_WITH_SECTIONS, '11'), '11');
  assert.equal(resolveSectionFilter(HR_WITH_SECTIONS, '99'), TASK_SECTION_ALL);
  assert.equal(resolveSectionFilter(HR_WITH_SECTIONS, TASK_SECTION_NONE), TASK_SECTION_NONE);
  assert.equal(resolveSectionFilter(null, '11'), TASK_SECTION_ALL);
});

/* Ключ доски в окне «Проекты» (владелец 06.11.2026: ключ можно менять). */
test('ключ доски: занятый — сразу, шаблон — после «Сохранить», отказ сервера — пока ключ тот же', () => {
  const boards = [{ id: 1, code: 'HR' }, { id: 2, code: 'ACC' }];
  // Свой ключ — не «занят».
  assert.equal(projectCodeIssue({ code: 'HR', projectId: 1 }, boards), '');
  // Чужой — сразу, без нажатия «Сохранить», и у новой доски тоже.
  assert.equal(projectCodeIssue({ code: 'ACC', projectId: 1 }, boards), 'Проект с таким ключом уже есть');
  assert.equal(projectCodeIssue({ code: 'HR', projectId: null }, boards), 'Проект с таким ключом уже есть');
  // Пока печатают — шаблоном не ругаемся; после попытки сохранить — да.
  assert.equal(projectCodeIssue({ code: 'H', projectId: 1 }, boards), '');
  assert.match(projectCodeIssue({ code: 'H', projectId: 1, strict: true }, boards), /латинских/);
  assert.match(projectCodeIssue({ code: '1HR', projectId: 1, strict: true }, boards), /латинских/);
  // Бывший ключ чужой доски знает только сервер: его отказ — у поля, пока ключ тот же.
  const refusal = { code: 'OLD', text: 'Этим ключом раньше назывались задачи другой доски' };
  assert.equal(projectCodeIssue({ code: 'OLD', projectId: 1, refusal, strict: true }, boards), refusal.text);
  assert.equal(projectCodeIssue({ code: 'NEW', projectId: 1, refusal, strict: true }, boards), '');
  // Тот же шаблон, что CHECK на task_projects.code.
  for (const ok of ['HR', 'HRD', 'IC', 'SZOV2', 'A123456789']) assert.ok(PROJECT_CODE_RE.test(ok), ok);
  for (const bad of ['H', 'hr', '1HR', 'HR-1', 'A1234567890', '']) assert.ok(!PROJECT_CODE_RE.test(bad), bad);
});

/* ─── Личные доски (задача IC-8; владелец 07.12.2026: «реализуем именно личные доски,
   адаптируй под здешний наш формат») ─── */
const OWN_PERSONAL = {
  id: 90, code: 'P40', name: 'Личная доска · Личнов Лев', board_type: 'personal', access: 'owner',
  is_own_personal: true, owner_user_id: 40, owner_name: 'Личнов Лев', can_create: true, task_count: 0,
};
const ZAREMA_PERSONAL = {
  id: 91, code: 'P41', name: 'Личная доска · Звонкова Зарема', board_type: 'personal', access: 'personal',
  is_own_personal: false, owner_user_id: 41, owner_name: 'Звонкова Зарема', can_create: false, task_count: 3,
};
const SAMAT_PERSONAL = {
  id: 92, code: 'P42', name: 'Личная доска · Сменов Самат', board_type: 'personal', access: 'personal',
  is_own_personal: false, owner_user_id: 42, owner_name: 'Сменов Самат', can_create: false, task_count: 1,
};
const HR_BOARD = { id: 1, code: 'HR', name: 'HR отдел', board_type: 'project', can_create: true, task_count: 4 };
const ACC_BOARD = { id: 2, code: 'ACC', name: 'Бухгалтерия', board_type: 'project', can_create: true, task_count: 0 };

test('личная доска: своя — «Личная доска», чужая — с именем владельца, служебного ключа нет', () => {
  assert.equal(isPersonalBoard(OWN_PERSONAL), true);
  assert.equal(isPersonalBoard(HR_BOARD), false);
  assert.equal(isOwnPersonalBoard(OWN_PERSONAL), true);
  assert.equal(isOwnPersonalBoard(ZAREMA_PERSONAL), false);
  assert.equal(projectLabel(OWN_PERSONAL), 'Личная доска');
  assert.equal(projectLabel(ZAREMA_PERSONAL), 'Личная доска · Звонкова Зарема');
  // Без имени владельца — название из базы, а не пустая подпись.
  assert.equal(projectLabel({ ...ZAREMA_PERSONAL, owner_name: '' }), 'Личная доска · Звонкова Зарема');
  assert.equal(projectLabel(HR_BOARD), 'HR · HR отдел');
});

test('переключатель проектов — как на проде: личных досок в нём нет', () => {
  const options = buildProjectOptions([HR_BOARD, SAMAT_PERSONAL, ZAREMA_PERSONAL, OWN_PERSONAL, ACC_BOARD]);
  assert.deepEqual(options.map((option) => option.label), ['Все проекты', 'ACC · Бухгалтерия', 'HR · HR отдел']);
  assert.equal(options.some((option) => option.groupLabel), false);
  assert.deepEqual(sortPersonalBoards([SAMAT_PERSONAL, OWN_PERSONAL, ZAREMA_PERSONAL]).map((p) => p.id), [90, 91, 92]);
  // Сохранённый выбор личной доски (стенд, старая вкладка) на входе не держится.
  assert.equal(resolveInitialProject([HR_BOARD, OWN_PERSONAL], null, '90'), TASK_PROJECT_ALL);
});

test('форма: своя личная доска — первой среди досок; чужая личная — не для постановки', () => {
  assert.deepEqual(creatableProjects([HR_BOARD, ZAREMA_PERSONAL, ACC_BOARD, OWN_PERSONAL]).map((p) => p.code),
    ['P40', 'ACC', 'HR']);
  // Подставляется открытая доска — и своя личная тоже.
  assert.equal(resolveComposerProject([HR_BOARD, OWN_PERSONAL], { boardValue: '90' }), '90');
  // Чужая личная не подставляется — подставляется единственная доступная (09.12.2026).
  assert.equal(resolveComposerProject([HR_BOARD, ZAREMA_PERSONAL], { boardValue: '91' }), '1');
  assert.equal(resolveComposerProject([HR_BOARD, ACC_BOARD, ZAREMA_PERSONAL], { boardValue: '91' }), '');
});

/* Владелец 09.12.2026: «по логике нельзя ставить задачи с исполнителями, если не выбран
   проект». Раньше (30.11) проект требовался лишь у того, у кого есть доска, кроме личной, —
   и человек без досок ставил разработчикам задачи без ключа. */
test('проект обязателен всегда, когда есть куда ставить: своя личная доска — тоже доска', () => {
  assert.equal(requiresProjectChoice([OWN_PERSONAL]), true);
  assert.equal(requiresProjectChoice([OWN_PERSONAL, ZAREMA_PERSONAL]), true);
  assert.equal(requiresProjectChoice([OWN_PERSONAL, HR_BOARD]), true);
  assert.equal(requiresProjectChoice([OWN_PERSONAL, { ...HR_BOARD, can_create: false }]), true);
  // Ставить некуда (доски не пришли) — требовать не из чего, ответит сервер.
  assert.equal(requiresProjectChoice([ZAREMA_PERSONAL]), false);
  assert.equal(requiresProjectChoice([]), false);
});

test('кроме своей личной доски ставить некуда: форма сама подставляет личную', () => {
  assert.equal(onlyOwnPersonalBoard([OWN_PERSONAL]), true);
  assert.equal(onlyOwnPersonalBoard([OWN_PERSONAL, ZAREMA_PERSONAL]), true);
  assert.equal(onlyOwnPersonalBoard([OWN_PERSONAL, { ...HR_BOARD, can_create: false }]), true);
  assert.equal(onlyOwnPersonalBoard([OWN_PERSONAL, HR_BOARD]), false);
  assert.equal(onlyOwnPersonalBoard([HR_BOARD]), false);
  assert.equal(onlyOwnPersonalBoard([]), false);
  assert.equal(resolveComposerProject([OWN_PERSONAL, ZAREMA_PERSONAL], {}), '90');
  assert.equal(resolveComposerProject([OWN_PERSONAL, HR_BOARD], {}), '');
});

test('у кого из досок только своя личная, тому переключатель проектов не нужен', () => {
  assert.equal(hasProjectBoards([OWN_PERSONAL]), false);
  assert.equal(hasProjectBoards([OWN_PERSONAL, HR_BOARD]), true);
});

test('«Личные доски» под доской проекта: значение фильтра, ссылка и запрос', () => {
  assert.equal(normalizeSectionValue('personal'), TASK_SECTION_PERSONAL);
  assert.equal(isPersonalSectionView('personal'), true);
  assert.equal(isPersonalSectionView(TASK_SECTION_ALL), false);
  assert.deepEqual(sectionQueryParams(TASK_SECTION_PERSONAL), { section_id: 'personal' });
  // Есть только у доски, где сервер их открыл смотрящему; иначе — обычная доска.
  assert.equal(resolveSectionFilter({ ...HR_WITH_SECTIONS, can_view_personal: true }, 'personal'), TASK_SECTION_PERSONAL);
  assert.equal(resolveSectionFilter({ ...HR_WITH_SECTIONS, can_view_personal: false }, 'personal'), TASK_SECTION_ALL);
  assert.equal(resolveSectionFilter(HR_WITH_SECTIONS, 'personal'), TASK_SECTION_ALL);
  // В списке разделов «Личных досок» нет: это отдельный переключатель «Доска | Личные доски».
  assert.equal(buildSectionOptions({ ...HR_WITH_SECTIONS, can_view_personal: true }, TASK_SECTION_PERSONAL)
    .some((option) => option.value === TASK_SECTION_PERSONAL), false);
});
