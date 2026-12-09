/*
 * Табло СЗоВ, направление «Чат»: колонка людей и плитка «Не в системе» в настоящей отрисовке.
 * Браузера в проекте нет, поэтому компонент собирается esbuild'ом в один модуль и рисуется
 * через react-dom/server — так проверяется разметка, а не строчки исходника: какая вкладка
 * открыта, чей список под ней, какие подписи у людей и где стоит число. Графики recharts
 * подменены пустышками: в серверном рендере им нечего рисовать, а проверяем мы не их.
 * Имена вымышленные — репозиторий публичный.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const require = createRequire(import.meta.url);
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const esbuild = require('esbuild');

const ROOT = new URL('../', import.meta.url);
// Сборка кладётся ВНУТРЬ node_modules: из системного temp внешний react не резолвится.
const OUT_DIR = join(new URL('../node_modules/.cache/otp-szov-chat-render-test/', import.meta.url)
    .pathname.replace(/^\/([A-Za-z]:)/, '$1'));
mkdirSync(OUT_DIR, { recursive: true });

const RECHARTS_STUB = ['Bar', 'CartesianGrid', 'ComposedChart', 'LabelList', 'Legend', 'Line',
    'ReferenceLine', 'ResponsiveContainer', 'Tooltip', 'XAxis', 'YAxis']
    .map((name) => `export const ${name} = () => null;`).join('\n');

async function bundle() {
    const stubPath = join(OUT_DIR, 'recharts-stub.mjs');
    writeFileSync(stubPath, RECHARTS_STUB);
    const result = await esbuild.build({
        entryPoints: [new URL('src/components/monitoring/SzovChatWallboard.jsx', ROOT).pathname
            .replace(/^\/([A-Za-z]:)/, '$1')],
        bundle: true,
        write: false,
        format: 'esm',
        platform: 'node',
        target: 'node18',
        jsx: 'transform',
        loader: { '.jsx': 'jsx', '.js': 'jsx' },
        external: ['react', 'react-dom', 'lucide-react'],
        alias: { recharts: stubPath },
        logLevel: 'silent',
    });
    const outPath = join(OUT_DIR, 'szov-chat-wallboard.mjs');
    writeFileSync(outPath, result.outputFiles[0].text);
    return import(pathToFileURL(outPath).href + `?t=${Date.now()}`);
}

const { default: SzovChatWallboardBody, ChatPeopleColumn, statusMenuItems } = await bundle();

const ON_SHIFT = [
    { operator_id: 235, name: 'Тестова Алия Тестовна', status: 'Онлайн', status_key: 'online',
      since: '2026-10-02 09:00:00', seconds: 3600, open_chats: 7, chats: 12,
      first_reply_seconds: 40, inner_reply_seconds: 90 },
];
const OFFLINE = [
    { operator_id: 18, name: 'Ночная Дана Сменовна', since: '2026-10-02 18:59:52' },
    { operator_id: 149, name: 'Примеров Бекзат Примерулы', since: '2026-10-01 22:09:27' },
    { operator_id: 37, name: 'Учебный Ерлан Тренингулы', since: '' },
];
const SNAPSHOT = {
    day: '2026-10-02',
    target_seconds: 120,
    now: { operators_online: 1, operators_busy: 0, operators_on_training: 0, operators_offline: 3,
           open_chats: 7, operators: ON_SHIFT, offline_operators: OFFLINE },
    today: { chats: 40, first_reply_seconds: 40, inner_reply_seconds: 90 },
    hourly: [],
};

const tabs = (html) => [...html.matchAll(/<button[^>]*role="tab"[^>]*aria-selected="(true|false)"[^>]*>(.*?)<\/button>/g)]
    .map(([, selected, inner]) => `${inner.replace(/<[^>]+>/g, '')}:${selected}`);

const column = (page, extra = {}) => renderToStaticMarkup(React.createElement(ChatPeopleColumn, {
    people: ON_SHIFT, offlinePeople: OFFLINE, day: '2026-10-02', targetSeconds: 120,
    page, onPageChange: () => {}, ...extra,
}));

test('табло: по умолчанию открыта смена, число вышедших — на вкладке и плиткой', () => {
    const html = renderToStaticMarkup(React.createElement(SzovChatWallboardBody, { snapshot: SNAPSHOT }));
    assert.deepEqual(tabs(html), ['На смене1:true', 'Не в системе3:false']);
    assert.match(html, /Тестова Алия Тестовна/);
    assert.doesNotMatch(html, /Ночная Дана Сменовна/);
    // Плитка «Не в системе» — кнопка с числом рядом с остальными людьми, до «Открыто чатов».
    const tile = html.match(/<button type="button" title="Показать, кто не в системе"[^>]*>(.*?)<\/button>/);
    assert.ok(tile, 'плитка «Не в системе» должна быть кнопкой');
    assert.match(tile[1], />Не в системе</);
    assert.match(tile[1], />3</);
    assert.ok(html.indexOf('Показать, кто не в системе') < html.indexOf('Открыто чатов'));
    // Прежней строки «Не в системе: N» внизу колонки больше нет.
    assert.doesNotMatch(html, /Не в системе: /);
});

test('вкладка «Не в системе»: вышедшие с моментом выхода, смены под ней нет', () => {
    const html = column('offline');
    assert.deepEqual(tabs(html), ['На смене1:false', 'Не в системе3:true']);
    assert.doesNotMatch(html, /Тестова Алия Тестовна/);
    const people = [...html.matchAll(/<li[^>]*>(.*?)<\/li>/g)].map(([, inner]) => inner.replace(/<[^>]+>/g, '|')
        .split('|').filter(Boolean).join(' · '));
    // Порядок задаёт сервер; подпись — время сегодня, дата раньше, без момента — ничего.
    assert.deepEqual(people, [
        'Ночная Дана Сменовна · с 18:59',
        'Примеров Бекзат Примерулы · с 01.10',
        'Учебный Ерлан Тренингулы',
    ]);
});

test('вкладка «На смене»: смена со статусами, вышедших под ней нет', () => {
    const html = column('shift');
    assert.deepEqual(tabs(html), ['На смене1:true', 'Не в системе3:false']);
    assert.match(html, /Тестова Алия Тестовна/);
    assert.match(html, />Онлайн</);
    assert.doesNotMatch(html, /Ночная Дана Сменовна/);
});

test('никого не в системе — «Никого», а не пустая страница', () => {
    const html = column('offline', { offlinePeople: [] });
    assert.match(html, />Никого</);
    assert.doesNotMatch(html, /<li/);
});

// Syntony (SZOV-12): статусов операторов и открытых чатов у неё нет, снимок приходит со
// statuses: false. Нули на месте «Занят» или «Открыто чатов» читались бы как «все свободны».
const SYNTONY_SNAPSHOT = {
    ...SNAPSHOT,
    source: 'syntony',
    source_label: 'Syntony',
    statuses: false,
    now: { ...SNAPSHOT.now, operators_busy: null, operators_on_training: null, operators_on_break: null,
           open_chats: null, operators: ON_SHIFT.map((item) => ({ ...item, open_chats: null })) },
    today: { ...SNAPSHOT.today, chats_new: 31 },
};

test('Syntony: «сейчас» — только «Онлайн» и «Не в системе», без статусов и открытых чатов', () => {
    const html = renderToStaticMarkup(React.createElement(SzovChatWallboardBody, { snapshot: SYNTONY_SNAPSHOT }));
    assert.match(html, />Онлайн</);
    assert.match(html, /title="Показать, кто не в системе"/);
    for (const label of ['Занят', 'Тренинг', 'Открыто чатов', 'на перерыве']) {
        assert.doesNotMatch(html, new RegExp(`>${label}<`), label);
    }
    assert.match(html, /ответили за 15 минут/);
});

test('Syntony: за день — всего, поступивших, ответ внутри чата и первый ответ', () => {
    const html = renderToStaticMarkup(React.createElement(SzovChatWallboardBody, { snapshot: SYNTONY_SNAPSHOT }));
    const labels = ['Чатов за сутки', 'Поступивших', 'Ответ внутри чата', 'Первый ответ'];
    const positions = labels.map((label) => html.indexOf(`>${label}<`));
    assert.ok(positions.every((index) => index > 0), JSON.stringify(positions));
    assert.deepEqual([...positions].sort((a, b) => a - b), positions);
    assert.match(html, />31</);
});

test('Syntony: у человека на смене — чаты за сутки, а не «в работе»', () => {
    const html = column('shift', { openChats: false, people: SYNTONY_SNAPSHOT.now.operators });
    const text = html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
    assert.match(text, /12 чатов за сутки/);
    assert.doesNotMatch(text, /в работе/);
});

test('Chat2Desk (откат): прежние плитки на месте', () => {
    const html = renderToStaticMarkup(React.createElement(SzovChatWallboardBody, { snapshot: SNAPSHOT }));
    for (const label of ['Занят', 'Тренинг', 'Открыто чатов']) {
        assert.match(html, new RegExp(`>${label}<`), label);
    }
    assert.doesNotMatch(html, />Поступивших</);
});

// Регламент СЗоВ (правка владельца 20.11.2026): цель 2 мин — у первого ответа. Красным горит
// он, ответ внутри чата — без оценки, сколько бы ни было.
const tileValueClass = (html, label) => {
    const at = html.indexOf(`>${label}<`);
    assert.ok(at > 0, label);
    const value = html.slice(at).match(/<div class="([^"]*tabular-nums[^"]*)"/);
    return value ? value[1] : '';
};

test('цель — у первого ответа: он красный, ответ внутри чата без оценки', () => {
    const slow = { ...SYNTONY_SNAPSHOT,
        today: { ...SYNTONY_SNAPSHOT.today, first_reply_seconds: 600, inner_reply_seconds: 900 } };
    const html = renderToStaticMarkup(React.createElement(SzovChatWallboardBody, { snapshot: slow }));
    assert.match(tileValueClass(html, 'Первый ответ'), /text-rose-600/);
    assert.match(tileValueClass(html, 'Ответ внутри чата'), /text-slate-900/);
    const fast = { ...SYNTONY_SNAPSHOT,
        today: { ...SYNTONY_SNAPSHOT.today, first_reply_seconds: 60, inner_reply_seconds: 900 } };
    const ok = renderToStaticMarkup(React.createElement(SzovChatWallboardBody, { snapshot: fast }));
    assert.match(tileValueClass(ok, 'Первый ответ'), /text-emerald-600/);
    assert.doesNotMatch(tileValueClass(ok, 'Ответ внутри чата'), /text-rose-600/);
});

// Статусы Syntony (метод /operator-statuses, 24.11.2026): плитки «Онлайн / Перерыв / Не в
// системе», прочие статусы — строкой «ещё…», у человека — статус Syntony как есть, а вместо
// «в работе» — чаты за сутки (открытых чатов у Syntony нет).
const SYNTONY_STATUS_SNAPSHOT = {
    ...SYNTONY_SNAPSHOT,
    statuses: true,
    now: {
        ...SYNTONY_SNAPSHOT.now,
        // «Занят» Syntony у чатников — закрытие чатов (решение владельца 27.11.2026): отдельного
        // «Занят» у Syntony нет, есть счётчик закрытия чатов.
        operators_online: 1, operators_on_break: 1, operators_busy: null, operators_on_training: 0,
        operators_other: 1, operators_on_holiday: 2, open_chats: null,
        operators: [
            { ...ON_SHIFT[0], status: 'Онлайн', status_key: 'online', open_chats: null },
            { ...ON_SHIFT[0], operator_id: 99, name: 'Перерывова Дана', status: 'Перерыв',
              status_key: 'break', seconds: 600, chats: 0, open_chats: null },
            { ...ON_SHIFT[0], operator_id: 98, name: 'Закрывающая Алия', status: 'Закрытие чатов',
              status_key: 'holiday', seconds: 300, chats: 4, open_chats: null },
        ],
    },
};

test('Syntony со статусами: плитки онлайн, перерыв и не в системе; прочее — строкой', () => {
    const html = renderToStaticMarkup(React.createElement(SzovChatWallboardBody, { snapshot: SYNTONY_STATUS_SNAPSHOT }));
    for (const label of ['Онлайн', 'Перерыв', 'Не в системе']) {
        assert.match(html, new RegExp(`>${label}<`), label);
    }
    for (const label of ['Занят', 'Тренинг', 'Открыто чатов']) {
        assert.doesNotMatch(html, new RegExp(`>${label}<`), label);
    }
    const text = html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
    assert.match(text, /Ещё 2 на закрытии чатов · 1 в прочих статусах/);
    assert.doesNotMatch(text, /занят/i);
    const one = renderToStaticMarkup(React.createElement(SzovChatWallboardBody, {
        snapshot: { ...SYNTONY_STATUS_SNAPSHOT, now: { ...SYNTONY_STATUS_SNAPSHOT.now, operators_on_holiday: 1, operators_other: 0 } },
    })).replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
    assert.match(one, /Ещё 1 на закрытии чатов/);
    assert.doesNotMatch(text, /на тренинге/);
    assert.match(html, /статус «Онлайн» в Syntony/);
    // «Поступивших» у Syntony есть и со статусами.
    assert.match(html, />Поступивших</);
});

test('Syntony со статусами: у человека статус Syntony, время в нём и чаты за сутки', () => {
    const html = renderToStaticMarkup(React.createElement(SzovChatWallboardBody, { snapshot: SYNTONY_STATUS_SNAPSHOT }));
    const text = html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
    assert.match(text, /Перерывова Дана Перерыв 10:00/);
    assert.match(text, /чатов за сутки/);
    assert.doesNotMatch(text, /в работе/);
    // «Закрытие чатов» — янтарным чипом, как закрытие чатов у Chat2Desk.
    assert.match(text, /Закрывающая Алия Закрытие чатов 5:00/);
    assert.match(html, /bg-amber-100 text-amber-700[^>]*>Закрытие чатов</);
});

// Статус чатника с табло (владелец 09.12.2026: «сделай так чтобы можно было управлять статусами
// чат менеджера»): чип статуса — кнопка с меню, если сервер прислал меню (status_control: статусы
// Syntony забираются и отправка включена). Без меню чип — прежняя подпись.
const STATUS_CONTROL = {
    statuses: [
        { key: 'available', label: 'Активный', tone: 'work' },
        { key: 'busy', label: 'Закрытие чатов', tone: 'closing' },
        { key: 'break', label: 'Перерыв', tone: 'break' },
        { key: 'training', label: 'Тренинг', tone: 'training' },
        { key: 'technical', label: 'Тех. причина', tone: 'tech' },
        { key: 'offline_work', label: 'Офлайн работа', tone: 'other' },
    ],
    offline: 'offline',
    offline_label: 'Не в сети',
};
const MANAGED_SNAPSHOT = {
    ...SYNTONY_STATUS_SNAPSHOT,
    status_control: STATUS_CONTROL,
    now: {
        ...SYNTONY_STATUS_SNAPSHOT.now,
        operators: SYNTONY_STATUS_SNAPSHOT.now.operators.map((item, index) => ({
            ...item, syntony_status: ['available', 'break', 'busy'][index] })),
    },
};
const menuButtons = (html) => [...html.matchAll(/<button[^>]*aria-haspopup="menu"[^>]*aria-label="([^"]*)"/g)]
    .map(([, label]) => label);

test('статус с табло: чип у человека на смене — кнопка с меню', () => {
    const html = renderToStaticMarkup(React.createElement(SzovChatWallboardBody, {
        snapshot: MANAGED_SNAPSHOT, onStatus: () => {} }));
    assert.deepEqual(menuButtons(html), [
        'Тестова Алия Тестовна: Онлайн. Сменить статус',
        'Перерывова Дана: Перерыв. Сменить статус',
        'Закрывающая Алия: Закрытие чатов. Сменить статус',
    ]);
    // Цвет чипа прежний: кнопка — тот же янтарный чип закрытия чатов.
    assert.match(html, /<button[^>]*class="[^"]*bg-amber-100 text-amber-700[^"]*"[^>]*><span>Закрытие чатов<\/span>/);
});

test('статус с табло: без меню от сервера, без статусов или без обработчика — просто подпись', () => {
    const cases = [
        { snapshot: SYNTONY_STATUS_SNAPSHOT, onStatus: () => {} },                         // сервер меню не прислал
        { snapshot: { ...MANAGED_SNAPSHOT, statuses: false }, onStatus: () => {} },          // онлайн по ответам
        { snapshot: MANAGED_SNAPSHOT },                                                     // смотрят без права
    ];
    for (const props of cases) {
        const html = renderToStaticMarkup(React.createElement(SzovChatWallboardBody, props));
        assert.deepEqual(menuButtons(html), []);
    }
    const plain = renderToStaticMarkup(React.createElement(SzovChatWallboardBody, { snapshot: SYNTONY_STATUS_SNAPSHOT }));
    assert.match(plain, /<span class="[^"]*bg-amber-100 text-amber-700">Закрытие чатов<\/span>/);
});

test('статус с табло: у вышедшего чип появляется под курсором, со стены его не видно', () => {
    const html = column('offline', { statusControl: STATUS_CONTROL, onStatus: () => {} });
    assert.deepEqual(menuButtons(html), OFFLINE.map((item) => `${item.name}: Не в системе. Сменить статус`));
    assert.match(html, /<button[^>]*class="[^"]*opacity-0[^"]*group-hover\/row:opacity-100/);
    // Пока статус уходит — у этой строки крутится значок, и чип виден.
    const busy = column('offline', { statusControl: STATUS_CONTROL, onStatus: () => {}, pendingIds: new Set([18]) });
    const row = busy.slice(busy.indexOf('Ночная Дана Сменовна'), busy.indexOf('Примеров Бекзат'));
    assert.match(row, /<button[^>]*disabled=""/);
    const buttonClass = row.match(/<button[^>]*class="([^"]*)"/)[1];
    assert.doesNotMatch(buttonClass, /(^| )opacity-0( |$)/);
    assert.match(row, /animate-spin/);
    // Отправка у одного не мешает поставить статус другому.
    const other = busy.slice(busy.indexOf('Примеров Бекзат'));
    assert.doesNotMatch(other.slice(0, other.indexOf('</li>')), /disabled=""/);
});

test('меню статуса: на смене — статусы и «Завершить смену», у вышедшего — только статусы', () => {
    const picked = [];
    const items = statusMenuItems(STATUS_CONTROL, 'break', (key) => picked.push(key));
    assert.deepEqual(items.map((item) => [item.key, item.label, item.checked ?? null, Boolean(item.separatorBefore)]), [
        ['available', 'Активный', false, false],
        ['busy', 'Закрытие чатов', false, false],
        ['break', 'Перерыв', true, false],
        ['training', 'Тренинг', false, false],
        ['technical', 'Тех. причина', false, false],
        ['offline_work', 'Офлайн работа', false, false],
        ['offline', 'Завершить смену', null, true],
    ]);
    items[2].onSelect();                  // нынешний статус — ничего не отправляем
    items[0].onSelect();
    items[6].onSelect();
    assert.deepEqual(picked, ['available', 'offline']);
    const away = statusMenuItems(STATUS_CONTROL, null, () => {});
    assert.deepEqual(away.map((item) => item.key), ['available', 'busy', 'break', 'training', 'technical', 'offline_work']);
    assert.ok(away.every((item) => item.checked === false));
    assert.deepEqual(statusMenuItems(null, 'break', () => {}), []);
});
