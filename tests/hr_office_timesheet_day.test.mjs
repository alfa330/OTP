// Табель «Кадров»: окно дня и итоги месяца — время опозданий и переработки так же, как в «Отметках».
import test from 'node:test';
import assert from 'node:assert/strict';

import { hasDayFacts, minutesText } from '../src/components/hr_office/hrOffice.js';

test('минуты опоздания и переработки — как в «Отметках»', () => {
    assert.equal(minutesText(47), '47 мин');
    assert.equal(minutesText(59), '59 мин');
    assert.equal(minutesText(60), '1 ч 00 мин');
    assert.equal(minutesText(65), '1 ч 05 мин');
    assert.equal(minutesText(725), '12 ч 05 мин');
    assert.equal(minutesText(0), '0 мин');
    assert.equal(minutesText(-5), '0 мин');
    assert.equal(minutesText(null), '0 мин');
});

test('день закрытого месяца открывается, только когда по «Отметкам» есть что показать', () => {
    assert.equal(hasDayFacts({ v: '8', fact: { in: '09:14', out: '18:02', late: 14 } }), true);
    assert.equal(hasDayFacts({ v: '8', fact: { plan_in: '09:00', plan_out: '18:00' } }), true);
    assert.equal(hasDayFacts({ v: '8', no_marks: true }), true);
    assert.equal(hasDayFacts({ v: 'В', no_marks: false }), false);
    assert.equal(hasDayFacts(null), false);
});
