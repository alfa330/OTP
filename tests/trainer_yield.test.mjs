/* Тренажёр, 02.12.2026: ИИ-водитель дожидается оператора.
 *
 * Тренер: «он не дожидается ответа, и получается так, будто оператор его
 * перебивает». Механизм: реплика уходит модели после паузы, а оператор посреди
 * мысли молчит дольше — ищет водителя в CRM. Ответ на обрывок приходил, когда
 * оператор уже говорил дальше, и звучал поверх него, а продолжение оператора
 * обрывало водителя как перебивание.
 *
 * Здесь держится:
 *   — оператор продолжил фразу раньше, чем водитель ответил, — ответ на обрывок
 *     не звучит (или гаснет на первом слове), продолжение уходит следующей
 *     репликой, а услышанное — «ничего» — доходит до сервера ДО следующего хода;
 *   — опоздавший хвост той же фразы продолжением не считается (прод 22.08.2026:
 *     «…чем могу вам помочь?» → «Помочь?» убивал каждую пятую реплику);
 *   — ответ, который уже отзвучал, ничего не меняет в следующем;
 *   — «ээ», «так», «енді» в конце — фраза не кончилась, ждём как оборванную;
 *   — молчание водителя («минутку, сейчас посмотрю») не озвучивается;
 *   — кто положил трубку, уходит на сервер для «ИИ-оценки».
 */
import test from 'node:test';
import assert from 'node:assert/strict';

import { utteranceHold, VoiceLink } from '../src/components/trainer/voice.js';
import { createAiCall } from '../src/components/trainer/aiCall.js';
import { applySpeech } from '../src/components/trainer/trainerFormat.js';
import {
    QA_POLL_LIMIT, qaPollDelay, qaScaleLabel, qaShowsComment, qaTally, qaVerdict,
} from '../src/components/trainer/trainerQa.js';

const RATE = 24000;
const CHUNK_S = 0.2;
const chunk = () => Buffer.from(new Int16Array(Math.round(RATE * CHUNK_S)).buffer).toString('base64');
const wait = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

class FakeContext {
    constructor() {
        this.started = performance.now();
        this.baseLatency = 0;
        this.state = 'running';
        this.destination = {};
    }

    get currentTime() { return (performance.now() - this.started) / 1000; }

    createBuffer(_channels, length, sampleRate) {
        return { duration: length / sampleRate, getChannelData: () => new Float32Array(length) };
    }

    createBufferSource() { return { connect() {}, start() {}, stop() {}, onended: null }; }
    createGain() { return { gain: { value: 1 }, connect() {}, disconnect() {} }; }
    close() { this.state = 'closed'; }
}

const speakResponse = (gapMs = 20) => ({
    ok: true,
    body: new ReadableStream({
        start(controller) {
            const enc = new TextEncoder();
            const events = [
                { t: 'start', rate: RATE },
                { t: 'audio', b64: chunk() },
                { t: 'audio', b64: chunk() },
                { t: 'audio', b64: chunk() },
                { t: 'done', audio_ms: CHUNK_S * 3000, rate: RATE },
            ];
            let index = 0;
            const push = () => {
                if (index >= events.length) { controller.close(); return; }
                controller.enqueue(enc.encode(`data: ${JSON.stringify(events[index++])}\n\n`));
                setTimeout(push, gapMs);
            };
            push();
        },
    }),
});

/** Канал без микрофона и сети; fetches — сколько раз просили озвучку. */
const linkWithFakes = () => {
    const log = [];
    const link = new VoiceLink({
        apiBaseUrl: '', headers: () => ({}), telephone: false,
        onEvent: (type, payload) => log.push({ type, ...payload }),
        hold: { short: 20, long: 80 },
    });
    link.ctx = new FakeContext();
    link.charsPerSec = 13.3;
    const state = { fetches: 0 };
    const saved = globalThis.fetch;
    globalThis.fetch = async () => { state.fetches += 1; return speakResponse(); };
    return { link, log, state, restore: () => { link.stop(); globalThis.fetch = saved; } };
};

