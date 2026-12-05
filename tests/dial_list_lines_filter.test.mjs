// Поиск и фильтр по отделам во вкладке «Линии» (владелец 05.12.2026: «К табу Линии нужно добавить возможность поиск и
// фильтрацию по отделам»). Чистая логика — src/components/dial_list/linesFilter.js, проводка — DialListLinesPanel.jsx.
// Что защищаем: отделы с числом линий и «Свободные линии»; поиск по словам в номере, ФИО, логине, Binotel и отделе;
// пока фильтр включён, «Всем» переключает только показанных — и об этом сказано на кнопке.
//
// Запуск: node --test tests/dial_list_lines_filter.test.mjs

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import {
    ALL_DEPARTMENTS, FREE_LINES, departmentOptions, filterActive, filterLines, lineDepartment, lineMatches,
    shownOperatorIds,
} from '../src/components/dial_list/linesFilter.js';

const read = (path) => readFileSync(new URL(`../${path}`, import.meta.url), 'utf8').split('\r\n').join('\n');

const LINES = [
    { internal_number: '901', icore_user: { id: 1, name: 'Тестова Алёна', login: 'alena', home_department: 'Удаленный КЦ' } },
    { internal_number: '902', icore_user: { id: 2, name: 'Пробный Пётр', login: 'petr', guest: true,
        department_name: 'СЗоВ', home_department: 'СЗоВ' }, binotel_employee: { name: 'Оператор 902', email: 'op902@example.com' } },
    { internal_number: '903', icore_user: { id: 3, name: 'Учебная Ирина', login: 'irina', home_department: 'Удаленный КЦ' } },
    { internal_number: '904', icore_user: null },
    { internal_number: '905', icore_user: { id: 5, name: 'Робот Сидящий', login: 'robo', home_department: 'СЗоВ' },
        informer: true },
    // Старый сервер: отдел только у «гостя» (department_name), у своего — пусто.
    { internal_number: '906', icore_user: { id: 6, name: 'Старый Сервер', login: 'old', guest: false, department_name: '' } },
];

test('отдел линии: home_department, у старого сервера — department_name гостя; свободная — пусто', () => {
    assert.equal(lineDepartment(LINES[0]), 'Удаленный КЦ');
    assert.equal(lineDepartment({ icore_user: { guest: true, department_name: 'СЗоВ' } }), 'СЗоВ');
    assert.equal(lineDepartment(LINES[3]), '');
    assert.equal(lineDepartment(LINES[5]), 'Без отдела');
    // Свой сотрудник у старого сервера — отдел-хозяин линий (его передаёт панель); «гость» — свой отдел.
    assert.equal(lineDepartment(LINES[5], 'Удаленный КЦ'), 'Удаленный КЦ');
    assert.equal(lineDepartment({ icore_user: { guest: true, department_name: 'СЗоВ' } }, 'Удаленный КЦ'), 'СЗоВ');
    assert.deepEqual(filterLines(LINES, { department: 'Удаленный КЦ', ownDepartment: 'Удаленный КЦ' })
        .map((l) => l.internal_number), ['901', '903', '906']);
});

test('варианты фильтра: все, отделы по числу линий, без отдела, свободные — с числами', () => {
    assert.deepEqual(departmentOptions(LINES), [
        { value: ALL_DEPARTMENTS, label: 'Все отделы · 6' },
        { value: 'СЗоВ', label: 'СЗоВ · 2' },
        { value: 'Удаленный КЦ', label: 'Удаленный КЦ · 2' },
        { value: 'Без отдела', label: 'Без отдела · 1' },
        { value: FREE_LINES, label: 'Свободные линии · 1' },
    ]);
    assert.deepEqual(departmentOptions(null), [{ value: ALL_DEPARTMENTS, label: 'Все отделы · 0' }]);
});

test('поиск: каждое слово — в номере, ФИО, логине, Binotel или отделе; регистр и «ё» не важны', () => {
    assert.ok(lineMatches(LINES[0], 'алена'));
    assert.ok(lineMatches(LINES[0], 'ТЕСТОВА  алёна'));
    assert.ok(lineMatches(LINES[0], '@alena'));
    assert.ok(lineMatches(LINES[1], '902'));
    assert.ok(lineMatches(LINES[1], 'op902@'));
    assert.ok(lineMatches(LINES[1], 'сзов пётр'));
    assert.ok(!lineMatches(LINES[1], 'сзов ирина'));
    assert.ok(lineMatches(LINES[3], '904'));
    assert.ok(lineMatches(LINES[3], '   '));
});

test('фильтр: отдел, свободные, поиск вместе; «Показанным» — сотрудники показанных линий', () => {
    assert.deepEqual(filterLines(LINES, { department: 'СЗоВ' }).map((l) => l.internal_number), ['902', '905']);
    assert.deepEqual(filterLines(LINES, { department: FREE_LINES }).map((l) => l.internal_number), ['904']);
    assert.deepEqual(filterLines(LINES, { department: 'Удаленный КЦ', query: 'ирина' }).map((l) => l.internal_number), ['903']);
    assert.deepEqual(filterLines(LINES, {}).length, LINES.length);
    assert.equal(filterActive({}), false);
    assert.equal(filterActive({ query: '  ' }), false);
    assert.equal(filterActive({ query: 'а' }), true);
    assert.equal(filterActive({ department: FREE_LINES }), true);
    // Человек на линии автоинформатора — тоже оператор (как у «Всем»); свободные линии — без сотрудника.
    assert.deepEqual(shownOperatorIds(filterLines(LINES, { department: 'СЗоВ' })), [2, 5]);
    assert.deepEqual(shownOperatorIds(filterLines(LINES, { department: FREE_LINES })), []);
});

test('проводка: поле поиска и список отделов над линиями, «Показанным (N)» шлёт поимённо', () => {
    const panel = read('src/components/dial_list/DialListLinesPanel.jsx');
    assert.match(panel, /import \{ ALL_DEPARTMENTS, departmentOptions, filterActive, filterLines, shownOperatorIds \} from '\.\/linesFilter';/);
    assert.match(panel, /aria-label="Поиск по линиям"/);
    assert.match(panel, /ariaLabel="Отдел"/);
    assert.match(panel, /const shown = narrowed \? filterLines\(lines, filters\) : lines;/);
    assert.match(panel, /const ownDepartment = hosted \? \(lineModes\?\.host\?\.name \|\| ''\) : departmentName;/);
    assert.match(panel, /\) : shown\.map\(\(line\) => \{/);
    assert.match(panel, /\{narrowed \? `Показанным \(\$\{bulkCount\}\):` : 'Всем:'\}/);
    assert.match(panel, /switchMode\(\{ \.\.\.modeRequest\(value\), user_ids: shownIds \}, 'all'\);/);
    assert.match(panel, /switchMode\(\{ \.\.\.modeRequest\(value\), all: true \}, 'all'\);/);
    const service = read('dial_list/service.py');
    assert.match(service, /"home_department": r\[8\] or ""\}/);
    assert.match(service, /"home_department": holder\.get\("home_department"\) or ""\} if holder else None,/);
});
