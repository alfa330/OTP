// Доля повторов в пачке «Удаленного КЦ» (владелец, 24.11.2026: «таких повторов до окончания общего списка в
// выдаваемых пачках должно быть не больше 20%… добавь такую настройку»). Поле настроек
// (src/components/dial_list/repeatShare.js) и проводка в панели настроек отдела.
//
// Запуск: node --test tests/dial_list_repeat_share.test.mjs

import assert from 'node:assert/strict';
import { mkdirSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { REPEAT_SHARE_DEFAULT, REPEAT_SHARE_MAX, repeatShareHint, repeatShareValue } from '../src/components/dial_list/repeatShare.js';

test('значение поля: пустое и мусор не превращаются в 0, края — 0 и 100', () => {
    assert.equal(REPEAT_SHARE_DEFAULT, 20);
    assert.equal(REPEAT_SHARE_MAX, 100);
    assert.equal(repeatShareValue('20'), 20);
    assert.equal(repeatShareValue(' 35 '), 35);
    assert.equal(repeatShareValue(''), 20);
    assert.equal(repeatShareValue('', 100), 100);
    assert.equal(repeatShareValue('abc', 40), 40);
    assert.equal(repeatShareValue('0'), 0);
    assert.equal(repeatShareValue('150'), 100);
    assert.equal(repeatShareValue('-5'), 0);
    assert.equal(repeatShareValue('12.6'), 13);
});

test('подпись под полем — что это значит для пачки отдела', () => {
    assert.equal(repeatShareHint('20', '100'), 'до 20 из 100 в пачке');
    assert.equal(repeatShareHint('20', '20'), 'до 4 из 20 в пачке');
    assert.equal(repeatShareHint('100', '100'), 'без ограничения');
    assert.equal(repeatShareHint('0', '100'), 'без повторов, пока есть другие водители');
    assert.equal(repeatShareHint('10', '5'), 'без повторов, пока есть другие водители');
    assert.equal(repeatShareHint('', '100'), 'без ограничения');
});

test('панель удалённого КЦ: поле есть, уходит на сервер тем же ключом', () => {
    const src = readFileSync(new URL('../src/components/sip/DialListSettings.jsx', import.meta.url), 'utf8');
    assert.match(src, /label="Повторов в пачке, не больше, %"/);
    assert.match(src, /numberInput\('repeat_share_pct', 0, REPEAT_SHARE_MAX\)/);
    assert.match(src, /repeat_share_pct: repeatShareValue\(form\.repeat_share_pct, settings\?\.repeat_share_pct \?\? REPEAT_SHARE_MAX\)/);
    assert.match(src, /repeat_share_pct: String\(settings\.repeat_share_pct \?\? REPEAT_SHARE_MAX\)/);
    // Пояснение — под «i», а под полем — только число словами.
    assert.match(src, /hint=\{repeatShareHint\(form\.repeat_share_pct, form\.portion_size\)\}/);
});

/* «Активация водителей» (владелец, 30.11.2026: «операторы получают пачки водителей на перезвоны по нескольку раз…
   надо поделить перезвоны на 5 % и 95 % новых»): то же поле — в настройках автообзвона «Активации», у Тез его нет.
   Настоящие строки настроек через react-dom/server (как dial_list_outcome_format): сборка esbuild, React и иконки —
   внешние. */
const requireCjs = createRequire(import.meta.url);
const React = requireCjs('react');
const { renderToStaticMarkup } = requireCjs('react-dom/server');

async function loadSettingsModule() {
    const { buildSync } = requireCjs('esbuild');
    const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
    mkdirSync(dir, { recursive: true });
    const file = join(dir, 'DialListSettings.mjs');
    buildSync({
        entryPoints: [fileURLToPath(new URL('../src/components/sip/DialListSettings.jsx', import.meta.url))],
        bundle: true,
        format: 'esm',
        platform: 'node',
        target: 'node18',
        outfile: file,
        loader: { '.js': 'jsx', '.jsx': 'jsx' },
        jsx: 'transform',
        external: ['react', 'react-dom', 'react-dom/*', 'lucide-react'],
        logLevel: 'silent',
    });
    return import(pathToFileURL(file).href);
}

const { TezAutodialRows } = await loadSettingsModule();
const FORM = {
    auto_dial: true, call_interval_sec: '10', wrapup_sec: '60', portion_size: '20', max_attempts: '3',
    retry_schedule: ['60', '180', '1440'], retry_after_hours: '0', callback_own_minutes: '120',
    followup_after_min: '60', repeat_share_pct: '5',
};
const renderRows = (props) => renderToStaticMarkup(React.createElement(TezAutodialRows, {
    form: FORM, setForm: () => {}, canEdit: true,
    numberInput: (key, min, max) => React.createElement('input', { 'data-key': key, min, max, value: FORM[key], readOnly: true }),
    ...props,
}));

test('«Активация»: поле доли повторов в настройках автообзвона, под ним — что это для пачки', () => {
    const html = renderRows({ activation: true, hosted: true });
    assert.match(html, />Повторов в пачке, не больше, %</);
    assert.match(html, /data-key="repeat_share_pct" min="0" max="100" readonly="" value="5"/);
    assert.match(html, />до 1 из 20 в пачке</);
    // Тез — без поля: у Тез свои сроки перезвона, доля не ограничена.
    const tez = renderRows({ activation: false });
    assert.doesNotMatch(tez, /Повторов в пачке/);
    assert.doesNotMatch(tez, /data-key="repeat_share_pct"/);
});

test('«Активация»: доля уходит на сервер тем же ключом и только у «Активации»', () => {
    const src = readFileSync(new URL('../src/components/sip/DialListSettings.jsx', import.meta.url), 'utf8');
    const block = src.match(/if \(tezPayload && isActivation\) \{([\s\S]*?)\n        \}/);
    assert.ok(block, 'блок тела запроса «Активации»');
    assert.match(block[1], /tezPayload\.repeat_share_pct = repeatShareValue\(form\.repeat_share_pct, settings\?\.repeat_share_pct \?\? REPEAT_SHARE_MAX\);/);
    // Тело запроса Тез (tezSettingsPayload) доли не знает: сервер её не трогает.
    const tez = readFileSync(new URL('../src/components/dial_list/tezAutodial.js', import.meta.url), 'utf8');
    assert.doesNotMatch(tez.match(/export const tezSettingsPayload = [\s\S]*?\n\}\);/)[0], /repeat_share_pct/);
});

