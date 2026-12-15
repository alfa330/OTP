/*
 * Сканер «QR доступ» на iPhone: что отдаём jsQR. Разбор от 15.12.2026, вопрос
 * владельца «почему на айфоне QR сканируется не сразу».
 *
 * У iPhone нет BarcodeDetector, и сканер разбирает кадр сам, через jsQR. Раньше он
 * брал полный кадр 1080×1920. Обычное для камеры в помещении зерно (σ ≈ 6)
 * разваливает бинаризатор jsQR: код не находится ни в одном кадре, а каждая
 * попытка стоит 0,7–0,9 с (замер в WebKit). Теперь кадр разбирается двумя
 * уменьшенными проходами (src/components/qr/qrScanPasses.js). Ниже — их
 * геометрия и проверка на синтетическом кадре с тем же зерном: код находится
 * и вблизи, и издалека, и не по центру.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import jsQR from 'jsqr';
import QRCode from 'qrcode';

import {
    JSQR_CENTER_SIDE, JSQR_FULL_LONG_SIDE, JSQR_SMOOTHING, boxToFrame, jsQrCanvasSize, jsQrPass,
} from '../src/components/qr/qrScanPasses.js';

const view = readFileSync(new URL('../src/components/qr/QrAccessView.jsx', import.meta.url), 'utf8')
    .replace(/\r\n/g, '\n');

/* Код как у портала: 'OTPQ:' + 52 знака base32, коррекция M, поле 2 модуля (App.jsx). */
const PAYLOAD = 'OTPQ:ABCDEFGHIJKLMNOPQRSTUVWXYZ234567ABCDEFGHIJKLMNOPQRST';
const QR = QRCode.create(PAYLOAD, { errorCorrectionLevel: 'M' });
const MARGIN = 2;

/* Кадр камеры iPhone в портрете: серый фон, белая карточка с кодом, поворот,
   зерно с заданной σ. Пишем серым: jsQR всё равно переводит цвет в яркость. */
const cameraFrame = ({ width = 1080, height = 1920, module, noise, dx = 0, dy = 0, angle = 7 }) => {
    let seed = 20261215;
    const random = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; };
    const gauss = () => {
        let u = 0;
        while (u === 0) u = random();
        return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * random());
    };
    const size = QR.modules.size;
    const side = (size + MARGIN * 2) * module;
    const cx = width / 2 + dx;
    const cy = height / 2 + dy;
    const cos = Math.cos((angle * Math.PI) / 180);
    const sin = Math.sin((angle * Math.PI) / 180);
    const gray = new Float32Array(width * height);
    for (let y = 0; y < height; y += 1) {
        for (let x = 0; x < width; x += 1) {
            let acc = 0;
            for (let sy = 0; sy < 2; sy += 1) {
                for (let sx = 0; sx < 2; sx += 1) {
                    const px = x + 0.25 + sx * 0.5 - cx;
                    const py = y + 0.25 + sy * 0.5 - cy;
                    const u = px * cos + py * sin + side / 2;
                    const v = -px * sin + py * cos + side / 2;
                    if (u >= 0 && v >= 0 && u < side && v < side) {
                        const col = Math.floor(u / module) - MARGIN;
                        const row = Math.floor(v / module) - MARGIN;
                        const dark = row >= 0 && col >= 0 && row < size && col < size && QR.modules.get(row, col);
                        acc += dark ? 45 : 210;
                    } else {
                        acc += 90 + 50 * (y / height) + 20 * Math.sin(x / 70);
                    }
                }
            }
            gray[y * width + x] = acc / 4 + gauss() * noise;
        }
    }
    return { width, height, gray, center: { x: cx, y: cy }, side };
};

/* Что делает canvas с imageSmoothingQuality 'medium' при уменьшении: усредняет
   по площади (доли пикселя на краях учитываются весом). */
