// «Чаты Syntony» своим экраном (IC-358): чистая логика экрана — src/components/syntony/inboxRules.js.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

import {
    DIRECTIONS, TABS, TAB_KEYS, absolutizeMessages, chatBanner, cleanDirections, cleanTab, dayLabel, deliveryStatus,
    directionLabel, emptyText, initials, listQuery, listTime, ownerLabel, phoneText, pickDirection, readDirection,
    onShift, readSeen, replyPhones, seenKey, shiftView, tabAlert, threadItems, writeDirection, writeSeen,
} from '../src/components/syntony/inboxRules.js';

test('вкладки — как у оператора Syntony, плюс «Уведомления», и сервер знает каждую', () => {
    assert.deepEqual(TAB_KEYS, ['ai', 'operator', 'returned', 'waiting', 'mine', 'colleagues', 'closed', 'notifications']);
    assert.deepEqual(TABS.slice(0, 7).map((tab) => tab.label),
        ['ИИ ведёт', 'У оператора', 'Вернули ИИ', 'Ждут ответа', 'Мои', 'Коллеги', 'Завершены']);
    const rules = fs.readFileSync(new URL('../syntony_inbox/rules.py', import.meta.url), 'utf8');
    for (const key of TAB_KEYS) assert.match(rules, new RegExp(`= '${key}'`), key);
    assert.equal(cleanTab('closed'), 'closed');
    assert.equal(cleanTab('nope'), 'ai');
});

test('красным — только то, что ждёт действия, и только не ноль', () => {
    assert.equal(tabAlert('waiting', 4), true);
    assert.equal(tabAlert('waiting', 0), false);
    assert.equal(tabAlert('notifications', 2), true);
    assert.equal(tabAlert('colleagues', 58), false);
    assert.equal(tabAlert('ai', 769), false);
});

test('время строки: сегодня — часы, вчера — «вчера», раньше — дата', () => {
    const now = '2026-12-04T18:20:00';
    assert.equal(listTime('2026-12-04T18:12:31', now), '18:12');
    assert.equal(listTime('2026-12-03T23:59:00', now), 'вчера');
    assert.equal(listTime('2026-12-01T10:00:00', now), '01.12');
    assert.equal(listTime('2025-12-31T10:00:00', '2026-01-01T09:00:00'), 'вчера');
    assert.equal(listTime('', now), '');
});

test('имя, номер и подпись «кто ведёт»', () => {
    assert.equal(initials('ab+'), 'AB');
    assert.equal(initials('Мерей Сабитова'), 'МС');
    assert.equal(initials(''), '?');
    assert.equal(phoneText('77001234567'), '+7 700 123 45 67');
    assert.equal(phoneText('905317298361'), '+905317298361');
    assert.equal(ownerLabel({ status: 'active', kind: 'ai' }), 'ИИ');
    assert.equal(ownerLabel({ status: 'active', kind: 'none', handoff: 'open' }), 'Ждёт оператора');
    assert.equal(ownerLabel({ status: 'active', kind: 'user', operator: 'Бекова Динара', operator_id: 'u-2' }, ['u-1']), 'Бекова Динара');
    assert.equal(ownerLabel({ status: 'active', kind: 'user', operator: 'Я', operator_id: 'u-1' }, ['u-1']), 'Вы');
    assert.equal(ownerLabel({ status: 'closed', closed_reason: 'вопрос решён' }), 'Завершён · вопрос решён');
    assert.equal(emptyText('mine'), 'У вас нет чатов в работе');
    assert.equal(emptyText('mine', true), 'В этой вкладке ничего не нашлось');
});

test('полоса над перепиской: ИИ ведёт — «Взять в работу», передал — янтарём с кратким содержанием', () => {
    assert.deepEqual(chatBanner({ status: 'active', kind: 'ai' }), { tone: 'slate', text: 'Чат ведёт ИИ', action: true });
    const handed = chatBanner({ status: 'active', kind: 'none', handoff: { state: 'open', reason: 'жалоба', summary: 'Штраф' } });
    assert.equal(handed.tone, 'amber');
    assert.equal(handed.text, 'ИИ передал чат оператору — жалоба');
    assert.equal(handed.summary, 'Штраф');
    assert.equal(handed.action, true);
    assert.equal(chatBanner({ status: 'active', kind: 'user', operator: 'Бекова Динара', operator_id: 'u-2' }, ['u-1']).text,
        'Чат ведёт Бекова Динара');
    assert.equal(chatBanner({ status: 'active', kind: 'user', operator: 'Я', operator_id: 'u-1' }, ['u-1']).text, 'Чат ведёте вы');
    assert.equal(chatBanner({ status: 'closed', closed_reason: 'спам' }).text, 'Чат завершён — спам');
    assert.equal(chatBanner(null), null);
});

