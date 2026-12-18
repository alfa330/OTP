/*
 * Наклейка ОС (src/components/fixed_assets/barcodeLabel.js): штрихкод, раскладка, картинка и печать.
 * Кодировщик сверяется с независимым эталоном (битовые таблицы EAN из стандарта, а не ширины, как в
 * модуле) и со своим же чтением (barcodeScan.js): что напечатано, то сканер «Основных средств» и прочитает.
 *
 *     node --test tests/fixed_assets_label.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { deflateSync } from 'node:zlib';
import { decodeRuns, runsFromSamples, scanGray } from '../src/components/fixed_assets/barcodeScan.js';
import {
    FRAME_WIDTH, LABEL_SIZES, MIN_MODULE, SHEET_MARGIN, SHEET_PAPER, barcodeOf, code128Modules, code128Values, crc32,
    ean13Modules, ean8Modules, estimateWidth, labelFileName, labelLayout, labelPrintHtml, labelSheetHtml, labelSize, labelSvg,
    sheetCell, sheetGrid, sheetPages, withDpi, wrapText,
} from '../src/components/fixed_assets/barcodeLabel.js';

/* ── Эталон EAN: семибитные коды цифр из стандарта ─────────────────────────── */
const L = ['0001101', '0011001', '0010011', '0111101', '0100011', '0110001', '0101111', '0111011', '0110111', '0001011'];
const G = ['0100111', '0110011', '0011011', '0100001', '0011101', '0111001', '0000101', '0010001', '0001001', '0010111'];
const R = ['1110010', '1100110', '1101100', '1000010', '1011100', '1001110', '1010000', '1000100', '1001000', '1110100'];
const PARITY = ['LLLLLL', 'LLGLGG', 'LLGGLG', 'LLGGGL', 'LGLLGG', 'LGGLLG', 'LGGGLG', 'LGLGLG', 'LGLGGL', 'LGGLGL'];
const referenceEan13 = (code) => {
    const d = [...code].map(Number);
    let out = '101';
    for (let i = 1; i <= 6; i += 1) out += (PARITY[d[0]][i - 1] === 'L' ? L : G)[d[i]];
    out += '01010';
    for (let i = 7; i <= 12; i += 1) out += R[d[i]];
    return `${out}101`;
};
const referenceEan8 = (code) => {
    const d = [...code].map(Number);
    return `101${d.slice(0, 4).map((x) => L[x]).join('')}01010${d.slice(4).map((x) => R[x]).join('')}101`;
};
const check = (body) => {
    let sum = 0;
    [...body].reverse().forEach((digit, index) => { sum += Number(digit) * (index % 2 === 0 ? 3 : 1); });
    return String((10 - (sum % 10)) % 10);
};
const withCheck = (body) => body + check(body);

// Наклейки бухгалтерии до портала, общеизвестный EAN-13 и коды из ряда портала.
const EAN13_CODES = ['2000000039275', '2000000056784', '4006381333931', '4601234567893',
    withCheck('290000000001'), withCheck('290000000042'), withCheck('299999999999'), withCheck('012345678905'.slice(0, 12))];

/* Модули → строка яркости (модуль — px точек, поля по 15 модулей) → ширины → своё чтение. */
const readLine = (modules, px = 3) => {
    const full = '0'.repeat(15) + modules + '0'.repeat(15);
    const samples = [];
    for (const bit of full) for (let k = 0; k < px; k += 1) samples.push(bit === '1' ? 30 : 225);
    return decodeRuns(runsFromSamples(samples));
};

/* Раскладка → серый снимок наклейки (только штрихи) → scanGray, как кадр камеры. */
const rasterize = (layout, dotsPerMm = 10) => {
    const width = Math.round(layout.width * dotsPerMm);
    const height = Math.round(layout.height * dotsPerMm);
    const gray = new Uint8Array(width * height).fill(235);
    layout.bars.forEach((bar) => {
        const x0 = Math.round(bar.x * dotsPerMm);
        const x1 = Math.round((bar.x + bar.w) * dotsPerMm);
        const y0 = Math.round(bar.y * dotsPerMm);
        const y1 = Math.round((bar.y + bar.h) * dotsPerMm);
        for (let y = y0; y < y1; y += 1) for (let x = x0; x < x1; x += 1) gray[y * width + x] = 25;
    });
    return { gray, width, height };
};

