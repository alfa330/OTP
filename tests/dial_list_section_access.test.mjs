// Кому портал открывает раздел «Удаленный КЦ» (ключ dial_list).
//
// Решение владельца 10.10.2026: «открыть раздел удаленный КЦ всем супервайзерам СЗоВ
// с полным доступом». Что внутри раздела можно делать, решает сервер (СВ СЗоВ он
// отдаёт то же, что главе СЗоВ, — tests/test_dial_list_szov_supervisors.py); портал
// решает пункт меню, страж маршрута и экран — все по флагу canAccessDialListSection.
//
// Исполняем НАСТОЯЩЕЕ объявление флага из App.jsx над профилем в том виде, в каком
// его отдаёт сервер (_get_user_payload), а не переписываем условие в тест.
//
// Запуск: node --test tests/dial_list_section_access.test.mjs

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import {
    headedDepartmentId, isAdminLikeRole, isDepartmentHead, isSupervisorRole, normalizeRole,
} from '../src/utils/roles.js';
import { marketingGrantAllows } from '../src/utils/marketingAccess.js';

const readLf = (name) => readFileSync(new URL(`../${name}`, import.meta.url), 'utf8')
    .split('\r\n').join('\n');

const appSource = readLf('src/App.jsx');

/* Объявление `const NAME ...;` из App.jsx целиком: комментарии и строки пропускаем,
   скобки считаем — как в tests/icore_phone_download_gate.test.mjs. */
const declarationOf = (name) => {
    const at = appSource.indexOf(`const ${name} `);
    assert.ok(at >= 0, `объявление ${name} не найдено — проверь тест`);
    let depth = 0;
    for (let i = at; i < appSource.length; i += 1) {
        const ch = appSource[i];
        const next = appSource[i + 1];
        if (ch === '/' && next === '/') { i = appSource.indexOf('\n', i); continue; }
        if (ch === '/' && next === '*') { i = appSource.indexOf('*/', i) + 1; continue; }
        if (ch === "'" || ch === '"' || ch === '`') {
            let j = i + 1;
            while (j < appSource.length && appSource[j] !== ch) j += appSource[j] === '\\' ? 2 : 1;
            i = j;
            continue;
        }
        if (ch === '(' || ch === '[' || ch === '{') depth += 1;
        else if (ch === ')' || ch === ']' || ch === '}') depth -= 1;
        else if (ch === ';' && depth === 0) return appSource.slice(at, i + 1);
    }
    throw new Error(`не нашёл конец объявления ${name} — проверь тест`);
};

const MODULE_NAMES = ['DIAL_LIST_DEPARTMENT_CODES', 'DIAL_LIST_PILOT_LOGINS', 'DIAL_LIST_OVERSEER_DEPARTMENT_CODES',
    'DIAL_LIST_FULL_ACCESS_SUPERVISOR_DEPARTMENT_CODES', 'DIAL_LIST_GROUP_REPORT_HEAD_CODES',
    'DIAL_LIST_VIEW_ONLY_USER_IDS', 'dialListPilotAllows', 'normalizeDepartmentCode', 'aiQaHeadDepartmentCodesOf'];
const FLAG_NAMES = ['currentUserRole', 'isSuperAdmin', 'isDepartmentHeadUser', 'scopedDepartmentId',
    'isScopedDepartmentHead', 'isAdminLikeRole', 'isDepartmentManager'];
