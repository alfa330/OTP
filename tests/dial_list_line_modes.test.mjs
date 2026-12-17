// Режим линий (владелец 26.11.2026): переключатель режима у линий удалённого КЦ — подписи вариантов, значение линии,
// тело запроса, кнопки «Всем», счёт линий и текст итога переключения. С 05.12.2026 обзвонов на линиях несколько
// (владелец: «быстро создавать новые обзвоны… легко туда подключать операторов»).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    MODE_ACTIVATION, MODE_HOST, MODE_INBOUND, allModeOptions, lineModeOptions, lineModeRequestText, lineModeValue, lineOptions,
    lineUnits, modeCounts, modeCountsText, modeRequest, modeResultToast,
} from '../src/components/dial_list/lineModes.js';

const HOST = { id: 1954, name: 'Удаленный КЦ' };
const UNITS = [{ id: 1, name: 'Активация' }, { id: 1000000, name: 'Провайдер' }];
const AT_HOST = { host: HOST, container: { id: 1, name: 'Активация' }, hosted: false, units: UNITS };
const IN_PROVIDER = { host: HOST, container: { id: 1000000, name: 'Провайдер' }, hosted: true, units: UNITS };
// Сервер до обзвонов: один обзвон — тот, что в container, units нет.
const OLD = { host: HOST, container: { id: 1, name: 'СЗоВ' }, hosted: false };

test('варианты: своя линия по имени отдела и каждый обзвон; старый сервер — один обзвон вкладки', () => {
    assert.deepEqual(lineModeOptions(AT_HOST), [
        { value: MODE_HOST, label: 'Удаленный КЦ' },
        { value: 'unit:1', label: 'Активация' },
        { value: 'unit:1000000', label: 'Провайдер' },
    ]);
    assert.deepEqual(lineModeOptions(OLD).map((o) => o.label), ['Удаленный КЦ', 'СЗоВ']);
    assert.equal(lineModeOptions(null)[0].label, 'Удаленный КЦ');
    assert.deepEqual(lineUnits(null), []);
});

test('значение линии и тело запроса', () => {
    assert.equal(lineModeValue({ mode: 'activation', mode_unit: 1000000 }, AT_HOST), 'unit:1000000');
    assert.equal(lineModeValue({ mode: 'other', mode_unit: 1 }, IN_PROVIDER), 'unit:1');
    assert.equal(lineModeValue({ mode: 'host', mode_unit: null }, AT_HOST), MODE_HOST);
    // Старый сервер: 'activation' — обзвон вкладки.
    assert.equal(lineModeValue({ mode: 'activation' }, OLD), 'unit:1');
    assert.deepEqual(modeRequest('unit:1000000'), { mode: MODE_ACTIVATION, unit_id: 1000000 });
    assert.deepEqual(modeRequest(MODE_HOST), { mode: MODE_HOST });
    assert.deepEqual(modeRequest(undefined), { mode: MODE_HOST });
});

test('«Всем»: у отдела линий — все варианты, во вкладке обзвона — свой обзвон и свои линии', () => {
    assert.equal(allModeOptions(AT_HOST).length, 3);
    assert.deepEqual(allModeOptions(IN_PROVIDER).map((o) => o.value), [MODE_HOST, 'unit:1000000']);
});

test('счёт: только занятые линии, по обзвонам', () => {
    const lines = [
        { internal_number: '901', icore_user: { id: 1 }, mode: 'activation', mode_unit: 1 },
        { internal_number: '902', icore_user: { id: 2 }, mode: 'activation', mode_unit: 1000000 },
        { internal_number: '903', icore_user: { id: 3 }, mode: 'host', mode_unit: null },
        { internal_number: '904', icore_user: null, mode: null },
    ];
    const counts = modeCounts(lines, AT_HOST);
    assert.deepEqual(counts, { taken: 3, activation: 2, byUnit: { 1: 1, 1000000: 1 }, inbound: 0 });
    assert.equal(modeCountsText(counts, AT_HOST), 'В обзвонах: «Активация» 1 · «Провайдер» 1 — из 3 занятых линий');
    // Во вкладке обзвона видно и тех, кто в других обзвонах: их «Всем» отсюда не трогает (09.12.2026).
    assert.equal(modeCountsText(counts, IN_PROVIDER), 'В этом обзвоне — 1 из 3 занятых линий · в других обзвонах — 1');
    assert.equal(modeCountsText({ taken: 3, activation: 1, byUnit: { 1000000: 1 } }, IN_PROVIDER),
        'В этом обзвоне — 1 из 3 занятых линий');
    assert.deepEqual(modeCounts(undefined), { taken: 0, activation: 0, byUnit: {}, inbound: 0 });
});

