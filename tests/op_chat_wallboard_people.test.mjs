/*
 * «Табло ОП» · «Чат»: люди таблицей внизу, как «Сотрудники» у «Линии» (владелец 19.10.2026) —
 * статус смены с временем в нём, время входа, счётчики чатов и время ответа. Здесь настоящий
 * компонент отрисовывается через react-dom/server; график (recharts) и иконки подменены.
 * Снимок с сервера — tests/test_op_chat_wallboard.py.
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
const output = join(cache, 'op-chat-wallboard-people.mjs');
await build({
    stdin: {
        contents: `import React from 'react';
            import { renderToStaticMarkup } from 'react-dom/server';
            import OpChatWallboardBody, { VerifiersTable } from './src/components/monitoring/OpChatWallboard.jsx';
            export const renderTable = (props) => renderToStaticMarkup(React.createElement(VerifiersTable, props));
            export const renderBody = (props) => renderToStaticMarkup(React.createElement(OpChatWallboardBody, props));
            export { OP_CHAT_METRICS, OP_CHAT_METRIC_MAP, DEFAULT_OP_CHAT_WIDGET_METRICS } from './src/components/monitoring/opWallboardShared.js';
            export { sanitizeWidgetMetrics } from './src/components/monitoring/szovWallboardShared.js';`,
        resolveDir: process.cwd(), loader: 'jsx', sourcefile: 'people-entry.jsx',
    },
    outfile: output, bundle: true, format: 'esm', platform: 'node', jsx: 'automatic',
    define: { 'process.env.NODE_ENV': '"production"' }, logLevel: 'error',
    // react-dom/server берёт модули node (stream) через require — даём его ESM-сборке.
    banner: { js: "import { createRequire as __otpRequire } from 'node:module'; const require = __otpRequire(import.meta.url);" },
    plugins: [{ name: 'people', setup(builder) {
        builder.onResolve({ filter: /^(recharts|\.\.\/common\/FaIcon)$/ }, ({ path }) => ({ path, namespace: 'stub' }));
        builder.onLoad({ filter: /.*/, namespace: 'stub' }, ({ path }) => ({ loader: 'js', contents: path === 'recharts'
            ? ['Bar', 'CartesianGrid', 'ComposedChart', 'LabelList', 'Legend', 'Line', 'ReferenceLine',
                'ResponsiveContainer', 'Tooltip', 'XAxis', 'YAxis'].map((name) => `export const ${name} = () => null;`).join(' ')
            : 'export default ({ className }) => `[icon ${className}]`;' }));
    } }],
});
const {
    renderTable, renderBody, OP_CHAT_METRICS, OP_CHAT_METRIC_MAP, DEFAULT_OP_CHAT_WIDGET_METRICS, sanitizeWidgetMetrics,
} = await import(pathToFileURL(output));

const person = (patch) => ({
    user_id: 1, id: 1, name: 'Иванова Айгерим', in_roster: true, in_work: 0, chats: 0,
    first_reply_seconds: null, inner_reply_seconds: null, status_key: 'unknown', status_label: 'Нет событий',
    status_weight: 90, status_seconds: null, status_at: '', entry_at: null, ...patch,
});

const render = (operators, extra = {}) => renderTable({
    snapshot: { day: '2026-10-19', now: { operators } }, firstTarget: 60, innerTarget: 240,
    onOpenJournal: () => {}, ...extra,
});

const cells = (html, name) => {
    const row = html.split('<tr').find((piece) => piece.includes(`>${name}<`));
    assert.ok(row, name);
    return [...row.matchAll(/<td[^>]*>(.*?)<\/td>/g)].map((match) => match[1].replace(/<[^>]+>/g, ''));
};

test('столбцы — как у «Линии», но про чаты', () => {
    const html = render([person({ status_key: 'free', status_label: 'Активный', status_weight: 20 })]);
    const heads = [...html.matchAll(/<th(?:\s[^>]*)?>(.*?)<\/th>/g)].map((match) => match[1]);
    assert.deepEqual(heads, ['Сотрудник', 'Статус', 'Время входа', 'В работе', 'Чатов за сутки',
        'Первый ответ, мин', 'Внутри чата, мин', '']);
});

