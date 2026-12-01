// «Учёт часов»: часы, введённые вручную (01.12.2026). Автопересчёт по статусам их больше не
// трогает; окно ячейки показывает пометку с автором и «Вернуть авто», ячейка месяца — точку.
// Здесь подписи пометки, точка в календаре телефона и то, что окно шлёт часы на сервер только
// после ручной правки (иначе сохранение штрафа записывало бы поверх автоподсчёта старое число).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
  formatManualWorkTimeAt,
  isManualWorkTime,
  manualWorkTimeMarkerTitle,
  manualWorkTimeNote,
} from '../src/components/hours/manualWorkTime.js';
import { HOURS_PHONE_MARKERS, buildHoursPhoneMonth } from '../src/components/hours/hoursAccountingPhone.js';

const APP = readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8');
const MOBILE = readFileSync(new URL('../src/components/hours/HoursAccountingMobile.jsx', import.meta.url), 'utf8');

const NBSP = '\u00A0';

const manualDay = {
  work_time: 7.0017,
  work_time_manual: true,
  work_time_auto: 0.0017,
  work_time_manual_by: 'Сабыр Азана',
  work_time_manual_at: '2026-11-26T17:44',
};

const sliceFrom = (source, start, length = 4000) => {
  const at = source.indexOf(start);
  assert.ok(at >= 0, `нет «${start}»`);
  return source.slice(at, at + length);
};

test('подпись ручных часов: автор, время и что насчитал бы автоподсчёт', () => {
  assert.equal(manualWorkTimeNote(manualDay), `Вручную · Сабыр Азана, 26.11${NBSP}17:44 · авто${NBSP}0,00${NBSP}ч`);
  assert.equal(manualWorkTimeNote({ work_time_manual: true, work_time_auto: 6.5 }), `Вручную · авто${NBSP}6,50${NBSP}ч`);
  assert.equal(manualWorkTimeNote({ work_time_manual: true }), 'Вручную', 'без автоподсчёта — одно слово');
  assert.equal(manualWorkTimeMarkerTitle(manualDay), `Вручную · Сабыр Азана, 26.11${NBSP}17:44 · авто${NBSP}0,00${NBSP}ч — автопересчёт эти часы не меняет`);
  assert.equal(formatManualWorkTimeAt('2026-12-01 09:05:33'), `01.12${NBSP}09:05`);
  assert.equal(formatManualWorkTimeAt('не время'), '');
});

test('пометка — только у дня, где сервер её поставил', () => {
  assert.equal(isManualWorkTime(manualDay), true);
  assert.equal(isManualWorkTime({ work_time: 8 }), false);
  assert.equal(isManualWorkTime({ work_time_manual: 'true' }), false, 'строка — не пометка');
  assert.equal(isManualWorkTime(null), false);
});

test('календарь телефона: точка «Вручную» у ручного дня и в легенде', () => {
  const model = buildHoursPhoneMonth({
    op: { operator_id: 1, daily: { 1: manualDay, 2: { work_time: 3 } } },
    month: '2026-11',
    days: [1, 2],
    tab: 'work_time',
    monthRelation: -1,
    scales: { work: 10 },
  });
  assert.deepEqual(model.cells[0].markers, ['manual']);
  assert.deepEqual(model.cells[1].markers, []);
  assert.deepEqual(model.markers, ['manual']);
  assert.equal(HOURS_PHONE_MARKERS.manual.label, 'Вручную');
  const other = buildHoursPhoneMonth({
    op: { operator_id: 1, daily: { 1: manualDay } }, month: '2026-11', days: [1], tab: 'calls',
    monthRelation: -1, scales: {},
  });
  assert.deepEqual(other.cells[0].markers, [], 'метки — только на вкладке часов');
});

test('окно ячейки шлёт часы только после ручной правки или у уже ручного дня', () => {
  const save = sliceFrom(APP, 'async function saveCell() {', 2500);
  assert.match(save, /\.\.\.\(\(cellModel\.work_time_touched \|\| cellModel\.work_time_manual\) \? \{/);
  assert.match(save, /work_time_manual: cellModel\.work_time_manual === true/);
  assert.doesNotMatch(save, /^\s*work_time: Number\(cellModel\.work_time\) \|\| 0,\s*\n\s*break_time/m,
    'безусловная отправка часов вернулась бы к затиранию автоподсчёта');

  const update = sliceFrom(APP, 'function updateCellField(field, value) {', 900);
  assert.match(update, /if \(field === 'work_time'\) \{[\s\S]*?next\.work_time_manual = true;[\s\S]*?next\.work_time_touched = true;/);

  const clear = sliceFrom(APP, 'function clearCellFields() {', 700);
  assert.match(clear, /next\.work_time_manual = false;/);

  const bulk = sliceFrom(APP, 'async function bulkDeleteSelectedHourCells() {', 2500);
  assert.match(bulk, /work_time: 0,\s*\n\s*\/\/[^\n]*\n\s*work_time_manual: false,/, 'удаление снимает пометку');
});

test('«Вернуть авто» — на компьютере и на телефоне, через ту же ручку с правами СВ', () => {
  const reset = sliceFrom(APP, 'async function resetCellWorkTimeAuto() {', 2500);
  assert.match(reset, /\/api\/hours\/upload_group_day/);
  assert.match(reset, /work_time_reset_auto: true/);
  assert.match(APP, /cellModel\.work_time_saved_manual && \(/);
  assert.match(APP, /onClick=\{resetCellWorkTimeAuto\}/);
  assert.match(APP, /resetWorkTimeAuto: resetCellWorkTimeAuto,/);
  assert.match(MOBILE, /field\.key === 'work_time' && model\.work_time_saved_manual/);
  assert.match(MOBILE, /onClick=\{day\.resetWorkTimeAuto\}/);
  // Точка в ячейке месяца на компьютере.
  assert.match(APP, /isManualWorkTime\(d\) \? \{ key: 'manual'/);
});
