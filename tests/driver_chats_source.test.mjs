// «Чаты водителей» на Syntony (25.11.2026): адреса вложений, привязка своей отметки к водителю,
// тексты про «Передан». Модуль без React — проверяется напрямую.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    absolutizeMediaLinks, driverKeyOf, handoffTexts, handoffToast,
} from '../src/components/driver_chats/chatSource.js';
import { syntonyNoteLabel } from '../src/components/driver_chats/journalMeta.js';

test('ссылки ручки /media получают адрес API, чужие полные адреса не трогаются', () => {
    const chats = [{
        key: 'cabc',
        messages: [
            { id: 'm1', photo: '/api/driver_chats/media/m1?u=7&e=1&s=x', attachments: [] },
            { id: 'm2', audio: 'https://storage-02.chat2desk.kz/a.ogg', attachments: [] },
            {
                id: 'm3',
                attachments: [{ name: 'техпаспорт.pdf', link: '/api/driver_chats/media/m3?s=y' }],
            },
        ],
    }];
    const out = absolutizeMediaLinks(chats, 'https://api.icorehub.kz/');
    assert.equal(out[0].messages[0].photo,
        'https://api.icorehub.kz/api/driver_chats/media/m1?u=7&e=1&s=x');
    assert.equal(out[0].messages[1].audio, 'https://storage-02.chat2desk.kz/a.ogg');
    assert.equal(out[0].messages[2].attachments[0].link,
        'https://api.icorehub.kz/api/driver_chats/media/m3?s=y');
    // Исходный ответ не мутируется: он живёт и в других местах экрана.
    assert.equal(chats[0].messages[0].photo, '/api/driver_chats/media/m1?u=7&e=1&s=x');
});

test('пустой ответ и сообщения без вложений проходят как есть', () => {
    assert.deepEqual(absolutizeMediaLinks(undefined, 'x'), []);
    const out = absolutizeMediaLinks([{ messages: [{ id: 1, text: 'привет' }] }], 'https://a');
    assert.deepEqual(out[0].messages[0], { id: 1, text: 'привет' });
});

test('водитель — клиент Chat2Desk, а без него — номер', () => {
    assert.equal(driverKeyOf({ clientId: 555, phone: '77011234567' }), 'c555');
    assert.equal(driverKeyOf({ clientId: 0, phone: '77011234567' }), 'c0');
    assert.equal(driverKeyOf({ clientId: null, phone: '77011234567' }), 'p77011234567');
    assert.equal(driverKeyOf({ clientId: null, phone: '' }), null);
    // Два водителя одного парка у Syntony — разные ключи: чужая отметка к ним не прилипнет.
    assert.notEqual(driverKeyOf({ clientId: null, phone: '77011234567' }),
        driverKeyOf({ clientId: null, phone: '77017654321' }));
});

test('без отправки в чат «Передан» не обещает заметку в чате', () => {
    const syntony = handoffTexts(false);
    assert.match(syntony.subtitle, /журнале раздела/);
    assert.doesNotMatch(syntony.subtitle + syntony.sent + syntony.failed, /уйдёт внутренний комментарий/);
    const chat2desk = handoffTexts(true);
    assert.match(chat2desk.subtitle, /В чат уйдёт внутренний комментарий/);
    // Пока /context не ответил — осторожная формулировка, как у Syntony.
    assert.deepEqual(handoffTexts(undefined), syntony);
});

// С 09.12.2026 «Передан» у Syntony уходит в чат комментарием (/v1/notes): тост — по ответу сервера.
test('комментарий встал в чат Syntony — зелёное «отправлено»', () => {
    const toast = handoffToast({
        delivered_to_chat: true,
        syntony: { state: 'delivered', result: 'created', message: '' },
    }, true);
    assert.deepEqual(toast, { text: handoffTexts(true).sent, kind: 'success' });
});

test('не встал — красным с причиной от сервера, ждёт повтора — синим', () => {
    const notLinked = 'Отметка сохранена в журнале, но в Syntony не ушла: ваша учётка не связана с сотрудником Syntony';
    assert.deepEqual(handoffToast({
        delivered_to_chat: false,
        syntony: { state: 'failed', result: 'operator_not_linked', message: notLinked },
    }, true), { text: notLinked, kind: 'error' });
    const pending = handoffToast({
        delivered_to_chat: false,
        syntony: { state: 'pending', result: 'network', message: 'Syntony сейчас не отвечает' },
    }, true);
    assert.deepEqual(pending, { text: 'Syntony сейчас не отвечает', kind: 'info' });
    // Сервер без текста — всё равно не «отправлено».
    const bare = handoffToast({ delivered_to_chat: false, syntony: { state: 'failed' } }, true);
    assert.deepEqual(bare, { text: handoffTexts(false).sent, kind: 'error' });
});

test('тосты — только видов, которые портал рисует (success, info, error)', () => {
    const kinds = [
        handoffToast({ syntony: { state: 'delivered' }, delivered_to_chat: true }, true),
        handoffToast({ syntony: { state: 'pending', message: 'x' } }, true),
        handoffToast({ syntony: { state: 'failed', message: 'x' } }, true),
        handoffToast({ syntony: null, delivered_to_chat: false }, false),
    ].map((toast) => toast.kind);
    kinds.forEach((kind) => assert.ok(['success', 'info', 'error'].includes(kind), kind));
});

test('без ключа Syntony и у Chat2Desk — прежние тексты', () => {
    // Сервер без ключа окна: отметка только в журнале.
    assert.deepEqual(handoffToast({ delivered_to_chat: false, syntony: null }, false),
        { text: handoffTexts(false).sent, kind: 'success' });
    // Chat2Desk поля delivered_to_chat не присылает — решает /context.
    assert.deepEqual(handoffToast({ sent: { message_id: 1 } }, true),
        { text: handoffTexts(true).sent, kind: 'success' });
    assert.deepEqual(handoffToast(undefined, undefined),
        { text: handoffTexts(false).sent, kind: 'success' });
});

test('журнал: строка про Syntony — только у не дошедшего комментария', () => {
    assert.equal(syntonyNoteLabel(null), null, 'Chat2Desk и прочие действия — без строки');
    assert.equal(syntonyNoteLabel({ state: 'delivered', result: 'created' }), null, 'норма — без строки');
    assert.equal(syntonyNoteLabel({ state: 'pending', result: 'network' }).tone, 'pending');
    const notLinked = syntonyNoteLabel({ state: 'failed', result: 'operator_not_linked' });
    assert.equal(notLinked.tone, 'failed');
    assert.match(notLinked.text, /не связана с сотрудником Syntony/);
    assert.match(syntonyNoteLabel({ state: 'failed', result: 'conversation_not_found' }).text,
        /нет этой переписки/);
    assert.match(syntonyNoteLabel({ state: 'failed', result: 'expired' }).text, /сутки/);
    assert.match(syntonyNoteLabel({ state: 'failed', result: 'invalid_request' }).text,
        /не приняла/);
});
