/*
 * Запись звонка в «Касаниях»: правила ожидания (src/components/cdr/recordingRules.js) и то, что
 * из них собрано на экране (CallRecording.jsx, таблица, «Сделки»).
 *
 * 15.12.2026, отдел продаж: «при нажатии на звонок для прослушивания запись не открывается на
 * сайте http://192.168.88.251/». Кнопка была ссылкой на саму АТС; теперь запись забирает портал.
 *
 * Хук проверяется настоящий: мини-React держит состояние и ссылки между вызовами, axios —
 * двойник, время — поддельное. Браузера в проекте нет.
 * Запуск: node --test tests/cdr_recording_rules.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

import {
    brokenLinkStep, FAST_FOR_MS, GIVE_UP_AFTER_MS, GIVE_UP_TEXT, LINK_FRESH_MS, pollDelay, pollErrorIsFinal,
    recordingFromSearch, requestErrorText, SLOW_AFTER_MS, waitingText,
} from '../src/components/cdr/recordingRules.js';

const require = createRequire(import.meta.url);
const esbuild = require('esbuild');
const ROOT = fileURLToPath(new URL('../', import.meta.url));

// ── правила ────────────────────────────────────────────────────────────────

test('спрашиваем часто, пока запись обычно едет, и реже потом', () => {
    assert.equal(pollDelay(0), 1000);
    assert.equal(pollDelay(FAST_FOR_MS - 1), 1000);
    assert.equal(pollDelay(FAST_FOR_MS), 3000);
});

test('подпись ожидания: долго — так и сказать, нет связи с АТС — тем более', () => {
    assert.equal(waitingText(), 'Забираем запись с АТС…');
    assert.match(waitingText({ elapsed: SLOW_AFTER_MS }), /дольше обычного/);
    assert.match(waitingText({ elapsed: 0, offline: true }), /Связи с АТС сейчас нет/);
});

test('отказ запроса: слова сервера, а без ответа — сеть', () => {
    assert.equal(requestErrorText({ response: { data: { error: 'Раздел вам не открыт' } } }), 'Раздел вам не открыт');
    assert.match(requestErrorText({ response: { data: '<html>' } }), /Сервер не отдал запись/);
    assert.match(requestErrorText({ message: 'Network Error' }), /Сервер не ответил/);
});

test('опрос сдаётся только на отказе, который повтором не лечится', () => {
    for (const status of [400, 401, 403, 404]) assert.equal(pollErrorIsFinal({ response: { status } }), true, status);
    for (const status of [408, 429, 500, 502, 503]) assert.equal(pollErrorIsFinal({ response: { status } }), false, status);
    assert.equal(pollErrorIsFinal({ message: 'Network Error' }), false);
});

test('плеер не открыл ссылку: вышел срок, нет файла, уже забирали', () => {
    const now = 10 ** 12;
    assert.equal(brokenLinkStep({ at: now - LINK_FRESH_MS - 1, now }), 'relink');
    assert.equal(brokenLinkStep({ at: now - LINK_FRESH_MS - 1, refetched: true, now }), 'relink', 'срок вышел и у забранной заново');
    assert.equal(brokenLinkStep({ at: now - 1000, now }), 'refetch');
    assert.equal(brokenLinkStep({ at: now - 1000, refetched: true, now }), 'fail');
});

test('запись из адреса страницы: только идентификатор звонка', () => {
    assert.equal(recordingFromSearch('?view=touches&rec=1797256431.151727'), '1797256431.151727');
    for (const search of ['', '?view=touches', '?rec=', '?rec=1%22%3E%3Cscript', `?rec=${'1'.repeat(65)}`, null]) {
        assert.equal(recordingFromSearch(search), '', String(search));
    }
});

// ── экран ──────────────────────────────────────────────────────────────────

async function bundle(contents, { stubs = {}, external = ['react', 'react-dom', 'lucide-react'] } = {}) {
    const result = await esbuild.build({
        stdin: { contents, resolveDir: ROOT, loader: 'jsx' },
        bundle: true, write: false, format: 'cjs', platform: 'node', target: 'node18', jsx: 'transform',
        loader: { '.jsx': 'jsx', '.js': 'jsx' }, external, logLevel: 'silent',
        plugins: [{
            name: 'stubs',
            setup(build) {
                for (const name of Object.keys(stubs)) {
                    build.onResolve({ filter: new RegExp(`^${name}$`) }, () => ({ path: name, namespace: 'stub' }));
                }
                build.onLoad({ filter: /.*/, namespace: 'stub' }, ({ path }) => ({ contents: stubs[path] }));
            },
        }],
    });
    return (globals = {}) => {
        const module = { exports: {} };
        new Function('module', 'exports', 'require', ...Object.keys(globals), result.outputFiles[0].text)(
            module, module.exports, require, ...Object.values(globals));
        return module.exports;
    };
}

