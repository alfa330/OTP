/*
 * «Табло ОП», столбец «ОСС» в списке «Сотрудники»: доля времени на линии в разговоре и наборе
 * (op_wallboard/occupancy.py). Клетка — целые проценты, расшифровка — в подсказке клетки, что это
 * такое — под «i» у заголовка; нет времени на линии — прочерк, не ноль. Настоящая таблица
 * отрисовывается через react-dom/server; иконки подменены. Снимок с сервера —
 * tests/test_op_wallboard_occupancy.py и tests/test_op_wallboard.py.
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
const output = join(cache, 'op-wallboard-occupancy.mjs');
await build({
    stdin: {
        contents: `import React from 'react';
            import { renderToStaticMarkup } from 'react-dom/server';
            import { OperatorsTable } from './src/components/monitoring/OpWallboardView.jsx';
            export const renderTable = (props) => renderToStaticMarkup(React.createElement(OperatorsTable, props));
            export { OP_OCC_HINT, opOccupancy } from './src/components/monitoring/opWallboardShared.js';`,
        resolveDir: process.cwd(), loader: 'jsx', sourcefile: 'occupancy-entry.jsx',
    },
    outfile: output, bundle: true, format: 'esm', platform: 'node', jsx: 'automatic',
    define: { 'process.env.NODE_ENV': '"production"' }, logLevel: 'error',
    // react-dom/server берёт модули node (stream) через require — даём его ESM-сборке.
    banner: { js: "import { createRequire as __otpRequire } from 'node:module'; const require = __otpRequire(import.meta.url);" },
    plugins: [{ name: 'occupancy', setup(builder) {
        builder.onResolve({ filter: /^(recharts|\.\.\/common\/FaIcon|\.\/FaIcon)$/ }, ({ path }) => ({ path, namespace: 'stub' }));
        builder.onLoad({ filter: /.*/, namespace: 'stub' }, ({ path }) => ({ loader: 'js', contents: path === 'recharts'
            ? ['Bar', 'CartesianGrid', 'ComposedChart', 'LabelList', 'Legend', 'Line', 'ReferenceLine',
                'ResponsiveContainer', 'Tooltip', 'XAxis', 'YAxis'].map((name) => `export const ${name} = () => null;`).join(' ')
            : 'export default ({ className }) => `[icon ${className}]`;' }));
    } }],
});
const { renderTable, OP_OCC_HINT, opOccupancy } = await import(pathToFileURL(output));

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

test('подсказка у заголовка называет, что на линии и что нет', () => {
    for (const word of ['Занятость', '«Активный»', '«Исход»', '«Автодозвон»', 'перерывы', 'тренинг',
        'офлайн', 'с 00:00', 'iCORE Phone']) {
        assert.ok(OP_OCC_HINT.includes(word), word);
    }
});

const person = (patch) => ({
    id: 1, name: 'Иванова Айгерим', ext: '6650', in_roster: true, answered: 0, missed: 0, outgoing: 0,
    outgoing_answered: 0, talk_seconds: 0, status_key: 'free', status_label: 'Активный', status_weight: 20,
    status_seconds: 60, status_at: '2026-12-02T10:00:00', entry_at: '2026-12-02T09:00:00', live: null,
    online_seconds: 0, busy_seconds: 0, occ: null, ...patch,
});

const cells = (html, name) => {
    const row = html.split('<tr').find((piece) => piece.includes(`>${name}<`));
    assert.ok(row, name);
    return [...row.matchAll(/<td([^>]*)>(.*?)<\/td>/g)].map((match) => ({
        attrs: match[1], text: match[2].replace(/<[^>]+>/g, ''),
    }));
};

test('таблица: «ОСС» — после «Разговора», с «i»; у каждого своя цифра, у не бывшего на линии — прочерк', () => {
    const html = renderTable({
        snapshot: {
            day: '2026-12-02',
            operators: [
                person({ answered: 4, talk_seconds: 610, online_seconds: 1800, busy_seconds: 600, occ: 1 / 3 }),
                person({ id: 2, name: 'Петров Ерлан', ext: '6651', online_seconds: 1200, occ: 0 }),
                person({ id: null, name: 'Номер 6999', ext: '6999', in_roster: false, outgoing: 1,
                    status_key: 'unknown', status_label: 'Нет в составе', status_weight: 95 }),
            ],
        },
        onOpenJournal: () => {},
    });
    const rawHeads = [...html.matchAll(/<th[^>]*>(.*?)<\/th>/g)].map((match) => match[1]);
    const heads = rawHeads.map((head) => head.replace(/<[^>]+>/g, '').replace(/\[icon [^\]]+\]/g, '').trim());
    assert.deepEqual(heads.slice(-3), ['Разговор', 'ОСС', '']);
    // У заголовка — «i» общего InfoHint, и только у него.
    assert.match(rawHeads[rawHeads.length - 2], /aria-label="Подробнее"/);
    assert.match(rawHeads[rawHeads.length - 2], /fa-circle-info/);
    assert.equal(rawHeads.filter((head) => head.includes('aria-label="Подробнее"')).length, 1);

    const first = cells(html, 'Иванова Айгерим');
    const occCell = first[first.length - 2];
    assert.equal(occCell.text, '33%');
    assert.match(occCell.attrs, /title="Разговор и набор 10:00 из 30:00 на линии"/);
    assert.match(occCell.attrs, /text-slate-700/);
    assert.equal(first[first.length - 3].text, '10:10', 'перед ОСС — разговор');

    const idle = cells(html, 'Петров Ерлан');
    assert.equal(idle[idle.length - 2].text, '0%');
    assert.match(idle[idle.length - 2].attrs, /text-slate-300/);

    const stranger = cells(html, 'Номер 6999');
    assert.equal(stranger[stranger.length - 2].text, '—');
    assert.doesNotMatch(stranger[stranger.length - 2].attrs, /title=/);
    // Столбцов в строках столько же, сколько в шапке: ничего не съехало.
    assert.equal(first.length, heads.length);
    assert.equal(stranger.length, heads.length);
});
