/*
 * Две просьбы владельца 01.12.2026 по разделу «Вики»:
 *
 *   1. «при создании статьи по умолчанию сразу выводилось общий отдел - общий
 *      сотрудник» — поле «Разделы» новой статьи заполнено общим разделом сразу;
 *   2. «чтобы был виден путь к файлу, то есть как мы сюда попали» — путь
 *      статьи над её заголовком.
 *
 * Здесь — чистые правила обеих (sectionPicker.js, articlePlace.js), без
 * браузера. Фикстура повторяет боевое дерево пространства «Таксопарки»: общий
 * отдел и две ветки-близнеца СЗоВ и ОП с одинаковыми «Оператор».
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import {
    defaultSectionFor, defaultSectionId, replaceDefaultSection,
} from '../src/components/wiki/sectionPicker.js';
import { articlePlace, placeCrumbs } from '../src/components/wiki/articlePlace.js';

const can = (create) => ({ can_read: true, can_create: create });

// Порядок — как отдаёт /structure: пространство, место в ветке, номер.
const SECTIONS = [
    { id: 7, space_id: 1, parent_section_id: null, name: 'Общий отдел', slug: 'obschiy-otdel', status: 'active', position: 0, permissions: can(true) },
    { id: 8, space_id: 1, parent_section_id: 7, name: 'Общий сотрудник', slug: 'obschiy-sotrudnik', status: 'active', position: 0, permissions: can(true) },
    { id: 2, space_id: 1, parent_section_id: null, name: 'СЗоВ', slug: 'szov', status: 'active', position: 1, permissions: can(true) },
    { id: 4, space_id: 1, parent_section_id: 2, name: 'Оператор', slug: 'szov-operator', status: 'active', position: 0, permissions: can(true) },
    { id: 30, space_id: 1, parent_section_id: null, name: 'ОП', slug: 'op', status: 'active', position: 2, permissions: can(true) },
    { id: 31, space_id: 1, parent_section_id: 30, name: 'Оператор', slug: 'op-operator', status: 'active', position: 0, permissions: can(true) },
];
const SPACES = [{ id: 1, name: 'Таксопарки', status: 'active' }];

const names = (place) => (place ? [place.space?.name, ...place.sections.map((s) => s.name)] : null);

/* ── Раздел новой статьи по умолчанию ──────────────────────────────────────── */

test('по умолчанию — «Общий отдел › Общий сотрудник»', () => {
    assert.equal(defaultSectionId(SECTIONS), 8);
    assert.equal(defaultSectionFor(SECTIONS), 8);
});

test('слаг важнее имени родителя — как у сервера (wiki/edit.py: default_section_id)', () => {
    // «Новички» стоят в «Общем отделе» выше по месту — и всё равно проигрывают слагу.
    const handMade = [
        { id: 50, space_id: 1, parent_section_id: 7, name: 'Новички', slug: 'novichki', status: 'active', position: -1 },
        ...SECTIONS,
    ];
    assert.equal(defaultSectionId(handMade), 8);
    // Слага нет вовсе — запасной путь по имени родителя «Общий отдел», внутри — по месту.
    const noSlug = handMade.map((s) => (s.id === 8 ? { ...s, slug: 'renamed' } : s));
    assert.equal(defaultSectionId(noSlug), 50);
});

test('архивный общий раздел не предлагается', () => {
    const archived = SECTIONS.map((s) => (s.id === 8 ? { ...s, status: 'archived' } : s));
    assert.equal(defaultSectionId(archived), null);
});

test('без права писать в общий раздел поле его не подставляет', () => {
    // Сервер спросит can_create и на общем разделе: подставленная плашка
    // кончилась бы отказом при сохранении.
    const noRight = SECTIONS.map((s) => (s.id === 8 ? { ...s, permissions: can(false) } : s));
    assert.equal(defaultSectionId(noRight), 8);
    assert.equal(defaultSectionFor(noRight), null);
});

test('права ещё не пришли — подставляем, как и выпадашка редактора', () => {
    const unknown = SECTIONS.map(({ permissions, ...rest }) => rest);
    assert.equal(defaultSectionFor(unknown), 8);
});

test('в чужом пространстве общего раздела нет — нет и подстановки', () => {
    assert.equal(defaultSectionFor(SECTIONS.filter((s) => s.id !== 8 && s.id !== 7)), null);
    assert.equal(defaultSectionFor([]), null);
    assert.equal(defaultSectionFor(null), null);
});

