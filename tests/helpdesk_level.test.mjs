/*
 * Уровень заявки в IT по ТЗ IC-4 (tasks.it_level) на доске ITH — src/components/tasks/helpdeskLevel.js.
 * Владелец 03.12.2026: «Надо что бы уровни опасности тоже отображались, в тз это указано»;
 * ТЗ §8: «метка Disaster красная, High оранжевая, Medium синяя, Low серая»; карточки в колонке —
 * от Disaster к Low. Порядок важности обязан совпадать с CASE в db/tasks.py (sort=importance).
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { IT_LEVELS, IT_LEVEL_META, importanceRank, itLevelOf, levelBars } from '../src/components/tasks/helpdeskLevel.js';

test('уровни ТЗ — четыре, от высшего к низшему, цветами меток доски', () => {
  assert.deepEqual([...IT_LEVELS], ['Disaster', 'High', 'Medium', 'Low']);
  assert.deepEqual(IT_LEVELS.map((level) => IT_LEVEL_META[level].badge),
    ['tv-badge-rose', 'tv-badge-amber', 'tv-badge-blue', 'tv-badge-gray']);
  assert.deepEqual(IT_LEVELS.map((level) => IT_LEVEL_META[level].rank), [0, 1, 2, 3]);
  IT_LEVELS.forEach((level) => assert.ok(IT_LEVEL_META[level].hint.startsWith(`${level} — `)));
});

test('уровень — только из известных значений; у прочих задач его нет', () => {
  assert.equal(itLevelOf({ it_level: 'High' }), 'High');
  assert.equal(itLevelOf({ it_level: 'high' }), null);
  assert.equal(itLevelOf({ it_level: 'toString' }), null, 'не свойства прототипа');
  assert.equal(itLevelOf({ priority: 'critical' }), null);
  assert.equal(itLevelOf(null), null);
});

test('«Сначала важные»: у заявки — уровень, у прочих — срочность', () => {
  const tasks = [
    { id: 1, priority: 'normal', it_level: 'Low' },
    { id: 2, priority: 'urgent', it_level: 'High' },
    { id: 3, priority: 'critical', it_level: 'Disaster' },
    { id: 4, priority: 'normal', it_level: 'Medium' },
    { id: 5, priority: 'urgent' },
    { id: 6, priority: 'normal' },
    { id: 7 },
  ];
  assert.deepEqual(tasks.map(importanceRank), [3, 1, 0, 2, 1, 2, 2]);
});

test('сервер сортирует «Сначала важные» тем же порядком', () => {
  const db = readFileSync(new URL('../db/tasks.py', import.meta.url), 'utf8');
  assert.ok(db.includes(
    "\"CASE t.it_level WHEN 'Disaster' THEN 0 WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 \"\n"
    + "                \"WHEN 'Low' THEN 3 ELSE CASE t.priority WHEN 'critical' THEN 0 WHEN 'urgent' THEN 1 \""
  ) || db.includes("WHEN 'Low' THEN 3 ELSE CASE t.priority WHEN 'critical' THEN 0 WHEN 'urgent' THEN 1 "));
  const board = readFileSync(new URL('../src/components/tasks/TaskBoardWorkspace.jsx', import.meta.url), 'utf8');
  assert.ok(board.includes('const leftPriority = importanceRank(left);'));
});

test('шкала уровня: закрашено столько полосок, сколько важен уровень (Disaster — все четыре)', () => {
  const T = true;
  const F = false;
  assert.deepEqual(levelBars('Disaster'), [T, T, T, T]);
  assert.deepEqual(levelBars('High'), [T, T, T, F]);
  assert.deepEqual(levelBars('Medium'), [T, T, F, F]);
  assert.deepEqual(levelBars('Low'), [T, F, F, F]);
  assert.deepEqual(levelBars(undefined), [F, F, F, F]);
});

test('метка уровня: шкалой на доске (карточка, бэклог, таймлайн), словом — в списке, карточке и закреплённой', () => {
  const board = readFileSync(new URL('../src/components/tasks/TaskBoardWorkspace.jsx', import.meta.url), 'utf8');
  // Владелец 03.12.2026: подпись словом перегружала карточку доски — на её месте шкала, точка
  // срочности осталась у задач без уровня, нижняя строка карточки — прежняя.
  assert.equal(board.split('<ImportanceMark task={task} />').length - 1, 3, 'карточка колонки, бэклог, таймлайн');
  assert.equal(board.split('<PriorityDot priority={task?.priority} />').length - 1, 1, 'точка — только внутри ImportanceMark');
  assert.ok(board.includes('return level ? <LevelScale level={level} /> : <PriorityDot priority={task?.priority} />;'));
  assert.equal(board.includes('LevelChip'), false);
  const view = readFileSync(new URL('../src/components/tasks/TasksView.jsx', import.meta.url), 'utf8');
  assert.equal(view.split('const priorityMark = priorityMarkOf(task);').length - 1, 3,
    'строка списка, карточка задачи, закреплённая задача');
  assert.ok(view.includes("const LEVEL_ROW_TONE = { Disaster: 'critical', High: 'urgent', Medium: 'medium', Low: 'low' };"));
  const mobile = readFileSync(new URL('../src/components/tasks/tasks-mobile.css', import.meta.url), 'utf8');
  assert.ok(mobile.includes('.tv-task-row-priority.is-medium') && mobile.includes('.tv-task-row-priority.is-low'));
});
