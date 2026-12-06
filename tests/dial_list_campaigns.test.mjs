// Обзвоны раздела «Обзвон СЗоК» (владелец 05.12.2026: «быстро создавать новые обзвоны с изменением деталей проверки»;
// «сверху сделать селектор типа и у каждого типа свои базы и подключённые операторы + на телефоне своя проверка»; раздел
// «переименовать на Обзвон СЗоК»). Чистая логика (src/components/dial_list/campaigns.js) и проводка экрана.
//
// Запуск: node --test tests/dial_list_campaigns.test.mjs

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import {
    CHECK_HINT, CHECK_OPTIONS, CHECK_PROVIDER, CHECK_TRIPS, campaignHint, campaignOptions, campaignOwnerId,
    campaignPayload, checkOf, checkSummary, goalTitle, goalVerb, isProviderCheck, newCampaignForm, reachedAtUploadText,
    validateCampaignForm,
} from '../src/components/dial_list/campaigns.js';
import { activationUploadSummary } from '../src/components/dial_list/driverActivation.js';

const read = (path) => readFileSync(new URL(`../${path}`, import.meta.url), 'utf8');
const UNITS = [
    { department_id: 1, department_name: 'Активация', check_kind: 'trips', trips_goal: 50, owner_department_id: 1 },
    { department_id: 1000000, department_name: 'Провайдер', check_kind: 'provider', target_provider: 'Sapar',
        owner_department_id: 1 },
];

test('проверка обзвона: вид, цель, провайдер; незнакомое — поездки', () => {
    assert.deepEqual(checkOf(UNITS[0]), { kind: CHECK_TRIPS, goal: 50, target: 'Sapar' });
    assert.deepEqual(checkOf(UNITS[1]), { kind: CHECK_PROVIDER, goal: 50, target: 'Sapar' });
    assert.deepEqual(checkOf({ check_kind: 'calls', trips_goal: 'x', target_provider: '  ' }),
        { kind: CHECK_TRIPS, goal: 50, target: 'Sapar' });
    assert.equal(isProviderCheck(UNITS[1]), true);
    assert.equal(isProviderCheck(null), false);
});

test('подписи цели и проверки', () => {
    assert.equal(goalTitle({ trips_goal: 21 }), 'Добрали 21 поездку');
    assert.equal(goalTitle({ check_kind: 'provider', target_provider: 'Payda' }), 'Перешли на Payda');
    assert.equal(goalVerb(UNITS[0]), 'добрали');
    assert.equal(goalVerb(UNITS[1]), 'перешли');
    assert.equal(checkSummary(UNITS[0]), 'Поездки · цель 50');
    assert.equal(checkSummary(UNITS[1]), 'Провайдер ЭДО · Sapar');
    assert.equal(reachedAtUploadText({ trips_goal: 30 }), 'уже добрали цель (30)');
    assert.equal(reachedAtUploadText({ check_kind: 'provider', target_provider: 'Sapar' }), 'уже на Sapar');
    assert.match(campaignHint(UNITS[1]), /^Обзвон водителей, которых нужно перевести на провайдера ЭДО Sapar\./);
    assert.match(campaignHint(UNITS[0]), /не сделали 50 поездок/);
    // Подсказка выбора называет ровно варианты селектора (правило владельца: у каждого варианта — строка под «i»).
    for (const option of CHECK_OPTIONS) assert.ok(CHECK_HINT.includes(`«${option.label}»`), option.label);
    assert.deepEqual(CHECK_OPTIONS.map((o) => o.value), [CHECK_TRIPS, CHECK_PROVIDER]);
});

test('итог загрузки «провайдера» — «уже на Sapar», а не цель по поездкам', () => {
    assert.equal(activationUploadSummary({ rows_new: 5, rows_goal_reached: 2, check_kind: 'provider', target_provider: 'Sapar' }),
        'новых 5, уже на Sapar — не загружены: 2');
    assert.equal(activationUploadSummary({ rows_new: 5, rows_goal_reached: 2, trips_goal: 50 }),
        'новых 5, уже добрали цель (50) — не загружены: 2');
});