const loadView = await bundle(`
    import React from 'react';
    import { renderToStaticMarkup } from 'react-dom/server';
    import { RecordingButton, RecordingPlayer, RecordingModal } from './src/components/cdr/CallRecording.jsx';
    const html = (component) => (props) => renderToStaticMarkup(React.createElement(component, props));
    export const button = html(RecordingButton);
    export const player = html(RecordingPlayer);
    export const modal = html(RecordingModal);
`, { stubs: { axios: 'export default {};' } });
const { button, player } = loadView();

const touch = { linkedid: '1.1', has_recording: true, recording_url: 'https://icorehub.kz/?view=touches&rec=1.1' };
const recordingOf = (current) => ({ current, open() {}, close() {}, broken() {}, retry() {} });

test('кнопка есть только там, где есть что слушать, и ссылкой она больше не бывает', () => {
    const html = button({ touch, recording: recordingOf(null) });
    assert.match(html, /^<button[^>]*aria-label="Слушать запись разговора"/);
    assert.doesNotMatch(html, /href=/);
    assert.equal(button({ touch: { ...touch, has_recording: false }, recording: recordingOf(null) }), '');
    assert.match(button({ touch, recording: recordingOf({ linkedid: '1.1', state: 'ready' }) }), /aria-label="Закрыть запись"/);
    assert.match(button({ touch, recording: recordingOf({ linkedid: '1.1', state: 'waiting' }) }), /animate-spin/);
    assert.doesNotMatch(button({ touch, recording: recordingOf({ linkedid: '2.2', state: 'waiting' }) }), /animate-spin/);
});

test('плеер: ждём — словами, готово — звук, отказ — с повтором, нет файла — без', () => {
    assert.equal(player({ recording: recordingOf(null) }), '');
    const waiting = player({ recording: recordingOf({ linkedid: '1.1', state: 'waiting', message: 'Забираем запись с АТС…' }) });
    assert.match(waiting, /role="status"[\s\S]*Забираем запись с АТС…/);
    assert.doesNotMatch(waiting, /<audio|Повторить/);
    const ready = player({ recording: recordingOf({ linkedid: '1.1', state: 'ready', url: 'https://storage.test/x.wav' }) });
    assert.match(ready, /<audio[^>]*controls=""[^>]*autoPlay=""[^>]*src="https:\/\/storage\.test\/x\.wav"/i);
    const failed = player({ recording: recordingOf({ linkedid: '1.1', state: 'failed', message: 'Не получилось забрать запись с АТС.' }) });
    assert.match(failed, /Не получилось забрать[\s\S]*Повторить/);
    const missing = player({ recording: recordingOf({ linkedid: '1.1', state: 'missing', message: 'На АТС нет файла этой записи.' }) });
    assert.match(missing, /На АТС нет файла/);
    assert.doesNotMatch(missing, /Повторить/, 'повтор файла не создаст');
});

