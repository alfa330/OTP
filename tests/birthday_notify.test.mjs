// Отбивка о днях рождения (IC-2): правила панели «Уведомления в Telegram» «Учета сотрудников» — src/components/employees/birthdayNotify.js.
import test from 'node:test';
import assert from 'node:assert/strict';

import { groupsByDepartment, telegramErrorText, telegramNotice, toggleChosen } from '../src/components/employees/birthdayNotify.js';

test('группы собираются по отделам в порядке ответа сервера, без отдела — своей секцией', () => {
    const sections = groupsByDepartment([
        { id: 37, name: 'Группа Регионы', department_id: 909, department_name: 'Фронт офисы' },
        { id: 5, name: 'Основа', department_id: 367, department_name: 'Отдел продаж' },
        { id: 38, name: 'Регионы Юг', department_id: 909, department_name: 'Фронт офисы' },
        { id: 9, name: 'Пилот', department_id: null },
        null,
        { name: 'без id' },
    ]);
    assert.deepEqual(sections.map((section) => [section.key, section.title, section.groups.map((group) => group.id)]), [
        ['909', 'Фронт офисы', [37, 38]],
        ['367', 'Отдел продаж', [5]],
        ['none', 'Без отдела', [9]],
    ]);
    assert.deepEqual(groupsByDepartment(undefined), []);
});

test('тумблер меняет выбор сразу и не дублирует группу', () => {
    assert.deepEqual(toggleChosen([5, 37], 37, false), [5]);
    assert.deepEqual(toggleChosen([5], '37', true), [5, 37]);
    assert.deepEqual(toggleChosen([5, 37], 37, true), [5, 37]);
    assert.deepEqual(toggleChosen(undefined, 5, true), [5]);
});

test('предупреждение: без Telegram, после отказа Telegram — по-русски; иначе ничего', () => {
    assert.equal(telegramNotice(null), null);
    assert.equal(telegramNotice({ telegram_linked: true, telegram_error: null }), null);
    assert.match(telegramNotice({ telegram_linked: false }).title, /Telegram не привязан/);
    const refused = telegramNotice({ telegram_linked: true, telegram_error: 'Bad Request: chat not found' });
    assert.equal(refused.title, 'Бот не смог вам написать');
    assert.match(refused.text, /чат с ботом не найден/);
    assert.doesNotMatch(refused.text, /Bad Request/);
});

test('отказы Telegram переводятся, незнакомый — общими словами', () => {
    assert.equal(telegramErrorText('Forbidden: bot was blocked by the user'), 'бот заблокирован');
    assert.equal(telegramErrorText('Forbidden: user is deactivated'), 'аккаунт Telegram удалён');
    assert.equal(telegramErrorText("Forbidden: bot can't initiate conversation with a user"), 'вы ещё не писали боту');
    assert.equal(telegramErrorText('HTTP 400'), 'Telegram не принял сообщение');
    assert.equal(telegramErrorText(undefined), 'Telegram не принял сообщение');
});