/* ── Выбор поверх подставленного ───────────────────────────────────────────── */

test('выбор другой ветки ЗАМЕНЯЕТ подставленный общий раздел', () => {
    // Иначе статья отдела ложилась бы ещё и в «Общий сотрудник» — те самые
    // дубли, что снимали руками 04.11.2026.
    assert.deepEqual(replaceDefaultSection([8], [8, 4], 8), [4]);
    assert.deepEqual(replaceDefaultSection(['8'], ['8', 4], 8), [4]);
});

test('снятая плашка общего раздела — пустое поле', () => {
    assert.deepEqual(replaceDefaultSection([8], [], 8), []);
});

test('если общий уже был не один, выбор работает как обычно', () => {
    assert.deepEqual(replaceDefaultSection([4], [4, 8], 8), [4, 8]);
    assert.deepEqual(replaceDefaultSection([8, 4], [8, 4, 31], 8), [8, 4, 31]);
});

test('без раздела по умолчанию выбор не трогается', () => {
    assert.deepEqual(replaceDefaultSection([8], [8, 4], null), [8, 4]);
    assert.deepEqual(replaceDefaultSection([], [4], undefined), [4]);
});

/* ── Путь статьи ───────────────────────────────────────────────────────────── */

test('путь — пространство и ветка до раздела статьи', () => {
    assert.deepEqual(names(articlePlace([8], SECTIONS, SPACES)),
        ['Таксопарки', 'Общий отдел', 'Общий сотрудник']);
});

test('статья в нескольких разделах: путь — тот, каким пришли', () => {
    // Открыли из «Оператора» ОП — путь ОП, хотя статья лежит и у СЗоВ.
    assert.deepEqual(names(articlePlace([4, 31], SECTIONS, SPACES, 31)),
        ['Таксопарки', 'ОП', 'Оператор']);
    assert.deepEqual(names(articlePlace([4, 31], SECTIONS, SPACES, '4')),
        ['Таксопарки', 'СЗоВ', 'Оператор']);
});

test('без раздела-источника — первый по порядку оглавления', () => {
    // В section_ids порядок любой — путь от него не зависит.
    assert.deepEqual(names(articlePlace([31, 4], SECTIONS, SPACES)),
        ['Таксопарки', 'СЗоВ', 'Оператор']);
    assert.deepEqual(names(articlePlace([31, 8], SECTIONS, SPACES)),
        ['Таксопарки', 'Общий отдел', 'Общий сотрудник']);
});

test('раздел-источник, где статьи нет, пути не меняет', () => {
    assert.deepEqual(names(articlePlace([4], SECTIONS, SPACES, 31)),
        ['Таксопарки', 'СЗоВ', 'Оператор']);
});

test('невидимый родитель в путь не попадает — путь начинается, как в оглавлении', () => {
    // Человеку «СЗоВ» не открыт: в оглавлении «Оператор» стоит в корне, и
    // путь называет ровно это — чужой раздел не раскрывается даже именем.
    const reader = SECTIONS.filter((s) => s.id !== 2);
    assert.deepEqual(names(articlePlace([4], reader, SPACES)), ['Таксопарки', 'Оператор']);
});

test('ни одного видимого раздела статьи — пути нет', () => {
    assert.equal(articlePlace([999], SECTIONS, SPACES), null);
    assert.equal(articlePlace([], SECTIONS, SPACES), null);
    assert.equal(articlePlace(undefined, SECTIONS, SPACES), null);
    assert.equal(articlePlace([8], null, SPACES), null);
    assert.deepEqual(placeCrumbs(null), []);
});

test('звенья: пространство ведёт к оглавлению, раздел — к своей строке', () => {
    const crumbs = placeCrumbs(articlePlace([8], SECTIONS, SPACES));
    assert.deepEqual(crumbs.map((c) => [c.label, c.spaceId, c.sectionId]), [
        ['Таксопарки', 1, null],
        ['Общий отдел', 1, 7],
        ['Общий сотрудник', 1, 8],
    ]);
    assert.equal(new Set(crumbs.map((c) => c.key)).size, crumbs.length, 'ключи звеньев повторяются');
});

test('пространство без имени звеном не становится', () => {
    const crumbs = placeCrumbs(articlePlace([8], SECTIONS, []));
    assert.deepEqual(crumbs.map((c) => c.label), ['Общий отдел', 'Общий сотрудник']);
});
