// «Чаты Syntony» своим экраном (IC-358): чистая логика экрана — src/components/syntony/inboxRules.js.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

import {
    TABS, TAB_KEYS, absolutizeMessages, chatBanner, cleanTab, emptyText, initials, listQuery, listTime,
    ownerLabel, phoneText, readSeen, replyPhones, seenKey, sinceText, statusTone, tabAlert, writeSeen,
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
    assert.equal(sinceText('2026-12-04T17:05:00', now), '1 ч 15 мин');
    assert.equal(sinceText('2026-12-04T18:08:00', now), '12 мин');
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
    assert.equal(statusTone('available'), 'bg-emerald-500');
    assert.equal(statusTone(''), 'bg-slate-300');
});
