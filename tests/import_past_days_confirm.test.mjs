/*
 * «Графики работы» → «Импорт из Excel»: файл, задевающий прошедшие дни, — только после
 * окна подтверждения с 5 секундами на прочтение и кнопкой «Принять».
 *
 * 05.12.2026 файл графика на 07–13.12 с ноябрьскими датами в шапке молча переписал
 * 07–13.11 у 70 операторов «Основы» и пересчитал по чужим сменам их часы, опоздания и
 * штрафы. Сервер теперь отвечает на такой файл 409 (tests/test_work_schedule_import_past_days.py),
 * а здесь — окно: что оно называет, когда «Принять» доступна и что App.jsx отправляет
 * файл повторно только с confirm_past_days=1.
 *
 * Серверный рендер (react-dom/server) эффектов не запускает — окно в первый кадр после
 * открытия, отсчёт ещё не начат: ровно то, что человек видит первым.
 *
 * Запуск: node --test tests/import_past_days_confirm.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const require = createRequire(import.meta.url);
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const esbuild = require('esbuild');

const ROOT = new URL('../', import.meta.url);
const rootPath = (rel) => new URL(rel, ROOT).pathname.replace(/^\/([A-Za-z]:)/, '$1');
// Сборка — внутри node_modules: из системного temp react не резолвится.
const OUT_DIR = rootPath('node_modules/.cache/otp-import-past-days-test/');
mkdirSync(OUT_DIR, { recursive: true });

async function bundle(entry, name) {
    const result = await esbuild.build({
        entryPoints: [rootPath(entry)],
        bundle: true,
        write: false,
        format: 'esm',
        platform: 'node',
        target: 'node18',
        jsx: 'transform',
        loader: { '.jsx': 'jsx', '.js': 'jsx', '.css': 'empty' },
        external: ['react', 'react-dom', 'lucide-react'],
        logLevel: 'silent',
    });
    const outPath = join(OUT_DIR, `${name}.mjs`);
    writeFileSync(outPath, result.outputFiles[0].text);
    return import(pathToFileURL(outPath).href + `?t=${Date.now()}`);
}

const helpers = await bundle('src/components/schedule/importPastDays.js', 'importPastDays');
const dialog = await bundle('src/components/schedule/ImportPastDaysConfirm.jsx', 'ImportPastDaysConfirm');
const ImportPastDaysConfirm = dialog.default;
const { ImportPastDaysConfirmFooter } = dialog;

// Ответ сервера на файл 05.12.2026: декабрьский график с ноябрьскими датами.
const NOVEMBER_PAYLOAD = {
    error: 'Файл затрагивает прошедшие дни — нужно подтверждение',
    code: 'IMPORT_PAST_DAYS_CONFIRM_REQUIRED',
    past_days: { start_date: '2026-11-07', end_date: '2026-11-13', days: 7, employees: 70, cells: 490 },
    file_period: { start_date: '2026-11-07', end_date: '2026-11-13' },
};

const textOf = (html) => html.replace(/<[^>]+>/g, ' ').replace(/&nbsp;/g, ' ').replace(/\s+/g, ' ').trim();

test('код ответа совпадает с сервером', () => {
    const bot = readFileSync(rootPath('bot_schedule2.py'), 'utf8');
    const match = /SCHEDULE_IMPORT_PAST_DAYS_CONFIRM_CODE = '([^']+)'/.exec(bot);
    assert.ok(match, 'константа кода в bot_schedule2.py');
    assert.equal(helpers.IMPORT_PAST_DAYS_CONFIRM_CODE, match[1]);
});

test('окно открывает только 409 с этим кодом и периодом', () => {
    const is = helpers.isImportPastDaysConfirmResponse;
    assert.equal(is(409, NOVEMBER_PAYLOAD), true);
    assert.equal(is(400, NOVEMBER_PAYLOAD), false);
    assert.equal(is(409, { ...NOVEMBER_PAYLOAD, code: 'OTHER' }), false);
    assert.equal(is(409, { code: NOVEMBER_PAYLOAD.code }), false);
    assert.equal(is(409, null), false);
});

test('«Принять» доступна ровно через 5 секунд', () => {
    const left = (ms) => helpers.readSecondsLeft(1000, 1000 + ms);
    assert.equal(helpers.IMPORT_PAST_DAYS_READ_SECONDS, 5);
    assert.equal(left(0), 5);
    assert.equal(left(200), 5);
    assert.equal(left(1000), 4);
    assert.equal(left(4000), 1);
    assert.equal(left(4999), 1);
    assert.equal(left(5000), 0);
    assert.equal(left(60000), 0);
    assert.equal(left(-500), 5, 'часы назад — отсчёт не сокращается');
});

test('период, дни и сотрудники — словами', () => {
    const summary = helpers.importPastDaysSummary(NOVEMBER_PAYLOAD);
    assert.equal(summary.period, '07.11.2026 — 13.11.2026');
    assert.equal(summary.countsLine, '7 дней · 70 сотрудников');
    assert.equal(summary.filePeriod, '', 'даты файла те же — второй строкой не повторяем');

    const one = helpers.importPastDaysSummary({
        past_days: { start_date: '2026-12-05', end_date: '2026-12-05', days: 1, employees: 1 },
        file_period: { start_date: '2026-12-05', end_date: '2026-12-11' },
    });
    assert.equal(one.period, '05.12.2026');
    assert.equal(one.countsLine, '1 день · 1 сотрудник');
    assert.equal(one.filePeriod, '05.12.2026 — 11.12.2026');
    assert.equal(helpers.importPastDaysSummary({ past_days: { days: 3, employees: 22 } }).countsLine,
        '3 дня · 22 сотрудника');
    assert.equal(helpers.importPastDaysSummary(null).period, '');
});

test('первый кадр окна: период, предупреждение и «Принять (5)» недоступна', () => {
    const html = renderToStaticMarkup(React.createElement(ImportPastDaysConfirm, {
        open: true, payload: NOVEMBER_PAYLOAD, fileName: 'График 07-13.xlsx',
        onCancel: () => {}, onAccept: () => {},
    }));
    const text = textOf(html);
    assert.match(text, /Импорт затронет прошедшие дни/);
    assert.match(text, /Файл: График 07-13\.xlsx/);
    assert.match(text, /07\.11\.2026 — 13\.11\.2026/);
    assert.match(text, /7 дней · 70 сотрудников/);
    assert.match(text, /часы, опоздания и штрафы за них пересчитаются/);
    assert.match(text, /Проверьте месяц в шапке файла/);
    assert.match(text, /Отмена/);
    assert.match(text, /Принять \(5\)/);
    const accept = /<button[^>]*>(?:(?!<\/button>).)*Принять(?:(?!<\/button>).)*<\/button>/s.exec(html)[0];
    assert.match(accept, /disabled=""/, 'в первый кадр «Принять» нельзя нажать');
    const cancel = /<button[^>]*>\s*Отмена\s*<\/button>/s.exec(html)[0];
    assert.doesNotMatch(cancel, /disabled=""/, '«Отмена» доступна сразу');
});

test('закрытое окно ничего не рисует', () => {
    const html = renderToStaticMarkup(React.createElement(ImportPastDaysConfirm, {
        open: false, payload: null, onCancel: () => {}, onAccept: () => {},
    }));
    assert.equal(html, '');
});

/* Кнопки подвала как элементы: «Принять» во время отсчёта не зовёт onAccept, даже если
   нажатие дошло (disabled снимают расширения и инструменты разработчика). */
