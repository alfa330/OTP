/*
 * «Недавно удалённые» журнала оценок: подписи срока (src/call_evaluation/trashMeta.js) и
 * серверный рендер раздела (EvaluationTrash.jsx) — падение при отрисовке уронило бы журнал.
 * Сервер и база — tests/test_call_evaluation_trash_postgres.py.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

import {
    TRASH_CONFIRM_TEXT, trashAppealDate, trashDaysLabel, trashDaysLeft, trashShortDateTime,
} from '../src/call_evaluation/trashMeta.js';

const require = createRequire(import.meta.url);
const { build } = require('esbuild');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

const DAY = 24 * 60 * 60 * 1000;
const T0 = Date.UTC(2026, 11, 1, 13, 0, 0);

test('сразу после удаления — 15 дней, в последние сутки — 1, после срока — сегодня', () => {
    const purgeAfter = new Date(T0 + 15 * DAY).toISOString();
    assert.equal(trashDaysLeft(purgeAfter, T0), 15);
    assert.equal(trashDaysLeft(purgeAfter, T0 + 14.5 * DAY), 1);
    assert.equal(trashDaysLeft(purgeAfter, T0 + 15 * DAY + 60 * 1000), 0);
    assert.equal(trashDaysLeft('мусор', T0), null);
    assert.equal(trashDaysLeft(null, T0), null);
});

test('подпись срока склоняется', () => {
    assert.equal(trashDaysLabel(15), 'через 15 дней');
    assert.equal(trashDaysLabel(1), 'через 1 день');
    assert.equal(trashDaysLabel(2), 'через 2 дня');
    assert.equal(trashDaysLabel(11), 'через 11 дней');
    assert.equal(trashDaysLabel(21), 'через 21 день');
    assert.equal(trashDaysLabel(0), 'сегодня');
    assert.equal(trashDaysLabel(null), '—');
});

test('даты в таблице — как в журнале', () => {
    assert.equal(trashAppealDate('2026-11-19T10:00:26'), '19.11.2026 10:00');
    assert.equal(trashAppealDate('2026-11-19 10:00:26'), '19.11.2026 10:00');
    assert.equal(trashAppealDate(null), '—');
    assert.match(trashShortDateTime('2026-12-01T13:40:00+00:00'), /^\d{2}\.12 \d{2}:40$/);
    assert.equal(trashShortDateTime(''), '—');
});

test('подтверждение говорит главное: качество, 15 дней, можно вернуть', () => {
    assert.match(TRASH_CONFIRM_TEXT, /перестанет учитываться/);
    assert.match(TRASH_CONFIRM_TEXT, /15 дней/);
    assert.match(TRASH_CONFIRM_TEXT, /вернуть/);
});

const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
mkdirSync(dir, { recursive: true });
const outfile = join(dir, 'call_evaluation_EvaluationTrash.mjs');
await build({
    entryPoints: [fileURLToPath(new URL('../src/call_evaluation/EvaluationTrash.jsx', import.meta.url))],
    bundle: true, format: 'esm', platform: 'node', target: 'node18', outfile,
    packages: 'external', loader: { '.js': 'jsx', '.jsx': 'jsx', '.css': 'empty' },
    logLevel: 'silent',
});
const { default: EvaluationTrash } = await import(`file://${outfile.replace(/\\/g, '/')}`);

test('раздел рисуется: до ответа сервера — заготовка и подвал со сроком', () => {
    const html = renderToStaticMarkup(React.createElement(EvaluationTrash, {
        fetchJson: async () => ({ ok: true, status: 200, body: { items: [], days: 15 } }),
        onChanged: () => {},
        notify: () => {},
    }));
    assert.ok(html.includes('skeleton'), html);
    assert.ok(html.includes('Удалённое хранится 15 дней'), html);
});