const SECTION_FLAGS = ['canManageDialListSection', 'dialListViewOnly', 'canAccessDialListSection'];
const evaluateFlags = new Function(
    'user', 'normalizeRole', 'isDepartmentHead', 'headedDepartmentId', 'isAdminLikeRoleFn', 'isSupervisorRole',
    `${[...MODULE_NAMES, ...FLAG_NAMES, ...SECTION_FLAGS].map(declarationOf).join('\n')}
     return { canAccessDialListSection, dialListViewOnly, isAdminLikeRole, isDepartmentManager };`,
);
const flags = (user) => evaluateFlags(user, normalizeRole, isDepartmentHead, headedDepartmentId, isAdminLikeRole, isSupervisorRole);
const canOpen = (user) => flags(user).canAccessDialListSection;
// Список временного просмотра сейчас пуст (допуск снят 23.11.2026): правило проверяем на
// выдуманных id — объявление списка подменяется только в этом вычислителе.
const TEST_VIEWERS = [9170, 9225];
const evaluateWithViewers = new Function(
    'user', 'normalizeRole', 'isDepartmentHead', 'headedDepartmentId', 'isAdminLikeRoleFn', 'isSupervisorRole',
    `${[...MODULE_NAMES, ...FLAG_NAMES, ...SECTION_FLAGS].map((name) => (name === 'DIAL_LIST_VIEW_ONLY_USER_IDS'
        ? `const DIAL_LIST_VIEW_ONLY_USER_IDS = new Set(${JSON.stringify(TEST_VIEWERS)});`
        : declarationOf(name))).join('\n')}
     return { canAccessDialListSection, dialListViewOnly, isAdminLikeRole, isDepartmentManager };`,
);
const flagsWithViewers = (user) => evaluateWithViewers(user, normalizeRole, isDepartmentHead, headedDepartmentId,
    isAdminLikeRole, isSupervisorRole);

/* Профили в том виде, в каком их отдаёт /api/auth/me (id отделов — как на проде). */
const SZOV = 1;
const profile = (overrides = {}) => ({
    id: 700, role: 'sv', login: 'sv_szov', department_id: SZOV, department_code: 'szov',
    headed_department_id: null, headed_department_ids: [], headed_department_code: null,
    headed_department_codes: [], ...overrides,
});
const head = (id, code, overrides = {}) => profile({
    role: 'admin', department_id: id, department_code: code, headed_department_id: id,
    headed_department_ids: [id], headed_department_code: code, headed_department_codes: [code], ...overrides,
});

test('супервайзер СЗоВ видит раздел — и в ветке меню руководителей, а не админов', () => {
    for (const role of ['sv', 'supervisor', ' SV ']) {
        assert.equal(canOpen(profile({ role })), true, role);
    }
    // Код в карточке отдела бывает записан как угодно.
    assert.equal(canOpen(profile({ department_code: ' SZOV ' })), true);
    const f = flags(profile());
    assert.equal(f.isAdminLikeRole, false);
    assert.equal(f.isDepartmentManager, true);
});

test('СВ других отделов, рядовые и тренеры СЗоВ раздела не получают', () => {
    for (const [id, code] of [[367, 'op'], [560, 'tez'], [1954, 'remote_cc'], [909, 'front_office']]) {
        assert.equal(canOpen(profile({ department_id: id, department_code: code })), false, code);
    }
    for (const role of ['operator', 'trainee', 'trainer']) {
        assert.equal(canOpen(profile({ role })), false, role);
    }
    // Нет отдела в профиле — нет и раздела.
    assert.equal(canOpen(profile({ department_id: null, department_code: null })), false);
});

test('прежний круг не изменился', () => {
    assert.equal(canOpen(profile({ role: 'admin', department_id: null, department_code: null })), true);
    assert.equal(canOpen(profile({ role: 'super_admin' })), true);
    assert.equal(canOpen(head(SZOV, 'szov')), true);                 // глава СЗоВ
    assert.equal(canOpen(head(1954, 'remote_cc')), true);            // глава удалённого КЦ
    assert.equal(canOpen(head(367, 'op')), false);                   // глава другого отдела
    assert.equal(canOpen(head(367, 'op', { role: 'operator' })), false);
});

test('глава «Регионов» (фронт-офисы) видит раздел — отчётами своей группы, в ветке руководителей', () => {
    // Владелец, 15.10.2026: «глава Регионов мог выгружать отчеты только по своей группе».
    // Что внутри — решает сервер (report_groups); портал только открывает пункт меню.
    const regionsHead = head(909, 'front_office');
    assert.equal(canOpen(regionsHead), true);
    const f = flags(regionsHead);
    assert.equal(f.isAdminLikeRole, false);
    assert.equal(f.isDepartmentManager, true);
    // Код в карточке отдела бывает записан как угодно.
    assert.equal(canOpen(head(909, ' FRONT_OFFICE ')), true);
    // СВ и операторы фронт-офисов — нет: право только у главы.
    assert.equal(canOpen(profile({ department_id: 909, department_code: 'front_office' })), false);
    assert.equal(canOpen(profile({ role: 'operator', department_id: 909, department_code: 'front_office' })), false);
    // Тот же список, что на сервере.
    const server = readLf('dial_list/service.py');
    assert.match(server, /^DIAL_LIST_GROUP_REPORT_HEAD_CODES = frozenset\(\{"front_office"\}\)$/m);
    assert.match(appSource, /^const DIAL_LIST_GROUP_REPORT_HEAD_CODES = new Set\(\['front_office'\]\);$/m);
});

