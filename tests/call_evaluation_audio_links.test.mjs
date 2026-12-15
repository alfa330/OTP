import test from 'node:test';
import assert from 'node:assert/strict';

import {
    AUDIO_AUTO_REFRESH_GAP_MS, AUDIO_URL_REUSE_MS, audioUrlReuseMs, cachedAudioUrl, IMPORTED_AUDIO_GIVE_UP_MS,
    importedAudioDelay, importedAudioView, isLocalAudioUrl, rememberAudioUrl, shouldAutoRefreshAudio,
} from '../src/call_evaluation/audioLinks.js';

/**
 * Ссылки на записи звонков в «Журнале оценок» (01.12.2026: «аудио не подтягивается»).
 * Подписанная ссылка облака живёт 15 минут, а журнал держал её до перезагрузки страницы.
 */

const T0 = Date.UTC(2026, 11, 1, 9, 0, 0);
const MIN = 60 * 1000;

test('свежая ссылка берётся из памяти, протухшая — нет', () => {
    const cache = {};
    rememberAudioUrl(cache, 13761, 'https://storage.googleapis.com/b/a.mp3?X-Goog-Signature=1', { now: T0, expiresIn: 900 });
    assert.equal(cachedAudioUrl(cache, 13761, T0 + 5 * MIN), 'https://storage.googleapis.com/b/a.mp3?X-Goog-Signature=1');
    assert.equal(cachedAudioUrl(cache, 13761, T0 + 10 * MIN), null);
    assert.equal(cachedAudioUrl(cache, 13761, T0 + 3 * 60 * MIN), null);
});

test('срок из ответа сервера: держим не дольше двух третей и не дольше 10 минут', () => {
    assert.equal(audioUrlReuseMs(900), AUDIO_URL_REUSE_MS);
    assert.equal(audioUrlReuseMs(300), 200 * 1000);
    assert.equal(audioUrlReuseMs(undefined), AUDIO_URL_REUSE_MS);
    assert.equal(audioUrlReuseMs('мусор'), AUDIO_URL_REUSE_MS);
    assert.equal(audioUrlReuseMs(0), AUDIO_URL_REUSE_MS);
    const cache = {};
    rememberAudioUrl(cache, 1, 'https://x/a.mp3', { now: T0, expiresIn: 300 });
    assert.equal(cachedAudioUrl(cache, 1, T0 + 3 * MIN), 'https://x/a.mp3');
    assert.equal(cachedAudioUrl(cache, 1, T0 + 4 * MIN), null);
});

test('локальный файл из формы не протухает', () => {
    const cache = {};
    rememberAudioUrl(cache, 7, 'blob:https://icorehub.kz/5f0c', { now: T0 });
    assert.equal(cachedAudioUrl(cache, 7, T0 + 24 * 60 * MIN), 'blob:https://icorehub.kz/5f0c');
    assert.equal(isLocalAudioUrl('blob:https://icorehub.kz/5f0c'), true);
    assert.equal(isLocalAudioUrl('https://storage.googleapis.com/b/a.mp3'), false);
    assert.equal(isLocalAudioUrl(null), false);
});

test('старый вид записи в памяти (голая строка) не выдаётся за свежую', () => {
    const cache = { 5: 'https://x/a.mp3' };
    assert.equal(cachedAudioUrl(cache, 5, T0), null);
    assert.equal(cachedAudioUrl(cache, 404, T0), null);
    assert.equal(cachedAudioUrl(undefined, 5, T0), null);
});

test('пустая ссылка в память не кладётся', () => {
    const cache = {};
    assert.equal(rememberAudioUrl(cache, 9, null, { now: T0 }), null);
    assert.deepEqual(cache, {});
});

/* Записи отдела продаж приносит мост по заказу. До 15.12.2026 журнал спрашивал о них раз в 15
   секунд, а мост — раз в минуту: запись, которая едет три секунды, ждали минуту-две. */
test('запись с АТС: спрашиваем часто, пока она обычно едет', () => {
    assert.equal(importedAudioDelay(0), 1500);
    assert.equal(importedAudioDelay(19_999), 1500);
    assert.equal(importedAudioDelay(20_000), 4000);
    assert.ok(IMPORTED_AUDIO_GIVE_UP_MS >= 4 * MIN);
});

test('ответ ручки о неоценённом звонке: ссылка, ожидание, отказ', () => {
    assert.deepEqual(importedAudioView({ status: 'success', url: 'https://x/a.wav' }), { url: 'https://x/a.wav', pending: null });
    assert.deepEqual(importedAudioView({ status: 'pending_cloud', url: null, state: 'waiting', message: '' }),
        { url: null, pending: { state: 'waiting', message: '' } });
    assert.deepEqual(importedAudioView({ status: 'pending_cloud', state: 'missing', message: 'Запись сделана до переезда АТС' }),
        { url: null, pending: { state: 'missing', message: 'Запись сделана до переезда АТС' } });
    // Прежний сервер состояния не называет — только статус заказа и ссылку станции.
    const before = (cloud) => importedAudioView({ status: 'pending_cloud', url: null, lan_url: 'http://192.168.88.251/a.wav', cloud });
    assert.deepEqual(before('running'), { url: null, pending: { state: 'waiting', message: '' } });
    assert.equal(before('missing').pending.state, 'missing');
    assert.equal(before('error').pending.state, 'failed');
    assert.match(before('error').pending.message, /Не получилось забрать/);
    assert.deepEqual(importedAudioView({ error: 'нет доступа' }), { url: null, pending: null });
    assert.deepEqual(importedAudioView(null), { url: null, pending: null });
});

test('плеер обновляет ссылку сам: первый раз сразу, дальше не чаще раза в 5 минут', () => {
    assert.equal(shouldAutoRefreshAudio(0, T0), true);
    assert.equal(shouldAutoRefreshAudio(undefined, T0), true);
    assert.equal(shouldAutoRefreshAudio(T0, T0 + 30 * 1000), false);         // битый файл — не по кругу
    assert.equal(shouldAutoRefreshAudio(T0, T0 + AUDIO_AUTO_REFRESH_GAP_MS), true);
    assert.equal(shouldAutoRefreshAudio(T0, T0 + 16 * MIN), true);           // следующий срок ссылки
});