test('вложения — адресом API, чужие ссылки не трогаем, ответ не мутируем', () => {
    const source = [{ id: 1, photo: '/api/syntony/inbox/media/m1?u=1', attachments: [{ name: 'a.pdf', link: '/api/syntony/inbox/media/m2?u=1' }] },
        { id: 2, photo: 'https://cdn.example.test/x.jpg' }];
    const result = absolutizeMessages(source, 'https://api.icorehub.kz/');
    assert.equal(result[0].photo, 'https://api.icorehub.kz/api/syntony/inbox/media/m1?u=1');
    assert.equal(result[0].attachments[0].link, 'https://api.icorehub.kz/api/syntony/inbox/media/m2?u=1');
    assert.equal(result[1].photo, 'https://cdn.example.test/x.jpg');
    assert.equal(source[0].photo, '/api/syntony/inbox/media/m1?u=1');
});

test('адрес списка и окно ответа', () => {
    assert.equal(listQuery({ tab: 'mine', park: 'p1', operator: '', search: '  7701 ', seen: '2026-12-04T10:00:00.000Z', withFilters: true }),
        'tab=mine&park=p1&q=7701&seen=2026-12-04T10%3A00%3A00.000Z&filters=1');
    assert.equal(listQuery({ tab: 'bad' }), 'tab=ai');
    assert.deepEqual(replyPhones({ phone: '77001234567' }), ['77001234567']);
    assert.deepEqual(replyPhones({ phone: '' }), []);
    assert.deepEqual(replyPhones({ phone: 'olx-123' }), []);
});

