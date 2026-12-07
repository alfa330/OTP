import test from 'node:test';
import assert from 'node:assert/strict';

import {
    ACTION_LABEL, almatyClock, almatyStamp, GUARD_HINT, GUARD_MODES, GUARD_STATE_LABEL, groupByNumber, groupLog,
    memberState, memberTitle, queueName, queuesPhrase, shortStamp, strategyLabel,
} from '../src/components/cdr/queuesMeta.js';

/* Окно «Очереди станции» (сторож очередей). Номера и имена учебные. */

const dead = (queue, label) => ({
    queue, label, interface: 'Local/6764@from-queue/n', ext: '6764', name: 'Uchebnyi Operator',
    operator: 'Неизвестный номер 6764', direction: '', missing: true, phone_online: false, paused: false,
});
const alive = (queue, label, over = {}) => ({
    queue, label, interface: 'Local/6739@from-queue/n', ext: '6739', name: '6739', operator: 'Оператор Один',
    direction: 'Основа', missing: false, phone_online: true, paused: false, in_call: false, ...over,
});

test('подсказка «i» называет ровно варианты переключателя, и у каждого режима есть фраза', () => {
    assert.deepEqual(GUARD_HINT.options.map(([name]) => name), GUARD_MODES.map((mode) => mode.label));
    for (const mode of GUARD_MODES) assert.ok(GUARD_STATE_LABEL[mode.value], mode.value);
    for (const action of ['removed', 'manual', 'failed', 'static', 'found', 'blocked', 'paused', 'unpaused']) assert.ok(ACTION_LABEL[action], action);
});

test('состояние участника: «нет на АТС» важнее всего, потом разговор, пауза, телефон', () => {
    assert.deepEqual(memberState(dead('3010')), { label: 'номера нет на АТС', tone: 'red' });
    assert.deepEqual(memberState(alive('3010', '', { in_call: true, paused: true })), { label: 'в разговоре', tone: 'green' });
    assert.deepEqual(memberState(alive('3010', '', { paused: true, paused_reason: 'Break' })), { label: 'пауза: Break', tone: 'slate' });
    assert.deepEqual(memberState(alive('3010', '', { phone_online: false })), { label: 'телефон не в сети', tone: 'slate' });
    assert.deepEqual(memberState(alive('3010', '')), { label: 'ждёт звонка', tone: 'blue' });
});

test('кто это: оператор из справочника, иначе имя на станции, иначе номер', () => {
    assert.equal(memberTitle(alive('3010')), 'Оператор Один');
    assert.equal(memberTitle(dead('3010')), 'Uchebnyi Operator', 'незнакомый справочнику — именем станции');
    assert.equal(memberTitle({ ext: '6800', name: '6800', operator: '' }), 'Номер 6800');
});

test('по номерам: удалённый номер первым и со всеми своими очередями', () => {
    const groups = groupByNumber([
        alive('3010', 'Центр регистрации'), dead('3010', 'Центр регистрации'), dead('3001', 'iTaxi'),
        alive('3041', 'Ноль такси', { paused: true }),
    ]);
    assert.deepEqual(groups.map((g) => [g.ext, g.missing, g.members.length]), [['6764', true, 2], ['6739', false, 2]]);
    assert.equal(groups[0].state.label, 'номера нет на АТС');
    assert.equal(groups[1].state.label, 'ждёт звонка', 'из двух очередей — самое важное состояние');
});

test('журнал: одно действие над номером в одну минуту — одной строкой', () => {
    const rows = [
        { id: 3, at: '2026-12-07T09:01:40', action: 'removed', ext: '6764', queue: '3001', label: 'iTaxi', name: 'Uchebnyi Operator', operator: 'Неизвестный номер 6764' },
        { id: 2, at: '2026-12-07T09:01:39', action: 'removed', ext: '6764', queue: '3010', label: 'Центр регистрации', name: 'Uchebnyi Operator', operator: 'Неизвестный номер 6764' },
        { id: 1, at: '2026-12-07T09:00:00', action: 'manual', ext: '6772', queue: '3010', label: 'Центр регистрации', operator: 'Оператор Два', by: 'Админ' },
    ];
    const groups = groupLog(rows);
    assert.equal(groups.length, 2);
    assert.deepEqual(groups[0].queues, ['iTaxi', 'Центр регистрации']);
    assert.equal(groups[0].who, '6764 · Uchebnyi Operator');
    assert.equal(groups[1].who, '6772 · Оператор Два');
    assert.equal(groups[1].by, 'Админ');
});

test('подписи: очереди, стратегия, время станции', () => {
    assert.equal(queuesPhrase(['iTaxi']), 'из очереди iTaxi');
    assert.equal(queuesPhrase(new Array(11).fill('q')), 'из 11 очередей');
    assert.equal(queuesPhrase(new Array(21).fill('q')), 'из 21 очереди');
    assert.equal(queuesPhrase(new Array(2).fill('q')), 'из 2 очередей');
    assert.equal(queueName('3016', 'очередь 3016'), '3016');
    assert.equal(queueName('3010', 'Центр регистрации'), 'Центр регистрации');
    assert.equal(strategyLabel('leastrecent'), 'дольше всех без звонка');
    assert.equal(strategyLabel('somethingnew'), 'somethingnew');
    assert.equal(shortStamp('2026-12-07T09:01:40', '2026-12-07T10:00:00'), '09:01');
    assert.equal(shortStamp('2026-12-06T16:45:00', '2026-12-07T10:00:00'), '06.12 16:45');
    assert.equal(almatyClock('2026-12-07T04:01:00+00:00'), '09:01', 'отметка сервера — по Алматы');
    assert.equal(almatyStamp('2026-12-06T19:30:00+00:00', '2026-12-07T10:00:00'), '00:30', 'полночь по Алматы — уже сегодня');
    assert.equal(almatyClock('мусор'), '');
});
