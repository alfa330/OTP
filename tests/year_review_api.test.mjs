// «Итоги года»: кэш ответа — только того, кто вошёл. Выход из портала страницу не перезагружает:
// 14.12.2026 на стенде супервайзер чатников увидел итоги супервайзера линии, вошедшего перед ним.

import test from 'node:test';
import assert from 'node:assert/strict';
import axios from 'axios';

import { fetchYearReview } from '../src/components/year_review/yearReviewApi.js';

const API = 'http://api.test';

function stubAxios(answer) {
    const calls = [];
    const original = axios.get;
    axios.get = async (url, options) => {
        calls.push({ url, ...options });
        return { data: answer(options) };
    };
    return { calls, restore: () => { axios.get = original; } };
}

// Сервер отвечает итогами того, чей токен в заголовке.
const headersOf = (token) => () => ({ Authorization: `Bearer ${token}` });
const byToken = (options) => ({ who: options.headers.Authorization.replace('Bearer ', '') });

test('баннер и истории одной учётки — один запрос', async () => {
    const stub = stubAxios(byToken);
    try {
        const first = await fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('timur'), viewerId: 31 });
        const second = await fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('timur'), viewerId: 31 });
        assert.equal(first.who, 'timur');
        assert.equal(second, first);
        assert.equal(stub.calls.length, 1);
    } finally {
        stub.restore();
    }
});

test('другая учётка без перезагрузки страницы получает свои итоги, а не прошлого', async () => {
    const stub = stubAxios(byToken);
    try {
        await fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('timur'), viewerId: 131 });
        const alina = await fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('alina'), viewerId: 132 });
        assert.equal(alina.who, 'alina');
        // Вернулся первый — его итоги запрашиваются заново: кэш прошлого вошедшего стёрт целиком.
        const again = await fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('timur'), viewerId: '131' });
        assert.equal(again.who, 'timur');
        assert.equal(stub.calls.length, 3);
    } finally {
        stub.restore();
    }
});

test('без id вошедшего ответ не кэшируется', async () => {
    const stub = stubAxios(byToken);
    try {
        await fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('timur') });
        const next = await fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('alina') });
        assert.equal(next.who, 'alina');
        assert.equal(stub.calls.length, 2);
    } finally {
        stub.restore();
    }
});

test('просмотр чужих итогов админом и год — в запросе и в ключе кэша', async () => {
    const stub = stubAxios((options) => ({ params: options.params }));
    try {
        const own = await fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('admin'), viewerId: 1 });
        const other = await fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('admin'), viewerId: 1, operatorId: 17, year: 2025 });
        assert.deepEqual(own.params, {});
        assert.deepEqual(other.params, { operator_id: 17, year: 2025 });
        assert.equal(stub.calls[0].url, `${API}/api/year_review`);
        assert.equal(stub.calls.length, 2);
    } finally {
        stub.restore();
    }
});

test('ошибка не кэшируется: следующий запрос идёт на сервер', async () => {
    let fail = true;
    const original = axios.get;
    let count = 0;
    axios.get = async () => {
        count += 1;
        if (fail) throw Object.assign(new Error('503'), { response: { status: 503 } });
        return { data: { ok: true } };
    };
    try {
        await assert.rejects(fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('x'), viewerId: 77 }));
        fail = false;
        const answer = await fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('x'), viewerId: 77 });
        assert.equal(answer.ok, true);
        assert.equal(count, 2);
    } finally {
        axios.get = original;
    }
});

test('«итогов для вас нет» помнится до перезагрузки: баннер в «Моих часах» и «Профиле» не спрашивает заново', async () => {
    const original = axios.get;
    let count = 0;
    axios.get = async () => {
        count += 1;
        throw Object.assign(new Error('404'), { response: { status: 404, data: { code: 'YEAR_REVIEW_NOT_AVAILABLE' } } });
    };
    try {
        await assert.rejects(fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('tez'), viewerId: 88 }));
        await assert.rejects(fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('tez'), viewerId: 88 }));
        assert.equal(count, 1);
        // Другой вошедший — спрашивает сам.
        await assert.rejects(fetchYearReview({ apiBaseUrl: API, withAccessTokenHeader: headersOf('sv'), viewerId: 89 }));
        assert.equal(count, 2);
    } finally {
        axios.get = original;
    }
});

test('список «Кому показываются»: показ и скрытие — свои запросы, без кэша', async () => {
    const { fetchYearReviewAudience, lookupYearReviewPeople, saveYearReviewPerson, saveYearReviewShow } = await import('../src/components/year_review/yearReviewApi.js');
    const calls = [];
    const originalGet = axios.get;
    const originalPost = axios.post;
    axios.get = async (url, options) => {
        calls.push(['get', url, options.params ? options.params : options.headers]);
        return { data: { year: 2026, enabled: false, people: options.params ? [{ id: 9 }] : [] } };
    };
    axios.post = async (url, body, options) => {
        calls.push(['post', url, body, options.headers]);
        return { data: body };
    };
    try {
        const listing = await fetchYearReviewAudience({ apiBaseUrl: API, withAccessTokenHeader: headersOf('admin') });
        await fetchYearReviewAudience({ apiBaseUrl: API, withAccessTokenHeader: headersOf('admin') });
        await saveYearReviewShow({ apiBaseUrl: API, withAccessTokenHeader: headersOf('admin'), enabled: 1 });
        await saveYearReviewPerson({ apiBaseUrl: API, withAccessTokenHeader: headersOf('admin'), personId: '41', show: false });
        const found = await lookupYearReviewPeople({ apiBaseUrl: API, withAccessTokenHeader: headersOf('admin'), query: 'Азан' });
        assert.equal(listing.enabled, false);
        assert.deepEqual(found, [{ id: 9 }]);
        assert.deepEqual(calls.map((call) => call.slice(0, 3)), [
            ['get', `${API}/api/year_review/audience`, { Authorization: 'Bearer admin' }],
            ['get', `${API}/api/year_review/audience`, { Authorization: 'Bearer admin' }],
            ['post', `${API}/api/year_review/audience/settings`, { enabled: true }],
            // show — новый сервер; hidden — сервер до 15.12 (фронт Pages выезжает раньше сервера).
            ['post', `${API}/api/year_review/audience/41`, { show: false, hidden: true }],
            ['get', `${API}/api/year_review/audience/lookup`, { q: 'Азан' }],
        ]);
    } finally {
        axios.get = originalGet;
        axios.post = originalPost;
    }
});

test('музыка историй: админ отправляет файл формой на /api/year_review/music', async () => {
    const { uploadYearReviewMusic } = await import('../src/components/year_review/yearReviewApi.js');
    const original = axios.post;
    let seen = null;
    axios.post = async (url, body, options) => {
        seen = { url, body, headers: options.headers };
        return { data: { music: true, size: 3 } };
    };
    try {
        const file = new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/mp4' });
        const answer = await uploadYearReviewMusic({ apiBaseUrl: API, withAccessTokenHeader: headersOf('admin'), file });
        assert.deepEqual(answer, { music: true, size: 3 });
        assert.equal(seen.url, `${API}/api/year_review/music`);
        assert.ok(seen.body instanceof FormData);
        assert.equal(seen.body.get('file').size, 3);
        assert.deepEqual(seen.headers, { Authorization: 'Bearer admin' });
    } finally {
        axios.post = original;
    }
});
