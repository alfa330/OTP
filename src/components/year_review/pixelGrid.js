/* «Итоги года»: пиксельные модели — разбор сетки. Сами модели рисует скрипт scripts/year_review/pixel_models.py
 * (pixelArtData.js: строки клеток, точка — пусто, буква — цвет палитры брендбука). Здесь сетка превращается в SVG:
 * по одному пути на цвет, подряд идущие клетки строки — один прямоугольник; и собирается круг года с цифрой.
 * Рисует PixelArt.jsx. Имя модуля не совпадает с ним и без учёта регистра: на Маке pixelArt.js = PixelArt.jsx. */
import ART from './pixelArtData.js';

export const PIXEL_PALETTE = ART.palette;
export const PIXEL_MODEL_NAMES = Object.keys(ART.models);

export function modelRows(name) {
    return ART.models[name] || null;
}

export function sparkleRows() {
    return ART.sparkle;
}

/* Круг паттерна с цифрой года: оранжевый — белая цифра, белый — синяя. Не цифра (пробел) — пустой круг. */
const discs = new Map();
export function discRows(digit, variant = 'orange') {
    const key = `${digit}:${variant}`;
    if (!discs.has(key)) {
        const base = ART.discs[variant] || ART.discs.orange;
        const ink = variant === 'white' ? 'K' : 'w';
        const rows = base.map((row) => row.split(''));
        const glyph = ART.digit.glyphs[String(digit)];
        if (glyph) {
            glyph.forEach((line, y) => line.split('').forEach((cell, x) => {
                if (cell === '#') rows[ART.digit.y + y][ART.digit.x + x] = ink;
            }));
        }
        discs.set(key, rows.map((row) => row.join('')));
    }
    return discs.get(key);
}

/* Сетка → { width, height, paths: [{ fill, d }] }. Кэш — по самому массиву строк (они не меняются). */
const parsed = new WeakMap();
export function pixelPaths(rows, palette = ART.palette) {
    if (parsed.has(rows)) return parsed.get(rows);
    const byColor = new Map();
    rows.forEach((row, y) => {
        let x = 0;
        while (x < row.length) {
            const key = row[x];
            let end = x + 1;
            while (end < row.length && row[end] === key) end += 1;
            const fill = key === '.' ? null : palette[key];
            if (fill) byColor.set(fill, `${byColor.get(fill) || ''}M${x} ${y}h${end - x}v1h-${end - x}z`);
            x = end;
        }
    });
    const result = {
        width: rows.reduce((max, row) => Math.max(max, row.length), 0),
        height: rows.length,
        paths: [...byColor].map(([fill, d]) => ({ fill, d })),
    };
    parsed.set(rows, result);
    return result;
}