test('отметка «уведомления просмотрены» — своя у каждой учётки', () => {
    const store = new Map();
    const storage = { getItem: (key) => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
    assert.equal(readSeen(7, storage), '');
    writeSeen(7, '2026-12-04T10:00:00.000Z', storage);
    assert.equal(readSeen(7, storage), '2026-12-04T10:00:00.000Z');
    assert.equal(readSeen(8, storage), '');
    assert.equal(seenKey(7), 'syntony-inbox-seen:7');
    store.set(seenKey(9), 'мусор');
    assert.equal(readSeen(9, storage), '');
});

// Лента в виде «Архивных чатов» (владелец 07.12.2026: «сделай чат в таком стиле»).
const message = (id, type, created, extra = {}) => ({
    id, type, created, text: `текст ${id}`, photo: null, video: null, audio: null, pdf: null, attachments: [],
    status: null, ...extra,
});

test('лента: дни плашками, подпись над первым пузырём серии, «ИИ-агент» отдельно от сотрудника', () => {
    const items = threadItems([
        message('1', 'from_client', '2026-12-06T23:58:00', { status: 'received' }),
        message('2', 'autoreply', '2026-12-07T00:01:00', { label: 'ИИ-агент', status: 'read' }),
        message('3', 'autoreply', '2026-12-07T00:02:00', { label: 'ИИ-агент', status: 'delivered' }),
        message('handoff-requested', 'system', '2026-12-07T00:03:00', { text: 'ИИ передал чат оператору' }),
        message('4', 'to_client', '2026-12-07T00:05:00', { author: 'Оператор Один', status: 'pending' }),
        message('5', 'to_client', '2026-12-07T00:06:00', { author: 'Оператор Один', status: 'sent' }),
        message('6', 'to_client', '2026-12-07T00:07:00', { author: 'Оператор Два', status: 'read' }),
        message('7', 'to_client', '2026-12-07T00:08:00', { author: null, status: 'delivered' }),
        message('8', 'autoreply', '2026-12-07T00:09:00', { label: null }),
    ]);
    assert.deepEqual(items.map((item) => item.kind === 'message' ? item.id : `${item.kind}:${item.label || item.text}`), [
        'day:6 декабря 2026 г.', '1', 'day:7 декабря 2026 г.', '2', '3', 'system:ИИ передал чат оператору',
        '4', '5', '6', '7', '8',
    ]);
    const byId = Object.fromEntries(items.filter((item) => item.kind === 'message').map((item) => [item.id, item]));
    assert.equal(byId['1'].out, false);
    assert.equal(byId['1'].status, null, 'у водителя галочек нет');
    assert.deepEqual([byId['2'].showAuthor, byId['2'].author, byId['2'].auto], [true, 'ИИ-агент', true]);
    assert.equal(byId['3'].showAuthor, false, 'серия ИИ — подпись один раз');
    assert.deepEqual([byId['4'].showAuthor, byId['4'].author, byId['4'].auto], [true, 'Оператор Один', false],
        'после строки по центру подпись снова');
    assert.equal(byId['5'].showAuthor, false);
    assert.equal(byId['6'].showAuthor, true, 'сменился сотрудник');
    assert.deepEqual([byId['7'].showAuthor, byId['7'].author], [false, null], 'ответ с телефона — без чужого имени');
    assert.deepEqual([byId['8'].showAuthor, byId['8'].author], [true, 'Автоответ']);
    assert.deepEqual([byId['4'].status, byId['5'].status, byId['6'].status], ['queued', 'sent', 'read']);
    assert.equal(byId['2'].time, '00:01');
    assert.equal(byId['2'].created, '2026-12-07T00:01:00', 'дата строки — для плашки при прокрутке');
});

test('«Не доставлено» — строкой под своим пузырём; без пузыря в ленте — плашкой', () => {
    const items = threadItems([
        message('a', 'to_client', '2026-12-07T10:00:00', { author: 'Оператор', status: 'failed' }),
        message('failed-a', 'system', '2026-12-07T10:00:00', { text: 'Не доставлено: номер не в WhatsApp' }),
        message('failed-gone', 'system', '2026-12-07T10:01:00', { text: 'Не доставлено: окно 24 часа' }),
        null,
    ]);
    const kinds = items.map((item) => item.kind);
    assert.deepEqual(kinds, ['day', 'message', 'system']);
    assert.equal(items[1].failure, 'Не доставлено: номер не в WhatsApp');
    assert.equal(items[1].status, 'failed');
    assert.equal(items[2].text, 'Не доставлено: окно 24 часа');
    assert.deepEqual(threadItems(null), []);
});

test('вложения проходят в строку ленты, пустые ссылки — нет; статусы Syntony — значками ленты', () => {
    const [, item] = threadItems([message('f', 'from_client', '2026-12-07T09:00:00', {
        text: '', photo: 'https://api/x/p', attachments: [{ name: 'техпаспорт.pdf', link: 'https://api/x/d' }, { name: 'пусто' }],
    })]);
    assert.equal(item.photo, 'https://api/x/p');
    assert.deepEqual(item.attachments, [{ name: 'техпаспорт.pdf', link: 'https://api/x/d' }]);
    assert.equal(deliveryStatus('PENDING'), 'queued');
    assert.equal(deliveryStatus('unknown'), 'unknown');
    assert.equal(deliveryStatus('received'), null);
    assert.equal(dayLabel('2026-01-02T03:04:05'), '2 января 2026 г.');
    assert.equal(dayLabel('мусор'), '');
});

test('лента и окно носят классы «Архивных чатов» — по ним ложатся темы и обои «Кастомизации»', () => {
    const read = (path) => fs.readFileSync(new URL(path, import.meta.url), 'utf8');
    const thread = read('../src/components/syntony/SyntonyThread.jsx');
    for (const token of ['wazzup-message-row', 'wazzup-message-bubble', 'wazzup-message-incoming', 'wazzup-message-outgoing',
        'bg-[#dcf8c6]', 'wazzup-message-meta', 'wz-day-pill', 'wz-wall-label', 'wz-wall-note', 'wz-thread-surface',
        'max-w-[1040px]', 'sm:max-w-[min(78%,720px)]', 'data-message-date', 'text-[14.5px]']) {
        assert.ok(thread.includes(token), `лента: ${token}`);
    }
    const inbox = read('../src/components/syntony/SyntonyInbox.jsx');
    for (const token of ['wz-columns', 'wz-contact-list', 'wz-contact-row', 'wz-chat-pane relative isolate', 'bg-[#f2f2f7]',
        'ChatWallpaperLayer', 'syntony-reply-composer', 'wz-wall-card']) {
        assert.ok(inbox.includes(token), `окно: ${token}`);
    }
    const view = read('../src/components/syntony/SyntonyView.jsx');
    for (const token of ['wz-workspace', 'data-chat-theme', 'data-chat-wallpaper', 'useThemeMenus(themed && !hidden',
        "import('../wazzup/ChatCustomizeSheet')"]) {
        assert.ok(view.includes(token), `раздел: ${token}`);
    }
    const cherry = read('../scripts/chat_cherry_theme_chrome.css');
    assert.ok(cherry.includes("[data-testid='syntony-reply-composer']"), 'кнопка ответа в «Вишнёвом биоме»');
});

// ОП и чат-менеджеры СЗоВ (владелец 07.12.2026).
const memoryStorage = () => {
    const data = new Map();
    return { getItem: (key) => (data.has(key) ? data.get(key) : null), setItem: (key, value) => data.set(key, String(value)) };
};

test('направления: только знакомые из профиля, по порядку; выбор — свой или первый открытый', () => {
    assert.deepEqual(DIRECTIONS.map((item) => item.key), ['op', 'szov']);
    const rules = fs.readFileSync(new URL('../syntony_inbox/rules.py', import.meta.url), 'utf8');
    for (const item of DIRECTIONS) assert.match(rules, new RegExp(`DIRECTION_\\w+ = '${item.key}'`), item.key);
    assert.deepEqual(cleanDirections(['szov', 'op', 'tez']), ['op', 'szov']);
    assert.deepEqual(cleanDirections(['szov']), ['szov']);
    assert.deepEqual(cleanDirections(undefined), []);
    assert.equal(pickDirection(['op', 'szov'], 'szov'), 'szov');
    assert.equal(pickDirection(['szov'], 'op'), 'szov');
    assert.equal(pickDirection(['op', 'szov'], ''), 'op');
    assert.equal(pickDirection([], 'szov'), '', 'сервер до разделения — направления нет');
    assert.equal(directionLabel('szov'), 'СЗоВ');
    assert.equal(directionLabel('x'), '');
    const storage = memoryStorage();
    assert.equal(readDirection(7, storage), '');
    writeDirection(7, 'szov', storage);
    assert.equal(readDirection(7, storage), 'szov');
    assert.equal(readDirection(8, storage), '');
});

test('направление — в адресе списка; отметка уведомлений своя у направления, старая общая — пока своей нет', () => {
    assert.equal(listQuery({ tab: 'ai', direction: 'szov' }), 'tab=ai&direction=szov');
    assert.equal(listQuery({ tab: 'ai', direction: '' }), 'tab=ai');
    assert.equal(seenKey(7, 'szov'), 'syntony-inbox-seen:7:szov');
    assert.equal(seenKey(7), 'syntony-inbox-seen:7');
    const storage = memoryStorage();
    writeSeen(7, '2026-12-04T10:00:00.000Z', storage);
    assert.equal(readSeen(7, storage, 'szov'), '2026-12-04T10:00:00.000Z');
    writeSeen(7, '2026-12-07T09:00:00.000Z', storage, 'szov');
    assert.equal(readSeen(7, storage, 'szov'), '2026-12-07T09:00:00.000Z');
    assert.equal(readSeen(7, storage, 'op'), '2026-12-04T10:00:00.000Z');
    assert.equal(readSeen(7, storage), '2026-12-04T10:00:00.000Z');
});

test('сайдбар: «Чаты Syntony» с двумя направлениями — подменю, подпись пункта остаётся в разметке меню', () => {
    const app = fs.readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8');
    const at = app.indexOf('<li className="relative" ref={sidebarSyntonyRef}>');
    assert.ok(at > 0, 'пункт «Чаты Syntony»');
    const item = app.slice(at, app.indexOf('</li>', at));
    assert.match(item, /<span className="sidebar-text">Чаты Syntony<\/span>/);
    assert.match(item, /syntonyInboxDirections\.length > 1/);
    assert.match(item, /<SidebarVariantMenu/);
    assert.match(item, /onPick=\{openSyntonyDirection\}/);
    const view = fs.readFileSync(new URL('../src/components/syntony/SyntonyView.jsx', import.meta.url), 'utf8');
    assert.match(view, /direction=\{inboxDirection\}/);
    assert.match(view, /inboxDirection === 'szov'/, 'у СЗоВ нет «Аналитики» ОП');
});

// Статус чат-менеджера слева вверху раздела (владелец 08.12.2026).
test('статус на кнопке: поставленный в iCORE, а поменяли в самой Syntony позже — тот', () => {
    const statuses = [{ key: 'available', label: 'Активный', tone: 'work' }, { key: 'busy', label: 'Закрытие чатов', tone: 'closing' }];
    const ours = { key: 'busy', label: 'Закрытие чатов', tone: 'closing', since: '2026-12-08T14:15:00', elapsedSeconds: 60 };
    assert.equal(shiftView({ ours, syntony: null, statuses }), ours);
    // Syntony приняла наш же статус (тот же момент) — показываем наш.
    assert.equal(shiftView({ ours, syntony: { key: 'busy', since: '2026-12-08T14:15:00' }, syntonyAt: '2026-12-08T14:20:00', statuses }), ours);
    const later = shiftView({ ours, syntony: { key: 'available', label: 'Онлайн', since: '2026-12-08T14:30:00' },
        syntonyAt: '2026-12-08T14:42:00', statuses });
    assert.deepEqual(later, { key: 'available', label: 'Активный', tone: 'work', since: '2026-12-08T14:30:00',
        elapsedSeconds: 720, fromSyntony: true });
    assert.equal(shiftView({ ours: null, syntony: null }), null);
    assert.equal(onShift({ key: 'available' }), true);
    assert.equal(onShift({ key: 'offline' }), false);
    assert.equal(onShift(null), false);
});

// Владелец 10.12.2026: «убрать наше поверхностное окно, чтобы показывался их айфрейм» и «пусть статусы у
// чат менеджеров останется».
test('свой экран выключен: в разделе окно Syntony, кнопка статуса чат-менеджера — над ним', () => {
    const app = fs.readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8');
    assert.match(app, /const SYNTONY_NATIVE_INBOX = false;/, 'вернуть свой экран — решение владельца');
    // Без своего экрана нет и подменю «ОП / СЗоВ»: направления — только у него.
    assert.match(app, /const syntonyNativeInbox = SYNTONY_NATIVE_INBOX && user\?\.syntony_inbox === true;/);
    assert.match(app, /const syntonyInboxDirectionsKey = syntonyNativeInbox\n/);
    assert.match(app, /canInbox=\{syntonyNativeInbox\}/);
    // Кнопка статуса — по флагу пилота или флагу кнопки (с 10.12.2026 — и верификаторы ОП), а не по
    // своему экрану; нужна ли она учётке, решает сервер.
    assert.match(app, /canShift=\{user\?\.syntony_inbox === true \|\| user\?\.syntony_status === true\}/);
    const view = fs.readFileSync(new URL('../src/components/syntony/SyntonyView.jsx', import.meta.url), 'utf8');
    assert.match(view, /const shiftOn = sectionKey === NATIVE_SECTION && canShift && canWindow;/);
    assert.match(view, /canShift=\{canShift\}/);
    // Над окном статус Syntony берётся из опроса GET /status (списка чатов там нет).
    assert.match(view, /syntony: native \? me\?\.status : shift\.syntony/);
    assert.match(view, /const shiftPolled = shiftOn && !native;/);
});

test('строка раздела: статус слева рядом с названием, окно Syntony справа без статуса', () => {
    const view = fs.readFileSync(new URL('../src/components/syntony/SyntonyView.jsx', import.meta.url), 'utf8');
    const title = view.indexOf('{section.title}');
    const control = view.indexOf('<ShiftControl shift={shift}');
    const windowButton = view.indexOf('<WindowButton onClick=');
    assert.ok(title > 0 && control > title && windowButton > control, 'статус — сразу после названия, до кнопок справа');
    assert.match(view, /logoutLabel="Завершить смену"/);
    // Кнопка — только когда сервер сказал, что она нужна этой учётке (пока — отмеченным чат-менеджерам).
    assert.match(view, /\{shiftOn && shift\.enabled && \(\s*<ShiftControl/);
    assert.match(view, /enabled: data\?\.enabled !== false/);
    // «Заявки» — и по своему флагу: чат-менеджерам СЗоВ их нет (08.12.2026).
    assert.match(view, /\(canWindow && \(key !== 'syntony_leads' \|\| canLeads\)\)/);
    const app = fs.readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8');
    assert.match(app, /canLeads=\{canAccessSyntonyLeads\}/);
    assert.match(view, /\/api\/syntony\/inbox\/status/);
    const menu = fs.readFileSync(new URL('../src/components/wazzup/ShiftStatusMenu.jsx', import.meta.url), 'utf8');
    assert.match(menu, /export function ShiftStatusButton/);
    assert.match(menu, /return <ShiftStatusButton statuses=\{statuses\}/, '«Архивные чаты» — та же кнопка');
});
