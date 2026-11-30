import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

import { normalizeMcpLoginCode, readMcpLoginCode } from '../src/components/videoTts/mcpLoginCode.js';
import { parseUserAgent } from '../src/components/sessions/userAgent.js';

const here = dirname(fileURLToPath(import.meta.url));
const read = (path) => readFileSync(join(here, '..', path), 'utf8');

/* «Разрешить вход» MCP «Видеоролики iCORE» (video_tts/): код из адреса, подпись сессии MCP, проводка в App. */

test('код входа читается так, как его набирает человек, и только из 20 согласных', () => {
    assert.equal(readMcpLoginCode('?mcp_login=KXQM-ZPRT'), 'KXQM-ZPRT');
    assert.equal(readMcpLoginCode('?view=tasks&mcp_login=kxqmzprt'), 'KXQM-ZPRT');
    assert.equal(normalizeMcpLoginCode(' kxqm zprt '), 'KXQM-ZPRT');
    assert.equal(normalizeMcpLoginCode('KXQM—ZPRT'), 'KXQM-ZPRT');
    for (const bad of ['KXQM-7PRT', 'KAQM-ZPRT', 'KXQM-ZPR', '', null, '<script>']) {
        assert.equal(normalizeMcpLoginCode(bad), '', String(bad));
    }
    assert.equal(readMcpLoginCode('?view=tasks'), '');
});

test('та же азбука кода, что у сервера (video_tts/device.py)', () => {
    const server = read('video_tts/device.py');
    const alphabet = /USER_CODE_ALPHABET = '([A-Z]+)'/.exec(server)[1];
    assert.equal(alphabet, 'BCDFGHJKLMNPQRSTVWXZ');
    assert.ok(read('src/components/videoTts/mcpLoginCode.js').includes(`[${alphabet}]{8}`));
});

test('сессия MCP в «Сессиях» — компьютер с системой и пометкой MCP', () => {
    const mac = parseUserAgent('icore-video-mcp/0.1.0 (Macintosh; Mac OS X 15_1)');
    assert.equal(mac.type, 'desktop');
    assert.equal(mac.os, 'macOS 15.1');
    assert.equal(mac.browser, 'MCP «Видеоролики»');
    const win = parseUserAgent('icore-video-mcp/0.1.0 (Windows NT 10.0)');
    assert.equal(win.os, 'Windows 10/11');
    assert.equal(win.browser, 'MCP «Видеоролики»');
    // Браузеры по-прежнему узнаются как раньше.
    assert.equal(parseUserAgent('Mozilla/5.0 (Windows NT 10.0) Chrome/124.0 Safari/537.36').browser, 'Chrome');
});

test('окно входа грузится только по адресу с меткой и стоит внутри вошедшего портала', () => {
    const app = read('src/App.jsx');
    assert.ok(app.includes("lazyWithRetry(() => import('./components/videoTts/McpLoginPrompt'))"));
    assert.ok(/MCP_LOGIN_AT_START && \(\s*<Suspense fallback=\{null\}>\s*<McpLoginPromptLazy \/>/.test(app));
    const prompt = read('src/components/videoTts/McpLoginPrompt.jsx');
    // Решение — на сервере (обычный вход в портал, не сессия MCP); окно только спрашивает и снимает метку.
    assert.ok(prompt.includes('/api/video-tts/device/${encodeURIComponent(code)}/${action}'));
    assert.ok(prompt.includes('dropCodeFromAddress'));
    assert.ok(prompt.includes('IosModal'), 'общее окно портала, не своё');
});

test('выдача доступа — вкладка «Видеоролики» в «Сессиях», только суперадмину, ручки панели под /api/admin', () => {
    const app = read('src/App.jsx');
    assert.ok(app.includes("lazyWithRetry(() => import('./components/videoTts/VideoTtsAccessPanel'))"));
    assert.ok(app.includes("{ value: 'video', label: 'Видеоролики' }"));
    assert.ok(app.includes("const showVideo = Boolean(canManageKeys) && panelTab === 'video';"), 'тот же признак, что у «Ключей»');
    const panel = read('src/components/videoTts/VideoTtsAccessPanel.jsx');
    for (const route of ['/api/admin/video-tts/access', '/api/admin/video-tts/candidates']) {
        assert.ok(panel.includes(route), route);
    }
    assert.ok(panel.includes('axios.delete(`${base}/api/admin/video-tts/access/${person.user_id}`'));
    assert.ok(panel.includes('Intl.Collator'), 'порядок людей — на клиенте (кириллица в Postgres на Маке)');
    const prompt = read('src/components/videoTts/McpLoginPrompt.jsx');
    assert.ok(prompt.includes('daily_limit_usd') && prompt.includes('в день'), 'окно «Разрешить» говорит о лимите в день');
});
