/*
 * Наклейка ОС: штрихкод и подписи — без сторонних библиотек, как и чтение (barcodeScan.js).
 *
 * Владелец 18.12.2026: раздел «сразу генерировал и штрих код, который можно скачать, распечатать». Код
 * выдаёт сервер (GET /assets/next-number, POST /assets/<id>/barcode generate), здесь — сама наклейка.
 *
 * Наклейка — как те, что бухгалтерия клеила до портала (из 1С): сверху инвентарный номер и название, ниже
 * штрихкод, под ним цифры. Штрихкод — EAN-13, если код им является (так выдаёт
 * портал: «29…», так печатала 1С: «2000000…»), EAN-8 — для восьми цифр, иначе Code 128 (серийный номер,
 * буквы с цифрами). Кириллицу линейный штрихкод не несёт: для такого кода наклейки нет.
 *
 * Раскладка считается в миллиметрах один раз (labelLayout) и рисуется двумя способами: SVG — предпросмотр
 * и печать (вектор: принтер наклеек сам растрирует его под свои точки), PNG — «Скачать» (модуль кода —
 * целое число пикселей, чтобы полосы на картинке были чёткими; в файл вписано разрешение — Word и
 * просмотрщики открывают наклейку в настоящем размере).
 */
import { C128, C128_STOP, eanCheckOk } from './barcodeScan.js';

/* ── Штрихкод: строка модулей ('1' — штрих, '0' — пробел), без полей тишины ─────────────── */

// Ширины «пробел-штрих-пробел-штрих» цифр набора L. G — те же задом наперёд, R (правая половина EAN) —
// те же ширины, но начиная со штриха. Первая цифра EAN-13 задаёт, какие из шести левых — L, какие — G.
const EAN_L = [[3, 2, 1, 1], [2, 2, 2, 1], [2, 1, 2, 2], [1, 4, 1, 1], [1, 1, 3, 2],
    [1, 2, 3, 1], [1, 1, 1, 4], [1, 3, 1, 2], [1, 2, 1, 3], [3, 1, 1, 2]];
const EAN_PARITY = ['LLLLLL', 'LLGLGG', 'LLGGLG', 'LLGGGL', 'LGLLGG', 'LGGLLG', 'LGGGLG', 'LGLGLG', 'LGLGGL', 'LGGLGL'];

const runs = (widths, darkFirst) => widths
    .map((width, index) => ((index % 2 === 0) === darkFirst ? '1' : '0').repeat(width)).join('');

export const ean13Modules = (code) => {
    const digits = [...String(code)].map(Number);
    let out = '101';
    for (let index = 1; index <= 6; index += 1) {
        const widths = EAN_PARITY[digits[0]][index - 1] === 'L' ? EAN_L[digits[index]] : [...EAN_L[digits[index]]].reverse();
        out += runs(widths, false);
    }
    out += '01010';
    for (let index = 7; index <= 12; index += 1) out += runs(EAN_L[digits[index]], true);
    return `${out}101`;
};

export const ean8Modules = (code) => {
    const digits = [...String(code)].map(Number);
    let out = '101';
    for (let index = 0; index < 4; index += 1) out += runs(EAN_L[digits[index]], false);
    out += '01010';
    for (let index = 4; index < 8; index += 1) out += runs(EAN_L[digits[index]], true);
    return `${out}101`;
};

const START_B = 104;
const START_C = 105;
const TO_B = 100;
const TO_C = 99;
const isDigit = (char) => char >= '0' && char <= '9';
const digitRun = (text, from) => {
    let end = from;
    while (end < text.length && isDigit(text[end])) end += 1;
    return end - from;
};

/* Значения символов Code 128 без контрольного и STOP. Набор B — печатный ASCII, C — пары цифр. Где
   переключаться — по приложению к ISO/IEC 15417 (короче выходит тот же текст): C с начала, если там
   четыре цифры и больше (или весь текст — чётное число цифр); из B в C — на шести цифрах подряд или на
   четырёх в конце; нечётную цифру C не берёт — она уходит в B. */