test('плеер звучит один: на широком экране — в таблице, на узком — в карточке', () => {
    const current = { linkedid: '1.1', state: 'ready', url: 'https://storage.test/x.wav' };
    const before = globalThis.window;
    const shown = (wide) => {
        globalThis.window = { matchMedia: (query) => {
            assert.equal(query, '(min-width: 768px)', 'та же граница, что у md: в таблице');
            return { matches: wide, addEventListener() {}, removeEventListener() {} };
        } };
        return ['wide', 'narrow', ''].map((on) => /<audio/.test(player({ recording: recordingOf(current), on })));
    };
    try {
        assert.deepEqual(shown(true), [true, false, true]);
        assert.deepEqual(shown(false), [false, true, true], 'окно по ссылке — на любом экране');
    } finally {
        if (before === undefined) delete globalThis.window; else globalThis.window = before;
    }
    // Обе разметки «Сделок» и «Звонков» говорят плееру, где он стоит.
    for (const [file, marks] of [['TouchesView.jsx', ['on="wide"', 'on="narrow"']],
        ['DealsView.jsx', ["on={compact ? 'narrow' : 'wide'}"]]]) {
        const source = readFileSync(new URL(`../src/components/cdr/${file}`, import.meta.url), 'utf8');
        const players = source.match(/<RecordingPlayer\b/g) || [];
        assert.equal(players.length, marks.length, file);
        for (const mark of marks) assert.ok(source.includes(mark), `${file}: ${mark}`);
    }
});

// ── хук ────────────────────────────────────────────────────────────────────

const loadHook = await bundle(`
    export { useCallRecording } from './src/components/cdr/CallRecording.jsx';
`, {
    external: ['react-dom', 'lucide-react'],
    stubs: {
        axios: 'module.exports = __axios__;',
        react: 'module.exports = __react__;',
    },
});

/* Мини-React: ячейки состояния и ссылок по порядку вызова, эффекты — один раз при входе. */
function harness(t, answers) {
    t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 });
    const cells = [];
    let index = 0;
    const cell = (make) => {
        const at = index++;
        if (!(at in cells)) cells[at] = make();
        return cells[at];
    };
    const react = {
        useState: (initial) => {
            const state = cell(() => ({ value: initial }));
            return [state.value, (next) => { state.value = typeof next === 'function' ? next(state.value) : next; }];
        },
        useRef: (initial) => cell(() => ({ current: initial })),
        useCallback: (fn) => fn,
        useEffect: (fn) => { const at = cell(() => ({})); if (!at.done) { at.done = true; at.cleanup = fn(); } },
    };
    const calls = [];
    const reply = (method, url, body) => {
        calls.push([method, url, body]);
        const next = answers.shift();
        if (next === undefined) return new Promise(() => {});
        return next instanceof Error || next?.response ? Promise.reject(next) : Promise.resolve({ data: next });
    };
    const axios = {
        post: (url, body) => reply('POST', url, body),
        get: (url) => reply('GET', url),
    };
    const { useCallRecording } = loadHook({ __react__: react, __axios__: axios });
    const hook = () => { index = 0; return useCallRecording({ apiBaseUrl: 'http://api.test', headers: () => ({}) }); };
    const settle = async () => { for (let i = 0; i < 6; i += 1) await Promise.resolve(); };
    const tick = async (ms) => { t.mock.timers.tick(ms); await settle(); };
    return { hook, calls, settle, tick };
}

const BASE = 'http://api.test/api/cdr/recording';

test('хук: заказал, дождался, играет', async (t) => {
    const { hook, calls, settle, tick } = harness(t, [
        { id: 31, state: 'waiting', bridge_connected: true, call: { phone: '7015550001' } },
        { id: 31, state: 'waiting', bridge_connected: true },
        { id: 31, state: 'ready', url: 'https://storage.test/x.wav' },
    ]);
    hook().open('1.1');
    assert.equal(hook().current.state, 'waiting');
    await settle();
    assert.deepEqual(calls[0], ['POST', BASE, { linkedid: '1.1', again: false }]);
    await tick(1000);
    await tick(1000);
    const { current } = hook();
    assert.deepEqual(calls.slice(1).map((c) => c[1]), [`${BASE}/31`, `${BASE}/31`]);
    assert.equal(current.state, 'ready');
    assert.equal(current.url, 'https://storage.test/x.wav');
    assert.equal(current.call.phone, '7015550001', 'подпись звонка пришла с заказом и осталась');
    await tick(60_000);
    assert.equal(calls.length, 3, 'готово — опрос прекращён');
});

