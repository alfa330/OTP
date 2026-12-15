// «Итоги года» → «Кому показываются»: страницы списка (владелец 15.12.2026: «пагинацию реализуй тоже»).

import test from 'node:test';
import assert from 'node:assert/strict';

import { AUDIENCE_PAGE_SIZE, audiencePage } from '../src/components/year_review/audienceList.js';

const people = [
    ...Array.from({ length: 3 }, (_, index) => ({ id: 100 + index, department: 'other' })),
    ...Array.from({ length: 60 }, (_, index) => ({ id: index + 1, department: 'op' })),
    ...Array.from({ length: 55 }, (_, index) => ({ id: 200 + index, department: 'szov' })),
];

test('страницы по 50: СЗоВ, потом ОП, потом добавленные вручную — подряд', () => {
    assert.equal(AUDIENCE_PAGE_SIZE, 50);
    const first = audiencePage(people, 1);
    assert.deepEqual([first.page, first.pageCount, first.total, first.from, first.to], [1, 3, 118, 1, 50]);
    assert.ok(first.items.every((person) => person.department === 'szov'));
    const second = audiencePage(people, 2);
    assert.deepEqual(second.items.map((person) => person.department).slice(0, 6), ['szov', 'szov', 'szov', 'szov', 'szov', 'op']);
    const last = audiencePage(people, 3);
    assert.deepEqual([last.from, last.to, last.items.length], [101, 118, 18]);
    assert.deepEqual(last.items.slice(-3).map((person) => person.id), [100, 101, 102]);
});

test('страница за пределами — ближайшая настоящая; пустой список — одна пустая страница', () => {
    assert.equal(audiencePage(people, 9).page, 3);
    assert.equal(audiencePage(people, 0).page, 1);
    assert.deepEqual(audiencePage([], 1), { items: [], page: 1, pageCount: 1, total: 0, from: 0, to: 0 });
    // Человек без известного раздела в списке не теряется молча — его просто нет на странице (разделы — правило сервера).
    assert.equal(audiencePage([{ id: 1, department: 'tez' }], 1).total, 0);
});
