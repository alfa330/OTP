// «Посмотреть как»: вкладка просмотра держит токены у себя и не трогает вход суперадмина (src/viewAs/viewAsTab.js).
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    AUTH_KEYS, VIEW_AS_FLAG_KEY, bannerText, buildViewAsUrl, createScopedStorage, readViewAsCode,
    readViewAsFlag, runViewAsBoot, stripViewAsParam,
} from '../src/viewAs/viewAsTab.js';

const CODE = 'A'.repeat(43);

class MemoryStorage {
    constructor(entries = {}) { this.map = new Map(Object.entries(entries)); }
    get length() { return this.map.size; }
    key(index) { return [...this.map.keys()][index] ?? null; }
    getItem(key) { return this.map.has(key) ? this.map.get(key) : null; }
    setItem(key, value) { this.map.set(key, String(value)); }
    removeItem(key) { this.map.delete(key); }
}

const fakeWindow = ({ search = '', session = {}, local = {}, exchange = null } = {}) => {
    const listeners = [];
    const appended = [];
    const win = {
        location: {
            href: `https://icorehub.kz/${search}`,
            search,
            replaced: null,
            replace(url) { this.replaced = url; },
        },
        history: { state: null, replaceState(_s, _t, url) { win.location.href = `https://icorehub.kz${url}`; win.location.search = url.includes('?') ? url.slice(url.indexOf('?')) : ''; } },
        sessionStorage: new MemoryStorage(session),
        addEventListener: (type, fn, capture) => listeners.push({ type, fn, capture }),
        fetchCalls: [],
        fetch: async (url, init) => {
            win.fetchCalls.push({ url, init });
            return exchange;
        },
        close() { win.closed = true; },
        setTimeout: () => 0,
        document: {
            body: { appendChild: (node) => appended.push(node) },
            getElementById: () => null,
            createElement: () => ({
                style: {}, setAttribute() {}, append() {}, addEventListener() {}, textContent: '',
            }),
            addEventListener() {},
        },
        listeners,
        appended,
    };
    Object.defineProperty(win, 'localStorage', { configurable: true, value: new MemoryStorage(local) });
    return win;
};

const okResponse = (body) => ({ ok: true, status: 200, json: async () => body });

test('код из адреса и ссылка на вкладку', () => {
    assert.equal(readViewAsCode(`?view_as=${CODE}`), CODE);
    assert.equal(readViewAsCode('?view_as=short'), '');
    assert.equal(readViewAsCode('?view=tasks'), '');
    assert.equal(buildViewAsUrl('https://icorehub.kz/?view=tasks&tasks_board=all#x', CODE), `https://icorehub.kz/?view_as=${CODE}`);
    assert.equal(stripViewAsParam(`https://icorehub.kz/OTP?view_as=${CODE}&view=tasks`), '/OTP?view=tasks');
});

test('хранилище вкладки — свои ключи в sessionStorage, чужих не видно', () => {
    const backing = new MemoryStorage({ unrelated: '1' });
    const store = createScopedStorage(backing, 'p:');
    store.setItem('otp_access_token', 't');
    assert.equal(backing.getItem('p:otp_access_token'), 't');
    assert.equal(store.getItem('unrelated'), null);
    assert.equal(store.length, 1);
    assert.equal(store.key(0), 'otp_access_token');
    store.clear();
    assert.equal(store.length, 0);
    assert.equal(backing.getItem('unrelated'), '1');
});

test('обычная вкладка не трогается', async () => {
    const win = fakeWindow({ search: '?view=tasks', local: { otp_access_token: 'admin' } });
    const result = await runViewAsBoot(win, 'https://api');
    assert.deepEqual(result, { active: false, halt: false });
    assert.equal(win.localStorage.getItem('otp_access_token'), 'admin');
    assert.equal(win.fetchCalls.length, 0);
});

test('ссылка меняется на сеанс, токены — во вкладке, вход суперадмина цел', async () => {
    const realLocal = new MemoryStorage({ otp_access_token: 'admin-access', user: '{"id":448}' });
    const win = fakeWindow({
        search: `?view_as=${CODE}`,
        // Браузер мог скопировать sessionStorage вкладки суперадмина — его токены должны уйти.
        session: { otp_access_token: 'admin-copy', otp_refresh_token: 'admin-copy' },
        exchange: okResponse({
            access_token: 'view-access', refresh_token: 'view-refresh', user: { id: 202, name: 'Супервайзерова Айгерим' },
            view_as: { user_name: 'Супервайзерова Айгерим', admin_name: 'Суперадминов Сергей', expires_at: '2026-12-01T16:40:00+00:00' },
        }),
    });
    Object.defineProperty(win, 'localStorage', { configurable: true, value: realLocal });

    const result = await runViewAsBoot(win, 'https://api');
    assert.deepEqual(result, { active: true, halt: false });
    const [call] = win.fetchCalls;
    assert.equal(call.url, 'https://api/api/auth/view_as/exchange');
    assert.equal(call.init.credentials, 'omit');
    assert.deepEqual(JSON.parse(call.init.body), { code: CODE });

    assert.equal(win.localStorage.getItem('otp_access_token'), 'view-access');
    assert.equal(win.localStorage.getItem('otp_auth_transport'), 'bearer');
    assert.equal(JSON.parse(win.localStorage.getItem('user')).id, 202);
    assert.equal(realLocal.getItem('otp_access_token'), 'admin-access');
    assert.equal(realLocal.getItem('user'), '{"id":448}');
    assert.equal(win.sessionStorage.getItem('otp_access_token'), null);
    assert.equal(readViewAsFlag(win.sessionStorage).user_name, 'Супервайзерова Айгерим');
    assert.equal(win.location.search, '');
    assert.ok(win.listeners.some((l) => l.type === 'storage' && l.capture === true));
    assert.equal(win.appended.length, 1);
});

test('недействительная ссылка — портал не рисуется', async () => {
    const win = fakeWindow({
        search: `?view_as=${CODE}`,
        exchange: { ok: false, status: 410, json: async () => ({ error: 'Ссылка просмотра недействительна' }) },
    });
    assert.deepEqual(await runViewAsBoot(win, 'https://api'), { active: true, halt: true });
});

test('сеанс кончился — вкладка уходит в обычный портал', async () => {
    const win = fakeWindow({
        search: '?view=tasks&auth_reload=1',
        session: { [VIEW_AS_FLAG_KEY]: JSON.stringify({ user_name: 'Супервайзерова Айгерим' }) },
    });
    const result = await runViewAsBoot(win, 'https://api');
    assert.deepEqual(result, { active: true, halt: true });
    assert.equal(win.sessionStorage.getItem(VIEW_AS_FLAG_KEY), null);
    assert.equal(win.location.replaced, '/?view=tasks&auth_reload=1');
    AUTH_KEYS.forEach((key) => assert.equal(win.sessionStorage.getItem(key), null));
});

test('полоса говорит, чей это портал и до какого времени', () => {
    const text = bannerText({ user_name: 'Супервайзерова Айгерим', expires_at: '2026-12-01T16:40:00+00:00' });
    assert.match(text, /^Просмотр как: Супервайзерова Айгерим · только просмотр · до \d\d:\d\d$/);
    assert.equal(bannerText({}), 'Просмотр как: сотрудник · только просмотр');
});