function footerButtons(secondsLeft, calls) {
    const tree = ImportPastDaysConfirmFooter({
        secondsLeft,
        onCancel: () => calls.push('cancel'),
        onAccept: () => calls.push('accept'),
    });
    return React.Children.toArray(tree.props.children);
}

test('во время отсчёта «Принять» не срабатывает, после — срабатывает', () => {
    const calls = [];
    let [cancel, accept] = footerButtons(3, calls);
    assert.equal(accept.props.disabled, true);
    accept.props.onClick();
    assert.deepEqual(calls, []);
    cancel.props.onClick();
    assert.deepEqual(calls, ['cancel']);

    [cancel, accept] = footerButtons(0, calls);
    assert.equal(accept.props.disabled, false);
    accept.props.onClick();
    assert.deepEqual(calls, ['cancel', 'accept']);
    assert.match(renderToStaticMarkup(accept), />Принять</);
});

test('App.jsx: 409 открывает окно, повтор — с confirm_past_days=1, сам по себе — никогда', () => {
    const app = readFileSync(rootPath('src/App.jsx'), 'utf8');
    const start = app.indexOf('const runPlannerExcelImport = async');
    assert.ok(start > 0, 'функция загрузки файла графика');
    const body = app.slice(start, app.indexOf('const handlePlannerExcelImportFileChange', start));
    assert.match(body, /if \(confirmPastDays\) formData\.append\('confirm_past_days', '1'\);/);
    assert.match(body, /!confirmPastDays && isImportPastDaysConfirmResponse\(response\.status, payload\)/);
    assert.match(body, /setExcelPastDaysConfirm\(\{ file, payload \}\);\s*return;/);
    // Подтверждение уходит только из «Принять»: других вызовов с confirmPastDays: true нет.
    const confirmedCalls = app.match(/runPlannerExcelImport\([^)]*confirmPastDays: true/g) || [];
    assert.equal(confirmedCalls.length, 1);
    const accept = app.slice(app.indexOf('const acceptPlannerExcelPastDaysImport'));
    assert.match(accept.slice(0, 400), /runPlannerExcelImport\(pending\.file, \{ confirmPastDays: true \}\)/);
    assert.match(app, /<ImportPastDaysConfirm[\s\S]{0,400}onAccept=\{acceptPlannerExcelPastDaysImport\}/);
});