test('«Активация» без линий удалённого КЦ: поле доли есть, подсказка — от значений формы, пояснение под «i»', () => {
    const form = { ...FORM, portion_size: '40', repeat_share_pct: '10' };
    const html = renderToStaticMarkup(React.createElement(TezAutodialRows, {
        form, setForm: () => {}, canEdit: true, activation: true, hosted: false,
        numberInput: (key, min, max) => React.createElement('input', { 'data-key': key, min, max, value: form[key], readOnly: true }),
    }));
    assert.match(html, />Повторов в пачке, не больше, %</);
    assert.match(html, /data-key="repeat_share_pct" min="0" max="100" readonly="" value="10"/);
    assert.match(html, />до 4 из 40 в пачке</);
    assert.match(html, /aria-label="Что значит «Повторов в пачке, не больше, %»"/);
    // Текст «i» — по исходнику (в статичной разметке его нет): что такое повтор и что бывает, когда других мало.
    const src = readFileSync(new URL('../src/components/sip/DialListSettings.jsx', import.meta.url), 'utf8');
    assert.match(src, /info="Повтор — водитель, с которым уже говорили и которого вернули в общий список: сброс, отказ или перезвон, который не взял свой оператор\. Пока есть новые и недозвоны, повторов в пачке не больше этой доли; их мало — пачка короче; их нет — пачка из повторов\. 100 — без ограничения\."/);
});
