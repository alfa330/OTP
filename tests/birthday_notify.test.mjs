// Отбивка о днях рождения (IC-2): правила панели «Уведомления в Telegram» «Учета сотрудников» — src/components/employees/birthdayNotify.js.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    chatErrorText, chatIssues, chatOptions, chosenLabels, draftFrom, groupOptions, groupsByDepartment, namesSummary,
    nextSave, nowhereToSend, supportsDelivery, telegramErrorText, telegramNotice,
} from '../src/components/employees/birthdayNotify.js';

const GROUPS = [
    { id: 37, name: 'Группа Регионы', department_id: 909, department_name: 'Фронт офисы' },
    { id: 5, name: 'Основа', department_id: 367, department_name: 'Отдел продаж' },
    { id: 38, name: 'Регионы Юг', department_id: 909, department_name: 'Фронт офисы' },
    { id: 9, name: 'Пилот', department_id: null },
    null,
    { name: 'без id' },
];

test('группы собираются по отделам в порядке ответа сервера, без отдела — своей секцией', () => {
    const sections = groupsByDepartment(GROUPS);
    assert.deepEqual(sections.map((section) => [section.key, section.title, section.groups.map((group) => group.id)]), [
        ['909', 'Фронт офисы', [37, 38]],
        ['367', 'Отдел продаж', [5]],
        ['none', 'Без отдела', [9]],
    ]);
    assert.deepEqual(groupsByDepartment(undefined), []);
});

test('селектор групп: отдел подписью-разделителем, только когда отделов больше одного', () => {
    assert.deepEqual(groupOptions(GROUPS).map((option) => [option.value, option.label, option.groupLabel]), [
        ['37', 'Группа Регионы', 'Фронт офисы'],
        ['38', 'Регионы Юг', 'Фронт офисы'],
        ['5', 'Основа', 'Отдел продаж'],
        ['9', 'Пилот', 'Без отдела'],
    ]);
    const own = groupOptions(GROUPS.filter((group) => group?.department_id === 909));
    assert.deepEqual(own, [{ value: '37', label: 'Группа Регионы' }, { value: '38', label: 'Регионы Юг' }]);
});

test('выбранное в закрытом селекторе — три имени и «ещё N»', () => {
    assert.equal(namesSummary(['А', 'Б']), 'А, Б');
    assert.equal(namesSummary(['А', 'Б', 'В']), 'А, Б, В');
    assert.equal(namesSummary(['А', 'Б', 'В', 'Г', 'Д']), 'А, Б, В и ещё 2');
    assert.equal(namesSummary(['А', undefined, 'Б']), 'А, Б');
    assert.equal(namesSummary(undefined), '');
});

test('подписи выбранного — в порядке списка, а не щелчков и не ответа сервера', () => {
    const options = groupOptions(GROUPS);
    assert.deepEqual(chosenLabels(options, ['5', '37']), ['Группа Регионы', 'Основа']);
    assert.deepEqual(chosenLabels(options, [38, 37, 999]), ['Группа Регионы', 'Регионы Юг']);
    assert.deepEqual(chosenLabels(options, undefined), []);
});

test('селектор групп Telegram: доступные, следом выбранные без доступа — приглушённо, с причиной', () => {
    const options = chatOptions(
        [{ chat_id: -100, title: 'Фронт офис чат' }, { chat_id: -200, title: ' ' }],
        [
            { chat_id: -100, title: 'Фронт офис чат', bot_in_chat: true },
            { chat_id: -300, title: 'Бота выгнали', bot_in_chat: false },
            { chat_id: -400, title: 'Ушёл сам', bot_in_chat: true },
        ],
    );
    assert.deepEqual(options, [
        { value: '-100', label: 'Фронт офис чат' },
        { value: '-200', label: 'Группа без названия' },
        { value: '-300', label: 'Бота выгнали', meta: 'бота нет в группе', muted: true },
        { value: '-400', label: 'Ушёл сам', meta: 'вас нет в группе', muted: true },
    ]);
    // Telegram ответил не про все группы — «вас нет» не утверждаем.
    const partial = chatOptions([], [{ chat_id: -400, title: 'Ушёл сам', bot_in_chat: true }], { incomplete: true });
    assert.equal(partial[0].meta, '');
});

test('предупреждение: без Telegram, после отказа Telegram (только при личных) — по-русски; иначе ничего', () => {
    assert.equal(telegramNotice(null), null);
    assert.equal(telegramNotice({ telegram_linked: true, telegram_error: null }), null);
    assert.match(telegramNotice({ telegram_linked: false }).title, /Telegram не привязан/);
    assert.match(telegramNotice({ telegram_linked: false }).text, /группы Telegram/);
    const refused = telegramNotice({ telegram_linked: true, telegram_error: 'Bad Request: chat not found' });
    assert.equal(refused.title, 'Бот не смог вам написать');
    assert.match(refused.text, /чат с ботом не найден/);
    assert.doesNotMatch(refused.text, /Bad Request/);
    // Лично выключено — отказ личного чата не повод тревожить.
    assert.equal(telegramNotice({ telegram_linked: true, telegram_error: 'Bad Request: chat not found' }, false), null);
});

