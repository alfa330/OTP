// «Процессы» раздела «Задачи» (владелец 08.12.2026: «flow задачи») — правила экрана без React.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  FLOW_ASSIGN_ALL,
  FLOW_FIELD_SECRET,
  emptyFlowDraft,
  emptyFlowStep,
  flowBlockStep,
  flowDraftFromTemplate,
  flowDraftIssues,
  flowDraftPayload,
  flowPendingBoards,
  flowRouteLabel,
  flowRunStatusLabel,
  flowStageFraction,
  flowStepMissing,
  flowStepSpentLabel,
  flowStepStateText,
  flowTimingLabel,
  formatFlowMinutes,
  formatFlowMoment,
  joinFlowMinutes,
  moveFlowItem,
  onboardingFlowDraft,
  readFlowRunLink,
  splitFlowMinutes,
} from '../src/components/tasks/taskFlows.js';

test('minutes read in words', () => {
  assert.equal(formatFlowMinutes(0), '');
  assert.equal(formatFlowMinutes(30), '30 мин');
  assert.equal(formatFlowMinutes(120), '2 ч');
  assert.equal(formatFlowMinutes(1440), '1 дн');
  assert.equal(formatFlowMinutes(1440 + 240), '1 дн 4 ч');
  assert.equal(formatFlowMinutes(95), '1 ч 35 мин');
});

test('time field splits and joins minutes', () => {
  assert.deepEqual(splitFlowMinutes(0), { amount: '', unit: 'h' });
  assert.deepEqual(splitFlowMinutes(2880), { amount: '2', unit: 'd' });
  assert.deepEqual(splitFlowMinutes(90), { amount: '1.5', unit: 'h' });
  assert.equal(joinFlowMinutes('2', 'd'), 2880);
  assert.equal(joinFlowMinutes('1,5', 'h'), 90);
  assert.equal(joinFlowMinutes('', 'h'), 0);
  assert.equal(joinFlowMinutes('-3', 'h'), 0);
});

test('timing label: arrives and deadline', () => {
  assert.equal(flowTimingLabel({}), 'сразу');
  assert.equal(flowTimingLabel({ delay_minutes: 120, deadline_minutes: 1440 }), 'через 2 ч · срок 1 дн');
});

test('server time is shown as is, without time zone shifts', () => {
  assert.equal(formatFlowMoment('2026-12-08T14:30:00'), '08.12 14:30');
  assert.equal(formatFlowMoment(''), '');
});

const run = {
  status: 'active',
  current_stage: 1,
  stage_count: 3,
  stages: [
    { index: 0, title: 'Учётки', state: 'done', steps: [{ done: true, board: { name: 'IT Helpdesk' } }] },
    { index: 1, title: 'Разработка и СЗоВ', state: 'active', steps: [
      { done: true, board: { name: 'Разработка' } },
      { done: false, board: { name: 'СЗоВ' } },
      { done: false, board: { name: 'СЗоВ' } },
    ] },
    { index: 2, title: '', state: 'waiting', steps: [{ done: false, board: { name: 'HR' } }] },
  ],
};

test('initiator sees which departments have not done their part', () => {
  assert.deepEqual(flowPendingBoards(run), ['СЗоВ']);
  assert.deepEqual(flowPendingBoards({ ...run, status: 'done' }), []);
});

test('stage fraction and run status', () => {
  assert.equal(flowStageFraction(run.stages[0]), 1);
  assert.equal(Math.round(flowStageFraction(run.stages[1]) * 3), 1);
  assert.equal(flowStageFraction(run.stages[2]), 0);
  assert.equal(flowRunStatusLabel(run), 'Этап 2 из 3 · Разработка и СЗоВ');
  assert.equal(flowRunStatusLabel({ ...run, status: 'done' }), 'Завершён');
  assert.equal(flowRunStatusLabel({ ...run, status: 'cancelled' }), 'Остановлен');
});

