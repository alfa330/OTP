/*
 * Раздел «Удаленный КЦ»: кнопка «Детализация» — звонки отдела за период в Excel (владелец,
 * 15.10.2026). Правила кнопки — в src/components/dial_list/callsExport.js (без React), файл
 * собирает сервер (dial_list/calls_export.py).
 *
 * Что защищаем:
 *   • потолок периода и имя файла совпадают с сервером: период, который кнопка пропустила,
 *     сервер не отклонит, а имя скачанного файла (его ставит сайт) — то же, что у сервера;
 *   • пресеты дают ровно те дни, что написаны на кнопках, и не уходят в будущее;
 *   • число дней считается по календарю, а не по часам (перевод часов его не сдвигает);
 *   • кнопка стоит в шапке раздела и ходит в свою ручку отдела;
 *   • «Скачать детальный отчёт» (владелец, 11.12.2026) — внизу блока «Документы» «Аналитики», по месяцу, который
 *     показан, своей ручкой; имя файла — как у сервера (sign_export.report_filename).
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    ACTIVATION_CALLS_TITLE, EXPORT_MAX_DAYS, activationCallsTitle, baseExportFileName, baseExportQuery, exportFileName,
    exportPresets, isoDay, maxDaysLabel, rangeDays, signExportFileName,
} from '../src/components/dial_list/callsExport.js';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8').split('\r\n').join('\n');

test('потолок периода — тот же, что у сервера', () => {
    const server = read('../dial_list/calls_export.py');
    const match = server.match(/^MAX_DAYS = (\d+)$/m);
    assert.ok(match, 'MAX_DAYS не найден в dial_list/calls_export.py');
    assert.equal(EXPORT_MAX_DAYS, Number(match[1]));
    assert.equal(EXPORT_MAX_DAYS, 31);
    assert.equal(maxDaysLabel(), '31 дня');
    assert.equal(maxDaysLabel(7), '7 дней');
    assert.equal(maxDaysLabel(11), '11 дней');
    assert.equal(maxDaysLabel(21), '21 дня');
});

test('имя файла — как у сервера', () => {
    assert.equal(exportFileName('2026-10-01', '2026-10-15'), 'Детализация звонков 01.10.2026 — 15.10.2026.xlsx');
    assert.equal(exportFileName('2026-10-15', '2026-10-15'), 'Детализация звонков 15.10.2026.xlsx');
    const server = read('../dial_list/calls_export.py');
    // Сервер: f"Детализация звонков {period_label(...)}.xlsx", период — «%d.%m.%Y — %d.%m.%Y».
    assert.match(server, /return f"Детализация звонков \{period_label\(day_from, day_to\)\}\.xlsx"/);
    assert.match(server, /return f"\{day_from:%d\.%m\.%Y\} — \{day_to:%d\.%m\.%Y\}"/);
});

test('число дней — по календарю, обе границы включительно', () => {
    assert.equal(rangeDays('2026-10-01', '2026-10-01'), 1);
    assert.equal(rangeDays('2026-10-01', '2026-10-31'), 31);
    assert.equal(rangeDays('2026-09-01', '2026-10-01'), 31);
    assert.equal(rangeDays('2026-09-01', '2026-10-02'), 32);
    // Через переход на летнее время в Европе (29.03.2026) — сутки не теряются.
    assert.equal(rangeDays('2026-03-28', '2026-03-30'), 3);
    assert.equal(rangeDays('', '2026-10-01'), 0);
    // Февраль високосного года и смена года.
    assert.equal(rangeDays('2028-02-01', '2028-02-29'), 29);
    assert.equal(rangeDays('2026-12-31', '2027-01-01'), 2);
});

test('пресеты: сегодня, вчера, неделя, месяц с первого числа', () => {
    const now = () => new Date(2026, 9, 15, 23, 50); // 15.10.2026, поздний вечер
    const [today, yesterday, week, month] = exportPresets(now);
    assert.deepEqual([today.label, yesterday.label, week.label, month.label], ['Сегодня', 'Вчера', '7 дней', 'Месяц']);
    assert.deepEqual(today.range(), { from: '2026-10-15', to: '2026-10-15' });
    assert.deepEqual(yesterday.range(), { from: '2026-10-14', to: '2026-10-14' });
    assert.deepEqual(week.range(), { from: '2026-10-09', to: '2026-10-15' });
    assert.equal(rangeDays(week.range().from, week.range().to), 7);
    assert.deepEqual(month.range(), { from: '2026-10-01', to: '2026-10-15' });
    // Первое число месяца: «Вчера» — последний день прошлого, «Месяц» — один сегодняшний день.
    const first = () => new Date(2026, 10, 1, 9, 0);
    const [, y2, , m2] = exportPresets(first);
    assert.deepEqual(y2.range(), { from: '2026-10-31', to: '2026-10-31' });
    assert.deepEqual(m2.range(), { from: '2026-11-01', to: '2026-11-01' });
    // Ни один пресет не длиннее потолка и не заходит в завтра.
    for (const preset of exportPresets(now)) {
        const { from, to } = preset.range();
        assert.ok(rangeDays(from, to) <= EXPORT_MAX_DAYS, preset.label);
        assert.ok(to <= isoDay(now()), preset.label);
    }
});

test('пресеты считают день в момент нажатия, а не при загрузке страницы', () => {
    let moment = new Date(2026, 9, 15, 23, 59);
    const [today] = exportPresets(() => moment);
    assert.deepEqual(today.range(), { from: '2026-10-15', to: '2026-10-15' });
    moment = new Date(2026, 9, 16, 0, 1); // раздел открыт со вчера, полночь прошла
    assert.deepEqual(today.range(), { from: '2026-10-16', to: '2026-10-16' });
});

test('кнопка — в шапке раздела и ходит в ручку своего отдела', () => {
    const view = read('../src/components/dial_list/DialListView.jsx');
    assert.match(view, /import DialListCallsExport from '\.\/DialListCallsExport';/);
    // В шапке (до полосы вкладок), только при выбранном отделе, с его id — в «Удаленном КЦ» и «Активации водителей»
    // (30.11.2026, своя книга и своё имя файла); «Воронка ОП Tez» кнопки не получает (там успешка — другая).
    const header = view.slice(view.indexOf('{/* Шапка */}'), view.indexOf('<IosSegmented'));
    assert.match(header, /\{selected && \(!tez \|\| activation\) && \(\s*<DialListCallsExport[\s\S]*?departmentId=\{selected\.department_id\}/);
    assert.match(header, /fileTitle=\{activation \? activationCallsTitle\(selected\.department_name\) : undefined\}/);
    assert.equal((view.match(/<DialListCallsExport\b/g) || []).length, 1);
    const button = read('../src/components/dial_list/DialListCallsExport.jsx');
    assert.match(button, /\/api\/dial_list\/departments\/\$\{departmentId\}\/calls\/export\?/);
    // Эталон формы: календарь сайта с «Подтвердить», а не системный <input type="date">.
    assert.match(button, /<IosDateRangeCalendar/);
    assert.doesNotMatch(button, /type="date"/);
    // Пустой период — спокойной строкой под кнопкой, а не красным тостом «ошибки».
    assert.match(button, /const EMPTY_CODE = 'DIAL_LIST_CALLS_EXPORT_EMPTY';/);
    assert.match(button, /data\?\.code === EMPTY_CODE\) tell\('empty', /);
    assert.match(button, /NOTICE_TONE = \{ empty: 'text-amber-600', error: 'text-rose-500' \}/);
    const server = read('../dial_list/routes.py');
    assert.match(server, /"code": "DIAL_LIST_CALLS_EXPORT_EMPTY"/);
    assert.match(server, /'\/api\/dial_list\/departments\/<int:department_id>\/calls\/export'/);
});

