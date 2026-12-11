// Анкета кандидата по QR (задача IC-373): правила страницы icorehub.kz/job (src/job/jobForm.js) и решение задачи на
// вычисление (src/job/pow.js) — хеш сверяется с node:crypto, решение — с тем, как задачу проверяет сервер.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash, randomBytes } from 'node:crypto';

import {
    APPLIED_DAYS, ERRORS, HONEYPOT_FIELD, LANGUAGES, SHIFTS, ageValue, appliedFrom, appliedRecord, emptyForm, firstErrorField,
    firstName, formatPhone, payloadOf,
    phoneDigits, toggleShift, validateForm,
} from '../src/job/jobForm.js';
import { searchRange, sha256Hex, solveChallenge } from '../src/job/pow.js';

const good = () => ({ ...emptyForm(), name: 'Алия', phone: '7771234567', age: '19', languages: 'both', shifts: ['evening'], consent: true });

test('a filled form has no errors and is sent with +7 and the honeypot', () => {
    assert.deepEqual(validateForm(good()), {});
    const proof = { salt: 's', challenge: 'c', signature: 'g', number: 1 };
    assert.deepEqual(payloadOf({ ...good(), name: '  Алия   Серикова ' }, proof), {
        form: { name: 'Алия Серикова', phone: '+77771234567', age: '19', languages: 'both', shifts: ['evening'],
                consent: true, [HONEYPOT_FIELD]: '' },
        proof,
    });
});

test('every empty field is red, in page order', () => {
    const errors = validateForm(emptyForm());
    assert.deepEqual(errors, {
        name: ERRORS.name, phone: ERRORS.phone, age: ERRORS.age, languages: ERRORS.languages, shifts: ERRORS.shifts,
        consent: ERRORS.consent,
    });
    assert.equal(firstErrorField(errors), 'age');          // сначала три вопроса, потом контакты — как на странице
    assert.equal(firstErrorField({ shifts: 'x', age: 'y' }), 'age');
    assert.equal(firstErrorField({}), null);
});

test('names: letters of any alphabet, no digits or links', () => {
    for (const name of ['Айгерім', 'Әсем Қайратқызы', 'Анна-Мария', "O'Neil", 'А. Серикова', 'Nurlan']) {
        assert.equal(validateForm({ ...good(), name }).name, undefined, name);
    }
    for (const name of ['А', 'Алия1', 'http://spam.kz', 'Алия@mail', 'Ⅻ', '..', 'А'.repeat(61)]) {
        assert.equal(validateForm({ ...good(), name }).name, ERRORS.name, name);
    }
});

test('phone: the mask keeps 10 digits after +7, drops 8 and a pasted country code', () => {
    assert.equal(phoneDigits('8 777 123 45 67'), '7771234567');
    assert.equal(phoneDigits('+7 777 123 45 67'), '7771234567');
    assert.equal(phoneDigits('77771234567'), '7771234567');
    assert.equal(phoneDigits('777123456789'), '7771234567');
    // Лишняя цифра в заполненном поле не встаёт и номер не сдвигает; в пустое поле так вставили номер с кодом страны.
    assert.equal(phoneDigits('777 123 45 678', '7771234567'), '7771234567');
    assert.equal(phoneDigits('77771234567', ''), '7771234567');
    assert.equal(phoneDigits('8'), '');
    assert.equal(formatPhone('7771234567'), '777 123 45 67');
    assert.equal(formatPhone('77712'), '777 12');
    assert.equal(formatPhone(''), '');
    assert.equal(validateForm({ ...good(), phone: '9161234567' }).phone, ERRORS.phone);
    assert.equal(validateForm({ ...good(), phone: '777123' }).phone, ERRORS.phone);
});

test('age: digits only, 14 to 80', () => {
    assert.equal(ageValue('19 лет'), '19');
    assert.equal(ageValue('123'), '12');
    assert.equal(validateForm({ ...good(), age: '' }).age, ERRORS.age);
    assert.equal(validateForm({ ...good(), age: '13' }).age, ERRORS.age_range);
    assert.equal(validateForm({ ...good(), age: '17' }).age, undefined);   // младше 18 — пометка у рекрутера, не ошибка
});

