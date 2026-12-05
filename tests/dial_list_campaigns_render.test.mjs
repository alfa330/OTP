// «Обзвон СЗоК» (владелец 05.12.2026: «сверху сделать селектор типа… быстро создавать новые обзвоны с изменением деталей
// проверки») — отрисовываются НАСТОЯЩИЕ CampaignSwitcher и NewCampaignModal (react-dom/server; модуль собирается
// esbuild'ом). Что защищаем: переключатель показывает обзвоны раздела и «Обзвон» только тому, кто может заводить; при
// многих обзвонах — списком; окно «Новый обзвон» открывается без выбранной проверки (обязательный выбор без молчаливого
// значения) и без полей проверки, пока её не выбрали; образец — выбранный обзвон.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { mkdirSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';

const require = createRequire(import.meta.url);
const { build } = require('esbuild');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

const printError = console.error;
console.error = (...args) => {
    if (String(args[0] || '').includes('useLayoutEffect does nothing on the server')) return;
    printError(...args);
};

const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
mkdirSync(dir, { recursive: true });
const outfile = join(dir, 'dial_list_campaigns_render.mjs');
await build({
    entryPoints: [fileURLToPath(new URL('../src/components/dial_list/DialListCampaigns.jsx', import.meta.url))],
    bundle: true, format: 'esm', platform: 'node', target: 'node18', outfile,
    packages: 'external', loader: { '.js': 'jsx', '.jsx': 'jsx', '.css': 'empty' }, logLevel: 'silent',
});
const { CampaignSwitcher, NewCampaignModal } = await import(`${pathToFileURL(outfile).href}?t=${Date.now()}`);

const UNITS = [
    { department_id: 1, department_name: 'Активация', check_kind: 'trips', trips_goal: 50, owner_department_id: 1 },
    { department_id: 1000000, department_name: 'Провайдер', check_kind: 'provider', owner_department_id: 1 },
];
const render = (component, props) => renderToStaticMarkup(React.createElement(component, props));

test('переключатель: обзвоны раздела, текущий выбран, «Обзвон» — только тому, кто может заводить', () => {
    const html = render(CampaignSwitcher, { units: UNITS, value: '1000000', onChange() {}, canCreate: true, onCreate() {} });
    assert.match(html, /role="tablist" aria-label="Обзвон"/);
    assert.match(html, /aria-selected="false"[^>]*>(?:(?!<\/button>).)*Активация/);
    assert.match(html, /aria-selected="true"[^>]*>(?:(?!<\/button>).)*Провайдер/);
    assert.match(html, /title="Завести новый обзвон"/);
    const viewer = render(CampaignSwitcher, { units: UNITS, value: '1', onChange() {}, canCreate: false });
    assert.ok(!viewer.includes('Завести новый обзвон'));
    assert.equal(render(CampaignSwitcher, { units: [], value: '', onChange() {} }), '');
    // Обзвонов больше четырёх — списком, сегменты в шапку не помещаются.
    const many = Array.from({ length: 6 }, (_, i) => ({ department_id: i + 1, department_name: `Обзвон ${i + 1}` }));
    assert.ok(!render(CampaignSwitcher, { units: many, value: '1', onChange() {} }).includes('role="tablist"'));
});

test('окно «Новый обзвон»: проверка не выбрана, полей проверки нет, образец — текущий обзвон', () => {
    const html = render(NewCampaignModal, {
        open: true, onClose() {}, units: UNITS, current: UNITS[0], ownerId: 1, apiBaseUrl: '', authHeaders: () => ({}),
        showToast() {}, onCreated() {},
    });
    for (const text of ['Новый обзвон', 'Название', 'Проверка', 'Поездки', 'Провайдер ЭДО', 'Настройки и итоги — как у', 'Завести']) {
        assert.ok(html.includes(text), text);
    }
    assert.match(html, /aria-label="Проверка обзвона"/);
    assert.ok(!/aria-label="Проверка обзвона"[^]*aria-selected="true"[^]*Настройки и итоги/.test(html), 'проверка не выбрана');
    assert.ok(!html.includes('Цель по поездкам'), 'поле цели — после выбора «Поездки»');
    assert.ok(!html.includes('placeholder="Sapar"'), 'поле провайдера — после выбора «Провайдер ЭДО»');
    assert.equal(render(NewCampaignModal, { open: false, onClose() {}, units: UNITS, current: UNITS[0], ownerId: 1,
        apiBaseUrl: '', authHeaders: () => ({}), showToast() {}, onCreated() {} }).includes('Новый обзвон'), false);
});
