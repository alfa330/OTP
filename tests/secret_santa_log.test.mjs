// «Тайный Санта»: «убрать из игры» и журнал изменений (владелец 08.12.2026) — чистые
// функции экрана: строка журнала, сроки строкой, дни, последствия удаления.
// Сервер — tests/test_secret_santa_exclusions_log.py. Люди выдуманы.

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    LOG_PLAYER_ACTIONS, groupLogByDay, logEntryView, logTime, pairChangeNotes, removalNotes, scheduleText,
} from '../src/components/secret_santa/santaModel.js';

const PEOPLE = { 448: 'Владелец Портала', 2: 'Руслан Ведущий', 5: 'Иванов Иван', 7: 'Петрова Анна', 9: 'Сидоров Пётр' };
const NBSP = ' ';

const entry = (action, extra = {}) => ({ id: 1, at: '2026-12-08T14:32:10', department_id: 1, actor_id: 448,
    action, user_id: 5, target_id: null, details: {}, restored: false, ...extra });

test('ведущий — первым, имя — после двоеточия (без склонения), подробности — бледной строкой', () => {
    const removed = logEntryView(entry('exclude', { details: { joined: true, receiver_id: 7, santa_id: 9 } }), PEOPLE);
    assert.equal(removed.text, 'Владелец Портала убрал(а) из игры: Иванов Иван');
    assert.deepEqual(removed.line, [{ text: 'Владелец Портала убрал(а) из игры: ' }, { name: 'Иванов Иван' }]);
    assert.equal(removed.detail, 'уже вытянул(а): Петрова Анна · его (её) Санта: Сидоров Пётр — вытянет другое имя');
    assert.equal(logEntryView(entry('exclude', { details: { joined: true } }), PEOPLE).detail, 'уже вступил(а) в игру');
    assert.equal(logEntryView(entry('exclude', { details: { joined: false } }), PEOPLE).detail, '');
    assert.equal(logEntryView(entry('restore', { actor_id: 2 }), PEOPLE).text, 'Руслан Ведущий вернул(а) в игру: Иванов Иван');
    const wish = logEntryView(entry('wish_edit', { details: { before: 'Книгу', after: 'Плед' } }), PEOPLE);
    assert.equal(wish.text, 'Владелец Портала изменил(а) пожелание: Иванов Иван');
    assert.equal(wish.detail, '«Книгу» → «Плед»');
    // Восстановленная по данным игры правка — без прежнего текста.
    assert.equal(logEntryView(entry('wish_edit', { details: { after: 'Плед' }, restored: true }), PEOPLE).detail, '«Плед»');
});

test('пары и подарки — «кто → кому», заданная пара — с булавкой', () => {
    const set = logEntryView(entry('preset_set', { target_id: 7, details: { before_id: 9 } }), PEOPLE);
    assert.equal(set.text, 'Владелец Портала задал(а) пару: Иванов Иван → Петрова Анна');
    assert.equal(set.pin, true);
    assert.equal(set.detail, 'было: Сидоров Пётр');
    assert.equal(logEntryView(entry('preset_set', { target_id: 7 }), PEOPLE).detail, '');
    const clear = logEntryView(entry('preset_clear', { details: { before_id: 7 } }), PEOPLE);
    assert.equal(clear.text, 'Владелец Портала снял(а) заданную пару: Иванов Иван — теперь «Случайно»');
    assert.equal(clear.detail, 'было: Петрова Анна');
    assert.equal(logEntryView(entry('gift_mark', { target_id: 7 }), PEOPLE).text,
        'Владелец Портала отметил(а) «Принёс подарок»: Иванов Иван → Петрова Анна');
    assert.equal(logEntryView(entry('gift_unmark', { target_id: 7 }), PEOPLE).text,
        'Владелец Портала снял(а) отметку «Принёс подарок»: Иванов Иван → Петрова Анна');
    assert.equal(logEntryView(entry('late_open'), PEOPLE).text, 'Владелец Портала открыл(а) вступление после срока: Иванов Иван');
    assert.equal(logEntryView(entry('late_close'), PEOPLE).text, 'Владелец Портала закрыл(а) вступление после срока: Иванов Иван');
});

