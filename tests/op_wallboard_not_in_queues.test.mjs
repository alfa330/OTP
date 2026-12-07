import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';

// Модуль табло импортирует соседей без расширения (так их находит Vite) — собираем esbuild'ом.
const cache = join(process.cwd(), 'node_modules/.cache/otp-tests');
mkdirSync(cache, { recursive: true });
const output = join(cache, 'op-wallboard-not-in-queues.mjs');
await build({
    stdin: {
        contents: `export { OP_NOT_IN_QUEUES_HINT, opNotInQueues } from './src/components/monitoring/opWallboardShared.js';`,
        resolveDir: process.cwd(), loader: 'js', sourcefile: 'not-in-queues-entry.js',
    },
    bundle: true, format: 'esm', platform: 'node', outfile: output, logLevel: 'silent',
});
const { OP_NOT_IN_QUEUES_HINT, opNotInQueues } = await import(pathToFileURL(output));

/* «Нет в очередях» на «Табло ОП» (07.12.2026): «Активный» в iCORE, а номера в очередях станции нет.
 * Сервер ставит station_queues: false только тем, кому положено стоять в очередях, при свежем составе. */

test('пометка — только у «Активного», которого нет в очередях', () => {
    assert.equal(opNotInQueues({ station_queues: false, status_key: 'free' }), true);
    assert.equal(opNotInQueues({ station_queues: true, status_key: 'free' }), false);
    assert.equal(opNotInQueues({ station_queues: null, status_key: 'free' }), false, 'не судим — состав неизвестен');
    assert.equal(opNotInQueues({ status_key: 'free' }), false, 'старый сервер поля не шлёт');
});

test('перерыв, «Не в сети» и разговор станции пометку не получают', () => {
    for (const key of ['break', 'offline', 'training', 'tech', 'outgoing', 'unknown']) {
        assert.equal(opNotInQueues({ station_queues: false, status_key: key }), false, key);
    }
    assert.equal(opNotInQueues({ station_queues: false, status_key: 'free', live: { status_key: 'talking' } }), false,
        'живой звонок станции главнее статуса телефона');
});

test('подсказка объясняет, что делать', () => {
    assert.match(OP_NOT_IN_QUEUES_HINT, /звонки ему не приходят/);
    assert.match(OP_NOT_IN_QUEUES_HINT, /перезапустить iCORE Phone/);
});
