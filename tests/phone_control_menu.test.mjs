import test from 'node:test';
import assert from 'node:assert/strict';

import {
    PHONE_CONTROL_DONE_STATES,
    agoLabel,
    canCommand,
    deviceLine,
    resultMessage,
    sentMessage,
    statusItems,
} from '../src/components/phone_control/phoneControl.js';

/* Меню руководителя «Телефон оператора» (src/components/phone_control/phoneControl.js). Люди выдуманы. */

const SERVER_STATUSES = [
    { code: 'active', label: 'Активный' },
    { code: 'outbound', label: 'Исход' },
    { code: 'break', label: 'Перерыв' },
    { code: 'training', label: 'Тренинг' },
    { code: 'tech_break', label: 'Технический перерыв' },
    { code: 'offline', label: 'Офлайн' },
];

const live = (extra = {}) => ({
    user_id: 7,
    device: { machine: 'RM87', active: true, online: true, live: true, statuses: ['active', 'outbound', 'break'],
              last_seen_s: 4, ...extra },
});

test('команду можно отдать только рабочему компьютеру на связи', () => {
    assert.equal(canCommand(live()), true);
    assert.equal(canCommand(live({ online: false })), false);
    assert.equal(canCommand(live({ active: false })), false);
    assert.equal(canCommand({ user_id: 7, device: null }), false);
    assert.equal(canCommand(null), false);
});

test('шапка меню говорит, что с телефоном', () => {
    // Меню узкое: слева только имя компьютера, состояние — подсказкой справа.
    assert.deepEqual(deviceLine(live()), { title: 'RM87', hint: 'на связи', reason: '' });
    assert.equal(deviceLine(live({ machine: '' })).title, 'Компьютер');
    // «В разговоре» не показываем: телефон не шлёт это по кругу, снимок последней сверки врал бы.
    assert.equal(deviceLine(live({ in_call: true })).hint, 'на связи');
    assert.equal(deviceLine(live({ online: false, last_seen_s: 400 })).hint, 'нет связи 6 мин');
    assert.match(deviceLine(live({ online: false })).reason, /не дойдёт/);
    const replaced = deviceLine(live({ active: false, superseded_by: 'RM12' }));
    assert.equal(replaced.hint, 'вытеснен');
    assert.match(replaced.reason, /RM12/);
    assert.equal(deviceLine(live({ active: false, logged_out: true })).hint, 'вышел');
    // Компьютера нет даже за 30 дней — нейтрально: старая версия или не работал (не «старая версия» у выключенного
    // со вчера — его сервер теперь отдаёт как «нет связи 2 дн»).
    assert.deepEqual([deviceLine({ device: null }).title, deviceLine({ device: null }).hint], ['Телефон', 'не на связи']);
    assert.equal(deviceLine(live({ online: false, last_seen_s: 2 * 86400 + 5 })).hint, 'нет связи 2 дн');
});

test('статусы — из набора оператора, «Офлайн» всегда, текущий не отмечается и не гасится', () => {
    const items = statusItems(live({ status: 'outbound' }), SERVER_STATUSES);
    assert.deepEqual(items.map((item) => item.code), ['active', 'outbound', 'break', 'offline']);
    // Снимок статуса последней сверки устарел бы: пункт «как сейчас» не должен гаснуть.
    assert.equal(items.some((item) => 'current' in item), false);
    // Удалённый КЦ: «Активного» нет — в меню руководителя его тоже нет.
    const remote = statusItems(live({ statuses: ['outbound', 'break'] }), SERVER_STATUSES);
    assert.deepEqual(remote.map((item) => item.code), ['outbound', 'break', 'offline']);
    // Телефон набор не прислал — весь список сервера.
    assert.equal(statusItems(live({ statuses: [] }), SERVER_STATUSES).length, 6);
    // Сервер список не прислал — свой запасной.
    assert.equal(statusItems(live({ statuses: [] }), []).length, 6);
});

test('итог команды — уведомлением', () => {
    const ok = resultMessage({ state: 'ok', kind: 'set_status', label: 'Статус «Перерыв»' }, 'Выдуманная Алия');
    assert.deepEqual(ok, { text: 'Статус «Перерыв» поставлен — Выдуманная Алия', tone: 'success' });
    assert.equal(resultMessage({ state: 'ok', kind: 'logout', label: 'Выйти' }, '').text, 'Телефон вышел из аккаунта');
    assert.equal(resultMessage({ state: 'rejected', label: 'Статус «Активный»', text: 'Нет статуса в наборе' }).tone,
        'error');
    assert.match(resultMessage({ state: 'expired', label: 'Статус «Исход»', text: 'Телефон не вышел на связь' }).text,
        /Телефон не вышел на связь: статус «исход»/);
    assert.equal(resultMessage({ state: 'superseded', label: 'x' }).tone, 'info');
    // В пути — молчим.
    assert.equal(resultMessage({ state: 'delivered' }), null);
    assert.equal(resultMessage({ state: 'pending' }), null);
    for (const state of ['ok', 'rejected', 'expired', 'cancelled', 'superseded']) {
        assert.ok(PHONE_CONTROL_DONE_STATES.has(state), state);
    }
    assert.equal(PHONE_CONTROL_DONE_STATES.has('delivered'), false);
});

test('после отправки — сколько ждать: канал открыт — секунды, без канала — пауза опроса', () => {
    assert.equal(sentMessage({ label: 'Статус «Перерыв»' }, 'Алия', { live: true }, 60),
        'Отправлено: статус «Перерыв» — Алия. Телефон применит через пару секунд');
    assert.equal(sentMessage({ label: 'Выйти из iCORE Phone' }, '', { live: false }, 60),
        'Отправлено: выйти из iCORE Phone. Телефон применит в течение ~60 с');
    assert.match(sentMessage(null, '', null, 0), /~60 с/);
});

test('давность', () => {
    assert.equal(agoLabel(5), '5 с');
    assert.equal(agoLabel(61), '1 мин');
    assert.equal(agoLabel(7300), '2 ч');
    assert.equal(agoLabel(3 * 86400), '3 дн');
    assert.equal(agoLabel(null), '');
    assert.equal(agoLabel(-1), '');
});
