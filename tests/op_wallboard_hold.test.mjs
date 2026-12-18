import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';

// Модуль табло импортирует соседей без расширения (так их находит Vite) — собираем esbuild'ом.
const cache = join(process.cwd(), 'node_modules/.cache/otp-tests');
mkdirSync(cache, { recursive: true });
const output = join(cache, 'op-wallboard-hold.mjs');
await build({
    stdin: {
        contents: `export { OP_STATUS_STYLE, opStatusChip } from './src/components/monitoring/opWallboardShared.js';
export { TEZ_STATUS_STYLE } from './src/components/monitoring/tezWallboardShared.js';`,
        resolveDir: process.cwd(), loader: 'js', sourcefile: 'hold-entry.js',
    },
    bundle: true, format: 'esm', platform: 'node', outfile: output, logLevel: 'silent',
});
const { OP_STATUS_STYLE, TEZ_STATUS_STYLE, opStatusChip } = await import(pathToFileURL(output));

/* «На удержании» на табло ОП и СЗоВ (повторная проверка СЗоВ 18.12.2026: «не видно, что звонок на удержании»).
 * Сервер кладёт удержание и в статус строки, и поверх разговора станции (row.live). */

test('удержание поверх разговора станции — свой чип, не «В разговоре»', () => {
    const chip = opStatusChip({ status_key: 'hold', live: { status_key: 'hold', status_label: 'На удержании' } });
    assert.equal(chip.label, 'На удержании');
    assert.equal(chip.className, OP_STATUS_STYLE.hold.chip);
    assert.notEqual(chip.className, OP_STATUS_STYLE.talking.chip);
});

test('коннектор молчит — удержание из статуса строки', () => {
    const chip = opStatusChip({ status_key: 'hold', status_label: 'На удержании', live: null });
    assert.equal(chip.label, 'На удержании');
    assert.equal(chip.className, OP_STATUS_STYLE.hold.chip);
    assert.equal(chip.muted, false);
});

test('каталог статусов общий с Тез — у ключа есть оформление и там', () => {
    assert.equal(TEZ_STATUS_STYLE.hold.chip, OP_STATUS_STYLE.hold.chip);
});