test('участники — от своего имени; пару ушедшего снимает жеребьёвка — «Пара снята»', () => {
    const join = logEntryView(entry('join', { actor_id: 5, details: { late: true } }), PEOPLE);
    assert.equal(join.text, 'Иванов Иван вступил(а) в игру');
    assert.equal(join.detail, 'после срока — вступление открыл ведущий');
    assert.equal(logEntryView(entry('join', { actor_id: 5, details: null }), PEOPLE).detail, '');
    const draw = logEntryView(entry('draw', { actor_id: 5, target_id: 7, details: { preset: true } }), PEOPLE);
    assert.equal(draw.text, 'Иванов Иван вытянул(а) имя: Петрова Анна');
    assert.equal(draw.pin, true);
    const redraw = logEntryView(entry('draw', { actor_id: 5, target_id: 7, details: { replace: true, before_id: 9 } }), PEOPLE);
    assert.equal(redraw.text, 'Иванов Иван вытянул(а) другое имя: Петрова Анна');
    assert.equal(redraw.detail, 'прежний подопечный выбыл: Сидоров Пётр');
    assert.equal(redraw.pin, false);
    const cleared = logEntryView(entry('pair_cleared', { actor_id: null, target_id: 7, details: { reason: 'left' } }), PEOPLE);
    assert.equal(cleared.text, 'Пара снята: Иванов Иван → Петрова Анна');
    assert.equal(cleared.detail, 'дарящий больше не в игре');
    assert.equal(logEntryView(entry('pair_cleared', { actor_id: null, target_id: 7, details: { reason: 'moved' } }), PEOPLE).detail,
        'дарящий переведён(а) в другой отдел');
});

test('сроки и отделы; неизвестный человек и ведущий без учётки', () => {
    const after = { wish_deadline: '2026-12-10', draw_from: '2026-12-15', gift_day: '2026-12-26', gift_limit: 5000 };
    const first = logEntryView(entry('schedule', { user_id: null, details: { before: null, after } }), PEOPLE);
    assert.equal(first.text, 'Владелец Портала назначил(а) сроки игры');
    assert.equal(first.detail, `письма до 10 декабря · жеребьёвка 15 декабря · подарки 26 декабря · сумма до 5${NBSP}000${NBSP}₸`);
    const moved = logEntryView(entry('schedule', {
        user_id: null, details: { before: { ...after, gift_day: '2026-12-25' }, after } }), PEOPLE);
    assert.equal(moved.text, 'Владелец Портала изменил(а) сроки игры');
    assert.ok(moved.detail.endsWith('(было: подарки 25 декабря)'), moved.detail);
    // Время (08.12.2026) — вместе со своим днём: поменяли только время — «было» про жеребьёвку.
    const timed = { ...after, draw_time: '15:00', gift_time: null };
    const atTime = logEntryView(entry('schedule', { user_id: null, details: { before: after, after: timed } }), PEOPLE);
    assert.equal(atTime.detail,
        `письма до 10 декабря · жеребьёвка 15 декабря в 15:00 · подарки 26 декабря · сумма до 5${NBSP}000${NBSP}₸`
        + ' (было: жеребьёвка 15 декабря)');
    assert.equal(logEntryView(entry('department_on', { user_id: null }), PEOPLE).text, 'Владелец Портала включил(а) отдел в игру');
    assert.equal(logEntryView(entry('department_off', { user_id: null }), PEOPLE).text, 'Владелец Портала выключил(а) отдел из игры');
    assert.equal(logEntryView(entry('restore', { actor_id: 777, user_id: 778 }), PEOPLE).text, 'сотрудник вернул(а) в игру: сотрудник');
    assert.equal(logEntryView(entry('department_on', { actor_id: null, user_id: null }), PEOPLE).text, 'Ведущий игры включил(а) отдел в игру');
    assert.equal(logEntryView(entry('something_new'), PEOPLE).text, 'something_new');
});