/* «Активация водителей» (владелец, 30.11.2026: «нету выгрузки в excel, тоже нужно добавить» — «обе»): детализация звонков
   своей книгой и водители базы месяца кнопкой во вкладке «База». Имена файлов — двойники activation_export.py. */
test('«Активация»: имена файлов и запрос месяца — как у сервера', () => {
    assert.equal(ACTIVATION_CALLS_TITLE, 'Активация — детализация звонков');
    assert.equal(exportFileName('2026-11-01', '2026-11-30', ACTIVATION_CALLS_TITLE),
        'Активация — детализация звонков 01.11.2026 — 30.11.2026.xlsx');
    assert.equal(exportFileName('2026-11-01', '2026-11-30'), 'Детализация звонков 01.11.2026 — 30.11.2026.xlsx');
    assert.equal(baseExportFileName('2026-11-01'), 'Активация — водители базы Ноябрь 2026.xlsx');
    assert.equal(baseExportFileName('2026-01'), 'Активация — водители базы Январь 2026.xlsx');
    assert.equal(baseExportFileName(''), 'Активация — водители базы.xlsx');
    // «Обзвон СЗоК» (05.12.2026): имя начинается с названия обзвона; запрещённые в именах файлов знаки — пробелом.
    assert.equal(exportFileName('2026-12-01', '2026-12-05', activationCallsTitle('Провайдер')),
        'Провайдер — детализация звонков 01.12.2026 — 05.12.2026.xlsx');
    assert.equal(activationCallsTitle('  '), ACTIVATION_CALLS_TITLE);
    assert.equal(baseExportFileName('2026-12', 'Провайдер'), 'Провайдер — водители базы Декабрь 2026.xlsx');
    assert.equal(baseExportFileName('2026-12', 'Sapar / Payda: «тест»?'), 'Sapar Payda «тест» — водители базы Декабрь 2026.xlsx');
    assert.equal(baseExportQuery('2026-11-01'), '?period=2026-11');
    assert.equal(baseExportQuery('2026-11'), '?period=2026-11');
    assert.equal(baseExportQuery(''), '');
    assert.equal(baseExportQuery('all'), '');
    const server = read('../dial_list/activation_export.py');
    assert.match(server, /return f"Активация — детализация звонков \{calls_export\.period_label\(day_from, day_to\)\}\.xlsx"/);
    assert.match(server, /return f"Активация — водители базы \{month_label\(period\)\}\.xlsx"/);
});