export const code128Values = (text) => {
    const lead = digitRun(text, 0);
    let set = (lead >= 4 || (lead === text.length && lead >= 2 && lead % 2 === 0)) ? 'C' : 'B';
    const values = [set === 'C' ? START_C : START_B];
    let at = 0;
    while (at < text.length) {
        const run = digitRun(text, at);
        if (set === 'C') {
            if (run >= 2) {
                values.push(Number(text.slice(at, at + 2)));
                at += 2;
            } else {
                values.push(TO_B);
                set = 'B';
            }
            continue;
        }
        if (run >= 4 && (at + run === text.length || run >= 6)) {
            if (run % 2 === 1) {
                values.push(text.charCodeAt(at) - 32);
                at += 1;
            }
            values.push(TO_C);
            set = 'C';
            continue;
        }
        values.push(text.charCodeAt(at) - 32);
        at += 1;
    }
    return values;
};

export const code128Modules = (text) => {
    const values = code128Values(text);
    let sum = values[0];
    for (let index = 1; index < values.length; index += 1) sum += values[index] * index;
    values.push(sum % 103);
    return values.map((value) => runs(C128[value], true)).join('') + runs(C128_STOP, true);
};

const PRINTABLE_ASCII = /^[\x20-\x7e]+$/;

/* Код → штрихкод наклейки: { format, text, modules } или null (кириллица — линейным кодом не напечатать). */
export const barcodeOf = (value) => {
    const text = String(value ?? '').replace(/\s+/g, '');
    if (!text) return null;
    if (/^[0-9]{13}$/.test(text) && eanCheckOk(text)) return { format: 'ean_13', text, modules: ean13Modules(text) };
    if (/^[0-9]{8}$/.test(text) && eanCheckOk(text)) return { format: 'ean_8', text, modules: ean8Modules(text) };
    if (PRINTABLE_ASCII.test(text)) return { format: 'code_128', text, modules: code128Modules(text) };
    return null;
};

/* ── Наклейка: раскладка в миллиметрах ────────────────────────────────────── */

// Рулоны принтеров наклеек, на которых печатают учёт: 58 × 40 — самый ходовой, 43 × 25 и 40 × 30 — мельче.
export const LABEL_SIZES = [
    { value: '58x40', width: 58, height: 40, label: '58 × 40' },
    { value: '43x25', width: 43, height: 25, label: '43 × 25' },
    { value: '40x30', width: 40, height: 30, label: '40 × 30' },
];
export const labelSize = (value) => LABEL_SIZES.find((size) => size.value === value) || LABEL_SIZES[0];

export const LABEL_FONT = 'Arial, "Helvetica Neue", Helvetica, sans-serif';
// Поля тишины по сторонам кода, в модулях: у EAN-13 левое шире — в нём стоит первая цифра.
const QUIET = { ean_13: [11, 7], ean_8: [7, 7], code_128: [10, 10] };
// Модуль крупнее — только пустые поля; мельче MIN_MODULE полосу не держит принтер в 8 точек на мм.
const MAX_MODULE = 0.45;
export const MIN_MODULE = 0.19;
// Ниже штрихи становятся чертой: камера телефона и ручной сканер наводятся на неё с трудом.
const MIN_BARS = 6;
const LINE = 1.18;                // шаг строки — доля кегля
const ASCENT = 0.8;               // от верха строки до базовой линии — доля кегля

const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

/* Ширина строки в мм по средним ширинам знаков Arial — без браузера (тесты); в браузере меряет холст. */
export const estimateWidth = (text, size, bold = false) => {
    let units = 0;
    for (const char of String(text ?? '')) {
        if (char === ' ') units += 0.28;
        else if (isDigit(char)) units += 0.556;
        else if ('il.,:;\'|!()[]'.includes(char)) units += 0.28;
        else if (/[A-ZА-ЯЁ]/.test(char)) units += 0.68;
        else units += 0.56;
    }
    return units * size * (bold ? 1.06 : 1);
};

const ELLIPSIS = '…';

/* Текст в строки не шире width: по словам, слово длиннее строки — по знакам; не влезшее в limit строк —
   многоточием в конце последней. fits(text) — помещается ли строка. */
