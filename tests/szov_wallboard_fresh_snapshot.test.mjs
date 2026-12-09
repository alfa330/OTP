/*
 * Табло: «снимок после изменения» (reload) общего опроса. Статус чатника с табло СЗоВ «Чат»
 * (09.12.2026) меняют запросом, а снимок опрашивается раз в минуту: идущий в этот момент опрос
 * ушёл раньше изменения, и его ответ изменения не видит. reload дожидается его и спрашивает ещё
 * раз — обещание исполняется, когда на экране снимок, запрошенный после изменения.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createSnapshotFeed } from '../src/components/monitoring/szovWallboardShared.js';

const deferred = () => {
    let resolve;
    const promise = new Promise((done) => { resolve = done; });
    return { promise, resolve };
};

const reply = (data) => ({ ok: true, status: 200, json: async () => data });

test('reload: идущий опрос дожидается и спрашивает снимок ещё раз', async (t) => {
    const calls = [];
    const original = globalThis.fetch;
    globalThis.fetch = (url) => {
        const pending = deferred();
        calls.push({ url, pending });
        return pending.promise;
    };
    t.after(() => { globalThis.fetch = original; });
    const { feed } = createSnapshotFeed({ path: '/api/test/snapshot', pollIntervalMs: 60000 });
    feed.store.source = { apiBaseUrl: 'http://api', buildHeaders: null };

    const poll = feed.fetchSnapshot({ silent: true });      // опрос ушёл до изменения
    assert.equal(calls.length, 1);
    let fresh = false;
    const reload = feed.fetchFresh().then(() => { fresh = true; });
    await Promise.resolve();
    assert.equal(calls.length, 1, 'пока идёт опрос, второй запрос не уходит');

    calls[0].pending.resolve(reply({ status: 'старый' }));
    await poll;
    for (let i = 0; i < 5 && calls.length < 2; i += 1) await Promise.resolve();
    assert.equal(calls.length, 2, 'после опроса — свой запрос');
    assert.equal(calls[1].url, 'http://api/api/test/snapshot');
    assert.equal(fresh, false, 'обещание ждёт свежего снимка');
    assert.deepEqual(feed.store.state.snapshot, { status: 'старый' });

    calls[1].pending.resolve(reply({ status: 'новый' }));
    await reload;
    assert.equal(fresh, true);
    assert.deepEqual(feed.store.state.snapshot, { status: 'новый' });
    assert.equal(feed.store.inFlight, false);
});

test('reload без идущего опроса — сразу свой запрос', async (t) => {
    let count = 0;
    const original = globalThis.fetch;
    globalThis.fetch = async () => { count += 1; return reply({ n: count }); };
    t.after(() => { globalThis.fetch = original; });
    const { feed } = createSnapshotFeed({ path: '/api/test/snapshot', pollIntervalMs: 60000 });
    feed.store.source = { apiBaseUrl: 'http://api', buildHeaders: null };
    await feed.fetchFresh();
    assert.equal(count, 1);
    assert.deepEqual(feed.store.state.snapshot, { n: 1 });
    // Сбой запроса обещание не роняет: ошибка — в состоянии, как у опроса.
    globalThis.fetch = async () => { throw new Error('нет сети'); };
    await feed.fetchFresh();
    assert.equal(feed.store.state.error, 'нет сети');
    assert.deepEqual(feed.store.state.snapshot, { n: 1 });
});
