// «Запросы КЦ», 18.12.2026: период списка с точным временем — «от этого до этого».
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import {
    EMPTY_REQUEST_FILTERS, activeFilterCount, periodTimeInverted, periodTimeLabel, requestListParams,
} from '../src/components/client_cards/cardRules.js';

test('время уходит серверу только у заданного дня и только в виде ЧЧ:ММ', () => {
    const filters = { ...EMPTY_REQUEST_FILTERS, from: '2026-12-18', to: '2026-12-18', fromTime: '09:00', toTime: '13:00' };
    const params = requestListParams({ filters });
    assert.equal(params.from, '2026-12-18');
    assert.equal(params.from_time, '09:00');
    assert.equal(params.to_time, '13:00');
    // Без дня время ни о чём не говорит — не уходит.
    assert.deepEqual(requestListParams({ filters: { ...EMPTY_REQUEST_FILTERS, fromTime: '09:00', toTime: '13:00' } }), {});
    // Кривое время — не уходит.
    const odd = requestListParams({ filters: { ...EMPTY_REQUEST_FILTERS, from: '2026-12-18', fromTime: '9:5', to: '2026-12-18', toTime: '25:00' } });
    assert.equal(odd.from_time, undefined);
    assert.equal(odd.to_time, undefined);
    // Период с временем — один фильтр, как и без него.
    assert.equal(activeFilterCount(filters), 1);
});

test('подпись чипа: день и время, диапазон дней с временем, время у одной границы', () => {
    assert.equal(periodTimeLabel({ from: '2026-12-18', to: '2026-12-18' }), null);
    assert.equal(periodTimeLabel({ from: '2026-12-18', to: '2026-12-18', fromTime: '09:00', toTime: '13:00' }), '18 дек 2026, 09:00–13:00');
    assert.equal(periodTimeLabel({ from: '2026-12-18', to: '2026-12-18', fromTime: '09:00' }), '18 дек 2026, с 09:00');
    assert.equal(periodTimeLabel({ from: '2026-12-18', to: '2026-12-18', toTime: '13:00' }), '18 дек 2026, до 13:00');
    assert.equal(periodTimeLabel({ from: '2026-12-15', to: '2026-12-18', fromTime: '09:00', toTime: '18:30' }),
        '15 дек, 09:00 — 18 дек 2026, 18:30');
    assert.equal(periodTimeLabel({ from: '2025-12-30', to: '2026-01-02', fromTime: '09:00' }), '30 дек 2025, 09:00 — 2 янв 2026');
    // Без дней время в подпись не попадает.
    assert.equal(periodTimeLabel({ fromTime: '09:00', toTime: '13:00' }), null);
});

test('«По» раньше «С» того же дня — так выбрать нельзя; в разные дни — можно', () => {
    assert.equal(periodTimeInverted({ from: '2026-12-18', to: '2026-12-18', fromTime: '13:00', toTime: '09:00' }), true);
    assert.equal(periodTimeInverted({ from: '2026-12-18', to: '2026-12-18', fromTime: '09:00', toTime: '13:00' }), false);
    assert.equal(periodTimeInverted({ from: '2026-12-17', to: '2026-12-18', fromTime: '13:00', toTime: '09:00' }), false);
    assert.equal(periodTimeInverted({ from: '2026-12-18', to: '2026-12-18', fromTime: '13:00' }), false);
});

test('список «Запросы» берёт период с временем, общий календарь портала остаётся прежним', () => {
    const list = readFileSync(new URL('../src/components/client_cards/RequestsList.jsx', import.meta.url), 'utf8');
    assert.match(list, /<RequestPeriodPicker value=\{\{ from: filters\.from, to: filters\.to, fromTime: filters\.fromTime, toTime: filters\.toTime \}\}/);
    const calendar = readFileSync(new URL('../src/components/ui/DateRangePicker.jsx', import.meta.url), 'utf8');
    // Сетка быстрых периодов — только по просьбе вызывающего (presetColumns), остальным разделам — как было.
    assert.match(calendar, /presetColumns = 0/);
});