test('сроки строкой: все поля или только поменявшиеся', () => {
    const values = { wish_deadline: '2026-12-10', draw_from: '2026-12-15', gift_day: '2026-12-25', gift_limit: null };
    assert.equal(scheduleText(values), 'письма до 10 декабря · жеребьёвка 15 декабря · подарки 25 декабря');
    assert.equal(scheduleText(values, ['draw_from']), 'жеребьёвка 15 декабря');
    assert.equal(scheduleText(null), '');
});

test('время и дни журнала', () => {
    assert.equal(logTime('2026-12-08T09:05:41.123'), '09:05');
    assert.equal(logTime(''), '');
    const groups = groupLogByDay([
        { id: 3, at: '2026-12-08T14:00:00' }, { id: 2, at: '2026-12-08T09:00:00' }, { id: 1, at: '2026-12-07T23:59:00' },
    ]);
    assert.deepEqual(groups.map((g) => [g.day, g.entries.map((e) => e.id)]), [['2026-12-08', [3, 2]], ['2026-12-07', [1]]]);
    assert.deepEqual(groupLogByDay(), []);
});

test('что будет, если убрать: вытянутый им коллега и его Санта; ушедших не упоминаем', () => {
    const notes = removalNotes({ joined: true, receiver: { id: 7, name: 'Петрова Анна', in_game: true },
        santa: { id: 9, name: 'Сидоров Пётр', in_game: true } });
    assert.deepEqual(notes, [
        'Уже вытянул(а) Петрова Анна — это имя снова выпадет в жеребьёвке.',
        'Сидоров Пётр уже вытянул(а) его (её) — вытянет другое имя.',
    ]);
    assert.deepEqual(removalNotes({ joined: true, receiver: { name: 'Петрова Анна', in_game: false }, santa: null }),
        ['Уже вступил(а) в игру: подпись и пожелание сохранятся — если вернуть, он(а) снова в игре.']);
    assert.deepEqual(removalNotes({ joined: false }), []);
    assert.deepEqual(removalNotes(null), []);
});