const axisWeights = (start, length, out) => {
    const step = length / out;
    return Array.from({ length: out }, (_, i) => {
        const from = start + i * step;
        const to = from + step;
        const taps = [];
        for (let p = Math.floor(from); p < Math.ceil(to); p += 1) {
            const w = Math.min(to, p + 1) - Math.max(from, p);
            if (w > 0) taps.push([p, w / step]);
        }
        return taps;
    });
};

const drawPass = (frame, pass) => {
    const xs = axisWeights(pass.sx, pass.sw, pass.dw);
    const ys = axisWeights(pass.sy, pass.sh, pass.dh);
    const rows = new Float32Array(pass.dw * frame.height);
    for (let y = 0; y < frame.height; y += 1) {
        for (let x = 0; x < pass.dw; x += 1) {
            let acc = 0;
            for (const [p, w] of xs[x]) acc += frame.gray[y * frame.width + p] * w;
            rows[y * pass.dw + x] = acc;
        }
    }
    const rgba = new Uint8ClampedArray(pass.dw * pass.dh * 4);
    for (let y = 0; y < pass.dh; y += 1) {
        for (let x = 0; x < pass.dw; x += 1) {
            let acc = 0;
            for (const [p, w] of ys[y]) acc += rows[p * pass.dw + x] * w;
            const i = (y * pass.dw + x) * 4;
            rgba[i] = acc; rgba[i + 1] = acc; rgba[i + 2] = acc; rgba[i + 3] = 255;
        }
    }
    return rgba;
};

/* Как сканер: тик за тиком проход, уменьшение, jsQR. Ответ — первый пойманный код и
   его прямоугольник в координатах кадра. */
const scanLikeTheView = (frame, ticks = 2) => {
    for (let tick = 0; tick < ticks; tick += 1) {
        const pass = jsQrPass(frame.width, frame.height, tick);
        const code = jsQR(drawPass(frame, pass), pass.dw, pass.dh, { inversionAttempts: 'dontInvert' });
        if (code?.data) {
            const spot = code.location;
            const xs = [spot.topLeftCorner, spot.topRightCorner, spot.bottomRightCorner, spot.bottomLeftCorner];
            const x = Math.min(...xs.map((p) => p.x));
            const y = Math.min(...xs.map((p) => p.y));
            const box = { x, y, w: Math.max(...xs.map((p) => p.x)) - x, h: Math.max(...xs.map((p) => p.y)) - y };
            return { data: code.data, tick, box: boxToFrame(box, pass) };
        }
    }
    return null;
};

test('the centre pass is the middle two thirds of the short side, shrunk to 480', () => {
    assert.deepEqual(jsQrPass(1080, 1920, 0), { sx: 180, sy: 600, sw: 720, sh: 720, dw: 480, dh: 480 });
    assert.deepEqual(jsQrPass(1920, 1080, 0), { sx: 600, sy: 180, sw: 720, sh: 720, dw: 480, dh: 480 });
    // Кадр мельче — центр берётся как есть, без увеличения.
    assert.deepEqual(jsQrPass(640, 480, 0), { sx: 160, sy: 80, sw: 320, sh: 320, dw: 320, dh: 320 });
    assert.equal(JSQR_CENTER_SIDE, 480);
});

test('the whole-frame pass halves 1080p and never enlarges a small frame', () => {
    assert.deepEqual(jsQrPass(1080, 1920, 1), { sx: 0, sy: 0, sw: 1080, sh: 1920, dw: 540, dh: 960 });
    assert.deepEqual(jsQrPass(1920, 1080, 1), { sx: 0, sy: 0, sw: 1920, sh: 1080, dw: 960, dh: 540 });
    assert.deepEqual(jsQrPass(1280, 720, 1), { sx: 0, sy: 0, sw: 1280, sh: 720, dw: 960, dh: 540 });
    assert.deepEqual(jsQrPass(640, 480, 1), { sx: 0, sy: 0, sw: 640, sh: 480, dw: 640, dh: 480 });
    assert.equal(JSQR_FULL_LONG_SIDE, 960);
});