test('step state text and time spent', () => {
  assert.equal(flowStepStateText({ status: 'scheduled', open_at: '2026-12-08T16:40:00' }), 'Поступит 08.12 16:40');
  assert.equal(flowStepStateText({ status: 'blocked', blocked_reason: 'У доски нет исполнителей' }),
    'Не поставлена: У доски нет исполнителей');
  assert.equal(flowStepStateText({ status: 'review' }), 'На проверке');
  assert.equal(flowStepSpentLabel({ opened_at: '2026-12-08T10:40:00', completed_at: '2026-12-08T12:15:00' }), '1 ч 35 мин');
  assert.equal(flowStepSpentLabel({ opened_at: '2026-12-08T10:40:00' }), '');
});

test('route label goes stage by stage with board names', () => {
  const template = {
    boards: { 4: { name: 'IT Helpdesk' }, 7: { name: 'Разработка' }, 9: { name: 'HR' } },
    definition: { stages: [
      { steps: [{ project_id: 4, title: 'Учётки' }] },
      { steps: [{ project_id: 7, title: 'Оператор' }, { project_id: 7, title: 'Ещё' }] },
      { steps: [{ project_id: 9, title: 'Кадры' }] },
    ] },
  };
  assert.equal(flowRouteLabel(template), 'IT Helpdesk → Разработка → HR');
});

test('draft issues name what blocks saving', () => {
  const draft = emptyFlowDraft();
  const issues = flowDraftIssues(draft);
  assert.ok(issues.includes('Назовите процесс'));
  assert.ok(issues.includes('Укажите, кто запускает процесс: отдел или сотрудника'));
  assert.ok(issues.includes('Этап 1: добавьте задачу для отдела'));
  draft.name = 'Оформление';
  draft.launcher_department_ids = [3];
  draft.definition.stages[0].steps = [{ ...emptyFlowStep(), assignees: [] }];
  assert.deepEqual(flowDraftIssues(draft), [
    'Этап 1, задача 1: выберите доску отдела',
    'Этап 1, задача 1: нужно название',
    'Этап 1, задача 1: выберите исполнителей',
  ]);
  draft.definition.stages[0].steps = [{ ...emptyFlowStep(), title: 'Учётки', project_id: 4 }];
  assert.deepEqual(flowDraftIssues(draft), []);
});

test('payload keeps keys and drops untouched empty items', () => {
  const draft = onboardingFlowDraft();
  draft.launcher_department_ids = [3];
  draft.definition.stages.forEach((stage) => stage.steps.forEach((step) => { step.project_id = 4; }));
  draft.definition.stages[0].steps[0].items.push({ key: 'empty', title: '', fields: [] });
  draft.definition.launch_fields = [{ key: 'a1', label: ' Дата выхода ', required: true }, { key: 'a2', label: '' }];
  const payload = flowDraftPayload(draft);
  assert.equal(payload.name, 'Оформление нового сотрудника');
  assert.deepEqual(payload.definition.launch_fields, [{ key: 'a1', label: 'Дата выхода', required: true }]);
  const first = payload.definition.stages[0].steps[0];
  assert.equal(first.assignees, FLOW_ASSIGN_ALL);
  assert.deepEqual(first.items.map((item) => item.title), ['Учётка корп. чата', 'Учётка Oktell', 'Face ID']);
  assert.deepEqual(first.items[0].fields.map((field) => [field.label, field.type]), [['Логин', 'text'], ['Пароль', FLOW_FIELD_SECRET]]);
  assert.equal(new Set(first.items.map((item) => item.key)).size, 3);
  assert.equal(payload.definition.stages.length, 4);
});