test('переключение «после итога» (09.12.2026): тост зелёный, у строки — куда переключится', () => {
    const one = modeResultToast({ mode: MODE_HOST, changed: 0, skipped: [{ user_id: 7, name: 'Айгерим', deferred: true }] },
        AT_HOST);
    assert.deepEqual(one, {
        text: 'Переключится в «Удаленный КЦ», как только закончат разговор и поставят итог: Айгерим', kind: 'success',
    });
    const many = modeResultToast({
        mode: MODE_ACTIVATION, unit_id: 1, changed: 2,
        skipped: [1, 2].map((i) => ({ user_id: i, name: `Оператор ${i}`, deferred: true })),
    }, AT_HOST);
    assert.equal(many.text, 'Линий переведено: 2 в режим «Активация». '
        + 'Переключатся в «Активация», как только закончат разговор и поставят итог: Оператор 1, Оператор 2');
    assert.equal(many.kind, 'success');
    assert.equal(lineModeRequestText({ mode_request: { unit_id: null } }, AT_HOST),
        'Переключится в «Удаленный КЦ», как только освободится');
    assert.equal(lineModeRequestText({ mode_request: { unit_id: 1000000 } }, IN_PROVIDER),
        'Переключится в «Провайдер», как только освободится');
    assert.equal(lineModeRequestText({ mode_request: null }, AT_HOST), '');
    assert.equal(lineModeRequestText({}, AT_HOST), '');
});

test('«Всем» во вкладке обзвона, когда его операторов нет, — не «Уже в режиме», а сколько в других (прод 09.12)', () => {
    const toast = modeResultToast({ mode: MODE_HOST, changed: 0, skipped: [], others_kept: 55 }, IN_PROVIDER);
    assert.deepEqual(toast, {
        text: 'В этом обзвоне переключать некого. '
            + 'В других обзвонах остались: 55 — их переключают во вкладке их обзвона или в «Удаленный КЦ»',
        kind: 'success',
    });
    assert.equal(modeResultToast({ mode: MODE_HOST, changed: 18, skipped: [], others_kept: 55 }, IN_PROVIDER).text,
        'Линий переведено: 18 в режим «Удаленный КЦ». '
        + 'В других обзвонах остались: 55 — их переключают во вкладке их обзвона или в «Удаленный КЦ»');
});

test('итог переключения словами: куда — по имени обзвона', () => {
    assert.deepEqual(modeResultToast({ mode: MODE_ACTIVATION, unit_id: 1000000, changed: 1, skipped: [], released_rows: 0 },
        AT_HOST), { text: 'Линия переведена в режим «Провайдер»', kind: 'success' });
    assert.deepEqual(modeResultToast({ mode: MODE_HOST, changed: 3, skipped: [], released_rows: 2 }, AT_HOST),
        { text: 'Линий переведено: 3 в режим «Удаленный КЦ». Водителей вернули в общий список: 2', kind: 'success' });
    const busy = modeResultToast({ mode: MODE_HOST, changed: 0, skipped: [{ user_id: 7, name: 'Айгерим' }] }, AT_HOST);
    assert.equal(busy.kind, 'error');
    assert.match(busy.text, /^Не переключены \(идёт звонок или не поставлен итог\): Айгерим/);
    assert.equal(modeResultToast({ mode: MODE_HOST, changed: 0, skipped: [] }, AT_HOST).text, 'Уже в режиме «Удаленный КЦ»');
    // Старый сервер без unit_id — обзвон вкладки.
    assert.equal(modeResultToast({ mode: MODE_ACTIVATION, changed: 1, skipped: [] }, OLD).text,
        'Линия переведена в режим «СЗоВ»');
});

test('часть переключили, часть пропустили — тост зелёный и называет пропущенных (разбор 27.11)', () => {
    const skipped = ['Айгерим', 'Бекзат', 'Вера', 'Гульназ'].map((name, i) => ({ user_id: i + 1, name }));
    const toast = modeResultToast({ mode: MODE_ACTIVATION, unit_id: 1, changed: 2, skipped }, AT_HOST);
    assert.equal(toast.kind, 'success');
    assert.equal(toast.text, 'Линий переведено: 2 в режим «Активация». '
        + 'Не переключены (идёт звонок или не поставлен итог): Айгерим, Бекзат, Вера…');
});