test('EAN-13 и EAN-8 совпадают с эталоном стандарта', () => {
    EAN13_CODES.forEach((code) => {
        assert.equal(ean13Modules(code), referenceEan13(code), code);
        assert.equal(ean13Modules(code).length, 95);
    });
    ['12345670', withCheck('9638507'), withCheck('4602000')].forEach((code) => {
        assert.equal(ean8Modules(code), referenceEan8(code), code);
        assert.equal(ean8Modules(code).length, 67);
    });
});

test('что напечатано, то и читается: EAN-13, EAN-8 и Code 128 через своё чтение', () => {
    EAN13_CODES.forEach((code) => assert.deepEqual(readLine(barcodeOf(code).modules), { format: 'ean_13', text: code }, code));
    assert.deepEqual(readLine(barcodeOf('12345670').modules), { format: 'ean_8', text: '12345670' });
    ['K2201N0012345', 'SN5CG1234X', 'Book14-A7XZ', '1234567890', '12345', 'A1234567B', 'ab/12_x.Q', '2000000039274', '7']
        .forEach((text) => assert.deepEqual(readLine(code128Modules(text), 4), { format: 'code_128', text }, text));
});

test('Code 128: пары цифр — набором C, нечётная цифра — в B, переключения по правилам стандарта', () => {
    assert.deepEqual(code128Values('K2201N0012345'), [104, 43, 18, 18, 16, 17, 46, 16, 99, 1, 23, 45]);
    assert.deepEqual(code128Values('1234567890'), [105, 12, 34, 56, 78, 90]);
    assert.deepEqual(code128Values('12345'), [105, 12, 34, 100, 21]);
    assert.deepEqual(code128Values('12'), [105, 12]);
    assert.deepEqual(code128Values('AB'), [104, 33, 34]);
    assert.deepEqual(code128Values('A1234567B'), [104, 33, 17, 99, 23, 45, 67, 100, 34]);
    assert.deepEqual(code128Values('AB1234'), [104, 33, 34, 99, 12, 34]);          // четыре цифры в конце — уже C
    assert.deepEqual(code128Values('AB1234C'), [104, 33, 34, 17, 18, 19, 20, 35]);  // четыре в середине — ещё B
    // Каждый символ — 11 модулей, STOP — 13: длина строки модулей сходится с числом символов (+ контрольный).
    ['K2201N0012345', '1234567890', 'AB'].forEach((text) => {
        assert.equal(code128Modules(text).length, (code128Values(text).length + 1) * 11 + 13, text);
    });
});

test('какой штрихкод у кода: EAN по контрольной цифре, иначе Code 128; кириллицу не напечатать', () => {
    assert.equal(barcodeOf('2000000039275').format, 'ean_13');
    assert.equal(barcodeOf(' 2900000000018 ').text, '2900000000018');
    assert.equal(barcodeOf('12345670').format, 'ean_8');
    assert.equal(barcodeOf('2000000039274').format, 'code_128');      // контрольная не сошлась — это не EAN
    assert.equal(barcodeOf('K2201N0012345').format, 'code_128');
    assert.equal(barcodeOf('ЕК0000456'), null);
    assert.equal(barcodeOf(''), null);
    assert.equal(barcodeOf(null), null);
});

test('раскладка: код целиком на наклейке, модуль не тоньше печатного, текст над кодом, цифры под ним', () => {
    const name = 'Ноутбук Lenovo ThinkPad E14 Gen 5 14" IPS i5-1335U/16GB/512GB SSD/Win11 Pro/серый, сумка и мышь в комплекте';
    for (const size of LABEL_SIZES) {
        for (const code of [withCheck('290000000001'), 'K2201N0012345']) {
            const layout = labelLayout({ code, inventoryNumber: 'ЕК0000456', name, size });
            const pad = size.height >= 35 ? 2 : 1.5;
            const inner = size.width - pad * 2;
            const where = `${size.value} ${code}`;
            assert.equal(layout.ok, true, where);
            assert.ok(layout.module >= MIN_MODULE, where);
            const first = layout.bars[0];
            const last = layout.bars[layout.bars.length - 1];
            assert.ok(first.x >= pad - 1e-9 && last.x + last.w <= size.width - pad + 1e-9, where);
            // Поля тишины: у EAN-13 слева 11 модулей (там первая цифра), у Code 128 — по 10.
            const quiet = layout.format === 'ean_13' ? 11 : 10;
            assert.ok(first.x - pad >= quiet * layout.module - 1e-9, where);
            const [number, ...rest] = layout.texts;
            assert.equal(number.text, 'ЕК0000456', where);
            assert.equal(number.bold, true, where);
            const lines = rest.filter((item) => item.y < first.y);
            assert.ok(lines.length >= 1, where);
            assert.ok(lines.length <= (size.height >= 38 ? 3 : (size.height >= 28 ? 2 : 1)), where);
            lines.forEach((line) => assert.ok(estimateWidth(line.text, line.size) <= inner + 1e-9, `${where}: ${line.text}`));
            // Название целиком (на 58 × 40 оно влезает в три строки) — или многоточие в конце последней.
            const shown = lines.map((line) => line.text).join(' ');
            assert.ok(shown === name || lines[lines.length - 1].text.endsWith('…'), where);
            assert.ok(size.value === '58x40' ? shown === name : shown.endsWith('…'), where);
            const longer = labelLayout({ code, inventoryNumber: 'ЕК0000456', name: `${name} ${name}`, size });
            assert.ok(longer.texts.filter((item) => item.y < longer.bars[0].y).pop().text.endsWith('…'), where);
            const digits = rest.filter((item) => item.y > first.y);
            assert.equal(digits.length, layout.format === 'ean_13' ? 13 : 1, where);
            assert.equal(digits.map((item) => item.text).join(''), code, where);
            digits.forEach((item) => assert.ok(item.y <= size.height - pad + 1e-9, where));
            assert.ok(first.h >= 6 * 0.66, where);
        }
    }
});

