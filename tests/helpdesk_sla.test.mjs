/*
 * SLA заявки в IT (IC-4, ТЗ §4, §8) — src/components/tasks/helpdeskSla.js: таймер на карточке доски
 * и блок в карточке заявки. Счёт обязан совпадать с it_tickets/sla.py и workflow.py (сервер):
 * Disaster и High — круглосуточно, Medium и Low — в часы IT 9:00–21:00; ≤ 25 % — жёлтый, просрочено — красный.
 * Даты — местным временем (new Date(год, месяц, …)), как их отдаёт сервер.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
  SLA_LEVELS,
  SLA_MINUTES,
  elapsedMinutes,
  formatSlaMinutes,
  formatSlaMoment,
  slaChip,
  slaCurrent,
  slaNextDue,
  slaPauseReady,
  slaRelevelReady,
  slaShowsTimer,
  slaStages,
  slaSupportsRelevel,
} from '../src/components/tasks/helpdeskSla.js';

const at = (day, hour, minute = 0) => new Date(2026, 11, day, hour, minute, 0, 0);
const iso = (date) => {
  const pad = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}:00`;
};

test('сроки по ТЗ — те же минуты, что на сервере', () => {
  assert.deepEqual(SLA_MINUTES, {
    Disaster: [10, 60, 240], High: [15, 120, 480], Medium: [60, null, 720], Low: [240, null, 2160],
  });
  const py = readFileSync(new URL('../it_tickets/workflow.py', import.meta.url), 'utf8');
  assert.ok(py.includes('"Low": (240, None, 2160)') && py.includes('"Disaster": (10, 60, 240)'));
});

test('отсчёт: круглосуточно у High и Disaster, в часы 9–21 у Medium и Low', () => {
  assert.equal(elapsedMinutes(at(3, 10), at(3, 12, 30), 'High'), 150);
  assert.equal(elapsedMinutes(at(3, 20), at(4, 10), 'Medium'), 120, '20–21 и 9–10, ночь не в счёт');
  assert.equal(elapsedMinutes(at(3, 23), at(4, 9, 30), 'Low'), 30);
  assert.equal(elapsedMinutes(at(4, 10), at(3, 20), 'Medium'), -120);
  assert.equal(elapsedMinutes(at(3, 8), at(3, 8, 30), 'Low'), 0, 'до смены время стоит');
});

const highSla = {
  level: 'High', opened_at: iso(at(3, 10)), response_due: iso(at(3, 10, 15)), restore_due: iso(at(3, 12)),
  solve_due: iso(at(3, 18)), taken_at: null, restored_at: null, resolved_at: null, paused_at: null,
};

test('состояния сроков: идёт, ≤ 25 % — жёлтый, просрочено, выполнено, с опозданием', () => {
  const states = (sla, now) => slaStages(sla, now).map((stage) => [stage.key, stage.state, stage.left]);
  assert.deepEqual(states(highSla, at(3, 10, 5)), [
    ['response', 'running', 10], ['restore', 'running', 115], ['solve', 'running', 475]]);
  assert.equal(slaStages(highSla, at(3, 10, 9))[0].state, 'running', '6 мин из 15 (40 %) — ещё не жёлтый');
  assert.equal(slaStages(highSla, at(3, 10, 12))[0].state, 'warn', '3 мин из 15 — меньше четверти');
  assert.deepEqual(slaStages(highSla, at(3, 10, 20))[0].left, -5);
  assert.equal(slaStages(highSla, at(3, 10, 20))[0].state, 'overdue');
  const taken = { ...highSla, taken_at: iso(at(3, 10, 30)) };
  assert.equal(slaStages(taken, at(3, 11))[0].state, 'late');
  const solved = { ...taken, resolved_at: iso(at(3, 11, 30)) };
  assert.deepEqual(slaStages(solved, at(3, 12)).map((stage) => stage.state), ['late', 'done', 'done'],
    'решили — восстановление засчитано тем же моментом');
  const medium = { ...highSla, level: 'Medium', restore_due: null, response_due: iso(at(3, 11)), solve_due: iso(at(4, 10)) };
  assert.deepEqual(slaStages(medium, at(3, 10)).map((stage) => stage.key), ['response', 'solve'], 'у Medium нет восстановления');
});

test('пауза: таймер стоит на моменте паузы, состояние «пауза»', () => {
  const paused = { ...highSla, taken_at: iso(at(3, 10, 5)), paused_at: iso(at(3, 11)), pause_reason: 'supplier' };
  const stages = slaStages(paused, at(3, 17));
  assert.deepEqual(stages.map((stage) => stage.state), ['done', 'paused', 'paused']);
  assert.equal(stages[1].left, 60, 'осталось столько же, сколько было в момент паузы');
  assert.equal(slaCurrent(stages).key, 'restore');
});

test('таймер на карточке — только у открытой заявки; текст, цвет и подсказка', () => {
  const task = (patch, status = 'assigned') => ({ status, it_sla: { ...highSla, ...patch } });
  assert.deepEqual(slaChip(task({}), at(3, 10, 5)), {
    text: '10 мин', tone: 'ok', title: 'Реакция: осталось 10 мин, до 10:15',
  });
  assert.equal(slaChip(task({}), at(3, 10, 12)).tone, 'warn');
  const overdue = slaChip(task({}), at(3, 10, 27));
  assert.equal(overdue.text, '−12 мин');
  assert.equal(overdue.tone, 'overdue');
  assert.ok(overdue.title.startsWith('Реакция: просрочено на 12 мин'));
  const restore = slaChip(task({ taken_at: iso(at(3, 10, 5)) }, 'in_progress'), at(3, 10, 30));
  assert.equal(restore.text, '1 ч 30 мин');
  assert.ok(restore.title.startsWith('Восстановить работу'));
  const paused = slaChip(task({ taken_at: iso(at(3, 10, 5)), paused_at: iso(at(3, 11)), pause_reason: 'user' }, 'in_progress'), at(3, 12));
  assert.equal(paused.text, 'пауза');
  assert.ok(paused.title.startsWith('Ожидание: Ждём пользователя'));
  const mediumTitle = slaChip({ status: 'assigned', it_sla: { ...highSla, level: 'Medium', restore_due: null, response_due: iso(at(3, 11)) } }, at(3, 10, 30)).title;
  assert.ok(mediumTitle.includes('(в часы 9–21)'));
  for (const status of ['completed', 'accepted']) assert.equal(slaShowsTimer(task({}, status)), false);
  assert.equal(slaChip({ status: 'assigned' }, at(3, 10)), null, 'задача без SLA — обычный срок');
});

test('числа и время — коротко', () => {
  assert.equal(formatSlaMinutes(45), '45 мин');
  assert.equal(formatSlaMinutes(60), '1 ч');
  assert.equal(formatSlaMinutes(70), '1 ч 10 мин');
  assert.equal(formatSlaMinutes(-125), '−2 ч 5 мин');
  assert.equal(formatSlaMinutes(24 * 60 + 180), '1 д 3 ч');
  assert.equal(formatSlaMoment(at(3, 14, 26), at(3, 9)), '14:26');
  assert.equal(formatSlaMoment(at(4, 10, 5), at(3, 9)), '04.12 10:05');
});

test('«Сначала важные»: внутри уровня — ближайший невыполненный срок', () => {
  assert.equal(slaNextDue({ it_sla: highSla }).getTime(), at(3, 10, 15).getTime());
  assert.equal(slaNextDue({ it_sla: { ...highSla, taken_at: iso(at(3, 10, 5)) } }).getTime(), at(3, 12).getTime());
  assert.equal(slaNextDue({ it_sla: { ...highSla, taken_at: iso(at(3, 10, 5)), restored_at: iso(at(3, 11)) } }).getTime(), at(3, 18).getTime());
  assert.equal(slaNextDue({ it_sla: { ...highSla, taken_at: iso(at(3, 10, 5)), resolved_at: iso(at(3, 11)) } }), null);
  assert.equal(slaNextDue({}), null);
  const db = readFileSync(new URL('../db/tasks.py', import.meta.url), 'utf8');
  assert.ok(db.includes('order_by_sql = f"{importance_sql}{importance_sla_sql}t.created_at DESC, t.id DESC"'));
});

test('разводка: таймер вместо срока на карточке и в бэклоге, блок SLA в карточке заявки', () => {
  const board = readFileSync(new URL('../src/components/tasks/TaskBoardWorkspace.jsx', import.meta.url), 'utf8');
  assert.equal(board.split('{slaShowsTimer(task) ? <SlaChip task={task} /> : task?.due_at && (').length - 1, 2);
  assert.ok(board.includes('const leftDue = slaNextDue(left)?.getTime() ?? null;'));
  const view = readFileSync(new URL('../src/components/tasks/TasksView.jsx', import.meta.url), 'utf8');
  assert.ok(view.includes('{deadlineLabel && !hasSla && ('), 'строки «Дедлайн» у заявки с SLA нет');
  assert.ok(view.includes('<HelpdeskSlaBlock'));
  assert.ok(view.includes('onSlaAction={updateTaskSla}'));
  assert.ok(view.includes('await axios.post(`${apiBaseUrl}/api/tasks/${taskId}/sla`, { action, ...payload }'));
});

test('формы блока SLA: «ждём пользователя» — с вопросом, смена уровня — с комментарием (ТЗ §9)', () => {
  assert.deepEqual([...SLA_LEVELS], ['Disaster', 'High', 'Medium', 'Low']);
  assert.equal(slaPauseReady('', 'что-то'), false, 'без причины — нельзя');
  assert.equal(slaPauseReady('supplier', ''), true, 'поставщик — пояснение по желанию');
  assert.equal(slaPauseReady('user', '   '), false, 'заявителю нечего ответить на пустой вопрос');
  assert.equal(slaPauseReady('user', 'Пришлите фото ошибки'), true);
  assert.equal(slaRelevelReady('High', 'Medium', 'Работает один оператор'), true);
  assert.equal(slaRelevelReady('High', 'High', 'тот же'), false, 'тот же уровень — нечего менять');
  assert.equal(slaRelevelReady('High', 'Medium', ' '), false, 'заявитель получит причину — она обязательна');
  assert.equal(slaRelevelReady('High', 'Urgent', 'чужое слово'), false, 'только уровни ТЗ');
  assert.equal(slaRelevelReady('High', '', 'без уровня'), false);
  // Фронт выходит на сайт раньше сервера: «Изменить уровень» — только у сервера, который отдаёт историю уровня.
  assert.equal(slaSupportsRelevel({ level: 'High', level_from: null }), true);
  assert.equal(slaSupportsRelevel({ level: 'High' }), false, 'сервер шага 2 — кнопки нет');
  assert.equal(slaSupportsRelevel(null), false);
});

test('разводка: смена уровня и вопрос заявителю из блока SLA, «Заявки в IT» в колоколе', () => {
  const block = readFileSync(new URL('../src/components/tasks/HelpdeskSlaBlock.jsx', import.meta.url), 'utf8');
  assert.ok(block.includes("act('relevel', { level: nextLevel, comment: levelNote })"));
  assert.ok(block.includes('disabled={busy || !slaRelevelReady(sla.level, nextLevel, levelNote)}'));
  assert.ok(block.includes('disabled={busy || !slaPauseReady(reason, comment)}'));
  assert.ok(block.includes('{sla.level_from && ('), 'история уровня в карточке (ТЗ §8)');
  assert.ok(block.includes('{canRelevel && ('), 'кнопка — только с новым сервером');
  assert.ok(block.includes("{canAct && isOpen && canRelevel && form === 'relevel' && ("));
  assert.ok(block.includes('{askingUser && canRelevel && ('), 'подсказка про вопрос — только когда сервер его шлёт');
  const view = readFileSync(new URL('../src/components/tasks/TasksView.jsx', import.meta.url), 'utf8');
  assert.ok(view.includes('notify(slaActionDoneText(action, payload));'));
  assert.ok(view.includes("relevel: 'Уровень изменён — заявитель получит уведомление',"));
  const bell = readFileSync(new URL('../src/components/notifications/NotificationsBell.jsx', import.meta.url), 'utf8');
  assert.ok(bell.includes("it_tickets: { label: 'IT‑заявки', icon: LifeBuoy,"), 'одно слово — подпись не переносится');
  assert.match(bell, /const CLEARABLE = \[[^\]]*'it_tickets'[^\]]*\];/);
});

test('у неактуальной заявки таймера нет — на карточке обычный срок', () => {
  const live = { status: 'in_progress', it_sla: { ...highSla } };
  assert.equal(slaShowsTimer(live), true);
  assert.equal(slaShowsTimer({ ...live, irrelevant: { comment: 'Дубль заявки' } }), false);
  assert.equal(slaChip({ ...live, irrelevant: { comment: 'Дубль заявки' } }, at(3, 10, 30)), null);
});