test('проводка: панель линий шлёт тело modeRequest и показывает значение lineModeValue', () => {
    const panel = readFileSync(new URL('../src/components/dial_list/DialListLinesPanel.jsx', import.meta.url), 'utf8');
    assert.match(panel, /switchMode\(\{ \.\.\.modeRequest\(value\), user_ids: \[line\.icore_user\.id\] \}, line\.internal_number\)/);
    assert.match(panel, /switchMode\(\{ \.\.\.modeRequest\(value\), all: true \}, 'all'\)/);
    assert.match(panel, /value=\{lineModeValue\(line, lineModes\)\}/);
    assert.match(panel, /allModeOptions\(lineModes\)\.map/);
    // Строка занятого — куда переключится; подтверждения не обещают «останется в прежнем режиме».
    assert.match(panel, /\{lineModeRequestText\(line, lineModes\)\}/);
    assert.doesNotMatch(panel, /останется в прежнем режиме/);
});

// Режим «Вход» (владелец 18.12.2026: «у тех, кто на удалённом КЦ, переключение режимов, чтобы они на линии могли
// принимать вход»): линия обзвона за человеком, телефон — на АТС его отдела.
const WITH_INBOUND = { ...AT_HOST, inbound: { name: 'Вход', users: [541], ready: { 541: '955' } } };

test('«Вход» предлагается, когда его есть кому включить, а у строки — только тому, у кого есть номер', () => {
    assert.deepEqual(lineModeOptions(WITH_INBOUND).map((o) => o.value), [MODE_HOST, 'unit:1', 'unit:1000000', MODE_INBOUND]);
    assert.ok(allModeOptions({ ...IN_PROVIDER, inbound: WITH_INBOUND.inbound }).some((o) => o.value === MODE_INBOUND));
    assert.ok(!lineModeOptions({ ...AT_HOST, inbound: { name: 'Вход', users: [], ready: {} } }).some((o) => o.value === MODE_INBOUND));
    assert.ok(lineOptions({ inbound_ready: true }, WITH_INBOUND).some((o) => o.value === MODE_INBOUND));
    assert.ok(!lineOptions({ inbound_ready: false }, WITH_INBOUND).some((o) => o.value === MODE_INBOUND));
    // Номер забрали, пока человек был на входе: вернуть его к обзвону по-прежнему можно.
    assert.ok(lineOptions({ inbound_ready: false, mode: 'inbound' }, WITH_INBOUND).some((o) => o.value === MODE_INBOUND));
});

test('«Вход»: значение строки, запрос, счёт и просьба «после итога»', () => {
    const line = { icore_user: { id: 541 }, mode: 'inbound', mode_unit: null, inbound_ready: true };
    assert.equal(lineModeValue(line, WITH_INBOUND), MODE_INBOUND);
    assert.deepEqual(modeRequest(MODE_INBOUND), { mode: 'inbound' });
    const counts = modeCounts([line, { icore_user: { id: 2 }, mode: 'host' }], WITH_INBOUND);
    assert.deepEqual(counts, { taken: 2, activation: 0, byUnit: {}, inbound: 1 });
    assert.match(modeCountsText(counts, WITH_INBOUND), /«Вход» 1 — из 2 занятых линий/);
    assert.equal(lineModeRequestText({ mode_request: { unit_id: 0 } }, WITH_INBOUND), 'Переключится в «Вход», как только освободится');
});

test('«Вход»: тост говорит, что стало с телефоном и у кого нет номера', () => {
    const one = (phone) => modeResultToast({ mode: 'inbound', changed: 1, skipped: [], phones: { 541: phone } }, WITH_INBOUND).text;
    assert.equal(one('station'), 'Линия переведена в режим «Вход»');
    assert.match(one('logout'), /Телефон попросит войти заново/);
    assert.match(one('busy'), /после звонка пусть выйдет из аккаунта в телефоне и войдёт снова/);
    assert.match(one('later'), /Телефон выключен — перейдёт при запуске/);
    const many = modeResultToast({ mode: 'inbound', changed: 3, skipped: [{ user_id: 9, name: 'Оператор Б', deferred: false }],
        phones: { 1: 'logout', 2: 'logout', 3: 'station' } }, WITH_INBOUND);
    assert.match(many.text, /Телефон попросит войти заново: 2/);
    assert.match(many.text, /Без номера на АТС своего отдела, вход принимать негде: Оператор Б/);
    assert.equal(many.kind, 'success');
});