test('template comes back as an editable copy', () => {
  const template = {
    id: 5, revision: 3, name: 'Процесс', launcher_department_ids: [1], launcher_user_ids: [],
    definition: { title_label: 'Кого', launch_fields: [], stages: [{ key: 's1', steps: [{ key: 't1', title: 'А', project_id: 4 }] }] },
  };
  const draft = flowDraftFromTemplate(template);
  draft.definition.stages[0].steps[0].title = 'Б';
  assert.equal(template.definition.stages[0].steps[0].title, 'А');
  assert.equal(draft.revision, 3);
  assert.equal(draft.definition.stages[0].steps[0].delay_minutes, 0);
});

test('move in list keeps bounds', () => {
  assert.deepEqual(moveFlowItem(['a', 'b', 'c'], 0, 1), ['b', 'a', 'c']);
  assert.deepEqual(moveFlowItem(['a', 'b', 'c'], 0, -1), ['a', 'b', 'c']);
  assert.deepEqual(moveFlowItem(['a', 'b', 'c'], 2, 1), ['a', 'b', 'c']);
});

test('telegram link to a run', () => {
  assert.equal(readFlowRunLink('?view=tasks&flow_run=15'), 15);
  assert.equal(readFlowRunLink('?view=tasks&flow_run=abc'), null);
  assert.equal(readFlowRunLink(''), null);
});

// Ответ GET /api/task_flows/tasks/<id> (service._items_view): исполнитель видит свои пункты.
const executorStep = (overrides = {}) => ({
  id: 7,
  can_edit: true,
  items: [
    {
      key: 'chat', title: 'Учётка корп. чата', kind: 'fields', required: true, done: false,
      fields: [
        { key: 'login', label: 'Логин', type: 'text', required: true, value: '' },
        { key: 'pass', label: 'Пароль', type: FLOW_FIELD_SECRET, required: true, has_value: false },
        { key: 'note', label: 'Заметка', type: 'text', required: false, value: '' },
      ],
    },
    { key: 'face', title: 'Face ID', kind: 'check', required: true, done: false, fields: [] },
    { key: 'extra', title: 'Необязательное', kind: 'check', required: false, done: false, fields: [] },
  ],
  ...overrides,
});

test('task card finds its own step in the run', () => {
  const step = executorStep();
  const block = { current_step_id: 7, stages: [{ steps: [{ id: 3 }] }, { steps: [{ id: 9 }, step] }] };
  assert.equal(flowBlockStep(block), step);
  assert.equal(flowBlockStep({ current_step_id: 8, stages: block.stages }), null);
  assert.equal(flowBlockStep({ current_step_id: null, stages: block.stages }), null);
  assert.equal(flowBlockStep(null), null);
});

test('required items left to the executor follow the server rule', () => {
  assert.equal(flowStepMissing(executorStep()), 2);
  // Поля чата заполнены на сервере, галочка Face ID — нет.
  const saved = executorStep();
  saved.items[0].fields[0].value = 'serikova.chat';
  saved.items[0].fields[1].has_value = true;
  assert.equal(flowStepMissing(saved), 1);
  saved.items[1].done = true;
  assert.equal(flowStepMissing(saved), 0);
  // Необязательные поле и пункт сдаче не мешают; не исполнитель — сдачу решает сервер.
  assert.equal(flowStepMissing(executorStep({ can_edit: false })), 0);
  assert.equal(flowStepMissing(null), 0);
});

test('typed but not yet saved fields count, erased ones do not', () => {
  const step = executorStep();
  step.items[1].done = true;
  assert.equal(flowStepMissing(step, { login: true }), 1);
  assert.equal(flowStepMissing(step, { login: true, pass: true }), 0);
  // Стёр сохранённый логин — пункт снова не выполнен; пустое поле пароля не стирает вписанный.
  const saved = executorStep();
  saved.items[0].fields[0].value = 'serikova.chat';
  saved.items[0].fields[1].has_value = true;
  saved.items[1].done = true;
  assert.equal(flowStepMissing(saved, { login: false }), 1);
  assert.equal(flowStepMissing(saved, { pass: false }), 0);
});