test('временный просмотр (владелец, 21.11.2026): двое операторов СЗоВ — раздел без правки', () => {
    // «Сотрудникам … в сзов надо открыть админский доступ временный к разделам Удаленный КЦ
    // и Графики работы чисто на просмотр». Что внутри открыто и что запись закрыта, решает
    // сервер (tests/test_dial_list_view_only.py); портал — пункт меню и экран без кнопок правки.
    // Список на сайте — тот же, что на сервере (23.11.2026 оба пусты: допуск снят).
    const viewers = [...appSource.match(/^const DIAL_LIST_VIEW_ONLY_USER_IDS = new Set\(\[([\d,\s]*)\]\);$/m)[1]
        .matchAll(/\d+/g)].map((m) => Number(m[0]));
    const server = readLf('dial_list/service.py').match(/^DIAL_LIST_VIEW_ONLY_USER_IDS = frozenset\(([^)]*)\)$/m);
    assert.ok(server, 'список на сервере не найден');
    assert.deepEqual([...server[1].matchAll(/\d+/g)].map((m) => Number(m[0])).sort(), [...viewers].sort());
    // По настоящему списку: у кого в нём нет — раздела нет.
    for (const id of [170, 225, 99999]) {
        if (viewers.includes(id)) continue;
        assert.equal(canOpen(profile({ id, role: 'operator' })), false, id);
    }
    // Само правило — на выдуманных id.
    for (const id of TEST_VIEWERS) {
        const f = flagsWithViewers(profile({ id, role: 'operator' }));
        assert.equal(f.canAccessDialListSection, true, id);
        assert.equal(f.dialListViewOnly, true, id);
        assert.equal(f.isDepartmentManager, false, 'пункт — в ветке рядового');
    }
    // Остальные операторы — как раньше.
    assert.equal(flagsWithViewers(profile({ id: 99999, role: 'operator' })).canAccessDialListSection, false);
    // Своё право сильнее просмотра: тот же человек СВ СЗоВ — раздел с правкой.
    const sv = flagsWithViewers(profile({ id: TEST_VIEWERS[0], role: 'sv' }));
    assert.equal(sv.canAccessDialListSection, true);
    assert.equal(sv.dialListViewOnly, false);
    // Экран раздела получает «без правки» ровно у просмотра.
    assert.ok(appSource.includes('canEdit={!dialListViewOnly}'));
});

test('пункт меню, страж маршрута и экран держатся на этом флаге', () => {
    const nav = "handleSidebarViewNavigation(e, 'dial_list')";
    const items = [...appSource.matchAll(/handleSidebarViewNavigation\(e, 'dial_list'\)/g)].map((m) => m.index);
    assert.equal(items.length, 3, `${nav}: ждём пункт у админов, у руководителей и у рядового (временный просмотр)`);
    // По пункту в каждой ветке: админов, руководителей (СВ и главы — её СВ СЗоВ и видит) и
    // рядового (временный просмотр).
    const branches = ['{isAdminLikeRole && (', '{isDepartmentManager && !isAdminLikeRole && (',
        '{isRankAndFileRole(currentUserRole) && !isScopedDepartmentHead && ('];
    const owner = (at) => branches
        .map((opener) => ({ opener, index: appSource.lastIndexOf(opener, at) }))
        .sort((a, b) => b.index - a.index)[0].opener;
    assert.deepEqual(items.map(owner).sort(), [...branches].sort());
    for (const at of items) {
        const gate = appSource.lastIndexOf('{canAccessDialListSection && (', at);
        assert.ok(gate > 0 && at - gate < 600, 'над пунктом нет своего условия');
        // Между условием и кнопкой нет ещё одного условия.
        assert.equal(appSource.slice(gate, at).split('&& (').length - 1, 1);
    }
    assert.ok(appSource.includes("if (view === 'dial_list' && canAccessDialListSection) return;"));
    assert.ok(appSource.includes('{( view === "dial_list" && canAccessDialListSection && ('));
});