test('у EAN охранные штрихи длиннее остальных, первая цифра — слева от кода', () => {
    const layout = labelLayout({ code: '2000000039275', size: labelSize('58x40') });
    const heights = layout.bars.map((bar) => Math.round(bar.h * 1000));
    const tall = Math.max(...heights);
    // Охранных штрихов шесть: по два у краёв и два посередине.
    assert.equal(heights.filter((value) => value === tall).length, 6);
    const firstDigit = layout.texts.find((item) => item.anchor === 'end');
    assert.equal(firstDigit.text, '2');
    assert.ok(firstDigit.x < layout.bars[0].x);
});

test('наклейка из раскладки читается сканером раздела — каждого размера', () => {
    for (const size of LABEL_SIZES) {
        for (const code of [withCheck('290000000123'), '2000000039275', 'K2201N0012345']) {
            const layout = labelLayout({ code, inventoryNumber: 'ОС-000124', name: 'Ноутбук Lenovo ThinkPad E14', size });
            const image = rasterize(layout, 10);
            const found = scanGray(image.gray, image.width, image.height, { band: [0.45, 0.85], lines: 15 });
            assert.ok(found, `${size.value} ${code}`);
            assert.equal(found.text, code, size.value);
        }
    }
});

test('картинка: модуль и края штрихов — на целых пикселях растра, код не вылезает за наклейку', () => {
    const dotsPerMm = 600 / 25.4;
    for (const size of LABEL_SIZES) {
        for (const code of [withCheck('290000000777'), 'K2201N0012345']) {
            const where = `${size.value} ${code}`;
            const layout = labelLayout({ code, inventoryNumber: 'ОС-1', size, dotsPerMm });
            const plain = labelLayout({ code, inventoryNumber: 'ОС-1', size });
            const pixels = layout.module * dotsPerMm;
            assert.ok(Math.abs(pixels - Math.round(pixels)) < 1e-6, where);
            assert.ok(pixels >= 4, where);
            layout.bars.forEach((bar) => {
                const left = bar.x * dotsPerMm;
                assert.ok(Math.abs(left - Math.round(left)) < 1e-6, where);
            });
            // Предпросмотр и картинка одного мнения о том, годен ли код; поля — не меньше половины отступа.
            assert.equal(layout.ok, plain.ok, where);
            assert.equal(layout.ok, true, where);
            const pad = size.height >= 35 ? 2 : 1.5;
            const quiet = layout.format === 'ean_13' ? [11, 7] : [10, 10];
            const from = layout.bars[0].x - quiet[0] * layout.module;
            const last = layout.bars[layout.bars.length - 1];
            const to = last.x + last.w + quiet[1] * layout.module;
            assert.ok(from >= pad / 2 - 1e-6 && to <= size.width - pad / 2 + 1e-6, where);
        }
    }
});

