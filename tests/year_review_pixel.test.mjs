// «Итоги года»: пиксельные модели (14.12.2026 вместо 3D) — сетки, цвета брендбука, круги года, разбор в SVG.
// Совпадение данных с генератором сверяет tests/test_year_review.py.

import test from 'node:test';
import assert from 'node:assert/strict';

import {
    PIXEL_MODEL_NAMES, PIXEL_PALETTE, discRows, modelRows, pixelPaths, sparkleRows,
} from '../src/components/year_review/pixelGrid.js';

// Палитра брендбука: основные синий и оранжевый, дополнительные оттенки, белый.
const BRAND = new Set([
    '#0C3BA3', '#FF8C19', '#426DCC', '#82A6F6', '#C1D3FA', '#D9E2F7', '#FE8834', '#FEB076', '#FFCFAE', '#FFE7D6',
    '#1D81C4', '#6AB6E9', '#FFB700', '#FFE299', '#FFFFFF',
]);

test('цвета моделей — только из палитры брендбука', () => {
    for (const [key, color] of Object.entries(PIXEL_PALETTE)) assert.ok(BRAND.has(color), `${key}: ${color}`);
});

test('модели, круги и искорка — прямоугольные сетки из известных клеток', () => {
    const grids = [...PIXEL_MODEL_NAMES.map(modelRows), discRows('2'), discRows('0', 'white'), sparkleRows()];
    for (const rows of grids) {
        assert.ok(rows.length > 0);
        for (const row of rows) {
            assert.equal(row.length, rows[0].length);
            for (const key of row) assert.ok(key === '.' || key in PIXEL_PALETTE, key);
        }
    }
});

test('есть все модели историй', () => {
    for (const name of ['headset', 'handset', 'trophy', 'spheres', 'chat', 'team', 'stopwatch']) assert.ok(modelRows(name), name);
    assert.equal(modelRows('vinyl'), null);
});

test('круг года: белая цифра на оранжевом, синяя на белом — для любой цифры', () => {
    const ink = (rows, key) => rows.join('').split('').filter((cell) => cell === key).length;
    const blankOrange = discRows(' ', 'orange');
    const blankWhite = discRows(' ', 'white');
    assert.equal(ink(blankOrange, 'w'), 0);
    assert.equal(ink(blankWhite, 'K'), 0);
    for (const digit of '0123456789') {
        assert.ok(ink(discRows(digit, 'orange'), 'w') >= 20, digit);
        assert.ok(ink(discRows(digit, 'white'), 'K') >= 20, digit);
    }
    assert.notDeepEqual(discRows('2'), discRows('6'));
    assert.equal(discRows('2', 'white'), discRows('2', 'white'));
});

test('сетка → один путь на цвет, подряд идущие клетки строки — один прямоугольник', () => {
    const { width, height, paths } = pixelPaths(['KK.O', '.KOO'], { K: '#0C3BA3', O: '#FF8C19' });
    assert.equal(width, 4);
    assert.equal(height, 2);
    assert.deepEqual(paths, [
        { fill: '#0C3BA3', d: 'M0 0h2v1h-2zM1 1h1v1h-1z' },
        { fill: '#FF8C19', d: 'M3 0h1v1h-1zM2 1h2v1h-2z' },
    ]);
});
