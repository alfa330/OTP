// Форматы раздела «База данных» (src/components/db_monitor/dbMonitorMeta.js): числа, размеры, длительности
// и время по Алматы — без браузера.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    PERIODS, QUERY_PERIODS, ago, axisTick, bytes, clock, compact, duration, hitPercent, moment, percent, pointRange,
    rate, seconds,
} from '../src/components/db_monitor/dbMonitorMeta.js';

const NBSP = /[  ]/g;
const plain = (text) => String(text).replace(NBSP, ' ');

test('скорость — точность по величине, пусто — прочерк', () => {
    assert.equal(plain(rate(153.4)), '153');
    assert.equal(plain(rate(37.25)), '37,3');
    assert.equal(plain(rate(0.4234)), '0,42');
    assert.equal(rate(null), '—');
    assert.equal(rate(undefined), '—');
});

test('крупные числа — сокращённо, до десяти тысяч — целиком', () => {
    assert.equal(plain(compact(9876)), '9 876');
    assert.match(plain(compact(9_400_000)), /^9,4\s?млн$/);
    assert.equal(compact(null), '—');
});

test('размеры — в двоичных единицах с одной цифрой после запятой', () => {
    assert.equal(plain(bytes(512)), '512 Б');
    assert.equal(plain(bytes(1536)), '1,5 КБ');
    assert.equal(plain(bytes(5_496_100_531)), '5,1 ГБ');
    assert.equal(plain(bytes(-1048576)), '−1 МБ');
    assert.equal(bytes(null), '—');
});

test('длительность — от долей миллисекунды до часов', () => {
    assert.equal(plain(duration(0.42)), '0,42 мс');
    assert.equal(plain(duration(4.25)), '4,3 мс');
    assert.equal(plain(duration(120)), '120 мс');
    assert.equal(plain(duration(1400)), '1,4 с');
    assert.equal(plain(duration(192000)), '3 мин 12 с');
    assert.equal(plain(duration(3900000)), '1 ч 5 мин');
    assert.equal(plain(seconds(2.5)), '2,5 с');
    assert.equal(duration(null), '—');
});

test('проценты: попадание в кэш показывает разницу у самого края', () => {
    assert.equal(plain(percent(0.1234)), '12,3 %');
    assert.equal(plain(hitPercent(0.95)), '95 %');
    assert.equal(plain(hitPercent(0.9995)), '99,95 %');
    assert.equal(plain(hitPercent(0.99987)), '99,987 %');
    assert.equal(hitPercent(null), '—');
});

test('время — по Алматы, ось — часы или дни по периоду', () => {
    const at = Date.UTC(2026, 11, 7, 8, 40);          // 13:40 по Алматы
    assert.equal(clock(at), '13:40');
    assert.equal(axisTick('24h')(at), '13:40');
    assert.equal(axisTick('7d')(at), '07.12');
    assert.equal(plain(pointRange(at, 300)), '7 дек, 13:40–13:45');
    assert.equal(moment(at, at + 3600000), '13:40');
    assert.equal(plain(moment(at, at + 2 * 86400000)), '7 дек, 13:40');
    assert.equal(ago(at, at + 30000), 'только что');
    assert.equal(ago(at, at + 25 * 60000), '25 мин назад');
});

test('у «Запросов» нет «Месяца» — разрез хранится 8 суток', () => {
    assert.deepEqual(PERIODS.map((p) => p.value), ['1h', '6h', '24h', '7d', '30d']);
    assert.deepEqual(QUERY_PERIODS.map((p) => p.value), ['1h', '6h', '24h', '7d']);
});