test('«Активация»: кнопка базы — во вкладке «База», только у «Активации», своя ручка и спокойное «пусто»', () => {
    const panel = read('../src/components/sip/DialListSettings.jsx');
    assert.match(panel, /import DialListBaseExport from '\.\.\/dial_list\/DialListBaseExport';/);
    assert.match(panel, /\{isActivation && \(\s*<DialListBaseExport[\s\S]*?departmentId=\{departmentId\}\s*period=\{shownPeriod\}/);
    assert.equal((panel.match(/<DialListBaseExport\b/g) || []).length, 1);
    const button = read('../src/components/dial_list/DialListBaseExport.jsx');
    assert.match(button, /\/api\/dial_list\/departments\/\$\{departmentId\}\/leads\/export\$\{baseExportQuery\(period\)\}/);
    assert.match(button, /const EMPTY_CODE = 'DIAL_LIST_BASE_EXPORT_EMPTY';/);
    assert.match(button, /link\.download = baseExportFileName\(period, name\);/);
    assert.match(panel, /period=\{shownPeriod\}\s*name=\{campaignName\}/);
    assert.match(read('../src/components/dial_list/DialListView.jsx'),
        /<DialListLeadsPanel[\s\S]*?campaignName=\{activation \? selected\.department_name : ''\}/);
    assert.match(button, /'Выгрузить в Excel'/);
    const server = read('../dial_list/routes.py');
    assert.match(server, /"code": "DIAL_LIST_BASE_EXPORT_EMPTY"/);
    assert.match(server, /'\/api\/dial_list\/departments\/<int:department_id>\/leads\/export'/);
});

test('«Активация»: кнопка базы рисуется настоящим компонентом', async () => {
    const { createRequire } = await import('node:module');
    const { mkdirSync } = await import('node:fs');
    const { join } = await import('node:path');
    const { fileURLToPath, pathToFileURL } = await import('node:url');
    const require = createRequire(import.meta.url);
    const React = require('react');
    const { renderToStaticMarkup } = require('react-dom/server');
    const { buildSync } = require('esbuild');
    const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
    mkdirSync(dir, { recursive: true });
    const file = join(dir, 'DialListBaseExport.mjs');
    buildSync({
        entryPoints: [fileURLToPath(new URL('../src/components/dial_list/DialListBaseExport.jsx', import.meta.url))],
        bundle: true, format: 'esm', platform: 'node', target: 'node18', outfile: file,
        loader: { '.js': 'jsx', '.jsx': 'jsx' }, jsx: 'transform',
        external: ['react', 'react-dom', 'react-dom/*', 'lucide-react'], logLevel: 'silent',
    });
    const { default: DialListBaseExport } = await import(pathToFileURL(file).href);
    const html = renderToStaticMarkup(React.createElement(DialListBaseExport, {
        apiBaseUrl: '', authHeaders: () => ({}), departmentId: 2100, period: '2026-11-01',
    }));
    assert.match(html, />Выгрузить в Excel</);
    assert.match(html, /lucide-file-spreadsheet/);                // FaIcon «fa-file-excel» рисует иконкой lucide
    assert.match(html, /title="Водители базы этого месяца в Excel/);
    assert.doesNotMatch(html, /role="status"/);
});

test('детальный отчёт по подписанию: имя файла — как у сервера, месяц — показанный', () => {
    assert.equal(signExportFileName('2026-12-01'), 'Детальный отчёт по подписанию Декабрь 2026.xlsx');
    assert.equal(signExportFileName('2027-01'), 'Детальный отчёт по подписанию Январь 2027.xlsx');
    assert.equal(signExportFileName(''), 'Детальный отчёт по подписанию.xlsx');
    const server = read('../dial_list/sign_export.py');
    assert.match(server, /REPORT_TITLE = "Детальный отчёт по подписанию"/);
    assert.match(server, /return f"\{REPORT_TITLE\} \{month_label\(period\)\}\.xlsx"/);
    // Прежнее имя базы «Активации» не съехало от общей подписи месяца.
    assert.equal(baseExportFileName('2026-11-01', 'Активация'), 'Активация — водители базы Ноябрь 2026.xlsx');
});

test('детальный отчёт по подписанию: кнопка внизу блока «Документы», своя ручка и спокойное «пусто»', () => {
    const analytics = read('../src/components/dial_list/DialListAnalytics.jsx');
    assert.match(analytics, /import DialListSignExport from '\.\/DialListSignExport';/);
    // Под строками блока, только когда в базе месяца кто-то есть, и по месяцу, который показан на вкладке.
    assert.match(analytics, /\{footer && <div className="mt-1 border-t border-slate-100 pt-2">\{footer\}<\/div>\}\s*<\/>/);
    assert.match(analytics, /<DocumentsCard[\s\S]*?footer=\{\([\s\S]*?<DialListSignExport[\s\S]*?period=\{data\.period\}/);
    const button = read('../src/components/dial_list/DialListSignExport.jsx');
    assert.match(button,
        /\/api\/dial_list\/departments\/\$\{departmentId\}\/sign_report\/export\$\{baseExportQuery\(period\)\}/);
    assert.match(button, /const EMPTY_CODE = 'DIAL_LIST_SIGN_EXPORT_EMPTY';/);
    assert.match(button, /link\.download = signExportFileName\(period\);/);
    assert.match(button, /'Скачать детальный отчёт'/);
    const server = read('../dial_list/routes.py');
    assert.match(server, /"code": "DIAL_LIST_SIGN_EXPORT_EMPTY"/);
    assert.match(server, /'\/api\/dial_list\/departments\/<int:department_id>\/sign_report\/export'/);
});

test('детальный отчёт по подписанию: кнопка рисуется настоящим компонентом', async () => {
    const { createRequire } = await import('node:module');
    const { mkdirSync } = await import('node:fs');
    const { join } = await import('node:path');
    const { fileURLToPath, pathToFileURL } = await import('node:url');
    const require = createRequire(import.meta.url);
    const React = require('react');
    const { renderToStaticMarkup } = require('react-dom/server');
    const { buildSync } = require('esbuild');
    const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
    mkdirSync(dir, { recursive: true });
    const file = join(dir, 'DialListSignExport.mjs');
    buildSync({
        entryPoints: [fileURLToPath(new URL('../src/components/dial_list/DialListSignExport.jsx', import.meta.url))],
        bundle: true, format: 'esm', platform: 'node', target: 'node18', outfile: file,
        loader: { '.js': 'jsx', '.jsx': 'jsx' }, jsx: 'transform',
        external: ['react', 'react-dom', 'react-dom/*', 'lucide-react'], logLevel: 'silent',
    });
    const { default: DialListSignExport } = await import(pathToFileURL(file).href);
    const html = renderToStaticMarkup(React.createElement(DialListSignExport, {
        apiBaseUrl: '', authHeaders: () => ({}), departmentId: 1954, period: '2026-12-01',
    }));
    assert.match(html, />Скачать детальный отчёт</);
    assert.match(html, /lucide-file-spreadsheet/);                // FaIcon «fa-file-excel» рисует иконкой lucide
    assert.match(html, /title="Каждый водитель базы месяца в Excel/);
    assert.doesNotMatch(html, /role="status"/);
});
