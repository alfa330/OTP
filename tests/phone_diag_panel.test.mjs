import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    clockOf, dayLabel, fileNameFromDisposition, formatBytes, logQuery, phoneMatches, timeRange
} from '../src/components/sessions/phoneDiag.js';

/*
 * Вкладка «Телефоны» раздела «Сессии» (01.12.2026): журнал iCORE Phone, который телефон присылает сам.
 * Помощники — настоящие функции модуля; проводка в App.jsx и ручки панели — по исходнику.
 */

const APP = readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8');
const PANEL = readFileSync(new URL('../src/components/sessions/PhoneDiagPanel.jsx', import.meta.url), 'utf8');

test('поиск: часть ФИО и логина без регистра, номер SIP — по началу', () => {
    const item = { name: 'Тестова Анна Сергеевна', login: 'testova', sip_number: '6766' };
    assert.ok(phoneMatches(item, 'анна'));
    assert.ok(phoneMatches(item, 'ТЕСТОВА'));
    assert.ok(phoneMatches(item, '67'));
    assert.ok(!phoneMatches(item, '76'));
    assert.ok(phoneMatches(item, '  '));
    assert.ok(!phoneMatches(item, 'иванов'));
});

test('размеры и время — как в журнале, без пересчёта пояса', () => {
    assert.equal(formatBytes(512), '512 Б');
    assert.equal(formatBytes(171 * 1024), '171 КБ');
    assert.equal(formatBytes(1941817), '1,9 МБ');
    assert.equal(clockOf('2026-11-29T12:34:32.235000'), '12:34');
    assert.equal(timeRange('2026-11-29T12:34:32', '2026-11-29T15:10:52'), '12:34–15:10');
    assert.equal(timeRange('2026-11-29T12:34:32', '2026-11-29T12:34:59'), '12:34');
    assert.equal(timeRange(null, null), '');
});

test('день — с днём недели, год только не текущий', () => {
    assert.equal(dayLabel('2026-11-29', new Date(2026, 11, 1)), 'Вс, 29 ноября');
    assert.equal(dayLabel('2026-12-01', new Date(2026, 11, 1)), 'Вт, 1 декабря');
    assert.equal(dayLabel('2026-12-31', new Date(2027, 0, 2)), 'Чт, 31 декабря 2026');
    assert.equal(dayLabel('не дата'), 'не дата');
});

test('имя файла и параметры скачивания', () => {
    assert.equal(fileNameFromDisposition('attachment; filename="icore-diag-6766-2026-11-29.log"'),
        'icore-diag-6766-2026-11-29.log');
    assert.equal(fileNameFromDisposition(undefined, 'x.log'), 'x.log');
    assert.equal(logQuery({ userId: 412, date: '2026-11-29' }), 'user_id=412&date=2026-11-29');
    assert.equal(logQuery({ userId: 412, date: '2026-11-29', withoutSip: true }),
        'user_id=412&date=2026-11-29&view=phone');
});

test('вкладка «Телефоны» только супер-админу и рядом с «Видеороликами»', () => {
    assert.match(APP, /const PhoneDiagPanel = lazyWithRetry\(\(\) => import\('\.\/components\/sessions\/PhoneDiagPanel'\)\);/);
    assert.match(APP, /const showPhones = Boolean\(canManageKeys\) && panelTab === 'phones';/);
    assert.match(APP, /\{ value: 'video', label: 'Видеоролики' \}, \{ value: 'phones', label: 'Телефоны' \}/);
    assert.match(APP, /<PhoneDiagPanel base=\{API_BASE_URL\} headers=\{apiHeaders \|\| \{\}\} formatDate=\{formatDate\} \/>/);
});

test('панель ходит в ручки суперадмина и скачивает файлом, а не открывает вкладку', () => {
    for (const path of ['/api/admin/phone-diag/phones', '/api/admin/phone-diag/days', '/api/admin/phone-diag/log?']) {
        assert.ok(PANEL.includes(path), `нет ручки ${path}`);
    }
    assert.match(PANEL, /responseType: 'blob'/);
    assert.doesNotMatch(PANEL, /window\.open\(/);
});
