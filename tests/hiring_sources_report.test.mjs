// «Отчёты → Источники» (просьба HR 10.12.2026): логика экрана — sourcesReportMeta.js.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    DEFAULT_MODE, PERIOD_MODES, REASON_GROUP_ALL, barWidth, candidatesText, canGoNext, cellKey, clampRange, periodLabel,
    periodRange, pickMode, reasonKey, reportColumns, rowHint, shiftAnchor, sourcesQuery, sourcesViewReady,
} from '../src/components/hiring/sourcesReportMeta.js';

test('view exists only on a server that serves it; modes day / week / month / period, month by default', () => {
    assert.equal(sourcesViewReady({ meta: { reports_sources: true } }), true);
    assert.equal(sourcesViewReady({ meta: {} }), false);
    assert.equal(sourcesViewReady(null), false);
    assert.deepEqual(PERIOD_MODES.map((item) => item.label), ['День', 'Неделя', 'Месяц', 'Период']);
    assert.equal(DEFAULT_MODE, 'month');
    assert.equal(pickMode('week'), 'week');
    assert.equal(pickMode('year'), 'month');
    assert.equal(pickMode(undefined), 'month');
});

test('period range: day, week Monday to Sunday across months and years, month to its last day', () => {
    assert.deepEqual(periodRange('day', '2026-12-10'), { from: '2026-12-10', to: '2026-12-10' });
    // Четверг 10.12.2026 — неделя с понедельника 7.12 по воскресенье 13.12.
    assert.deepEqual(periodRange('week', '2026-12-10'), { from: '2026-12-07', to: '2026-12-13' });
    assert.deepEqual(periodRange('week', '2026-12-07'), { from: '2026-12-07', to: '2026-12-13' });
    assert.deepEqual(periodRange('week', '2026-12-13'), { from: '2026-12-07', to: '2026-12-13' });
    assert.deepEqual(periodRange('week', '2027-01-01'), { from: '2026-12-28', to: '2027-01-03' });
    assert.deepEqual(periodRange('month', '2026-12-10'), { from: '2026-12-01', to: '2026-12-31' });
    assert.deepEqual(periodRange('month', '2028-02-15'), { from: '2028-02-01', to: '2028-02-29' });
    assert.deepEqual(periodRange('month', '2026-11-30'), { from: '2026-11-01', to: '2026-11-30' });
    assert.deepEqual(periodRange('day', ''), { from: '', to: '' });
});

test('stepping periods: back and forth, month from the 1st, not into the future', () => {
    assert.equal(shiftAnchor('day', '2026-12-01', -1), '2026-11-30');
    assert.equal(shiftAnchor('week', '2026-12-10', 1), '2026-12-17');
    assert.equal(shiftAnchor('month', '2026-01-31', 1), '2026-02-01');
    assert.equal(shiftAnchor('month', '2026-01-15', -1), '2025-12-01');
    assert.equal(shiftAnchor('day', 'bad', 1), 'bad');
    const today = '2026-12-10';
    assert.equal(canGoNext('day', '2026-12-09', today), true);
    assert.equal(canGoNext('day', today, today), false);
    assert.equal(canGoNext('week', '2026-12-03', today), true);         // следующая неделя 7–13.12 уже идёт
    assert.equal(canGoNext('week', today, today), false);
    assert.equal(canGoNext('month', '2026-11-05', today), true);
    assert.equal(canGoNext('month', today, today), false);
});

test('days sent to the server stop at today and keep their order', () => {
    const today = '2026-12-10';
    assert.deepEqual(clampRange({ from: '2026-12-01', to: '2026-12-31' }, today), { from: '2026-12-01', to: '2026-12-10' });
    assert.deepEqual(clampRange({ from: '2026-12-20', to: '2026-12-25' }, today), { from: '2026-12-10', to: '2026-12-10' });
    assert.deepEqual(clampRange({ from: '2026-12-09', to: '2026-12-02' }, today), { from: '2026-12-02', to: '2026-12-09' });
    assert.deepEqual(clampRange({ from: '', to: '' }, today), { from: '', to: '' });
});

test('period labels: day with weekday, week within and across months, month, other year', () => {
    const today = '2026-12-10';
    assert.equal(periodLabel('day', '2026-12-10', today), '10 декабря, чт');
    assert.equal(periodLabel('day', '2025-12-31', today), '31 декабря 2025, ср');
    assert.equal(periodLabel('week', '2026-12-10', today), '7 — 13 декабря');
    assert.equal(periodLabel('week', '2026-12-01', today), '30 ноября — 6 декабря');
    assert.equal(periodLabel('week', '2027-01-01', today), '28 декабря — 3 января 2027');
    assert.equal(periodLabel('month', '2026-12-10', today), 'Декабрь 2026');
    assert.equal(periodLabel('month', '', today), '');
});

test('query, columns, keys, bars and hints', () => {
    assert.deepEqual(sourcesQuery({ from: '2026-12-01', to: '2026-12-10' }, []), { from: '2026-12-01', to: '2026-12-10' });
    assert.deepEqual(sourcesQuery({ from: '2026-12-01', to: '2026-12-10' }, ['1', 596]), { from: '2026-12-01', to: '2026-12-10', sources: '1,596' });
    assert.deepEqual(sourcesQuery(null, null), {});
    const hh = { key: '1', label: 'HeadHunter' };
    const target = { key: '4', label: 'Таргет' };
    const total = { key: 'all', label: 'Итого' };
    assert.deepEqual(reportColumns({ columns: [hh, target], total }), [hh, target, { ...total, total: true }]);
    // Один источник — его столбец и есть итог; без данных — пусто.
    assert.deepEqual(reportColumns({ columns: [hh], total }), [hh]);
    assert.deepEqual(reportColumns(null), []);
    assert.equal(cellKey(hh, 'line'), '1:line');
    assert.equal(cellKey(total, 'contact'), 'all:contact');
    assert.equal(reasonKey(hh, 'refusal_ours', 'Языковой барьер'), '1:reason:refusal_ours:Языковой барьер');
    assert.equal(reasonKey(total, 'drop_self', REASON_GROUP_ALL), 'all:reason:drop_self:*');
    assert.deepEqual([[0, 10], [1, 10], [5, 10], [1, 1000], [12, 10], [3, 0], ['4', '8']].map(([count, taken]) => barWidth(count, taken)),
        [0, 10, 50, 3, 100, 0, 50]);
    assert.equal(rowHint({ hint: 'Дозвонились.', base_label: 'от взятых в работу' }), 'Дозвонились. Процент — от взятых в работу.');
    assert.equal(rowHint({ hint: 'Взяты.', base_label: null }), 'Взяты.');
    assert.deepEqual([0, 1, 2, 5, 11, 21, 22, 112, 1961].map(candidatesText),
        ['0 кандидатов', '1 кандидат', '2 кандидата', '5 кандидатов', '11 кандидатов', '21 кандидат', '22 кандидата', '112 кандидатов',
            '1961 кандидат']);
});