test('отказы Telegram переводятся, незнакомый — общими словами', () => {
    assert.equal(telegramErrorText('Forbidden: bot was blocked by the user'), 'бот заблокирован');
    assert.equal(telegramErrorText('Forbidden: user is deactivated'), 'аккаунт Telegram удалён');
    assert.equal(telegramErrorText("Forbidden: bot can't initiate conversation with a user"), 'вы ещё не писали боту');
    assert.equal(telegramErrorText('HTTP 400'), 'Telegram не принял сообщение');
    assert.equal(telegramErrorText(undefined), 'Telegram не принял сообщение');
    assert.equal(chatErrorText('Forbidden: bot was kicked from the supergroup chat'), 'бота удалили из группы');
    assert.equal(chatErrorText('Forbidden: bot is not a member of the group chat'), 'бота нет в группе');
    assert.equal(chatErrorText('Bad Request: chat not found'), 'группа не найдена');
    assert.equal(chatErrorText('Bad Request: not enough rights to send text messages to the chat'), 'боту запрещено писать в группу');
    assert.equal(chatErrorText('HTTP 502'), 'Telegram не принял сообщение');
});

test('строки под селектором групп Telegram: отказ Telegram или бота убрали', () => {
    assert.deepEqual(chatIssues([
        { chat_id: -100, title: 'Фронт офис чат', bot_in_chat: true, error: null },
        { chat_id: -200, title: 'Регионы', bot_in_chat: true, error: 'Forbidden: bot was kicked from the group chat' },
        { chat_id: -300, title: '', bot_in_chat: false, error: null },
        null,
    ]), [
        { chatId: -200, title: 'Регионы', reason: 'бота удалили из группы' },
        { chatId: -300, title: 'Группа без названия', reason: 'бота нет в группе' },
    ]);
    assert.deepEqual(chatIssues(undefined), []);
});

const SERVER = {
    chosen: [37],
    personal: true,
    chosen_chats: [{ chat_id: -100, title: 'Фронт офис чат', bot_in_chat: true, error: null }],
};

test('выбор на экране из ответа сервера; старый сервер узнаётся по отсутствию «лично»', () => {
    assert.deepEqual(draftFrom(SERVER), { groups: [37], personal: true, chats: [-100] });
    assert.deepEqual(draftFrom({ chosen: ['5'] }), { groups: [5], personal: true, chats: [] });
    assert.equal(supportsDelivery(SERVER), true);
    assert.equal(supportsDelivery({ chosen: [], groups: [] }), false);
    assert.equal(supportsDelivery(null), false);
});

test('сохранение: новый сервер — поменявшиеся поля одним запросом, без изменений — ничего', () => {
    assert.equal(nextSave(SERVER, draftFrom(SERVER)), null);
    // Порядок выбора серверу не важен.
    assert.equal(nextSave({ ...SERVER, chosen: [37, 38] }, { groups: [38, 37], personal: true, chats: [-100] }), null);
    assert.deepEqual(nextSave(SERVER, { groups: [37, 38], personal: true, chats: [-100] }), { group_ids: [37, 38] });
    assert.deepEqual(nextSave(SERVER, { groups: [37], personal: false, chats: [] }), { personal: false, chat_ids: [] });
    assert.deepEqual(nextSave(SERVER, { groups: [], personal: true, chats: [-100, -200] }),
        { group_ids: [], chat_ids: [-100, -200] });
});

test('сохранение: старый сервер понимает только тумблер одной группы — по одному за раз', () => {
    const old = { chosen: [37, 5] };
    assert.deepEqual(nextSave(old, { groups: [37, 5, 38], personal: true, chats: [] }), { group_id: 38, enabled: true });
    assert.deepEqual(nextSave(old, { groups: [37], personal: true, chats: [] }), { group_id: 5, enabled: false });
    assert.deepEqual(nextSave(old, { groups: [5, 37], personal: false, chats: [-100] }), null);
});

test('«никуда не уходит» — только когда группы выбраны, а лично выключено и групп Telegram нет', () => {
    assert.equal(nowhereToSend({ groups: [37], personal: false, chats: [] }), true);
    assert.equal(nowhereToSend({ groups: [37], personal: true, chats: [] }), false);
    assert.equal(nowhereToSend({ groups: [37], personal: false, chats: [-100] }), false);
    assert.equal(nowhereToSend({ groups: [], personal: false, chats: [] }), false);
    assert.equal(nowhereToSend(null), false);
});
