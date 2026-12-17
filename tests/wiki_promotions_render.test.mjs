/*
 * «Акции» на вкладке «Парки»: список и форма рисуются настоящими компонентами через
 * react-dom/server (браузера в тестах нет). Ловит то, что сборка пропускает: обращение
 * к необъявленному значению на первом рендере, пустой словарь, чужую кнопку у читателя.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { buildSync } = require('esbuild');
const { mkdirSync } = require('node:fs');
const { join } = require('node:path');
const { fileURLToPath } = require('node:url');

async function load(name) {
    const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
    mkdirSync(dir, { recursive: true });
    const outfile = join(dir, `${name}.promotions.mjs`);
    buildSync({
        entryPoints: [fileURLToPath(new URL(`../src/components/wiki/${name}.jsx`, import.meta.url))],
        bundle: true, format: 'esm', target: 'node18', outfile,
        external: ['react', 'react-dom', 'axios', 'lucide-react'],
        loader: { '.jsx': 'jsx' }, logLevel: 'silent',
    });
    return (await import(`file://${outfile.replace(/\\/g, '/')}`)).default;
}

const WikiPromotions = await load('WikiPromotions');
const PromotionEditor = await load('PromotionEditor');

const VOCABULARY = {
    audience: [{ value: 'new', label: 'Новые' }], profiles: [{ value: 'courier_foot', label: 'Пешие курьеры' }],
};
const PARKS = [{ id: 1, name: 'iTaxi', status: 'active' }, { id: 13, name: 'Eki Dongelek', status: 'active' }];
const PROMO = {
    id: 3, title: 'Быстрый старт', condition: '20 поездок за 3 дня', reward_amount: 5000, reward_text: null,
    how_to_join: 'Подключает оператор', description: null, parks_mode: 'except', picked_park_ids: [13],
    cities: ['Тестбург'], city_ids: [7], audience: ['new'], profiles: [], valid_from: '2026-08-01', valid_to: null,
    state: 'running',
};
const list = (props) => renderToStaticMarkup(React.createElement(WikiPromotions, {
    base: '/api/wiki', req: {}, toast: () => {}, items: [PROMO], parks: PARKS, cities: [], vocabulary: VOCABULARY,
    canManage: true, onChanged: () => {}, ...props,
}));
const form = (draft) => renderToStaticMarkup(React.createElement(PromotionEditor, {
    draft, setDraft: () => {}, parks: PARKS, cities: [{ id: 7, name: 'Тестбург' }], vocabulary: VOCABULARY,
}));

test('в строке — название, награда, условие, парки, город, кому и срок', () => {
    const html = list();
    for (const part of ['Быстрый старт', '5\u00a0000\u00a0₸', '20 поездок за 3 дня', 'Все, кроме Eki Dongelek',
                        'Тестбург', 'Новые', 'с 01.08.26']) {
        assert.ok(html.includes(part), part);
    }
    // Подробности — по нажатию: список не должен становиться стеной текста.
    assert.ok(!html.includes('Подключает оператор'));
});

test('читатель видит акции без кнопок правки и без архива', () => {
    const html = list({ canManage: false });
    assert.ok(html.includes('Быстрый старт'));
    for (const part of ['Изменить акцию', 'Убрать в архив', 'Архив', '> Акция<']) {
        assert.ok(!html.includes(part), part);
    }
});

test('пусто и «ничего не нашлось» — разными словами, без словаря экран не падает', () => {
    assert.ok(list({ items: [], vocabulary: null }).includes('Сейчас акций нет'));
    assert.ok(list({ query: 'нет такой' }).includes('Ничего не найдено'));
});

test('форма: выбор парков появляется только у «Все, кроме» и «Только»', () => {
    const blank = { title: '', condition: '', reward_amount: '', reward_text: '', how_to_join: '', description: '',
                    parks_mode: 'all', picked_park_ids: [], city_ids: [], audience: [], profiles: [],
                    valid_from: '', valid_to: '', combinable_group: '', driver_text_ru: '', driver_text_kk: '',
                    operator_notes: '' };
    const plain = form(blank);
    assert.ok(!plain.includes('Выберите парки'));
    assert.ok(plain.includes('Все города') && plain.includes('Без срока'));
    assert.ok(!plain.includes('Заметка оператору'));                 // «Дополнительно» свёрнуто
    assert.ok(form({ ...blank, parks_mode: 'only' }).includes('Выберите парки'));
    const filled = form({ ...blank, parks_mode: 'except', picked_park_ids: [13], city_ids: [7],
                          operator_notes: 'CRM', reward_amount: '5000' });
    for (const part of ['Eki Dongelek', 'Тестбург', 'Заметка оператору', '5\u00a0000']) {
        assert.ok(filled.includes(part), part);
    }
});
