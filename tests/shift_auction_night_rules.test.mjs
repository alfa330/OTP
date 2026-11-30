/*
 * Ночные смены «Основы ОП» на экране аукциона (владелец 30.11.2026): «20*08» и «21*09»
 * берут только целиком, а кто их берёт — решают настройки («Все участники» или
 * «Только выбранные»). Сервер держит то же правило; экран не должен предлагать то,
 * что сервер отвергнет.
 */
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  AUCTION_NIGHT_ACCESS_HINT_LINES,
  AUCTION_NIGHT_ACCESS_OPTIONS,
  auctionAdjacentDates,
  formatAuctionNightShiftLabels,
  keepWholeAuctionClaimOption
} from '../src/components/resources/shiftAuctionNightRules.js';

// Операторы — в Казахстане (+5). Прежний расчёт соседних дат через местную полночь и
// toISOString уезжал здесь на сутки назад, а в UTC (CI) ошибки не было видно вовсе.
process.env.TZ = 'Asia/Almaty';

const segment = (start, end, startTime, endTime, isFull) => ({
  start, end, start_time: startTime, end_time: endTime, minutes: end - start, isFull
});

test('ночи подписаны так, как их пишут в графиках', () => {
  assert.equal(
    formatAuctionNightShiftLabels([{ start: '20:00', end: '08:00' }, { start: '21:00', end: '09:00' }]),
    '20*08 и 21*09'
  );
  assert.equal(formatAuctionNightShiftLabels([{ start: '20:00', end: '08:00' }]), '20*08');
  assert.equal(formatAuctionNightShiftLabels([{ start: '20:30', end: '08:30' }]), '20/30*08/30');
  assert.equal(formatAuctionNightShiftLabels([]), '');
  assert.equal(formatAuctionNightShiftLabels(null), '');
});

test('у ночи из свободных кусков остаётся только вся смена', () => {
  const full = segment(1200, 1920, '20:00', '08:00', true);
  const part = segment(1200, 1500, '20:00', '01:00', false);
  const whole = keepWholeAuctionClaimOption({
    availableSegments: [part, full], recommendedSegment: full, canClaim: true, isPartial: false
  });
  assert.deepEqual(whole.availableSegments, [full]);
  assert.equal(whole.recommendedSegment, full);
  assert.equal(whole.canClaim, true);
  assert.equal(whole.isPartial, false);
  assert.equal(whole.wholeOnly, true);
});

test('ночь, от которой свободен только кусок, взять нельзя', () => {
  const part = segment(1500, 1920, '01:00', '08:00', false);
  const whole = keepWholeAuctionClaimOption({
    availableSegments: [part], recommendedSegment: part, canClaim: true, isPartial: true
  });
  assert.deepEqual(whole.availableSegments, []);
  assert.equal(whole.recommendedSegment, null);
  assert.equal(whole.canClaim, false);
  assert.equal(whole.isPartial, false);
  assert.equal(keepWholeAuctionClaimOption(null), null);
});

test('подсказка «i» называет ровно варианты выбора, по строке на вариант', () => {
  assert.deepEqual(AUCTION_NIGHT_ACCESS_OPTIONS.map((option) => option.value), ['all', 'selected']);
  assert.equal(AUCTION_NIGHT_ACCESS_HINT_LINES.length, AUCTION_NIGHT_ACCESS_OPTIONS.length);
  AUCTION_NIGHT_ACCESS_OPTIONS.forEach((option, index) => {
    assert.ok(
      AUCTION_NIGHT_ACCESS_HINT_LINES[index].startsWith(`${option.label} — `),
      `строка ${index + 1} подсказки не про «${option.label}»`
    );
  });
});

test('соседние ночи — ровно вчера и завтра, и восточнее Гринвича тоже', () => {
  assert.equal(new Date('2026-12-01T00:00:00').getTimezoneOffset(), -300, 'тест обязан идти по времени Алматы');
  assert.deepEqual(auctionAdjacentDates('2026-12-01'), ['2026-11-30', '2026-12-02']);
  assert.deepEqual(auctionAdjacentDates('2026-03-01'), ['2026-02-28', '2026-03-02']);
  assert.deepEqual(auctionAdjacentDates('2027-01-01'), ['2026-12-31', '2027-01-02']);
  assert.deepEqual(auctionAdjacentDates('2026-12-01T20:00:00'), ['2026-11-30', '2026-12-02']);
  assert.deepEqual(auctionAdjacentDates(''), []);
  assert.deepEqual(auctionAdjacentDates(null), []);
});
