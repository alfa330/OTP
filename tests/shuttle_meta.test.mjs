// Помощники раздела «Шаттл»: склонения, даты, группы выгрузок, имя файла.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    exportCaption, fileNameFromDisposition, fmtShort, fmtStamp, groupByExport, shortDriverId, ticketsLabel,
} from '../src/components/shuttle/shuttleMeta.js';

test('обращения склоняются по числу', () => {
    assert.equal(ticketsLabel(1), '1 обращение');
    assert.equal(ticketsLabel(3), '3 обращения');
    assert.equal(ticketsLabel(11), '11 обращений');
    assert.equal(ticketsLabel(21), '21 обращение');
    assert.equal(ticketsLabel(0), '0 обращений');
});

test('обработанные — группами по выгрузке, догруженная порция продолжает последнюю', () => {
    const row = (id, exportId) => ({
        id, export_id: exportId, exported_at: '2026-12-15T17:17:00', exported_by_name: 'Светлана', export_count: 7,
    });
    const groups = groupByExport([row(1, 3), row(2, 3), row(3, 2), row(4, 2)]);
    assert.deepEqual(groups.map((g) => [g.exportId, g.items.map((i) => i.id)]), [[3, [1, 2]], [2, [3, 4]]]);
    // Вторая порция начинается с той же выгрузки — новой шапки нет.
    const more = groupByExport([row(1, 3), row(2, 3), row(5, 3)]);
    assert.equal(more.length, 1);
    assert.equal(exportCaption(groups[0], new Date(2026, 11, 15, 18, 0)), 'сегодня, 17:17 · Светлана · 7 обращений');
    assert.deepEqual(groupByExport([]), []);
});

test('время — как пришло с сервера, без перевода поясов', () => {
    assert.equal(fmtStamp('2026-12-15T16:40:00'), '15.12.2026, 16:40');
    assert.equal(fmtStamp(null), '');
    const now = new Date(2026, 11, 15, 18, 0);
    assert.equal(fmtShort('2026-12-15T16:40:00', now), 'сегодня, 16:40');
    assert.equal(fmtShort('2026-12-14T09:05:00', now), '14.12, 09:05');
    assert.equal(fmtShort('2025-12-31T23:59:00', now), '31.12.2025, 23:59');
});

test('driver_id в строке сокращается, короткий — как есть', () => {
    assert.equal(shortDriverId('0253f79a86d14b7ab9ac1d5d3017be47'), '0253f7…be47');
    assert.equal(shortDriverId('abc'), 'abc');
    assert.equal(shortDriverId(''), '');
});

test('имя файла из Content-Disposition, иначе запасное', () => {
    const name = 'Шаттл — выгрузка 12 от 15.12.2026 16-40.xlsx';
    assert.equal(fileNameFromDisposition(`attachment; filename*=UTF-8''${encodeURIComponent(name)}`, 'x.xlsx'), name);
    assert.equal(fileNameFromDisposition('attachment; filename="a.xlsx"', 'x.xlsx'), 'a.xlsx');
    assert.equal(fileNameFromDisposition('', 'x.xlsx'), 'x.xlsx');
});