test('форма «Нового обзвона»: проверка не выбрана, пока её не выбрали; ошибки словами', () => {
    const form = newCampaignForm(UNITS[0]);
    assert.deepEqual(form, { name: '', check_kind: null, trips_goal: '50', target_provider: 'Sapar', template_id: '1' });
    assert.equal(validateCampaignForm(form, UNITS), 'Назовите обзвон');
    assert.equal(validateCampaignForm({ ...form, name: '  провайдер ' }, UNITS), 'Обзвон с таким названием уже есть');
    assert.equal(validateCampaignForm({ ...form, name: 'Новый' }, UNITS), 'Выберите проверку: поездки или провайдер ЭДО');
    assert.equal(validateCampaignForm({ ...form, name: 'x'.repeat(121), check_kind: 'trips' }, UNITS),
        'Название — не длиннее 120 символов');
    assert.match(validateCampaignForm({ ...form, name: 'Новый', check_kind: 'trips', trips_goal: '0' }, UNITS), /от 1 до 1000/);
    assert.equal(validateCampaignForm({ ...form, name: 'Новый', check_kind: 'trips' }, UNITS), '');
    assert.equal(validateCampaignForm({ ...form, name: 'Новый', check_kind: 'provider', target_provider: ' ' }, UNITS),
        'Укажите провайдера ЭДО, на которого переводим');
    assert.equal(validateCampaignForm({ ...form, name: 'Новый', check_kind: 'provider' }, UNITS), '');
    assert.equal(newCampaignForm(null).template_id, '');
});

test('тело запроса: только поля своей проверки, владелец — отдел обзвона', () => {
    assert.deepEqual(campaignPayload({ name: ' Провайдер  2 ', check_kind: 'provider', trips_goal: '50',
        target_provider: ' Payda ', template_id: '1' }, 1), {
        owner_department_id: 1, name: 'Провайдер 2', check_kind: 'provider', target_provider: 'Payda', template_id: 1,
    });
    assert.deepEqual(campaignPayload({ name: 'А', check_kind: 'trips', trips_goal: ' 30 ', template_id: '' }, 1),
        { owner_department_id: 1, name: 'А', check_kind: 'trips', trips_goal: 30 });
    assert.equal(campaignOwnerId(UNITS[1]), 1);
    assert.equal(campaignOwnerId({ department_id: 7, owner_department_id: null }), 7);
    assert.equal(campaignOwnerId(null), null);
    assert.deepEqual(campaignOptions(UNITS), [{ value: '1', label: 'Активация' }, { value: '1000000', label: 'Провайдер' }]);
});

test('проводка: раздел «Обзвон СЗоК», переключатель и окно в шапке, настройки, ручки', () => {
    const app = read('src/App.jsx');
    assert.equal((app.match(/<span className="sidebar-text">Обзвон СЗоК<\/span>/g) || []).length, 3);
    assert.ok(!app.includes('<span className="sidebar-text">Активация водителей</span>'));
    assert.match(read('src/components/dial_list/tezAutodial.js'), /export const ACTIVATION_SECTION_TITLE = 'Обзвон СЗоК';/);
    const view = read('src/components/dial_list/DialListView.jsx');
    assert.match(view, /\{activation && !reportsOnly && \(\s*<CampaignSwitcher/);
    assert.match(view, /departments && departments\.length > 1 && !activation && \(/);
    assert.match(view, /ownerId=\{campaignOwnerId\(selected\)\}/);
    assert.match(view, /campaign=\{activation \? selected : null\}/);
    const modal = read('src/components/dial_list/DialListCampaigns.jsx');
    assert.match(modal, /fetch\(`\$\{apiBaseUrl\}\/api\/dial_list\/campaigns`/);
    assert.match(modal, /body: JSON\.stringify\(campaignPayload\(form, ownerId\)\)/);
    assert.match(modal, /const problem = validateCampaignForm\(form, units\);/);
    const settings = read('src/components/sip/DialListSettings.jsx');
    assert.match(settings, /\/api\/dial_list\/campaigns\/\$\{departmentId\}/);
    assert.match(settings, /body: JSON\.stringify\(\{ archived: true \}\)/);
    assert.match(settings, /tezPayload\.check_kind = form\.check_kind;/);
    assert.match(settings, /const checkLocked = Number\(campaign\?\.leads_total \|\| 0\) > 0;/);
    // Обзвон «провайдер» (06.12.2026): без карточки Fleet водителя не выдают — плитки «ждут проверки» и «не проверить».
    assert.match(settings, /label: 'Ждут проверки ЭДО', value: dash\('provider_waiting'\)/);
    assert.match(settings, /label: 'Не проверить ЭДО', value: dash\('provider_unknown'\)/);
});