/** Речь человека, как её отдаёт Soniox: с метками по часам микрофона. */
const says = (link, text, startMs, endMs, { final = true, ended = false } = {}) => link.onSttMessage({
    data: JSON.stringify({ tokens: [
        { text, is_final: final, confidence: 0.95, start_ms: startMs, end_ms: endMs },
        ...(ended ? [{ text: '<end>' }] : []),
    ] }),
});

/** Фраза сказана и ушла: возвращает её номер. */
const flushed = async (link, log, text, endMs) => {
    says(link, text, Math.max(0, endMs - 1500), endMs, { ended: true });
    await wait(120);
    const sent = log.filter((e) => e.type === 'utterance');
    assert.ok(sent.length, 'реплика не ушла');
    return sent[sent.length - 1].seq;
};

test('реплики человека нумеруются по порядку', async () => {
    const { link, log, restore } = linkWithFakes();
    try {
        assert.equal(await flushed(link, log, 'Здравствуйте, чем могу помочь?', 1500), 1);
        assert.equal(await flushed(link, log, 'Назовите номер телефона, пожалуйста.', 6000), 2);
    } finally { restore(); }
});

test('оператор продолжил фразу до ответа — ответ на обрывок не звучит', async () => {
    const { link, log, state, restore } = linkWithFakes();
    try {
        const seq = await flushed(link, log, 'Я вижу, что у вас списали', 1500);
        // Оператор договаривает через секунду после конца отправленной фразы.
        says(link, ' комиссию за заказ', 2600, 3400);
        const result = await link.speak('Что списали?', { turnId: 5, replyTo: seq });
        assert.equal(result.cancelled, true);
        assert.equal(state.fetches, 0, 'ответ на обрывок отправили в озвучку');
        assert.deepEqual(result.spoken, { turn_id: 5, spoken_ms: 0, spoken_chars: 0, cut: true });
        // Следующая реплика понесёт «ничего не услышано» серверу полем prev.
        assert.deepEqual(link.lastSpoken, result.spoken);
        assert.ok(log.find((e) => e.type === 'yield' && e.turn_id === 5), 'экран не узнал, что ответ отменён');
        assert.equal(log.find((e) => e.type === 'barge'), undefined, 'это не перебивание');

        // Продолжение уходит следующей репликой — и на неё водитель отвечает.
        says(link, ' комиссию за заказ.', 2600, 3400, { ended: true });
        await wait(150);
        const next = log.filter((e) => e.type === 'utterance').pop();
        assert.equal(next.seq, seq + 1);
        assert.match(next.text, /комиссию за заказ/);
        assert.deepEqual(next.metrics.prev, result.spoken);
        const answer = await link.speak('Да, да, комиссию.', { turnId: 6, replyTo: next.seq });
        assert.notEqual(answer.cancelled, true);
        assert.equal(state.fetches, 1);
    } finally { restore(); }
});

test('опоздавший хвост той же фразы ответ не отменяет', async () => {
    const { link, log, state, restore } = linkWithFakes();
    try {
        const seq = await flushed(link, log, 'Здравствуйте, чем могу вам', 1500);
        // Окончательный токен последнего слова приходит после отправки.
        says(link, ' помочь?', 1200, 1500);
        const result = await link.speak('Деньги не пришли.', { turnId: 7, replyTo: seq });
        assert.notEqual(result.cancelled, true);
        assert.equal(state.fetches, 1);
        assert.equal(log.find((e) => e.type === 'yield'), undefined);
    } finally { restore(); }
});

test('заговорили разом — водитель замолкает на первом слове, это не перебивание', async () => {
    const { link, log, restore } = linkWithFakes();
    try {
        const seq = await flushed(link, log, 'Так, я вижу у вас удержание', 1500);
        link.micMs = 3000;          // часы микрофона к моменту ответа
        // Оператор продолжил в 2,9 с, а водитель зазвучал около 3,08 с: начали
        // одновременно, токены оператора дошли, когда звук уже шёл.
        setTimeout(() => says(link, ' комиссии парка', 2900, 3500), 120);
        const result = await link.speak('А что это за удержание, мне никто не говорил?', {
            turnId: 8, replyTo: seq, since: performance.now(),
        });
        assert.equal(result.yielded, true);
        assert.equal(result.spoken.cut, true);
        assert.ok(log.find((e) => e.type === 'yield' && e.turn_id === 8));
        assert.equal(log.find((e) => e.type === 'barge'), undefined);
    } finally { restore(); }
});

