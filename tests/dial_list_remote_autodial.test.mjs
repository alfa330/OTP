// Автообзвон удалённого КЦ (владелец 09.12.2026: «для режима Удаленный КЦ по обзвону подписания тоже нужно добавить
// автообзвон»; «переключатель сделай и включи всем сам»): поля формы настроек, тело запроса, пределы и проводка
// в панель настроек отдела.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    REMOTE_AUTODIAL_INFO, REMOTE_AUTODIAL_PHONE, remoteAutodialForm, remoteAutodialPayload, validateRemoteAutodial,
} from '../src/components/dial_list/remoteAutodial.js';

test('форма из настроек отдела: выключен по умолчанию, пауза 10 с и постобработка 60 с', () => {
    assert.deepEqual(remoteAutodialForm({}), { auto_dial: false, call_interval_sec: '10', wrapup_sec: '60' });
    assert.deepEqual(remoteAutodialForm(null), { auto_dial: false, call_interval_sec: '10', wrapup_sec: '60' });
    assert.deepEqual(remoteAutodialForm({ auto_dial: true, call_interval_sec: 120, wrapup_sec: 0 }),
        { auto_dial: true, call_interval_sec: '120', wrapup_sec: '0' });
});

test('тело запроса и пределы — как у сервера', () => {
    const payload = remoteAutodialPayload({ auto_dial: true, call_interval_sec: ' 15 ', wrapup_sec: '90' });
    assert.deepEqual(payload, { auto_dial: true, call_interval_sec: 15, wrapup_sec: 90 });
    assert.equal(validateRemoteAutodial(payload), '');
    assert.equal(validateRemoteAutodial({ call_interval_sec: 0, wrapup_sec: 0 }), '');
    assert.match(validateRemoteAutodial({ call_interval_sec: 601, wrapup_sec: 60 }), /^Пауза между звонками — от 0 до 600 с/);
    assert.match(validateRemoteAutodial(remoteAutodialPayload({ call_interval_sec: 'abc', wrapup_sec: '60' })), /^Пауза/);
    assert.match(validateRemoteAutodial({ call_interval_sec: 10, wrapup_sec: 5 }), /^Постобработка — 0/);
    assert.match(validateRemoteAutodial({ call_interval_sec: 10, wrapup_sec: 1801 }), /^Постобработка/);
});

test('подсказка называет версию телефона, с которой автообзвон работает', () => {
    assert.equal(REMOTE_AUTODIAL_PHONE, '3.22.78');
    assert.match(REMOTE_AUTODIAL_INFO, /iCORE Phone 3\.22\.78/);
    assert.match(REMOTE_AUTODIAL_INFO, /«Активный»/);
});

test('проводка: настройки удалённого КЦ показывают «Автообзвон» и шлют его поля', () => {
    const panel = readFileSync(new URL('../src/components/sip/DialListSettings.jsx', import.meta.url), 'utf8');
    assert.match(panel, /\.\.\.\(isTez \? tezSettingsForm\(settings\) : remoteAutodialForm\(settings\)\)/);
    assert.match(panel, /const remoteAuto = tezPayload \? null : remoteAutodialPayload\(form\);/);
    assert.match(panel, /validateRemoteAutodial\(remoteAuto\)/);
    assert.match(panel, /\.\.\.remoteAuto,\s*enabled: form\.enabled,/);
    assert.match(panel, /\{!isTez && \(\s*<section className="space-y-1\.5">\s*<div className=\{iosGroupLabel\}>Автообзвон<\/div>/);
    assert.match(panel, /<Row label="Автообзвон" info=\{REMOTE_AUTODIAL_INFO\}>/);
});