test('название переносится по словам, длинное слово — по знакам, лишнее — многоточием', () => {
    const fits = (text) => text.length <= 10;
    assert.deepEqual(wrapText('Ноутбук HP ProBook 15 G9-6F1Y8EA#ABB', fits, 2), ['Ноутбук HP', 'ProBook 1…']);
    assert.deepEqual(wrapText('Ноутбук HP ProBook 15 G9-6F1Y8EA#ABB', fits, 9), ['Ноутбук HP', 'ProBook 15', 'G9-6F1Y8EA', '#ABB']);
    assert.deepEqual(wrapText('  Стол   ', fits, 3), ['Стол']);
    assert.deepEqual(wrapText('', fits, 3), []);
    assert.deepEqual(wrapText('что угодно', fits, 0), []);
    assert.deepEqual(wrapText('ABCDEFGHIJKLMNOPQRSTUVWXYZ', fits, 2), ['ABCDEFGHIJ', 'KLMNOPQRS…']);
});

test('без кода — пустая наклейка, а код, который не помещается, — не «ok»', () => {
    const blank = labelLayout({ code: 'ЕК0000456', size: labelSize('58x40') });
    assert.equal(blank.ok, false);
    assert.deepEqual(blank.bars, []);
    const long = labelLayout({ code: 'X'.repeat(64), size: labelSize('43x25') });
    assert.equal(long.ok, false);
    assert.equal(labelSize('нет такого').value, '58x40');
});

test('SVG и страница печати — в миллиметрах, текст экранирован', () => {
    const layout = labelLayout({ code: '2000000039275', inventoryNumber: 'ЕК0000456', name: 'Стол <b>"дуб"</b> & стул',
        size: labelSize('58x40') });
    const svg = labelSvg(layout);
    assert.ok(svg.startsWith('<svg xmlns="http://www.w3.org/2000/svg" width="58mm" height="40mm" viewBox="0 0 58 40">'));
    assert.equal((svg.match(/<rect /g) || []).length, layout.bars.length + 1);
    assert.ok(!svg.includes('<b>'));
    assert.ok(svg.includes('&lt;b&gt;&quot;дуб&quot;&lt;/b&gt; &amp; стул'));
    const page = labelPrintHtml(layout);
    assert.ok(page.includes('@page{size:58mm 40mm;margin:0}'));
    assert.ok(page.includes(svg));
});

/* Мини-PNG 1×1: подпись, IHDR, IDAT, IEND — с настоящими CRC. */
const chunk = (type, data) => {
    const bytes = new Uint8Array(12 + data.length);
    const view = new DataView(bytes.buffer);
    view.setUint32(0, data.length);
    bytes.set([...type].map((char) => char.charCodeAt(0)), 4);
    bytes.set(data, 8);
    view.setUint32(8 + data.length, crc32(bytes.subarray(4, 8 + data.length)));
    return bytes;
};
const tinyPng = () => {
    const ihdr = new Uint8Array(13);
    new DataView(ihdr.buffer).setUint32(0, 1);
    new DataView(ihdr.buffer).setUint32(4, 1);
    ihdr.set([8, 0, 0, 0, 0], 8);
    const parts = [new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ihdr),
        chunk('IDAT', new Uint8Array(deflateSync(Buffer.from([0, 255])))), chunk('IEND', new Uint8Array(0))];
    const out = new Uint8Array(parts.reduce((sum, part) => sum + part.length, 0));
    let at = 0;
    parts.forEach((part) => { out.set(part, at); at += part.length; });
    return out;
};
const chunks = (png) => {
    const view = new DataView(png.buffer, png.byteOffset, png.byteLength);
    const list = [];
    for (let at = 8; at < png.length;) {
        const length = view.getUint32(at);
        const type = String.fromCharCode(...png.subarray(at + 4, at + 8));
        const data = png.subarray(at + 8, at + 8 + length);
        const crcOk = view.getUint32(at + 8 + length) === crc32(png.subarray(at + 4, at + 8 + length));
        list.push({ type, data, crcOk });
        at += 12 + length;
    }
    return list;
};

test('в картинку вписано разрешение: pHYs сразу за IHDR, 600 точек на дюйм, CRC верный', () => {
    assert.equal(crc32(new TextEncoder().encode('IEND')), 0xAE426082);
    const png = withDpi(tinyPng(), 600);
    const list = chunks(png);
    assert.deepEqual(list.map((item) => item.type), ['IHDR', 'pHYs', 'IDAT', 'IEND']);
    assert.ok(list.every((item) => item.crcOk));
    const phys = new DataView(list[1].data.buffer, list[1].data.byteOffset, 9);
    assert.equal(phys.getUint32(0), 23622);
    assert.equal(phys.getUint32(4), 23622);
    assert.equal(phys.getUint8(8), 1);
    // Второй раз не дописывается, чужие байты не трогаются.
    assert.equal(withDpi(png, 300).length, png.length);
    const notPng = new Uint8Array([1, 2, 3]);
    assert.deepEqual(withDpi(notPng, 600), notPng);
});

