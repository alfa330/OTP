// «Аналитика» задач и причина переноса срока (IC-8, ТЗ §11–12; владелец 14.12.2026).
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  HEADLINE_METRICS,
  buildAnalyticsParams,
  countFilters,
  formatMetricValue,
  formatMinutes,
  lastDaysRange,
  metricDelta,
  taskStatusLabel,
} from '../src/components/tasks/taskAnalytics.js';
import {
  DUE_REASON_ISSUE,
  deadlinePostponedInForm,
  dueReasonIssues,
  isDuePostponed,
} from '../src/components/tasks/taskDueReason.js';
import { buildProjectOptions, isSubordinatesOnlyProject } from '../src/components/tasks/taskProjects.js';

test('четыре главные карточки — всего, завершённые, просроченные, в срок', () => {
  assert.deepEqual(HEADLINE_METRICS, ['total', 'done', 'overdue', 'on_time_rate']);
});

test('нулевой знаменатель — «Нет данных», доли — с запятой, минуты — словами', () => {
  assert.equal(formatMetricValue({ value: null, unit: 'percent' }), 'Нет данных');
  assert.equal(formatMetricValue({ value: 66.7, unit: 'percent' }), '66,7 %');
  assert.equal(formatMetricValue({ value: 0, unit: 'count' }), '0');
  assert.equal(formatMinutes(45), '45 мин');
  assert.equal(formatMinutes(135), '2 ч 15 мин');
  assert.equal(formatMinutes(3 * 24 * 60 + 4 * 60), '3 дн 4 ч');
});

test('разница с прошлым периодом красится по смыслу показателя', () => {
  assert.deepEqual(metricDelta({ key: 'done', unit: 'count', delta: 3 }), { text: '▲ 3', tone: 'up' });
  assert.deepEqual(metricDelta({ key: 'overdue', unit: 'count', delta: 2 }), { text: '▲ 2', tone: 'down' });
  assert.deepEqual(metricDelta({ key: 'on_time_rate', unit: 'percent', delta: -5.5 }), { text: '▼ 5,5 п.п.', tone: 'down' });
  assert.deepEqual(metricDelta({ key: 'total', unit: 'count', delta: 0 }), { text: '', tone: '' });
});

test('период «30 дней» — по сегодня включительно', () => {
  assert.deepEqual(lastDaysRange(30, new Date(2026, 11, 14, 15, 0)), { from: '2026-11-15', to: '2026-12-14' });
});

test('параметры запроса: сотрудник — только в «Моих сотрудниках», фильтры — через запятую', () => {
  const range = { from: '2026-11-15', to: '2026-12-14' };
  const filters = { projectIds: ['5', 'personal'], departmentIds: [], personIds: ['7'], statuses: [] };
  assert.deepEqual(
    buildAnalyticsParams({ mode: 'department', basis: 'due', range, subRole: 'author', subjectId: '7', filters }),
    { mode: 'department', basis: 'due', date_from: '2026-11-15', date_to: '2026-12-14', project_ids: '5,personal', person_ids: '7' },
  );
  // Режим не выбран — его выбирает сервер (самый широкий из доступных).
  assert.equal('mode' in buildAnalyticsParams({ mode: '', basis: 'created', range, filters: {} }), false);
  assert.deepEqual(
    buildAnalyticsParams({ mode: 'subordinates', basis: 'created', range, subRole: 'author', subjectId: '7', filters: {} }),
    { mode: 'subordinates', basis: 'created', date_from: '2026-11-15', date_to: '2026-12-14', sub_role: 'author', subject_id: '7' },
  );
  assert.equal(countFilters(filters), 2);
});

test('статус задачи в списке за числом', () => {
  assert.equal(taskStatusLabel({ status: 'assigned', is_backlog: true }), 'Бэклог');
  assert.equal(taskStatusLabel({ status: 'returned' }), 'На доработке');
  assert.equal(taskStatusLabel({ status: 'accepted' }), 'Завершена');
});

test('перенос — срок был и стал позже больше чем на минуту или снят', () => {
  assert.equal(isDuePostponed('2026-12-10T18:00', '2026-12-11T18:00'), true);
  assert.equal(isDuePostponed('2026-12-10T18:00', ''), true);
  assert.equal(isDuePostponed('2026-12-10T18:00', '2026-12-09T18:00'), false);   // раньше — не перенос
  assert.equal(isDuePostponed('', '2026-12-09T18:00'), false);                   // дали срок впервые
  assert.equal(isDuePostponed('2026-12-10T18:00:30', '2026-12-10T18:01'), false); // те же минуты
});

test('форма спрашивает причину только при переносе и не у повторяющейся задачи', () => {
  const base = { initialDueAt: '2026-12-10T18:00', dueAt: '2026-12-12T18:00', dueReason: '' };
  assert.equal(deadlinePostponedInForm(base), true);
  assert.deepEqual(dueReasonIssues(base), [{ key: 'dueReason', text: DUE_REASON_ISSUE }]);
  assert.deepEqual(dueReasonIssues({ ...base, dueReason: '  ждём доступ  ' }), []);
  assert.equal(deadlinePostponedInForm({ ...base, dueAt: '2026-12-10T18:00' }), false);
  assert.equal(deadlinePostponedInForm({ ...base, dueAt: '' }), true);
  assert.equal(deadlinePostponedInForm({ ...base, initialDueAt: '' }), false);   // новая задача
  assert.equal(deadlinePostponedInForm({ ...base, isRegulation: true, repeatFrom: '2026-12-15T09:00' }), false);
});

test('чужая доска с задачами сотрудников — в переключателе с пометкой', () => {
  const projects = [
    { id: 1, code: 'IC', name: 'iCore', access: 'subordinates', task_count: 2 },
    { id: 2, code: 'HR', name: 'HR', access: 'member', task_count: 5 },
  ];
  assert.equal(isSubordinatesOnlyProject(projects[0]), true);
  const labels = Object.fromEntries(buildProjectOptions(projects).map((item) => [item.value, item.label]));
  assert.equal(labels['1'], 'IC · iCore · задачи сотрудников');
  assert.equal(labels['2'], 'HR · HR');
});