test('ответ отзвучал — дальнейшая речь оператора следующий ответ не трогает', async () => {
    const { link, log, state, restore } = linkWithFakes();
    try {
        const first = await flushed(link, log, 'Назовите номер телефона, пожалуйста.', 1500);
        await link.speak('Семь семь семь.', { turnId: 9, replyTo: first });
        const second = await flushed(link, log, 'Спасибо, вижу вашу учётную запись.', 9000);
        const result = await link.speak('Ну и что там?', { turnId: 10, replyTo: second });
        assert.notEqual(result.cancelled, true);
        assert.equal(state.fetches, 2);
        assert.equal(log.find((e) => e.type === 'yield'), undefined);
    } finally { restore(); }
});

test('раздумье в конце фразы — ждём продолжения как у оборванной', () => {
    for (const text of ['Так, у вас списали, ээ', 'Вижу ваш аккаунт, так', 'Сіздің шотыңызда енді']) {
        assert.equal(utteranceHold(text), 1200, text);
    }
    // Точка после слова раздумья — фраза кончилась.
    assert.equal(utteranceHold('Хорошо, я поняла вас, так.'), 300);
    assert.equal(utteranceHold('Здравствуйте, меня зовут Айгуль, чем могу помочь?'), 300);
});

test('экран: отменённый ответ виден зачёркнутым, а не пропадает', () => {
    const turns = [{ id: 5, role: 'driver', text: 'Что списали?', shown: '' }];
    const [after] = applySpeech(turns, 'yield', { turn_id: 5, spoken_ms: 0, spoken_chars: 0, text: '' });
    assert.equal(after.yielded, true);
    assert.equal(after.shown, '');
    assert.deepEqual(after.spoken, { ms: 0, chars: 0, cut: true });
});

/* ── переходник звонка ───────────────────────────────────────────────────── */

const settle = async (n = 8) => { for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0)); };

const server = (answers) => {
    const calls = [];
    let turn = 100;
    const api = async (path, init = {}) => {
        const body = init.body ? JSON.parse(init.body) : null;
        calls.push([init.method || 'GET', path, body]);
        if (path === '/sessions') return { session_id: 7 };
        if (path === '/sessions/7/turn') {
            turn += 1;
            return { turn_id: turn, role: 'driver', ...(answers.shift() || { text: 'Ага.' }) };
        }
        if (path.startsWith('/turns/')) {
            await new Promise((r) => setTimeout(r, 5));
            calls.push(['DONE', path, null]);
            return {};
        }
        if (path === '/sessions/7/finish') return { review: null, qa: { status: 'pending' } };
        return {};
    };
    return { api, calls };
};

const linkStub = (results = []) => {
    const state = { spoken: [], onEvent: null };
    const make = (onEvent) => {
        state.onEvent = onEvent;
        return {
            start: async () => {},
            stop: () => {},
            speak: async (text, opts) => { state.spoken.push([text, opts]); return results.shift() || {}; },
        };
    };
    return { state, make };
};

test('звонок: молчание водителя не озвучивается', async () => {
    const srv = server([{ text: '', silent: true, kind: 'wait' }]);
    const { state, make } = linkStub();
    const call = createAiCall({ api: srv.api, makeLink: make, scenarioKey: 'payout_angry' });
    call.onCall('answer');
    await settle();
    state.onEvent('utterance', { text: 'Минутку, сейчас посмотрю.', metrics: {}, at: 1, seq: 1 });
    await settle();
    assert.deepEqual(state.spoken, [], 'водитель заговорил, хотя должен молча ждать');
});