test('имя файла — по инвентарному номеру, без знаков, которые запрещает Windows', () => {
    assert.equal(labelFileName({ inventoryNumber: 'ЕК/0000456', code: '2000000039275' }), 'Наклейка ЕК-0000456.png');
    assert.equal(labelFileName({ inventoryNumber: ' ', code: '2900000000018' }), 'Наклейка 2900000000018.png');
    assert.equal(labelFileName({}), 'Наклейка ОС.png');
});


/* ── Лист наклеек A4 (вкладка «Сотрудники») ────────────────────────────────── */

test('на листе A4 наклейки встают сеткой внутри полей 10 мм и не выходят за них', () => {
    const expected = { '58x40': [3, 6], '43x25': [4, 11], '40x30': [4, 9] };
    LABEL_SIZES.forEach((size) => {
        const grid = sheetGrid(size);
        assert.deepEqual([grid.cols, grid.rows], expected[size.value], size.value);
        assert.ok(grid.cols * size.width <= SHEET_PAPER.width - SHEET_MARGIN * 2, `${size.value}: по ширине`);
        assert.ok(grid.rows * size.height <= SHEET_PAPER.height - SHEET_MARGIN * 2, `${size.value}: по высоте`);
        assert.equal(grid.perPage, grid.cols * grid.rows);
    });
});

test('наклейки идут от левого верхнего угла по строкам, лишние — на следующий лист', () => {
    const grid = sheetGrid(labelSize('58x40'));
    assert.deepEqual(sheetCell(0, grid), { x: 0, y: 0 });
    assert.deepEqual(sheetCell(1, grid), { x: 58, y: 0 });
    assert.deepEqual(sheetCell(2, grid), { x: 116, y: 0 });
    assert.deepEqual(sheetCell(3, grid), { x: 0, y: 40 });
    assert.deepEqual(sheetCell(17, grid), { x: 116, y: 200 });
    const pages = sheetPages([...Array(20).keys()], grid);
    assert.deepEqual(pages.map((page) => page.length), [18, 2]);
    assert.deepEqual(sheetPages([], grid), []);
});

test('у наклейки на листе — чёрная рамка по краю, а до штрихов остаются поля и тихая зона', () => {
    const layout = labelLayout({ code: '2000000039275', inventoryNumber: 'ОС-000777', name: 'Монитор 27", черный', size: labelSize('58x40') });
    assert.ok(layout.ok);
    const plain = labelSvg(layout);
    const framed = labelSvg(layout, { frame: true });
    assert.ok(!plain.includes('stroke='));
    assert.match(framed, /<rect x="0.15" y="0.15" width="57.7" height="39.7" fill="none" stroke="#000" stroke-width="0.3"\/>/);
    const firstBar = Math.min(...layout.bars.map((bar) => bar.x));
    // EAN-13: слева 11 модулей тишины — рамка (FRAME_WIDTH) до них не дотягивается
    assert.ok(firstBar - 11 * layout.module >= FRAME_WIDTH, `первый штрих ${firstBar} мм`);
});

test('страница печати листов: A4 с полями, каждая наклейка на своём месте, листы — разрывом страницы', () => {
    const layouts = [...Array(19).keys()].map((index) => labelLayout({
        code: `29000000${String(index).padStart(4, '0')}`.slice(0, 12) + '0', inventoryNumber: `ОС-${index}`, name: 'Клавиатура', size: labelSize('58x40'),
    })).filter((layout) => layout.ok);
    const html = labelSheetHtml(layouts.length ? layouts : [], { title: 'Наклейки — Иванова А.' });
    assert.match(html, /@page\{size:210mm 297mm;margin:10mm\}/);
    assert.match(html, /<title>Наклейки — Иванова А\.<\/title>/);
    assert.equal((html.match(/<section class="sheet/g) || []).length, Math.ceil(layouts.length / 18));
    assert.equal((html.match(/class="cell"/g) || []).length, layouts.length);
    assert.match(html, /\.sheet\{position:relative;width:174mm;height:240mm;/);
    assert.ok(html.includes('style="left:0mm;top:0mm"') && html.includes('style="left:116mm;top:200mm"'));
    assert.equal((html.match(/stroke="#000"/g) || []).length, layouts.length);
});