test('passes alternate tick by tick', () => {
    assert.equal(jsQrPass(1080, 1920, 2).sw, 720);
    assert.equal(jsQrPass(1080, 1920, 3).sw, 1080);
});

test('one canvas fits both passes in any frame', () => {
    for (const [w, h] of [[1080, 1920], [1920, 1080], [640, 480], [2400, 600], [1080, 1080]]) {
        const size = jsQrCanvasSize(w, h);
        for (const tick of [0, 1]) {
            const pass = jsQrPass(w, h, tick);
            assert.ok(pass.dw <= size.width && pass.dh <= size.height, `${w}×${h}, проход ${tick}`);
        }
    }
});

test('a box found in the canvas is put back where it is in the frame', () => {
    const center = jsQrPass(1080, 1920, 0);
    assert.deepEqual(boxToFrame({ x: 0, y: 0, w: 480, h: 480 }, center), { x: 180, y: 600, w: 720, h: 720 });
    const full = jsQrPass(1080, 1920, 1);
    assert.deepEqual(boxToFrame({ x: 10, y: 20, w: 100, h: 50 }, full), { x: 20, y: 40, w: 200, h: 100 });
    assert.equal(boxToFrame(null, full), null);
});

test('with camera grain the code is caught close up, far away and off centre', () => {
    const cases = [
        // Обычно: телефон в 30–50 см от экрана.
        { name: 'обычно', module: 8, noise: 6 },
        // Вплотную: код шире центрального квадрата — его берёт проход по всему кадру.
        { name: 'вплотную', module: 22, noise: 6 },
        // Издалека: 3,5 px на модуль в кадре 1080p.
        { name: 'издалека', module: 3.5, noise: 6 },
        // Не по центру видоискателя.
        { name: 'не по центру', module: 9, noise: 6, dx: 250, dy: -330 },
        // Тёмное помещение.
        { name: 'зерно 8', module: 6, noise: 8 },
    ];
    for (const item of cases) {
        const frame = cameraFrame(item);
        const hit = scanLikeTheView(frame);
        assert.ok(hit, `${item.name}: код не найден за два прохода`);
        assert.equal(hit.data, PAYLOAD, item.name);
        // Рамка видоискателя сядет на код: середина найденного — там, где код в кадре.
        const midX = hit.box.x + hit.box.w / 2;
        const midY = hit.box.y + hit.box.h / 2;
        const tolerance = frame.side * 0.15;
        assert.ok(Math.abs(midX - frame.center.x) < tolerance, `${item.name}: x ${midX} против ${frame.center.x}`);
        assert.ok(Math.abs(midY - frame.center.y) < tolerance, `${item.name}: y ${midY} против ${frame.center.y}`);
    }
});

test('the scanner feeds jsQR the passes, not the whole 1080p frame', () => {
    const start = view.split('const startScanner = useCallback')[1].split('const toggleTorch')[0];
    assert.match(start, /jsQrPass\(frameW, frameH, passTick\)/);
    assert.ok(start.includes('ctx.drawImage(video, pass.sx, pass.sy, pass.sw, pass.sh, 0, 0, pass.dw, pass.dh);'));
    assert.ok(start.includes('ctx.getImageData(0, 0, pass.dw, pass.dh)'));
    assert.ok(start.includes('boxToFrame(boxOfJsQr(code), pass)'), 'рамка садилась бы мимо кода');
    assert.ok(!start.includes('canvas.width = video.videoWidth'), 'снова разбор полного кадра');
    // Сглаживание задаётся после смены размера холста: смена его сбрасывает.
    const resize = start.split('canvas.height = size.height;')[1];
    assert.ok(resize && resize.indexOf('ctx.imageSmoothingQuality = JSQR_SMOOTHING;') < resize.indexOf('canvasFor ='));
    assert.equal(JSQR_SMOOTHING, 'medium');
    const interval = Number(view.match(/const SCAN_INTERVAL_MS = (\d+);/)[1]);
    assert.ok(interval <= 150, `тик ${interval} мс: проходы дешёвые, редкий тик снова даст «не сразу»`);
});
