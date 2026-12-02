/*
 * «Отчёт по сменам» табло ОП (линия), колонка «ОСС» — последней, по слову владельца 02.12.2026: доля
 * времени на линии в разговоре и наборе (op_wallboard/activity.shift_occupancy). Клетка — целые
 * проценты, расшифровка — в подсказке клетки; в смене не было времени на линии — прочерк, не ноль.
 * Строка смены отрисовывается настоящими ячейками отчёта через react-dom/server; иконки подменены.
 * Расчёт и Excel — tests/test_op_activity_report.py.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';

// React и react-dom/server собраны в тот же модуль, что и компонент: одна копия React на оба.
const cache = join(process.cwd(), 'node_modules/.cache/otp-tests');
mkdirSync(cache, { recursive: true });
const output = join(cache, 'op-activity-occupancy.mjs');
await build({
    stdin: {
        contents: `import React from 'react';
            import { renderToStaticMarkup } from 'react-dom/server';
            import { lineCells } from './src/components/monitoring/OpActivityReport.jsx';
            export const renderShiftRow = (row) => renderToStaticMarkup(React.createElement('table', null,
                React.createElement('tbody', null, React.createElement('tr', null,
                    lineCells(row, { nameCell: React.createElement('td', { key: 'name' }, row.name) })))));
            export { OP_ACTIVITY_COLUMNS } from './src/components/monitoring/opActivityShared.js';
            export { opOccupancy } from './src/components/monitoring/opWallboardShared.js';`,
        resolveDir: process.cwd(), loader: 'jsx', sourcefile: 'activity-occupancy-entry.jsx',
    },
    outfile: output, bundle: true, format: 'esm', platform: 'node', jsx: 'automatic',
    define: { 'process.env.NODE_ENV': '"production"' }, logLevel: 'error',
    // react-dom/server берёт модули node (stream) через require — даём его ESM-сборке.
    banner: { js: "import { createRequire as __otpRequire } from 'node:module'; const require = __otpRequire(import.meta.url);" },
    plugins: [{ name: 'activity-occupancy', setup(builder) {
        builder.onResolve({ filter: /^(recharts|\.\.\/common\/FaIcon|\.\/FaIcon)$/ }, ({ path }) => ({ path, namespace: 'stub' }));
        builder.onLoad({ filter: /.*/, namespace: 'stub' }, ({ path }) => ({ loader: 'js', contents: path === 'recharts'
            ? ['Bar', 'CartesianGrid', 'ComposedChart', 'LabelList', 'Legend', 'Line', 'ReferenceLine',
                'ResponsiveContainer', 'Tooltip', 'XAxis', 'YAxis'].map((name) => `export const ${name} = () => null;`).join(' ')
            : 'export default ({ className }) => `[icon ${className}]`;' }));
    } }],
});
const { renderShiftRow, OP_ACTIVITY_COLUMNS, opOccupancy } = await import(pathToFileURL(output));

test('ОСС — целыми процентами, расшифровка минутами на линии', () => {
    const cell = opOccupancy({ occ: 600 / 1800, online_seconds: 1800, busy_seconds: 600 });
    assert.equal(cell.text, '33%');
    assert.equal(cell.title, 'Разговор и набор 10:00 из 30:00 на линии');
    assert.equal(cell.zero, false);
    assert.equal(opOccupancy({ occ: 0.996, online_seconds: 9000, busy_seconds: 8964 }).text, '100%');
    assert.equal(opOccupancy({ occ: 5400 / 10800, online_seconds: 10800, busy_seconds: 5400 }).title,
        'Разговор и набор 1:30:00 из 3:00:00 на линии');
});

test('на линии, но без звонков — 0% светло-серым; не был на линии — прочерк без подсказки', () => {
    assert.deepEqual(opOccupancy({ occ: 0, online_seconds: 1800, busy_seconds: 0 }),
        { text: '0%', title: 'Разговор и набор 0:00 из 30:00 на линии', zero: true });
    // Полминуты разговора за три часа на экране — тот же ноль, и цвет у него тот же.
    assert.equal(opOccupancy({ occ: 30 / 10800, online_seconds: 10800, busy_seconds: 30 }).zero, true);
    assert.equal(opOccupancy({ occ: 108 / 10800, online_seconds: 10800, busy_seconds: 108 }).zero, false);
    for (const row of [{ occ: null, online_seconds: 0, busy_seconds: 0 }, {}, null, undefined,
        { occ: 0.5, online_seconds: 0 }, { occ: 'x', online_seconds: 60 }]) {
        assert.deepEqual(opOccupancy(row), { text: '—', title: undefined, zero: true });
    }
});

const cellsOf = (html) => [...html.matchAll(/<td([^>]*)>(.*?)<\/td>/g)].map((match) => ({
    attrs: match[1], text: match[2].replace(/<[^>]+>/g, ''),
}));

test('строка смены: «ОСС» — последняя ячейка, знаменатель — время в статусе, а не отработанное', () => {
    const shift = {
        key: '1:2026-10-05T09:00:00', date: '2026-10-05', name: 'Иванов', group_label: 'ЯР',
        login_at: '2026-10-05T09:00:00', logout_at: '2026-10-05T18:00:00', logout_missing: false,
        avg_talk_seconds: 62, talk_seconds: 125, active_seconds: 1800, waiting_seconds: 1200, busy_seconds: 600,
        // Отработанное = статус + тренинг 10 мин: знаменатель ОСС — время в статусе, а не отработанное.
        break_seconds: 0, tech_seconds: 0, calls: 2, connected: 1, worked_seconds: 2400, occ: 600 / 1800,
    };
    const cells = cellsOf(renderShiftRow(shift));
    // Ячеек столько же, сколько колонок у шапки: столбец не съехал относительно заголовка.
    assert.equal(cells.length, OP_ACTIVITY_COLUMNS.length);
    assert.equal(OP_ACTIVITY_COLUMNS.at(-1).label, 'ОСС');
    const last = cells.at(-1);
    assert.equal(last.text, '33%');
    assert.match(last.attrs, /title="Разговор и набор 10:00 из 30:00 на линии"/);
    assert.match(last.attrs, /text-slate-700/);
    assert.equal(cells.at(-2).text, '00:40:00', 'перед ОСС — фактически отработанное');
    const empty = cellsOf(renderShiftRow({ ...shift, active_seconds: 0, waiting_seconds: 0, busy_seconds: 0, occ: null })).at(-1);
    assert.equal(empty.text, '—');
    assert.match(empty.attrs, /text-slate-300/);
    assert.doesNotMatch(empty.attrs, /title=/);
});
