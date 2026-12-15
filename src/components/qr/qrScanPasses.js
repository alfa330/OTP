/*
 * Какую часть кадра камеры отдавать jsQR и в каком размере. Это ветка iPhone и
 * всех браузеров, где нет родного BarcodeDetector.
 *
 * ПОЛНЫЙ КАДР 1920×1080 jsQR НЕ ПО СИЛАМ. Разбор от 15.12.2026, вопрос владельца
 * «почему на айфоне QR сканируется не сразу».
 * Бинаризатор jsQR режет кадр на клетки 8×8. Клетку, где яркость гуляет меньше чем
 * на 24 из 255, он считает ровной. Зерно камеры в помещении (σ ≈ 6 и выше)
 * раскачивает ровный белый фон сильнее этого. Фон рассыпается в «соль с перцем»,
 * а поиск трёх угловых квадратов тонет в ложных кандидатах. В итоге код не
 * находится ни в одном кадре, а каждая неудачная попытка стоит 0,7–0,9 с (замер в
 * WebKit на Маке, на iPhone быстрее не будет). Код ловился только в редком кадре с
 * зерном поменьше, когда камера уже подстроила выдержку под яркий экран. Отсюда
 * и «не сразу».
 *
 * Уменьшение в canvas усредняет соседние пиксели, а с ними и зерно: при уменьшении
 * вдвое зерна становится вдвое меньше. Поэтому проходов два, и они чередуются:
 * - центр: квадрат в 2/3 короткой стороны кадра, ровно там, куда смотрит рамка
 *   видоискателя, уменьшенный до 480 px. Он для кода издалека: пикселей на модуль
 *   здесь в полтора раза больше, чем в проходе по всему кадру;
 * - весь кадр вдвое меньше (длинная сторона 960 px). Он для кода вблизи, который
 *   в центральный квадрат не помещается, и для кода не по центру.
 * Каждый проход стоит 5–20 мс вместо 700–900, поэтому тикать можно чаще
 * (SCAN_INTERVAL_MS в QrAccessView.jsx).
 *
 * Дальность от этого не падает: «скан с расстояния» (11.09.2026) держится на кадре
 * 1920×1080 (CAMERA_CONSTRAINTS), и центральный проход берёт из него код с теми же
 * 2,5–3 px на модуль, что и разбор полного кадра в тихом свете. Сторожит
 * tests/qr_scan_passes.test.mjs.
 */

export const JSQR_CENTER_SHARE = 2 / 3;
export const JSQR_CENTER_SIDE = 480;
export const JSQR_FULL_LONG_SIDE = 960;

/* Уменьшение в canvas делается с imageSmoothingQuality 'medium'. При 'low' WebKit
   уменьшает в полтора раза почти без усреднения: из σ = 6 оставалось 4,8, и при
   σ = 8 центральный проход не находил код. При 'medium' остаётся 3,2. 'high' по
   зерну даёт то же самое, а на слабом телефоне может оказаться дороже. */
export const JSQR_SMOOTHING = 'medium';

/* Проход номер tick для кадра frameW×frameH: откуда брать (sx, sy, sw, sh) и в
   каком размере класть в canvas (dw, dh). Чётный тик — центр, нечётный — весь кадр. */
export const jsQrPass = (frameW, frameH, tick) => {
    if (tick % 2 === 0) {
        const side = Math.round(Math.min(frameW, frameH) * JSQR_CENTER_SHARE);
        const out = Math.min(side, JSQR_CENTER_SIDE);
        return {
            sx: Math.round((frameW - side) / 2),
            sy: Math.round((frameH - side) / 2),
            sw: side,
            sh: side,
            dw: out,
            dh: out,
        };
    }
    const shrink = Math.max(1, Math.max(frameW, frameH) / JSQR_FULL_LONG_SIDE);
    return {
        sx: 0,
        sy: 0,
        sw: frameW,
        sh: frameH,
        dw: Math.round(frameW / shrink),
        dh: Math.round(frameH / shrink),
    };
};

/* Холст, в который помещаются оба прохода. Его заводят один раз на размер кадра:
   смена width у canvas выделяет память заново и сбрасывает настройки контекста. */
export const jsQrCanvasSize = (frameW, frameH) => {
    const center = jsQrPass(frameW, frameH, 0);
    const full = jsQrPass(frameW, frameH, 1);
    return { width: Math.max(center.dw, full.dw), height: Math.max(center.dh, full.dh) };
};

/* Прямоугольник кода из координат холста в координаты КАДРА. По ним рамка
   видоискателя садится на код (lockOnBox). */
export const boxToFrame = (box, pass) => {
    if (!box || !pass?.dw || !pass?.dh) return null;
    const kx = pass.sw / pass.dw;
    const ky = pass.sh / pass.dh;
    return { x: pass.sx + box.x * kx, y: pass.sy + box.y * ky, w: box.w * kx, h: box.h * ky };
};
