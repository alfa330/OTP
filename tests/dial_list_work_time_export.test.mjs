/*
 * Раздел «Удаленный КЦ»: кнопка «Время работы» — сколько часов отработали на обзвоне, в Excel, с выбором отдела,
 * сотрудников и периода (владелец, 17.12.2026). Правила — в src/components/dial_list/workTimeExport.js (без React), файл
 * собирает сервер (dial_list/work_time_export.py).
 *
 * Что защищаем:
 *   • потолок периода и имя файла совпадают с сервером;
 *   • пресеты — полные дни, по вчера; выбранный целиком идущий месяц не уходит в будущее;
 *   • выбранный отдел или сотрудник, который в новые дни не звонил, не превращается молча в «все»;
 *   • запрос несёт ровно выбранное, а кнопка стоит в шапке только «Удаленного КЦ».
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { rangeDays } from '../src/components/dial_list/callsExport.js';
import {
    WORK_TIME_MAX_DAYS, clampRange, defaultRange, departmentOptions, operatorOptions, peopleLabel, periodQuery, reportPeople,
    shortDepartment, tooLong, workTimeFileName, workTimePresets, workTimeQuery,
} from '../src/components/dial_list/workTimeExport.js';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8').split('\r\n').join('\n');

const DEPARTMENTS = [
    { id: 1, name: 'СЗоВ — Служба заботы', operators: [{ id: 7, name: 'Аннова Анна' }, { id: 8, name: 'Борисов Борис' }] },
    { id: 1954, name: 'Удаленный КЦ', operators: [{ id: 7, name: 'Аннова Анна' }] }, // перевели посреди периода
    { id: null, name: 'Без отдела', operators: [{ id: 9, name: 'Ничей Никита' }] },
];

test('потолок периода — тот же, что у сервера', () => {
    const match = read('../dial_list/work_time.py').match(/^MAX_DAYS = (\d+)$/m);
    assert.equal(WORK_TIME_MAX_DAYS, Number(match[1]));
    assert.equal(tooLong({ from: '2026-09-16', to: '2026-12-16' }), false); // 92 дня
    assert.equal(tooLong({ from: '2026-09-15', to: '2026-12-16' }), true);
});

test('имя файла — как у сервера', () => {
    // Двойники примеров tests/test_dial_list_work_time.py::test_empty_and_file_name.
    assert.equal(workTimeFileName('2026-11-01', '2026-12-16'), 'Время на обзвоне 01.11.2026 — 16.12.2026.xlsx');
    assert.equal(workTimeFileName('2026-12-10', '2026-12-10', 'СЗоВ — Служба заботы о водителях'),
        'Время на обзвоне, СЗоВ 10.12.2026.xlsx');
    assert.equal(workTimeFileName('2026-12-10', '2026-12-10', 'ООЗ - Отдел: "Запросы"'), 'Время на обзвоне, ООЗ 10.12.2026.xlsx');
    assert.equal(workTimeFileName('2026-12-10', '2026-12-10', 'Фронт / офисы?'), 'Время на обзвоне, Фронт офисы 10.12.2026.xlsx');
    assert.equal(shortDepartment('  Тез   КЦ '), 'Тез КЦ');
    assert.equal(shortDepartment(''), '');
});

test('пресеты — полные дни, по вчера', () => {
    const now = () => new Date(2026, 11, 17, 22, 0);
    const [yesterday, week, month, previous] = workTimePresets(now);
    assert.deepEqual([yesterday, week, month, previous].map((p) => p.label), ['Вчера', '7 дней', 'Этот месяц', 'Прошлый месяц']);
    assert.deepEqual(yesterday.range(), { from: '2026-12-16', to: '2026-12-16' });
    assert.deepEqual(week.range(), { from: '2026-12-10', to: '2026-12-16' });
    assert.equal(rangeDays(week.range().from, week.range().to), 7);
    assert.deepEqual(month.range(), { from: '2026-12-01', to: '2026-12-16' });
    assert.deepEqual(previous.range(), { from: '2026-11-01', to: '2026-11-30' });
    assert.deepEqual(defaultRange(now), month.range());
    // Первое число: полных дней у месяца ещё нет — один сегодняшний, а не «с 1-го по 31-е прошлого».
    const first = () => new Date(2027, 0, 1, 9, 0);
    assert.deepEqual(defaultRange(first), { from: '2027-01-01', to: '2027-01-01' });
    assert.deepEqual(workTimePresets(first)[3].range(), { from: '2026-12-01', to: '2026-12-31' });
});

test('выбор календаря: один день, идущий месяц целиком — без будущего', () => {
    const today = '2026-12-17';
    assert.deepEqual(clampRange({ from: '2026-12-01', to: '2026-12-31' }, today), { from: '2026-12-01', to: today });
    assert.deepEqual(clampRange({ from: '2026-11-01', to: '2026-11-30' }, today), { from: '2026-11-01', to: '2026-11-30' });
    assert.deepEqual(clampRange({ from: '2026-12-05', to: '' }, today), { from: '2026-12-05', to: '2026-12-05' });
    assert.deepEqual(clampRange({}, today), { from: '', to: '' });
});

test('список отделов: только звонившие, с числом людей; выбранный не пропадает', () => {
    assert.deepEqual(departmentOptions(DEPARTMENTS), [
        { value: '', label: 'Все отделы', meta: 3 }, // переведённая — один человек, а не два
        { value: '1', label: 'СЗоВ — Служба заботы', meta: 2 },
        { value: '1954', label: 'Удаленный КЦ', meta: 1 },
    ]);
    // Сменили дни, и выбранный отдел в них не звонил: остаётся выбранным с нулём, а не становится «Все отделы».
    const kept = departmentOptions(DEPARTMENTS, { id: '909', name: 'Фронт офисы' });
    assert.deepEqual(kept.at(-1), { value: '909', label: 'Фронт офисы', meta: 0, muted: true });
    assert.equal(departmentOptions(DEPARTMENTS, { id: '1', name: 'СЗоВ' }).length, 3);
    assert.deepEqual(departmentOptions(null), [{ value: '', label: 'Все отделы', meta: '' }]);
});

test('список сотрудников: отдела или всех с заголовками; выбранный, кто не звонил, остаётся', () => {
    assert.deepEqual(operatorOptions(DEPARTMENTS, '1'), [{ value: '7', label: 'Аннова Анна' }, { value: '8', label: 'Борисов Борис' }]);
    const all = operatorOptions(DEPARTMENTS);
    assert.deepEqual(all.map((o) => [o.value, o.groupLabel]),
        [['7', 'СЗоВ — Служба заботы'], ['8', 'СЗоВ — Служба заботы'], ['9', 'Без отдела']]);
    // Пустой выбор значит «все», поэтому выбранный не должен исчезнуть вместе со своими днями.
    const kept = operatorOptions(DEPARTMENTS, '1', [{ id: '8', name: 'Борисов Борис' }, { id: '55', name: 'Отпускной Олег' }]);
    assert.deepEqual(kept.at(-1), { value: '55', label: 'Отпускной Олег', meta: 'не звонил', muted: true });
    assert.equal(kept.length, 3);
});

test('сколько человек попадёт в файл', () => {
    assert.equal(reportPeople(DEPARTMENTS), 3);
    assert.equal(reportPeople(DEPARTMENTS, '1'), 2);
    assert.equal(reportPeople(DEPARTMENTS, '', ['7', '55']), 1);
    assert.equal(reportPeople(DEPARTMENTS, '909'), 0);
    assert.equal(reportPeople(null), 0);
    assert.deepEqual([0, 1, 2, 5, 11, 21, 64, 112].map(peopleLabel), ['0 сотрудников', '1 сотрудник', '2 сотрудника', '5 сотрудников',
        '11 сотрудников', '21 сотрудник', '64 сотрудника', '112 сотрудников']);
});

test('запрос несёт ровно выбранное', () => {
    const range = { from: '2026-12-01', to: '2026-12-16' };
    assert.equal(periodQuery(range), 'date_from=2026-12-01&date_to=2026-12-16');
    assert.equal(workTimeQuery(range), 'date_from=2026-12-01&date_to=2026-12-16');
    const query = new URLSearchParams(workTimeQuery({ ...range, department: '1', operators: ['7', '8'] }));
    assert.deepEqual([query.get('home_department_id'), query.get('operator_ids')], ['1', '7,8']);
    const server = read('../dial_list/routes.py');
    assert.match(server, /_work_time_ids\('home_department_id'\)/);
    assert.match(server, /_work_time_ids\('operator_ids'\)/);
});

test('кнопка — в шапке «Удаленного КЦ», со своими ручками и спокойным «пусто»', () => {
    const view = read('../src/components/dial_list/DialListView.jsx');
    const header = view.slice(view.indexOf('{/* Шапка */}'), view.indexOf('<IosSegmented'));
    // Только удалённый КЦ: у Тез и обзвонов СЗоК сервер ответит 409.
    assert.match(header, /\{selected && !tez && \(\s*<DialListWorkTimeExport[\s\S]*?departmentId=\{selected\.department_id\}[\s\S]*?ownGroups=\{reportsOnly\}/);
    assert.equal((view.match(/<DialListWorkTimeExport\b/g) || []).length, 1);
    const button = read('../src/components/dial_list/DialListWorkTimeExport.jsx');
    assert.match(button, /\/api\/dial_list\/departments\/\$\{departmentId\}\/work_time\/options\?\$\{periodQuery\(range\)\}/);
    assert.match(button, /\/api\/dial_list\/departments\/\$\{departmentId\}\/work_time\/export\?\$\{query\}/);
    assert.match(button, /const EMPTY_CODE = 'DIAL_LIST_WORK_TIME_EMPTY';/);
    assert.match(button, /link\.download = workTimeFileName\(from, to, department\?\.name \|\| ''\);/);
    assert.match(button, /\{!ownGroups && \(\s*<CustomSelect/);
    // Списки — в портале вне панели: щелчок по ним её не закрывает.
    assert.match(button, /closest\?\.\('\[data-picker-panel\]'\)/);
    assert.match(read('../src/components/ui/CustomSelect.jsx'), /data-picker-panel=""/);
    const server = read('../dial_list/routes.py');
    assert.match(server, /"code": "DIAL_LIST_WORK_TIME_EMPTY"/);
    assert.match(server, /'\/api\/dial_list\/departments\/<int:department_id>\/work_time\/options'/);
    assert.match(server, /'\/api\/dial_list\/departments\/<int:department_id>\/work_time\/export'/);
});