test('действия участников — те же, что у сервера', () => {
    const queries = readFileSync(new URL('../secret_santa/queries.py', import.meta.url), 'utf8');
    const match = /LOG_PLAYER_ACTIONS = \(([^)]*)\)/.exec(queries);
    assert.ok(match);
    assert.deepEqual(match[1].split(',').map((s) => s.trim().replace(/'/g, '')).filter(Boolean), LOG_PLAYER_ACTIONS);
});

// ─── Поменять подопечного после жеребьёвки (владелец 08.12.2026: «даже после
// жеребьёвки можно было поменять людей») ──────────────────────────────────

test('журнал: смена подопечного — «кто → кому», что было и с кем поменялись', () => {
    const swap = logEntryView(entry('pair_change', { target_id: 7, details: { before_id: 9, swap_id: 2, gift_cleared: true } }),
        PEOPLE);
    assert.equal(swap.text, 'Владелец Портала поменял(а) подопечного: Иванов Иван → Петрова Анна');
    assert.equal(swap.detail, 'было: Сидоров Пётр · поменялся(ась) подопечными с Руслан Ведущий · отметка «Принёс подарок» снята');
    assert.equal(swap.pin, false);
    const free = logEntryView(entry('pair_change', { target_id: 7, details: { before_id: 9 } }), PEOPLE);
    assert.equal(free.detail, 'было: Сидоров Пётр');
    assert.equal(LOG_PLAYER_ACTIONS.includes('pair_change'), false);          // действие ведущего
});

// Учёт: 1 → 2, 2 → 3, 3 → 4, 4 → 1 (у 1 и 3 отмечен подарок).
const row = (id, receiver, extra = {}) => ({
    id, name: `Сотрудник ${id}`, joined: true,
    receiver: receiver === null ? null : { id: receiver, name: `Сотрудник ${receiver}`, in_game: true }, ...extra,
});
const CIRCLE = [row(1, 2, { gift: { at: 'x' } }), row(2, 3), row(3, 4, { gift: { at: 'y' } }), row(4, 1)];

test('подтверждение: имя у другого Санты — меняются подопечными, отметки снимутся', () => {
    const { notes, blocked, swapWith } = pairChangeNotes(CIRCLE, 1, 4);
    assert.equal(blocked, '');
    assert.equal(swapWith.id, 3);
    assert.deepEqual(notes, [
        'Сотрудник 1 будет дарить подарок: Сотрудник 4 (сейчас — Сотрудник 2).',
        'Сотрудник 3 будет дарить подарок: Сотрудник 2 (сейчас — Сотрудник 4).',
        'Получится пара «друг другу»: Сотрудник 1 и Сотрудник 4.',
        'Получится пара «друг другу»: Сотрудник 3 и Сотрудник 2.',
        'Отметка «Принёс подарок» у Сотрудник 1 снимется — пара новая.',
        'Отметка «Принёс подарок» у Сотрудник 3 снимется — пара новая.',
        'Каждый увидит нового подопечного в своей карточке; кто чей Санта — по-прежнему тайна.',
    ]);
});

test('подтверждение: другой Санта стал бы дарить сам себе — нельзя', () => {
    const { notes, blocked, swapWith } = pairChangeNotes(CIRCLE, 1, 3);        // 3 у Сотрудника 2 — он подопечный 1
    assert.match(blocked, /^Сотрудник 2 — подопечный\(ая\) у Сотрудник 1: поменявшись, дарил\(а\) бы подарок сам\(а\) себе/);
    assert.equal(swapWith, null);
    assert.deepEqual(notes, ['Сотрудник 1 будет дарить подарок: Сотрудник 3 (сейчас — Сотрудник 2).']);
});

test('подтверждение: свободное имя — прежний подопечный снова выпадет', () => {
    const people = [row(1, 2), row(2, null), row(3, null), row(4, null)];
    const { notes, blocked, swapWith } = pairChangeNotes(people, 1, 3);
    assert.equal(blocked, '');
    assert.equal(swapWith, null);
    assert.deepEqual(notes.slice(0, 2), ['Сотрудник 1 будет дарить подарок: Сотрудник 3 (сейчас — Сотрудник 2).',
        'Сотрудник 2 снова выпадет в жеребьёвке.']);
    assert.deepEqual(pairChangeNotes(people, 2, 3), { notes: [], blocked: '', swapWith: null });   // 2 ещё не тянул
});

test('без жеребьёвки (09.12.2026): сброс — одной строкой со счётом, отметка подарка — без «кому»', () => {
    const off = logEntryView(entry('draw_off', { user_id: null, details: { pairs: 81, presets: 9, gifts: 0 } }), PEOPLE);
    assert.equal(off.text, 'Владелец Портала убрал(а) жеребьёвку: пары сброшены, участники видят список пожеланий');
    assert.equal(off.detail, 'сброшено пар: 81 · заданных заранее: 9');
    const carried = logEntryView(entry('draw_off', { user_id: null, details: { pairs: 2, presets: 0, gifts: 1 } }), PEOPLE);
    assert.equal(carried.detail, 'сброшено пар: 2 · отметки «Принёс подарок» остались у участников: 1');
    const mark = logEntryView(entry('gift_mark', { target_id: null }), PEOPLE);
    assert.equal(mark.text, 'Владелец Портала отметил(а) «Принёс подарок»: Иванов Иван');
    assert.deepEqual(mark.line, [{ text: 'Владелец Портала отметил(а) «Принёс подарок»: ' }, { name: 'Иванов Иван' }]);
    assert.equal(logEntryView(entry('gift_unmark', { target_id: null }), PEOPLE).text,
        'Владелец Портала снял(а) отметку «Принёс подарок»: Иванов Иван');
    assert.equal(logEntryView(entry('gift_mark', { target_id: 7 }), PEOPLE).text,
        'Владелец Портала отметил(а) «Принёс подарок»: Иванов Иван → Петрова Анна');
});
