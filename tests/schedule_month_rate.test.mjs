import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

/* Ставка за открытый месяц (задача IC-359, 05.12.2026: «смена ставки в декабре не
 * меняет ноябрь», «ставки по месяцам видны в истории»): чистая логика из
 * src/components/schedule/monthRate.js и src/components/modals/rateByMonth.js.
 *
 * Модули исполняются напрямую, без сборщика: в них нет ни JSX, ни импортов.
 */

const load = async (path) => {
    const source = readFileSync(new URL(path, import.meta.url), 'utf8');
    return import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);
};

const { rateForDay, rateDayOfRange, mergeRateByMonth } = await load('../src/components/schedule/monthRate.js');
const { formatRate, formatRateMonth, rateByMonthRows, withRateByMonth, rateByMonthOf } = await load('../src/components/modals/rateByMonth.js');

/* Оператор: 0,75 → 1 с декабря. */
const ernis = { id: 1, rate: 1, rateByMonth: { '2026-10': 0.75, '2026-11': 0.75, '2026-12': 1 } };

/* ── «Графики работы» ──────────────────────────────────────────────────── */

test('ноябрь, открытый в декабре, подписан ноябрьской ставкой', () => {
    assert.equal(rateForDay(ernis, '2026-11-15'), 0.75);
    assert.equal(rateForDay(ernis, '2026-12-01'), 1);
    assert.equal(rateForDay(ernis, '2026-11'), 0.75);
});

test('месяц, которого нет в ответе, и старый ответ без rateByMonth — прежняя rate', () => {
    assert.equal(rateForDay(ernis, '2027-03-01'), 1);
    assert.equal(rateForDay({ id: 1, rate: 0.5 }, '2026-11-15'), 0.5);
    assert.equal(rateForDay({ id: 1, rate: 0.5, rateByMonth: { '2026-11': null } }, '2026-11-15'), 0.5);
    assert.equal(rateForDay(null, '2026-11-15'), undefined);
    assert.equal(rateForDay(ernis, ''), 1);
});

test('период подписан ставкой месяца своей середины', () => {
    const november = Array.from({ length: 30 }, (_, i) => `2026-11-${String(i + 1).padStart(2, '0')}`);
    assert.equal(rateDayOfRange(november).slice(0, 7), '2026-11');
    // Неделя 30.11–06.12: четверг 03.12 — декабрь.
    const week = ['2026-11-30', '2026-12-01', '2026-12-02', '2026-12-03', '2026-12-04', '2026-12-05', '2026-12-06'];
    assert.equal(rateDayOfRange(week), '2026-12-03');
    assert.equal(rateForDay(ernis, rateDayOfRange(week)), 1);
    // Неделя 23.11–29.11 — ноябрь.
    const prevWeek = ['2026-11-23', '2026-11-24', '2026-11-25', '2026-11-26', '2026-11-27', '2026-11-28', '2026-11-29'];
    assert.equal(rateForDay(ernis, rateDayOfRange(prevWeek)), 0.75);
    assert.equal(rateDayOfRange(['2026-12-05']), '2026-12-05');
    assert.equal(rateDayOfRange([]), '');
});

test('ответ за декабрь не стирает уже известный ноябрь', () => {
    const merged = mergeRateByMonth({ '2026-10': 0.75, '2026-11': 0.75 }, { '2026-12': 1, '2026-11': 0.75 });
    assert.deepEqual(merged, { '2026-10': 0.75, '2026-11': 0.75, '2026-12': 1 });
    assert.deepEqual(mergeRateByMonth({ '2026-11': 1 }, { '2026-11': 0.75 }), { '2026-11': 0.75 });
    assert.deepEqual(mergeRateByMonth(undefined, { '2026-12': 1 }), { '2026-12': 1 });
    assert.deepEqual(mergeRateByMonth({ '2026-12': 1 }, undefined), { '2026-12': 1 });
    assert.equal(mergeRateByMonth(undefined, null), undefined);
});

/* ── «История»: ставка по месяцам ─────────────────────────────────────── */

test('подписи ставки и месяца — как в выборе ставки', () => {
    assert.equal(formatRate(1), '1.0');
    assert.equal(formatRate(0.75), '0.75');
    assert.equal(formatRate('0.50'), '0.5');
    assert.equal(formatRate(null), '—');
    assert.equal(formatRateMonth('2026-12'), 'дек 2026');
    assert.equal(formatRateMonth('2027-01'), 'янв 2027');
});

test('месяцы — новые сверху, смена отмечена в том месяце, с которого действует', () => {
    // 0,75 → 0,5 с декабря.
    const rows = rateByMonthRows([
        { month: '2026-10', rate: 0.5 },
        { month: '2026-12', rate: 0.5 },
        { month: '2026-11', rate: 0.75 },
        { month: 'мусор', rate: 1 },
        { month: '2026-09', rate: 'нет' },
    ]);
    assert.deepEqual(rows.map((row) => [row.month, row.rateLabel, row.changed]), [
        ['2026-12', '0.5', true],
        ['2026-11', '0.75', true],
        ['2026-10', '0.5', false],
    ]);
    assert.equal(rows[0].label, 'дек 2026');
    assert.deepEqual(rateByMonthRows(null), []);
});

test('ставка по месяцам едет свойством массива истории и переживает кэш карточки', () => {
    const history = [{ id: 1, field: 'rate', old_value: '0.75', new_value: '0.5' }];
    const list = withRateByMonth(history, [{ month: '2026-12', rate: 0.5 }]);
    assert.equal(list, history);
    assert.deepEqual(rateByMonthOf(list), [{ month: '2026-12', rate: 0.5 }]);
    assert.equal(list.length, 1);
    assert.deepEqual(JSON.parse(JSON.stringify(list)), history.slice());
    // Старый сервер без rate_by_month — пустая строка ставок, история как была.
    assert.deepEqual(rateByMonthOf(withRateByMonth([], undefined)), []);
    assert.deepEqual(rateByMonthOf([]), []);
    assert.deepEqual(rateByMonthOf(null), []);
});