test('choices: one language answer, at least one shift, consent required', () => {
    assert.deepEqual(LANGUAGES.map((item) => item.code), ['both', 'ru', 'kk']);
    assert.equal(validateForm({ ...good(), languages: null }).languages, ERRORS.languages);
    assert.deepEqual(toggleShift(['night'], 'morning'), ['morning', 'night']);
    assert.deepEqual(toggleShift(['morning', 'night'], 'morning'), ['night']);
    assert.deepEqual(SHIFTS.map((item) => item.code), ['morning', 'day', 'evening', 'night', 'any']);
    // «В любое время» и отдельные смены взаимоисключающие (владелец 11.12.2026).
    assert.deepEqual(toggleShift(['morning', 'night'], 'any'), ['any']);
    assert.deepEqual(toggleShift(['any'], 'day'), ['day']);
    assert.deepEqual(toggleShift(['any'], 'any'), []);
    // У каждой смены — примерное время под названием (владелец 11.12.2026); в ответ оно не уходит.
    assert.deepEqual(SHIFTS.map((item) => item.time), ['10:00–14:00', '14:00–18:00', '17:00–21:00', 'после 21:00', 'подойдёт любая смена']);
    assert.deepEqual(payloadOf({ ...good(), shifts: toggleShift(['night'], 'morning') }).form.shifts, ['morning', 'night']);
    assert.equal(validateForm({ ...good(), shifts: [] }).shifts, ERRORS.shifts);
    assert.equal(validateForm({ ...good(), consent: false }).consent, ERRORS.consent);
    assert.equal(firstName('  Алия  Серикова'), 'Алия');
});

test('own SHA-256 equals node:crypto on every length up to several blocks', () => {
    for (let length = 0; length < 200; length += 1) {
        const text = randomBytes(length).toString('base64').slice(0, length);
        assert.equal(sha256Hex(text), createHash('sha256').update(text).digest('hex'), `length ${length}`);
    }
    assert.throws(() => sha256Hex('не ASCII'));
});

const challengeFor = (number, maxnumber) => {
    const salt = `${randomBytes(12).toString('hex')}.${Math.floor(Date.now() / 1000)}.${maxnumber}.`;
    return { algorithm: 'SHA-256', salt, maxnumber, signature: 'f'.repeat(64),
             challenge: createHash('sha256').update(salt + String(number)).digest('hex') };
};

test('the solver finds the number the server hid, at the edges too', async () => {
    for (const [number, maxnumber] of [[0, 5000], [4321, 5000], [5000, 5000], [999_999, 1_000_000]]) {
        const challenge = challengeFor(number, maxnumber);
        assert.equal(await solveChallenge(challenge), number);
    }
    const challenge = challengeFor(7, 10);
    assert.equal(searchRange(challenge, 0, 6), -1);
    assert.equal(searchRange(challenge, 7, 7), 7);
});

test('the solver gives up on an unsolvable task and stops when aborted', async () => {
    const challenge = { ...challengeFor(1, 100), challenge: '0'.repeat(64) };
    await assert.rejects(solveChallenge(challenge), /не найдено/);
    await assert.rejects(solveChallenge({ ...challenge, maxnumber: -1 }), /неверная задача/);
    const abort = new AbortController();
    abort.abort();
    await assert.rejects(solveChallenge(challengeFor(50_000, 60_000), { signal: abort.signal }), { name: 'AbortError' });
});

test('one application per device: remembered for 30 days, junk and future records are ignored (owner 11.12.2026)', () => {
    const day = 24 * 60 * 60 * 1000;
    const now = Date.UTC(2026, 11, 11, 9);
    assert.equal(APPLIED_DAYS, 30);
    assert.deepEqual(appliedFrom(appliedRecord('Алия', now), now), { name: 'Алия' });
    assert.deepEqual(appliedFrom(appliedRecord('Алия', now - 29 * day), now), { name: 'Алия' });
    assert.equal(appliedFrom(appliedRecord('Алия', now - 31 * day), now), null);         // месяц прошёл — можно снова
    assert.equal(appliedFrom(appliedRecord('Алия', now + 3 * day), now), null);          // часы переводили — не верим
    assert.deepEqual(appliedFrom(appliedRecord('', now), now), { name: '' });
    assert.equal(appliedFrom(appliedRecord('я'.repeat(100), now), now).name.length, 40);
    for (const junk of [null, '', 'не json', '{}', '{"at":"вчера"}', '[]']) assert.equal(appliedFrom(junk, now), null, junk);
});