// «Активация водителей» (26.11.2026): админы, глава и супервайзеры СЗоВ. Разбор 27.11 — правило не было покрыто:
// пункт меню у главы любого отдела или вне пилота тесты не заметили бы. Исполняем то же НАСТОЯЩЕЕ объявление.
// С 08.12.2026 флаг собран из двух: кто ведёт раздел, и просмотр по должности в «Маркетинге»
// (глава, таблица владельца) — список разделов приходит в профиле (marketing_grants).
const ACTIVATION_NAMES = ['canManageDriverActivationSection', 'driverActivationViewOnly', 'canAccessDriverActivationSection'];
const evaluateActivation = new Function(
    'user', 'normalizeRole', 'isDepartmentHead', 'headedDepartmentId', 'isAdminLikeRoleFn', 'isSupervisorRole',
    'marketingGrantAllows',
    `${[...MODULE_NAMES, ...FLAG_NAMES, ...ACTIVATION_NAMES].map(declarationOf).join('\n')}
     return { canAccessDriverActivationSection, canManageDriverActivationSection, driverActivationViewOnly };`,
);
const activationFlags = (user) => evaluateActivation(user, normalizeRole, isDepartmentHead, headedDepartmentId,
    isAdminLikeRole, isSupervisorRole, marketingGrantAllows);
const canOpenActivation = (user) => activationFlags(user).canAccessDriverActivationSection;

test('«Активация водителей»: админы, глава и супервайзеры СЗоВ — и только они', () => {
    assert.equal(canOpenActivation(profile({ role: 'admin', department_id: null, department_code: null })), true);
    assert.equal(canOpenActivation(profile({ role: 'super_admin' })), true);
    assert.equal(canOpenActivation(head(SZOV, 'szov')), true);
    assert.equal(canOpenActivation(profile()), true);                                    // СВ СЗоВ
    assert.equal(canOpenActivation(profile({ department_code: ' SZOV ' })), true);
    assert.equal(canOpenActivation(head(1954, 'remote_cc')), false);                     // глава удалённого КЦ
    assert.equal(canOpenActivation(head(367, 'op')), false);                             // глава другого отдела
    assert.equal(canOpenActivation(profile({ department_id: 1954, department_code: 'remote_cc' })), false);
    for (const role of ['operator', 'trainee', 'trainer']) {
        assert.equal(canOpenActivation(profile({ role })), false, role);
    }
    // Меню и страж маршрута — по этому флагу.
    assert.ok(appSource.includes("if (view === 'driver_activation' && canAccessDriverActivationSection) return;"));
});

test('«Обзвон СЗоК» главе «Маркетинга» — только просмотр, по списку разделов из профиля', () => {
    const marketingHead = { ...head(1041, 'marketing'), marketing_grants: ['driver_activation', 'profile'] };
    const flagsOfHead = activationFlags(marketingHead);
    assert.equal(flagsOfHead.canAccessDriverActivationSection, true);
    assert.equal(flagsOfHead.driverActivationViewOnly, true);
    assert.equal(flagsOfHead.canManageDriverActivationSection, false);
    // Без строки в списке (старый кэш профиля, другая должность) — раздела нет.
    assert.equal(canOpenActivation(head(1041, 'marketing')), false);
    assert.equal(canOpenActivation({ ...profile({ role: 'marketing_manager', department_code: 'marketing' }),
        marketing_grants: ['touches', 'op_funnel'] }), false);
    // Кто ведёт раздел, тот не «зритель», даже если строка в списке есть.
    const szovHead = { ...head(SZOV, 'szov'), marketing_grants: ['driver_activation'] };
    assert.equal(activationFlags(szovHead).driverActivationViewOnly, false);
    // Экран без кнопок правки — у зрителя.
    assert.ok(appSource.includes('canEdit={canManageDriverActivationSection}'));
});