test('хук: открыли другой звонок — ответ по прежнему на экран не идёт', async (t) => {
    const { hook, calls, settle, tick } = harness(t, [
        { id: 1, state: 'waiting' }, { id: 2, state: 'ready', url: 'https://storage.test/2.wav' },
    ]);
    hook().open('1.1');
    hook().open('2.2');
    await settle();
    await tick(5000);
    assert.equal(hook().current.linkedid, '2.2');
    assert.equal(hook().current.url, 'https://storage.test/2.wav');
    assert.equal(calls.length, 2, 'о прежней записи больше не спрашиваем');
});

test('хук: закрыли плеер — опрос прекращён и запись не появляется', async (t) => {
    const { hook, calls, settle, tick } = harness(t, [{ id: 1, state: 'waiting' }, { id: 1, state: 'ready', url: 'u' }]);
    hook().open('1.1');
    await settle();
    hook().close();
    await tick(10_000);
    assert.equal(hook().current, null);
    assert.equal(calls.length, 1);
});

test('хук: сеть моргнула посреди ожидания — ждём дальше, 403 — конец', async (t) => {
    const { hook, settle, tick } = harness(t, [
        { id: 1, state: 'waiting' }, new Error('Network Error'), { response: { status: 502, data: '' } },
        { response: { status: 403, data: { error: 'Раздел «Касания» вам не открыт' } } },
    ]);
    hook().open('1.1');
    await settle();
    await tick(1000);
    assert.equal(hook().current.state, 'waiting');
    await tick(1000);
    assert.equal(hook().current.state, 'waiting');
    await tick(1000);
    assert.deepEqual([hook().current.state, hook().current.message], ['failed', 'Раздел «Касания» вам не открыт']);
});

test('хук: мост молчит — так и сказано, через пять минут — отказ с повтором', async (t) => {
    const { hook, calls, settle, tick } = harness(t, Array.from({ length: 200 }, () => (
        { id: 1, state: 'waiting', bridge_connected: false })));
    hook().open('1.1');
    await settle();
    assert.match(hook().current.message, /Связи с АТС сейчас нет/);
    for (let spent = 0; spent <= GIVE_UP_AFTER_MS; spent += 1000) await tick(1000);
    await tick(3000);
    assert.deepEqual([hook().current.state, hook().current.message], ['failed', GIVE_UP_TEXT]);
    const asked = calls.length;
    await tick(60_000);
    assert.equal(calls.length, asked, 'после отказа не стучим');
    hook().retry();
    assert.deepEqual(calls.at(-1), ['POST', BASE, { linkedid: '1.1', again: true }]);
});

test('хук: файла в облаке нет — забираем заново один раз, вышел срок — берём новую ссылку с той же секунды', async (t) => {
    const ready = { id: 1, state: 'ready', url: 'https://storage.test/x.wav' };
    const { hook, calls, settle, tick } = harness(t, [ready, ready, ready]);
    hook().open('1.1');
    await settle();
    hook().broken(0);
    assert.deepEqual(calls.at(-1)[2], { linkedid: '1.1', again: true });
    await settle();
    await tick(LINK_FRESH_MS + 1);
    hook().broken(37);
    assert.deepEqual(calls.at(-1)[2], { linkedid: '1.1', again: false }, 'новая ссылка на тот же файл');
    assert.equal(hook().current.resumeAt, 37);
    await settle();
    hook().broken(37);
    await settle();
    hook().broken(37);
    assert.equal(hook().current.state, 'waiting', 'ответа ещё нет');
});

test('хук: забрали заново и снова не открылось — честный отказ, а не круг', async (t) => {
    const ready = { id: 1, state: 'ready', url: 'https://storage.test/x.wav' };
    const { hook, calls, settle } = harness(t, [ready, ready]);
    hook().open('1.1');
    await settle();
    hook().broken(0);
    await settle();
    hook().broken(0);
    assert.deepEqual([hook().current.state, hook().current.message], ['failed', 'Запись не открылась.']);
    assert.equal(calls.length, 2);
});