test('звонок: ответ знает, на какую реплику он, а отменённый — успевает на сервер раньше следующего хода', async () => {
    const srv = server([{ text: 'Что списали?' }, { text: 'А-а, комиссию.' }]);
    const cancelled = { cancelled: true, spoken: { turn_id: 101, spoken_ms: 0, spoken_chars: 0, cut: true } };
    const { state, make } = linkStub([cancelled]);
    const call = createAiCall({ api: srv.api, makeLink: make, scenarioKey: 'payout_angry' });
    call.onCall('answer');
    await settle();
    state.onEvent('utterance', { text: 'Я вижу, что у вас списали', metrics: {}, at: 1, seq: 3 });
    await settle(4);
    state.onEvent('utterance', { text: 'комиссию за заказ.', metrics: {}, at: 2, seq: 4 });
    await settle(30);
    assert.equal(state.spoken[0][1].replyTo, 3);
    assert.equal(state.spoken[1][1].replyTo, 4);
    const order = srv.calls.map(([method, path]) => `${method} ${path}`);
    const patched = order.indexOf('DONE /turns/101');
    const secondTurn = order.lastIndexOf('POST /sessions/7/turn');
    assert.ok(patched > -1, 'услышанное по отменённому ответу не ушло');
    assert.ok(patched < secondTurn, `следующий ход ушёл раньше, чем сервер узнал про отмену: ${order.join(', ')}`);
});

test('звонок: кто положил трубку — уходит на сервер для ИИ-оценки', async () => {
    for (const [type, payload, expected] of [
        ['end', { by: 'operator' }, 'operator'],
        ['transfer', { to: 'Айгерим (101)' }, 'transfer'],
    ]) {
        const srv = server([]);
        const { make } = linkStub();
        const reviews = [];
        const call = createAiCall({
            api: srv.api, makeLink: make, scenarioKey: 'payout_angry', onReview: (r) => reviews.push(r),
        });
        call.onCall('answer');
        await settle();
        call.onCall(type, payload);
        await settle();
        const finish = srv.calls.find(([, path]) => path === '/sessions/7/finish');
        assert.deepEqual(finish[2], { ended_by: expected });
        call.onCall('finish');
        await settle();
        assert.equal(reviews[0].session_id, 7);
        assert.deepEqual(reviews[0].qa, { status: 'pending' });
    }
});

/* ── ИИ-оценка на экране ─────────────────────────────────────────────────── */

test('оценка: знаки вердиктов и комментарии только там, где есть что исправлять', () => {
    assert.equal(qaVerdict('Incorrect').tone, 'bad');
    assert.equal(qaVerdict('Deficiency').tone, 'mid');
    assert.equal(qaVerdict('N/A').tone, 'muted');
    assert.equal(qaVerdict('что-то новое').label, 'ИИ не проверяет');
    assert.equal(qaShowsComment({ verdict: 'Incorrect', comment: 'Не представился.' }), true);
    assert.equal(qaShowsComment({ verdict: 'Correct', comment: 'Представился.' }), false);
    assert.equal(qaShowsComment({ verdict: 'Deficiency', comment: '  ' }), false);
    assert.equal(qaScaleLabel({ scale: { name: 'Основа', department: 'szov' } }), 'по шкале «Основа» · СЗоВ');
    assert.equal(qaScaleLabel({}), '');
    assert.deepEqual(qaTally({ criteria: [
        { verdict: 'Incorrect', critical: true }, { verdict: 'Deficiency' }, { verdict: 'Correct' },
    ] }), { bad: 1, mid: 1, critical: true });
});

test('оценка: опрос — сначала чаще, потом реже, и не бесконечно', () => {
    assert.ok(qaPollDelay(1) < qaPollDelay(10));
    assert.equal(qaPollDelay(500), 6000);
    let total = 0;
    for (let attempt = 1; attempt < QA_POLL_LIMIT; attempt += 1) total += qaPollDelay(attempt);
    assert.ok(total > 5 * 60 * 1000, `опрос сдаётся раньше пяти минут: ${total} мс`);
    assert.ok(total < 8 * 60 * 1000, `опрос слишком долгий: ${total} мс`);
});