test('строка: статус с временем в нём, вход, чаты и время ответа по норме', () => {
    const html = render([
        person({ id: 1, user_id: 1, name: 'Иванова Айгерим', status_key: 'free', status_label: 'Активный',
            status_weight: 20, status_seconds: 7205, entry_at: '2026-10-19T07:48:06', in_work: 2, chats: 9,
            first_reply_seconds: 45, inner_reply_seconds: 300 }),
        person({ id: 2, user_id: 2, name: 'Петров Данияр', status_key: 'break', status_label: 'Перерыв',
            status_weight: 60, status_seconds: 600, entry_at: '2026-10-18T21:05:00', chats: 3,
            first_reply_seconds: 90, inner_reply_seconds: 120 }),
    ]);
    assert.deepEqual(cells(html, 'Иванова Айгерим'),
        ['Иванова Айгерим', 'Активный2:00:05', '07:48', '2', '9', '0,8', '5,0', '[icon fas fa-chevron-right]']);
    // Ночная смена с вечера — время входа вчерашнее, с пометкой.
    assert.deepEqual(cells(html, 'Петров Данияр').slice(1, 4), ['Перерыв10:00', '21:05вчера', '0']);
    // Цвет статуса — те же чипы, что у «Линии»; время ответа — по норме (минута, четыре).
    assert.match(html, /bg-green-100 text-green-700[^>]*>Активный/);
    assert.match(html, /bg-orange-100 text-orange-700[^>]*>Перерыв/);
    assert.match(html, /text-emerald-600">0,8</);   // 45 с — в норме минуты
    assert.match(html, /text-rose-600">5,0</);      // 300 с — дольше четырёх минут
    assert.match(html, /text-rose-600">1,5</);      // первый ответ 90 с — дольше минуты
    // ФИО — кнопка журнала, как у «Линии».
    assert.match(html, /<button type="button" title="Журнал статусов"[^>]*>Иванова Айгерим<\/button>/);
});

test('не начинавшие смену сворачиваются в строку с числом; со статусом или чатами — на виду', () => {
    const html = render([
        person({ id: 1, user_id: 1, name: 'Иванова Айгерим', status_key: 'free', status_label: 'Активный', status_weight: 20 }),
        person({ id: 2, user_id: 2, name: 'Петров Данияр' }),                         // нет событий, чатов нет
        person({ id: 3, user_id: 3, name: 'Сидорова Дана', chats: 2 }),              // событий нет, но писала
        person({ id: 4, user_id: 4, name: 'Абаев Ерлан', status_key: 'offline', status_label: 'Не в сети', status_weight: 70 }),
    ]);
    assert.ok(!html.includes('>Петров Данияр<'));
    for (const name of ['Иванова Айгерим', 'Сидорова Дана', 'Абаев Ерлан']) assert.ok(html.includes(`>${name}<`), name);
    assert.match(html, /Показать не начинавших смену<span class="tabular-nums text-slate-400">1<\/span>/);
    // У «Нет событий» журнала нет: строка не нажимается.
    assert.ok(!/title="Журнал статусов"[^>]*>Сидорова Дана</.test(html));
    assert.match(html, /<span class="font-medium">Сидорова Дана<\/span>/);
});

test('пустые состояния говорят словами', () => {
    assert.match(render([]), /В группе верификаторов нет сотрудников\./);
    const idle = render([person({})]);
    assert.match(idle, /Сегодня никто из верификаторов не начинал смену\./);
    assert.match(idle, /не начинавших смену/);
});

test('Syntony: статус по ответам — без журнала, свёрнуты «не отвечавшие»', () => {
    // Снимок Syntony (26.11.2026): статус по ответам клиенту за 15 минут, журнала смен у него нет.
    const html = renderTable({
        snapshot: { day: '2026-11-26', statuses_source: 'replies', journal: false, now: { operators: [
            person({ id: 1, user_id: 1, name: 'Иванова Айгерим', status_key: 'free', status_label: 'Онлайн',
                status_weight: 20, status_seconds: 540, entry_at: '2026-11-26T09:00:00', in_work: 1, chats: 4 }),
            person({ id: 2, user_id: 2, name: 'Петров Данияр', status_key: 'offline', status_label: 'Не в системе',
                status_weight: 70, status_seconds: 6300, entry_at: '2026-11-26T08:10:00', chats: 6 }),
            person({ id: 3, user_id: 3, name: 'Сидорова Дана', status_label: 'Нет ответов' }),
        ] } },
        firstTarget: 60, innerTarget: 240, onOpenJournal: () => {},
    });
    assert.deepEqual(cells(html, 'Иванова Айгерим').slice(0, 3), ['Иванова Айгерим', 'Онлайн9:00', '09:00']);
    assert.deepEqual(cells(html, 'Петров Данияр').slice(1, 2), ['Не в системе1:45:00']);
    assert.ok(!html.includes('title="Журнал статусов"'));            // ФИО не нажимается
    assert.ok(!html.includes('fa-chevron-right'));
    assert.match(html, /Показать не отвечавших<span class="tabular-nums text-slate-400">1<\/span>/);
    const nobody = renderTable({ snapshot: { day: '2026-11-26', statuses_source: 'replies', journal: false,
        now: { operators: [person({})] } }, firstTarget: 60, innerTarget: 240 });
    assert.match(nobody, /Никто из верификаторов не отвечал клиентам\./);
});

test('«Чаты · сейчас» — три плитки, «Ждёт дольше всех» убран (владелец 27.11.2026)', () => {
    const html = renderBody({ snapshot: { day: '2026-11-27', now: {
        chats_in_work: 19, chats_waiting: 12, longest_wait_seconds: 3570, verifiers_in_work: 2, operators: [],
    }, today: { chats: 211 } } });
    const now = html.slice(0, html.indexOf('Показатели за день'));
    const labels = [...now.matchAll(/<div class="text-\[15px\] font-semibold[^"]*">([^<]+)<\/div>/g)]
        .map((match) => match[1]);
    assert.deepEqual(labels, ['Чатов в работе', 'Ждут ответа', 'Верификаторов в работе']);
    assert.match(now, /lg:grid-cols-3/);                     // ряд по колонкам «Показателей за день»
    assert.ok(!html.includes('Ждёт дольше всех'));
    assert.ok(!html.includes('59:30'));                      // 3570 с нигде не всплыли
});

test('виджет «ОП · Чат»: «Ждёт дольше всех» нет в выборе, сохранённый набор теряет только его (владелец 27.11.2026)', () => {
    assert.ok(!OP_CHAT_METRICS.some((metric) => metric.key === 'op_chat_longest_wait' || metric.label === 'Ждёт дольше всех'));
    assert.deepEqual(OP_CHAT_METRICS.filter((metric) => metric.group === 'now').map((metric) => metric.label),
        ['Чатов в работе', 'Ждут ответа', 'Верификаторов в работе']);
    // Браузер, где показатель был в наборе: он выпадает, остальное на месте.
    assert.deepEqual(sanitizeWidgetMetrics(['op_chat_in_work', 'op_chat_longest_wait', 'op_chat_first'], OP_CHAT_METRIC_MAP),
        ['op_chat_in_work', 'op_chat_first']);
    // Был выбран только он — набор пуст, и виджет откроется показателями по умолчанию.
    assert.deepEqual(sanitizeWidgetMetrics(['op_chat_longest_wait'], OP_CHAT_METRIC_MAP), []);
    assert.ok(DEFAULT_OP_CHAT_WIDGET_METRICS.every((key) => OP_CHAT_METRIC_MAP[key]));
});

/* Плитки ключевых показателей: [класс цвета подписи, подпись, значение]. */
const keyTiles = (html) => [...html.matchAll(
    /<div class="text-\[15px\] font-semibold ([^"]*)">([^<]+)<\/div><div class="font-semibold tabular-nums leading-none [^"]*"[^>]*>([^<]+)<\/div>/g,
)].map((match) => [match[1], match[2], match[3]]);

const syntonyBody = (now) => renderBody({ snapshot: { day: '2026-12-07', statuses_source: 'syntony', journal: false,
    now: { chats_in_work: 9, chats_waiting: 2, verifiers_in_work: 4, operators: [], ...now }, today: { chats: 300 } } });

test('статусы Syntony (07.12.2026): плитки «Онлайн / Перерыв / Не в системе», прочие статусы — строкой', () => {
    const html = syntonyBody({
        verifiers_online: 5, verifiers_on_break: 1, verifiers_offline: 8,
        verifiers_other: [{ key: 'busy', label: 'Занят', count: 2 }, { key: 'training', label: 'Тренинг', count: 1 }],
    });
    const people = html.slice(html.indexOf('Верификаторы · сейчас'), html.indexOf('Чаты · сейчас'));
    assert.ok(html.indexOf('Верификаторы · сейчас') >= 0 && html.indexOf('Верификаторы · сейчас') < html.indexOf('Чаты · сейчас'));
    assert.deepEqual(keyTiles(people), [
        ['text-blue-700', 'Онлайн', '5'],
        ['text-amber-700', 'Перерыв', '1'],
        ['text-slate-700', 'Не в системе', '8'],
    ]);
    assert.match(people, /статус «Онлайн» в Syntony/);
    assert.match(people, /Ещё 2 в статусе «Занят» · 1 на тренинге/);
    assert.match(html, /статусы — Syntony, счётчики — переписка за день/);
    // Ноль на перерыве цветом не выделяется, а строки «Ещё» нет, когда прочих статусов нет.
    const quiet = syntonyBody({ verifiers_online: 3, verifiers_on_break: 0, verifiers_offline: 11, verifiers_other: [] });
    assert.deepEqual(keyTiles(quiet).slice(0, 3).map(([tone, label]) => [tone, label]),
        [['text-blue-700', 'Онлайн'], ['text-slate-700', 'Перерыв'], ['text-slate-700', 'Не в системе']]);
    assert.ok(!quiet.includes('Ещё '));
});

test('статусы по ответам (Syntony замерла) — плиток людей нет, как до 07.12.2026', () => {
    const html = renderBody({ snapshot: { day: '2026-12-07', statuses_source: 'replies', presence_minutes: 15,
        journal: false, now: { chats_in_work: 9, operators: [] }, today: { chats: 300 } } });
    assert.ok(!html.includes('Верификаторы · сейчас'));
    assert.match(html, /онлайн — ответил клиенту за 15 мин/);
});

test('таблица при статусах Syntony: подпись Syntony, «Занят» — фиолетовым, не начинавшие смену — свёрнуты', () => {
    const html = renderTable({
        snapshot: { day: '2026-12-07', statuses_source: 'syntony', journal: false, now: { operators: [
            person({ id: 1, user_id: 1, name: 'Иванова Айгерим', status_key: 'free', status_label: 'Онлайн',
                status_weight: 20, status_seconds: 5400, entry_at: '2026-12-07T09:01:00', chats: 40 }),
            person({ id: 2, user_id: 2, name: 'Петров Данияр', status_key: 'busy', status_label: 'Занят',
                status_weight: 40, status_seconds: 300, entry_at: '2026-12-07T10:00:00', chats: 12 }),
            person({ id: 3, user_id: 3, name: 'Сидорова Дана', status_key: 'offline', status_label: 'Не в системе',
                status_weight: 70, status_seconds: 3600, entry_at: '2026-12-07T00:00:00', chats: 30 }),
            person({ id: 4, user_id: 4, name: 'Абаев Ерлан', status_label: 'Не в системе' }),
        ] } },
        firstTarget: 60, innerTarget: 240, onOpenJournal: () => {},
    });
    assert.deepEqual(cells(html, 'Иванова Айгерим').slice(1, 3), ['Онлайн1:30:00', '09:01']);
    assert.deepEqual(cells(html, 'Петров Данияр').slice(1, 2), ['Занят5:00']);
    assert.match(html, /bg-violet-100 text-violet-700[^>]*>Занят/);
    assert.deepEqual(cells(html, 'Сидорова Дана').slice(1, 2), ['Не в системе1:00:00']);
    assert.ok(!html.includes('>Абаев Ерлан<'));
    assert.match(html, /Показать не начинавших смену<span class="tabular-nums text-slate-400">1<\/span>/);
    assert.ok(!html.includes('title="Журнал статусов"'));
});

// Владелец 10.12.2026: «обновить табло оп чат, добавить контрол смен как и у чат менеджеров». Статус у
// верификатора — кнопка с меню статусов Syntony (меню присылает сервер — status_control), как у
// чат-менеджера на табло СЗоВ «Чат»; без меню или без обработчика — подпись, как было.
const STATUS_CONTROL = {
    statuses: [
        { key: 'available', label: 'Активный', tone: 'work' },
        { key: 'busy', label: 'Занят', tone: 'closing' },
        { key: 'break', label: 'Перерыв', tone: 'break' },
    ],
    offline: 'offline',
    offline_label: 'Не в сети',
};

const statusPeople = () => [
    person({ id: 1, user_id: 1, name: 'Иванова Айгерим', status_key: 'free', status_label: 'Онлайн',
        status_weight: 20, status_seconds: 600, entry_at: '2026-12-10T09:00:00', chats: 5, syntony_status: 'available' }),
    person({ id: 2, user_id: 2, name: 'Петров Данияр', status_key: 'offline', status_label: 'Не в системе',
        status_weight: 70, status_seconds: 60, entry_at: '2026-12-10T08:00:00', chats: 3, syntony_status: null }),
];

const rowOf = (html, name) => html.split('<tr').find((piece) => piece.includes(`>${name}<`));

test('статус верификатора — кнопка меню, когда сервер прислал меню (10.12.2026)', () => {
    const html = render(statusPeople(), { snapshot: { day: '2026-12-10', statuses_source: 'syntony', journal: false,
        now: { operators: statusPeople() } }, statusControl: STATUS_CONTROL, onStatus: () => {},
        pendingIds: new Set([2]) });
    assert.equal((html.match(/aria-haspopup="menu"/g) || []).length, 2, 'у каждого из состава, и у вышедшего');
    assert.match(html, /aria-label="Иванова Айгерим: Онлайн\. Сменить статус"/);
    assert.match(html, /title="Сменить статус в Syntony"/);
    // Вид — тот же чип, что подпись: цвет статуса и время в нём; обводка — только под курсором.
    assert.deepEqual(cells(html, 'Иванова Айгерим').slice(1, 3), ['Онлайн10:00', '09:00']);
    assert.match(rowOf(html, 'Иванова Айгерим'), /<button[^>]*hover:ring-2[^>]*>/);
    assert.doesNotMatch(rowOf(html, 'Иванова Айгерим'), /disabled=""|animate-spin/);
    // Статус Петрова сейчас уходит: кнопка занята, крутится значок.
    assert.match(rowOf(html, 'Петров Данияр'), /<button[^>]*disabled=""/);
    assert.match(rowOf(html, 'Петров Данияр'), /animate-spin/);
    // Меню закрыто, пока не нажали: на стене никаких списков.
    assert.doesNotMatch(html, /role="menu"/);
});

test('без меню от сервера или без обработчика статус остаётся подписью', () => {
    const plain = (extra) => render(statusPeople(), { snapshot: { day: '2026-12-10', statuses_source: 'syntony',
        journal: false, now: { operators: statusPeople() } }, ...extra });
    assert.doesNotMatch(plain({}), /aria-haspopup/);
    assert.doesNotMatch(plain({ statusControl: STATUS_CONTROL }), /aria-haspopup/);
    assert.doesNotMatch(plain({ onStatus: () => {} }), /aria-haspopup/);
    assert.deepEqual(cells(plain({}), 'Иванова Айгерим').slice(1, 2), ['Онлайн10:00']);
});

test('тело табло: меню — только у статусов Syntony и только с status_control в снимке', () => {
    const snapshot = { day: '2026-12-10', statuses_source: 'syntony', journal: false, status_control: STATUS_CONTROL,
        now: { chats_in_work: 2, operators: statusPeople(), verifiers_online: 1, verifiers_on_break: 0,
            verifiers_offline: 1, verifiers_other: [] }, today: { chats: 8 } };
    const menus = (props) => (renderBody(props).match(/aria-haspopup="menu"/g) || []).length;
    assert.equal(menus({ snapshot, onStatus: () => {} }), 2);
    assert.equal(menus({ snapshot: { ...snapshot, statuses_source: 'replies' }, onStatus: () => {} }), 0);
    assert.equal(menus({ snapshot: { ...snapshot, status_control: undefined }, onStatus: () => {} }), 0);
    assert.equal(menus({ snapshot: { ...snapshot, status_control: { offline: 'offline' } }, onStatus: () => {} }), 0);
    assert.equal(menus({ snapshot }), 0, 'без обработчика (виджет, чужой экран) — подпись');
});