export const wrapText = (text, fits, limit) => {
    if (limit < 1) return [];
    const words = String(text ?? '').split(/\s+/).filter(Boolean);
    const lines = [];
    let current = '';
    words.forEach((word) => {
        const joined = current ? `${current} ${word}` : word;
        if (fits(joined)) {
            current = joined;
            return;
        }
        if (current) lines.push(current);
        current = '';
        if (fits(word)) {
            current = word;
            return;
        }
        for (const char of word) {
            if (current && !fits(current + char)) {
                lines.push(current);
                current = '';
            }
            current += char;
        }
    });
    if (current) lines.push(current);
    if (lines.length <= limit) return lines;
    const kept = lines.slice(0, limit);
    let last = kept[limit - 1];
    while (last && !fits(last + ELLIPSIS)) last = last.slice(0, -1).trimEnd();
    kept[limit - 1] = last + ELLIPSIS;
    return kept;
};

/*
 * Раскладка наклейки, всё в мм: { width, height, format, text, module, ok, bars: [{x, y, w, h}],
 * texts: [{x, y, size, bold, anchor, text}] } — y у текста — базовая линия. ok — код помещается и
 * читается (модуль не тоньше MIN_MODULE). measure(text, size, bold) — ширина строки в мм; dotsPerMm —
 * растр картинки: модуль и левый край кода встают на целые пиксели.
 */
export const labelLayout = ({
    code, inventoryNumber = '', name = '', size = LABEL_SIZES[0], measure = estimateWidth, dotsPerMm = 0,
}) => {
    const { width, height } = size;
    const empty = { width, height, format: null, text: '', module: 0, ok: false, bars: [], texts: [] };
    const barcode = barcodeOf(code);
    if (!barcode) return empty;
    const pad = height >= 35 ? 2 : 1.5;
    const inner = width - pad * 2;
    const snap = (mm) => (dotsPerMm ? Math.round(mm * dotsPerMm) / dotsPerMm : mm);

    // Модуль — во всю ширину наклейки, но не крупнее MAX_MODULE; код — посередине. Годен ли он, решает
    // этот модуль — и для предпросмотра, и для картинки, чтобы они не расходились.
    const [quietLeft, quietRight] = QUIET[barcode.format];
    const total = barcode.modules.length + quietLeft + quietRight;
    const ideal = Math.min(MAX_MODULE, inner / total);
    let module = ideal;
    if (dotsPerMm) {
        // На картинке — целое число пикселей: ближайшее, если код с полями тишины встаёт хотя бы с половиной
        // отступа по краям, иначе меньшее.
        const rounded = Math.max(1, Math.round(ideal * dotsPerMm));
        module = (rounded * total <= (inner + pad) * dotsPerMm ? rounded : Math.max(1, Math.floor(ideal * dotsPerMm))) / dotsPerMm;
    }
    const left = snap(pad + (inner - total * module) / 2 + quietLeft * module);
    const codeWidth = barcode.modules.length * module;
    const digitSize = clamp(module * 7, 1.8, 2.9);
    const isEan = barcode.format !== 'code_128';
    // Под штрихами — цифры. У EAN крайние и средние (охранные) штрихи уходят вниз, к середине цифр.
    const digitsBand = digitSize * (isEan ? 1.02 : 1.2);
    const guardDrop = digitSize * 0.5;

    // Сверху — инвентарный номер (жирным) и название: сколько строк названия влезет, решает высота кода.
    const nameSize = clamp(height * 0.066, 1.9, 2.7);
    const numberSize = nameSize * 1.2;
    const fitsLine = (font, bold) => (text) => measure(text, font, bold) <= inner;
    const number = wrapText(String(inventoryNumber ?? '').trim(), fitsLine(numberSize, true), 1)[0] || '';
    const bottom = height - pad;
    const barsFor = (lines) => {
        const textHeight = (number ? numberSize * LINE : 0) + lines.length * nameSize * LINE;
        return { top: pad + textHeight + (textHeight ? 0.9 : 0), textHeight };
    };
    let nameLines = wrapText(String(name ?? '').trim(), fitsLine(nameSize, false), height >= 38 ? 3 : (height >= 28 ? 2 : 1));
    while (nameLines.length && bottom - digitsBand - barsFor(nameLines).top < MIN_BARS) {
        nameLines = wrapText(String(name ?? '').trim(), fitsLine(nameSize, false), nameLines.length - 1);
    }

    const texts = [];
    let y = pad;
    if (number) {
        texts.push({ x: width / 2, y: y + numberSize * ASCENT, size: numberSize, bold: true, anchor: 'middle', text: number });
        y += numberSize * LINE;
    }
    nameLines.forEach((line) => {
        texts.push({ x: width / 2, y: y + nameSize * ASCENT, size: nameSize, bold: false, anchor: 'middle', text: line });
        y += nameSize * LINE;
    });

    const barsTop = snap(barsFor(nameLines).top);
    const barsHeight = snap(bottom - digitsBand - barsTop);
    const guards = barcode.format === 'ean_13' ? [[0, 3], [45, 50], [92, 95]]
        : (barcode.format === 'ean_8' ? [[0, 3], [31, 36], [64, 67]] : []);
    const inGuard = (from) => guards.some(([start, end]) => from >= start && from < end);
    const bars = [];
    const { modules } = barcode;
    for (let at = 0; at < modules.length;) {
        if (modules[at] !== '1') {
            at += 1;
            continue;
        }
        let end = at;
        while (end < modules.length && modules[end] === '1') end += 1;
        bars.push({ x: left + at * module, y: barsTop, w: (end - at) * module, h: barsHeight + (inGuard(at) ? guardDrop : 0) });
        at = end;
    }

    // Цифры под кодом: у EAN — по группам между охранными штрихами, первая цифра EAN-13 — слева от кода.
    const digitsY = barsTop + barsHeight + digitSize * 0.92;
    const digit = (text, center, anchor = 'middle') => texts.push({ x: center, y: digitsY, size: digitSize, bold: false, anchor, text });
    const { text } = barcode;
    if (barcode.format === 'ean_13') {
        digit(text[0], left - module * 1.4, 'end');
        for (let index = 0; index < 6; index += 1) digit(text[1 + index], left + (3 + 7 * index + 3.5) * module);
        for (let index = 0; index < 6; index += 1) digit(text[7 + index], left + (50 + 7 * index + 3.5) * module);
    } else if (barcode.format === 'ean_8') {
        for (let index = 0; index < 4; index += 1) digit(text[index], left + (3 + 7 * index + 3.5) * module);
        for (let index = 0; index < 4; index += 1) digit(text[4 + index], left + (36 + 7 * index + 3.5) * module);
    } else {
        const shown = wrapText(text, (line) => measure(line, digitSize, false) <= Math.max(codeWidth, inner * 0.9), 1)[0] || '';
        texts.push({ x: left + codeWidth / 2, y: barsTop + barsHeight + digitSize * 1.02, size: digitSize, bold: false, anchor: 'middle', text: shown });
    }

    return {
        width, height, format: barcode.format, text, module, bars, texts,
        ok: ideal >= MIN_MODULE && barsHeight >= MIN_BARS * 0.66,
    };
};

