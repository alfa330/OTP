// Анкета по QR (IC-373): тексты на русском и казахском (src/job/i18n.js) — полнота и выбор языка.
import test from 'node:test';
import assert from 'node:assert/strict';

import { ERRORS, LANGUAGES, SHIFTS } from '../src/job/jobForm.js';
import { LANGS, LANG_LABELS, TEXTS, errorText, langFrom } from '../src/job/i18n.js';

const shape = (value) => {
    if (typeof value === 'function') return 'function';
    if (Array.isArray(value)) return value.map(shape);
    if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, shape(item)]));
    return typeof value;
};

test('both languages have the same texts, nothing left empty', () => {
    assert.deepEqual(LANGS, ['ru', 'kk']);
    assert.deepEqual(Object.keys(LANG_LABELS), LANGS);
    assert.deepEqual(shape(TEXTS.kk), shape(TEXTS.ru));
    const strings = (value) => (typeof value === 'string' ? [value]
        : value && typeof value === 'object' ? Object.values(value).flatMap(strings) : []);
    for (const lang of LANGS) {
        for (const text of strings(TEXTS[lang])) assert.ok(text.trim(), `${lang}: пустая строка`);
    }
});

test('russian answers and errors are the server ones; kazakh covers every code', () => {
    assert.deepEqual(TEXTS.ru.languages, Object.fromEntries(LANGUAGES.map((item) => [item.code, item.label])));
    assert.deepEqual(TEXTS.ru.shifts, Object.fromEntries(SHIFTS.map((item) => [item.code, { label: item.label, time: item.time }])));
    assert.deepEqual(TEXTS.ru.errors, ERRORS);
    assert.deepEqual(Object.keys(TEXTS.kk.languages), LANGUAGES.map((item) => item.code));
    assert.deepEqual(Object.keys(TEXTS.kk.shifts), SHIFTS.map((item) => item.code));
    assert.deepEqual(Object.keys(TEXTS.kk.errors), Object.keys(ERRORS));
    assert.equal(TEXTS.kk.steps.length, TEXTS.ru.steps.length);
    // Казахский — правда перевод, а не копия: вопросы шагов отличаются.
    TEXTS.kk.steps.forEach((step, index) => assert.notEqual(step.title, TEXTS.ru.steps[index].title));
});

test('server error texts are shown in the chosen language, unknown ones as they are', () => {
    for (const [key, text] of Object.entries(ERRORS)) {
        assert.equal(errorText('kk', text), TEXTS.kk.errors[key]);
        assert.equal(errorText('ru', text), text);
    }
    assert.equal(errorText('kk', 'Что-то новое с сервера'), 'Что-то новое с сервера');
});

test('language: link first, then the earlier choice, then the phone settings', () => {
    assert.equal(langFrom('ru', ['ru-RU'], 'kk'), 'kk');           // QR казахской карточки
    assert.equal(langFrom('kk', ['ru-RU'], null), 'kk');           // выбирал раньше
    assert.equal(langFrom(null, ['kk-KZ', 'ru-RU']), 'kk');        // телефон на казахском
    assert.equal(langFrom(null, ['ru-RU', 'kk-KZ']), 'ru');        // первым русский
    assert.equal(langFrom(null, ['en-US']), 'ru');
    assert.equal(langFrom(null, []), 'ru');
    assert.equal(langFrom('de', [undefined], 'xx'), 'ru');         // мусор не в счёт
});

test('the thank-you text keeps the dash with its word in both languages', () => {
    for (const lang of LANGS) {
        for (const already of [false, true]) assert.match(TEXTS[lang].done(already), /\u00A0—/u, `${lang} ${already}`);
    }
    assert.notEqual(TEXTS.kk.done(true), TEXTS.kk.done(false));
    assert.match(TEXTS.ru.progress(2, 4), /2.*4/u);
    assert.match(TEXTS.kk.progress(2, 4), /4.*2/u);
});
