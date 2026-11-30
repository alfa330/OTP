// Журнал звонков Тез КЦ (#469, п. 2): чистые помощники экрана (src/components/dial_list/callJournal.js).
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    buildQuery, callKind, callLine, copyableDigits, fmtDay, fmtDuration, groupByDay, isQrLocked, totalText,
    viewParams,
} from '../src/components/dial_list/callJournal.js';

test('вид ленты — параметры сервера', () => {
    assert.deepEqual(viewParams(''), {});
    assert.deepEqual(viewParams('in'), { direction: 'in' });
    assert.deepEqual(viewParams('out'), { direction: 'out' });
    assert.deepEqual(viewParams('missed'), { status: 'missed' });
});

test('запрос страницы — только заданное', () => {
    assert.equal(buildQuery({}).toString(), 'limit=50');
    assert.equal(
        buildQuery({ q: ' 8 701 ', view: 'missed', operator: 'Ашимова Айгерим', from: '2026-11-01', to: '2026-11-30',
            offset: 50, withOperators: true }).toString(),
        'q=8+701&status=missed&operator=%D0%90%D1%88%D0%B8%D0%BC%D0%BE%D0%B2%D0%B0+%D0%90%D0%B9%D0%B3%D0%B5%D1%80%D0%B8%D0%BC'
        + '&date_from=2026-11-01&date_to=2026-11-30&limit=50&offset=50&operators=1',
    );
});

test('длительность и вид звонка', () => {
    assert.equal(fmtDuration(0), '');
    assert.equal(fmtDuration(83), '1:23');
    assert.equal(fmtDuration(3725), '1:02:05');
    assert.equal(callKind({ answered: true, direction: 'in' }), 'in');
    assert.equal(callKind({ answered: true, direction: 'out' }), 'out');
    assert.equal(callKind({ answered: false, direction: 'in' }), 'missed');
    assert.equal(callKind({ answered: false, direction: 'out' }), 'no-answer');
    assert.equal(callLine({ answered: true, billsec: 83, operator: 'Ашимова Айгерим' }, '14:05'), 'Ашимова Айгерим · 14:05 · 1:23');
    assert.equal(callLine({ answered: false, direction: 'in', operator: '' }, '09:00'), '09:00 · Пропущенный');
    assert.equal(callLine({ answered: false, direction: 'out', operator: 'Сауле' }, ''), 'Сауле · Не дозвонились');
});

test('лента по дням', () => {
    const now = new Date(2026, 10, 30, 12, 0);
    assert.equal(fmtDay(new Date(2026, 10, 30, 9, 0).toISOString(), now), 'Сегодня');
    assert.equal(fmtDay(new Date(2026, 10, 29, 23, 0).toISOString(), now), 'Вчера');
    assert.equal(fmtDay(new Date(2026, 10, 3, 9, 0).toISOString(), now), '3 ноября');
    assert.equal(fmtDay(new Date(2025, 11, 31, 9, 0).toISOString(), now), '31 декабря 2025');
    const groups = groupByDay([
        { id: 'a', at: new Date(2026, 10, 30, 10, 0).toISOString() },
        { id: 'b', at: new Date(2026, 10, 30, 9, 0).toISOString() },
        { id: 'c', at: new Date(2026, 10, 28, 9, 0).toISOString() },
    ], now);
    assert.deepEqual(groups.map((g) => [g.title, g.items.map((i) => i.id)]), [['Сегодня', ['a', 'b']], ['28 ноября', ['c']]]);
});

test('копирование, итог, замок', () => {
    assert.equal(copyableDigits('+7 701 234 56 78'), '77012345678');
    assert.equal(copyableDigits('+7 ••• ••• 56 78'), '');
    assert.equal(totalText(0), 'Звонков нет');
    assert.equal(totalText(1), '1 звонок');
    assert.equal(totalText(22), '22 звонка');
    assert.match(totalText(1234), /^1\s234 звонка$/);
    assert.equal(isQrLocked(403, { error_kind: 'qr_locked' }), true);
    assert.equal(isQrLocked(403, { error: 'нет' }), false);
});