/* ── Отрисовка ─────────────────────────────────────────────────────────────── */

const num = (value) => String(Math.round(value * 1000) / 1000);
const escapeXml = (text) => String(text).replace(/[&<>"']/g, (char) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;' }[char]));

/* Рамка наклейки на листе: по ней режут. Внутри наклейки, по самому краю — до штрихов от неё остаются
   поля наклейки и тихая зона кода, сканер её не видит. */
export const FRAME_WIDTH = 0.3;

/* SVG наклейки в настоящем размере (width/height в мм, координаты — мм); frame — с чёрной рамкой. */
export const labelSvg = (layout, { frame = false } = {}) => {
    const border = frame
        ? `<rect x="${num(FRAME_WIDTH / 2)}" y="${num(FRAME_WIDTH / 2)}" width="${num(layout.width - FRAME_WIDTH)}" `
            + `height="${num(layout.height - FRAME_WIDTH)}" fill="none" stroke="#000" stroke-width="${num(FRAME_WIDTH)}"/>`
        : '';
    const bars = layout.bars
        .map((bar) => `<rect x="${num(bar.x)}" y="${num(bar.y)}" width="${num(bar.w)}" height="${num(bar.h)}"/>`).join('');
    const texts = layout.texts.map((item) => `<text x="${num(item.x)}" y="${num(item.y)}" font-size="${num(item.size)}"`
        + `${item.bold ? ' font-weight="700"' : ''} text-anchor="${item.anchor}">${escapeXml(item.text)}</text>`).join('');
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${num(layout.width)}mm" height="${num(layout.height)}mm" `
        + `viewBox="0 0 ${num(layout.width)} ${num(layout.height)}">`
        + `<rect width="${num(layout.width)}" height="${num(layout.height)}" fill="#fff"/>`
        + `<g fill="#000" shape-rendering="crispEdges">${bars}</g>`
        + `<g fill="#000" font-family='${LABEL_FONT}'>${texts}</g>${border}</svg>`;
};

/* Страница печати: лист ровно в размер наклейки, без полей — принтер наклеек кладёт её на свою этикетку. */
export const labelPrintHtml = (layout) => {
    const width = `${num(layout.width)}mm`;
    const height = `${num(layout.height)}mm`;
    return '<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">'
        + `<title>${escapeXml(`Наклейка ${layout.text || ''}`.trim())}</title><style>`
        + `@page{size:${width} ${height};margin:0}`
        + `html,body{margin:0;padding:0;background:#fff;width:${width};height:${height};overflow:hidden}`
        + `svg{display:block;width:${width};height:${height}}`
        + `</style></head><body>${labelSvg(layout)}</body></html>`;
};

/* ── Лист наклеек (A4) ─────────────────────────────────────────────────────── */

/* Наклейки сотрудника на обычном листе (владелец 18.12.2026: «распечатать на одном листе штрихкоды с черными
   рамками… начинаться сверху слева и так чтобы не выходил за рамки принта принтера»): сеткой по строкам слева
   направо от левого верхнего угла, каждая в рамке, с полями листа 10 мм — непечатаемый край офисных принтеров
   3–6 мм, поле его покрывает. Не влезло на лист — следующий лист, тем же порядком. */
export const SHEET_PAPER = { width: 210, height: 297, label: 'A4' };
export const SHEET_MARGIN = 10;

export const sheetGrid = (size, { paper = SHEET_PAPER, margin = SHEET_MARGIN } = {}) => {
    const cols = Math.max(1, Math.floor((paper.width - margin * 2 + 1e-9) / size.width));
    const rows = Math.max(1, Math.floor((paper.height - margin * 2 + 1e-9) / size.height));
    return { cols, rows, perPage: cols * rows, width: size.width, height: size.height, paper, margin };
};

export const sheetPages = (items, grid) => {
    const pages = [];
    for (let start = 0; start < items.length; start += grid.perPage) pages.push(items.slice(start, start + grid.perPage));
    return pages;
};

/* Где наклейка с этим номером на своём листе — в мм от верхнего левого угла поля. */
export const sheetCell = (index, grid) => ({
    x: (index % grid.cols) * grid.width,
    y: Math.floor(index / grid.cols) * grid.height,
});

/* Страница печати листов: @page — A4 с полями, на каждом листе — сетка наклеек в рамках. Все наклейки одного
   размера (размер — у первой). */
export const labelSheetHtml = (layouts, { title = 'Наклейки', paper = SHEET_PAPER, margin = SHEET_MARGIN } = {}) => {
    const first = layouts[0] || LABEL_SIZES[0];
    const grid = sheetGrid({ width: first.width, height: first.height }, { paper, margin });
    const pages = sheetPages(layouts, grid);
    const body = pages.map((page, pageIndex) => {
        const cells = page.map((layout, index) => {
            const { x, y } = sheetCell(index, grid);
            return `<div class="cell" style="left:${num(x)}mm;top:${num(y)}mm">${labelSvg(layout, { frame: true })}</div>`;
        }).join('');
        return `<section class="sheet${pageIndex === pages.length - 1 ? ' last' : ''}">${cells}</section>`;
    }).join('');
    return '<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">'
        + `<title>${escapeXml(title)}</title><style>`
        + `@page{size:${num(paper.width)}mm ${num(paper.height)}mm;margin:${num(margin)}mm}`
        + 'html,body{margin:0;padding:0;background:#fff}'
        + `.sheet{position:relative;width:${num(grid.cols * grid.width)}mm;height:${num(grid.rows * grid.height)}mm;`
        + 'overflow:hidden;break-after:page;page-break-after:always}'
        + '.sheet.last{break-after:auto;page-break-after:auto}'
        + `.cell{position:absolute;width:${num(grid.width)}mm;height:${num(grid.height)}mm}`
        + `.cell svg{display:block;width:${num(grid.width)}mm;height:${num(grid.height)}mm}`
        + `</style></head><body>${body}</body></html>`;
};

/* Ширина строки в мм — холстом браузера тем же шрифтом, что у наклейки; без браузера — по средним. */
let measureContext = null;
const MEASURE_PX = 100;
export const browserMeasure = () => {
    if (typeof document === 'undefined') return estimateWidth;
    if (!measureContext) measureContext = document.createElement('canvas').getContext('2d');
    if (!measureContext) return estimateWidth;
    return (text, size, bold = false) => {
        measureContext.font = `${bold ? '700 ' : ''}${MEASURE_PX}px ${LABEL_FONT}`;
        return (measureContext.measureText(String(text ?? '')).width / MEASURE_PX) * size;
    };
};

/* ── PNG с разрешением ─────────────────────────────────────────────────────── */

const CRC_TABLE = (() => {
    const table = new Uint32Array(256);
    for (let n = 0; n < 256; n += 1) {
        let c = n;
        for (let k = 0; k < 8; k += 1) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
        table[n] = c >>> 0;
    }
    return table;
})();
export const crc32 = (bytes) => {
    let c = 0xFFFFFFFF;
    for (let index = 0; index < bytes.length; index += 1) c = CRC_TABLE[(c ^ bytes[index]) & 0xFF] ^ (c >>> 8);
    return (c ^ 0xFFFFFFFF) >>> 0;
};

const PNG_SIGNATURE = [137, 80, 78, 71, 13, 10, 26, 10];
const IHDR_END = 8 + 25;          // подпись + чанк IHDR (длина, тип, 13 байт, CRC)

/* PNG холста разрешения не несёт — Word вставил бы наклейку «по 96 точек на дюйм», то есть впятеро
   крупнее. Чанк pHYs сразу за IHDR говорит, сколько точек на метр: картинка открывается в настоящем
   размере. Уже есть pHYs или это не PNG — байты как были. */
export const withDpi = (png, dpi) => {
    const bytes = png instanceof Uint8Array ? png : new Uint8Array(png);
    if (bytes.length < IHDR_END || PNG_SIGNATURE.some((value, index) => bytes[index] !== value)) return bytes;
    const type = (at) => String.fromCharCode(bytes[at + 4], bytes[at + 5], bytes[at + 6], bytes[at + 7]);
    if (type(8) !== 'IHDR') return bytes;
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    for (let at = 8; at + 8 <= bytes.length;) {
        const kind = type(at);
        if (kind === 'pHYs') return bytes;
        if (kind === 'IDAT' || kind === 'IEND') break;
        at += 12 + view.getUint32(at);
    }
    const perMetre = Math.round(dpi / 0.0254);
    const chunk = new Uint8Array(21);
    const out = new DataView(chunk.buffer);
    out.setUint32(0, 9);
    chunk.set([0x70, 0x48, 0x59, 0x73], 4);           // «pHYs»
    out.setUint32(8, perMetre);
    out.setUint32(12, perMetre);
    chunk[16] = 1;                                       // единица — метр
    out.setUint32(17, crc32(chunk.subarray(4, 17)));
    const result = new Uint8Array(bytes.length + chunk.length);
    result.set(bytes.subarray(0, IHDR_END), 0);
    result.set(chunk, IHDR_END);
    result.set(bytes.subarray(IHDR_END), IHDR_END + chunk.length);
    return result;
};

export const LABEL_DPI = 600;
const ALIGN = { start: 'left', middle: 'center', end: 'right' };

/* Наклейка картинкой PNG (для «Скачать»): 600 точек на дюйм, модуль кода — целое число пикселей. */
export const labelPng = async (input, { dpi = LABEL_DPI } = {}) => {
    const dotsPerMm = dpi / 25.4;
    const layout = labelLayout({ ...input, measure: browserMeasure(), dotsPerMm });
    if (!layout.ok) throw new Error('Этот код на наклейку такого размера не помещается');
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(layout.width * dotsPerMm);
    canvas.height = Math.round(layout.height * dotsPerMm);
    const context = canvas.getContext('2d');
    context.fillStyle = '#fff';
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.fillStyle = '#000';
    layout.bars.forEach((bar) => {
        const x0 = Math.round(bar.x * dotsPerMm);
        const y0 = Math.round(bar.y * dotsPerMm);
        context.fillRect(x0, y0, Math.round((bar.x + bar.w) * dotsPerMm) - x0, Math.round((bar.y + bar.h) * dotsPerMm) - y0);
    });
    context.textBaseline = 'alphabetic';
    layout.texts.forEach((item) => {
        context.font = `${item.bold ? '700 ' : ''}${item.size * dotsPerMm}px ${LABEL_FONT}`;
        context.textAlign = ALIGN[item.anchor] || 'left';
        context.fillText(item.text, item.x * dotsPerMm, item.y * dotsPerMm);
    });
    const blob = await new Promise((resolve, reject) => {
        canvas.toBlob((made) => (made ? resolve(made) : reject(new Error('Картинка наклейки не собралась'))), 'image/png');
    });
    return new Blob([withDpi(new Uint8Array(await blob.arrayBuffer()), dpi)], { type: 'image/png' });
};

/* Имя файла: «Наклейка ОС-000124.png» — по инвентарному номеру, без него — по коду. */
export const labelFileName = ({ code, inventoryNumber }) => {
    const base = String(inventoryNumber || '').trim() || String(code || '').trim() || 'ОС';
    return `Наклейка ${base.replace(/[\\/:*?"<>|]+/g, '-').slice(0, 80)}.png`;
};

/* ── Печать ────────────────────────────────────────────────────────────────── */

const PRINT_FRAME_ID = 'otp-label-print-frame';

/* Печать — через скрытый фрейм в этом же окне: системное окно печати открывается над порталом, новой
   вкладки нет (как и у скачивания, src/utils/fileDownload.js). Фрейм один на страницу: Safari держит
   окно печати, не останавливая скрипт, и убранный сразу фрейм напечатал бы пустой лист. */
export const printDocument = (html) => new Promise((resolve, reject) => {
    if (typeof document === 'undefined') {
        reject(new Error('Печать доступна только в браузере'));
        return;
    }
    let frame = document.getElementById(PRINT_FRAME_ID);
    if (!frame) {
        frame = document.createElement('iframe');
        frame.id = PRINT_FRAME_ID;
        frame.title = 'Печать наклейки';
        frame.tabIndex = -1;
        frame.setAttribute('aria-hidden', 'true');
        Object.assign(frame.style, {
            position: 'fixed', right: '0', bottom: '0', width: '0', height: '0', border: '0', opacity: '0', pointerEvents: 'none',
        });
        document.body.appendChild(frame);
    }
    frame.onload = () => {
        frame.onload = null;
        const target = frame.contentWindow;
        const go = () => {
            try {
                target.focus();
                target.print();
                resolve(true);
            } catch (error) {
                reject(error);
            }
        };
        // Шрифт — до печати: иначе первая наклейка ушла бы запасным шрифтом.
        const fonts = target?.document?.fonts;
        if (fonts?.ready) fonts.ready.then(go, go);
        else go();
    };
    frame.srcdoc = html;
});

export const printLabel = (layout) => printDocument(labelPrintHtml(layout));
export const printLabelSheet = (layouts, options) => printDocument(labelSheetHtml(layouts, options));

/* ── Что помнит браузер ───────────────────────────────────────────────────── */

const SIZE_KEY = 'fa_label_size';
const PRINTED_KEY = 'fa_printed_barcode';
const storage = () => {
    try {
        return typeof window !== 'undefined' ? window.localStorage : null;
    } catch {
        return null;
    }
};

/* Размер наклейки — один раз под свой рулон: дальше предлагается он же. */
export const savedLabelSize = () => labelSize(storage()?.getItem(SIZE_KEY)).value;
export const saveLabelSize = (value) => {
    try {
        storage()?.setItem(SIZE_KEY, labelSize(value).value);
    } catch { /* приватный режим — просто не запомним */ }
};

/* Код, наклейку с которым напечатали (или скачали) из формы приёма, а форму не сохранили: следующая форма
   попросит его у сервера снова (?barcode=), и наклейка, уже приклеенная к ОС, останется верной. */
export const printedBarcode = () => storage()?.getItem(PRINTED_KEY) || '';
export const rememberPrinted = (code) => {
    try {
        if (code) storage()?.setItem(PRINTED_KEY, String(code));
    } catch { /* приватный режим */ }
};
export const forgetPrinted = () => {
    try {
        storage()?.removeItem(PRINTED_KEY);
    } catch { /* приватный режим */ }
};
