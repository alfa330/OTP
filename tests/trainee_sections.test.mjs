/*
 * Стажёр «на данный момент» — четыре раздела (решение владельца 08.12.2026):
 * «Вики» (только тренажёры), «Тренажёр», «Списки Байги», «Термокороба», все за
 * QR, который открывает тренер; тренеру — ещё «Термокороба» и «QR доступ».
 *
 * Здесь — портал: правило набора (departmentViews.js), его строгость к разделам
 * со своим кругом, вики без лишних вкладок, строка стажёров в листе «Доступ»
 * «Байги», бар телефона, меню и сканер тренера. Серверная сторона — в
 * tests/test_wiki_trainee_trainers_only.py, test_trainer_access.py,
 * test_thermoboxes.py, test_baiga.py.
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    departmentAllowsView,
    departmentRestrictsViews,
    firstAllowedView,
    isRestrictedTrainee,
    personalViewsAllow,
    personalViewsOf,
    traineeViewsAllow,
    traineeViewsOf,
} from '../src/utils/departmentViews.js';
import { effectiveFeatures, FEATURE_KEYS } from '../src/components/wiki/spaceFeatures.js';
import { circleSections, circleSummary, slotTitle } from '../src/components/baiga/baigaAccess.js';

const readLf = (name) => readFileSync(new URL(`../${name}`, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
const appSource = readLf('src/App.jsx');

const FOUR = ['wiki', 'voice_trainer', 'baiga', 'thermoboxes'];
const trainee = (extra = {}) => ({ id: 77, role: 'trainee', department_code: 'szov', ...extra });

test('набор — у стажёра любого отдела, кроме главы', () => {
    for (const code of ['szov', 'op', 'tez', 'front_office', 'hr', 'accounting', 'marketing',
        'request_processing_department', 'remote_cc', 'car_rental', 'development', 'aho', 'it', '', null]) {
        const user = trainee({ department_code: code });
        assert.equal(isRestrictedTrainee(user), true, String(code));
        assert.deepEqual(personalViewsOf(user), FOUR, String(code));
        assert.equal(departmentRestrictsViews(user), true, String(code));
        assert.equal(firstAllowedView(user, []), 'wiki', String(code));
    }
    assert.equal(isRestrictedTrainee(trainee({ role: ' Trainee ' })), true);
    // Глава отдела с должностью стажёра — меню главы.
    assert.equal(isRestrictedTrainee(trainee({ headed_department_id: 9 })), false);
    assert.equal(traineeViewsOf(trainee({ headed_department_id: 9 })), null);
    for (const role of ['operator', 'trainer', 'sv', 'admin', 'super_admin', 'hr_manager', '', undefined]) {
        assert.equal(isRestrictedTrainee(trainee({ role })), false, String(role));
        assert.equal(traineeViewsOf(trainee({ role })), null, String(role));
    }
});

test('вики выключена отделу — вход в «Тренажёр», а не на пустую вику', () => {
    const user = trainee({ wiki_enabled: false });
    assert.deepEqual(traineeViewsOf(user), ['voice_trainer', 'baiga', 'thermoboxes', 'wiki']);
    assert.equal(firstAllowedView(user, []), 'voice_trainer');
    // Набор вику не открывает (свой флаг), он её только не прячет.
    assert.equal(departmentAllowsView(user, 'wiki'), false);
    assert.equal(personalViewsAllow(user, 'wiki'), true);
});

test('набор строже прочих: прячет и разделы со своим кругом — без исключений', () => {
    const user = trainee();
    for (const view of FOUR) assert.equal(traineeViewsAllow(user, view), true, view);
    for (const view of ['crm_tickets', 'parcels', 'water', 'sign_links', 'driver_chats', 'discipline',
        'wazzup_chats', 'twofa', 'syntony_chats', 'rental', 'hiring', 'client_cards', 'dress_code',
        'hr_office', 'mail', 'fixed_assets', 'group_late_bot', 'chatapp_chats']) {
        assert.equal(traineeViewsAllow(user, view), false, view);
    }
    // «Тайный Санта» — тоже (владелец 08.12.2026: «не нужно оставлять им тайного санту»).
    assert.equal(traineeViewsAllow(user, 'secret_santa'), false);
    // Остальным набор стажёра не мешает ничем.
    for (const role of ['operator', 'sv', 'trainer', 'admin']) {
        assert.equal(traineeViewsAllow(trainee({ role }), 'crm_tickets'), true, role);
    }
    // Ролевые пункты рядового у стажёра пропадают все.
    for (const view of ['profile', 'hours', 'work_schedules', 'shift_auction', 'evaluation', 'ai_feedback',
        'surveys', 'tasks', 'salary', 'contests', 'events', 'library', 'lms']) {
        assert.equal(departmentAllowsView(user, view), false, view);
    }
});

test('предикаты разделов со своим кругом спрашивают набор стажёра', () => {
    const wrapped = {
        canAccessVerifierChatsSection: 'wazzup_chats', canAccessChatAppSection: 'chatapp_chats',
        canAccessGroupLateBotSection: 'group_late_bot', canAccessCrmSection: 'crm_tickets',
        canAccessParcelsSection: 'parcels', canAccessWaterSection: 'water',
        canAccessDisciplineSection: 'discipline', showDisciplineMenu: 'discipline',
        canAccessSignLinksSection: 'sign_links', canAccessDriverChatsSection: 'driver_chats',
        canAccessTwofaSection: 'twofa', canAccessSyntonySection: 'syntony_chats',
        canAccessSyntonyOpAnalytics: 'syntony_chats', canAccessRentalSection: 'rental',
        canAccessHiringSection: 'hiring', canAccessClientCardsSection: 'client_cards',
        canAccessDressCodeSection: 'dress_code', canAccessHrOfficeSection: 'hr_office',
        canAccessMailSection: 'mail', canAccessFixedAssetsSection: 'fixed_assets',
        canAccessSecretSantaSection: 'secret_santa',
    };
    for (const [name, view] of Object.entries(wrapped)) {
        const line = appSource.split('\n').find((row) => row.trimStart().startsWith(`const ${name} = `));
        assert.ok(line, `${name} не найден`);
        assert.ok(line.trimEnd().endsWith(`&& traineeViewsAllow(user, '${view}');`), line.trim());
    }
    // «Термокороба» и «Байга» — в наборе: их предикаты прежние.
    assert.ok(appSource.includes('const canAccessThermoboxesSection = canAccessThermoboxesSectionForUser(user);'));
    assert.ok(appSource.includes('const canAccessBaigaSection = canAccessBaigaSectionForUser(user);'));
});

test('вики стажёра: одна главная — ни помощника, ни справочников, ни рельса парков', () => {
    const space = { id: 11, features: {} };
    const flags = effectiveFeatures(space, { trainersOnly: true });
    for (const key of FEATURE_KEYS) assert.equal(flags[key], false, key);
    // Без признака — как было: пустые тумблеры значат «включено».
    const plain = effectiveFeatures(space);
    for (const key of FEATURE_KEYS) assert.equal(plain[key], true, key);
    assert.deepEqual(effectiveFeatures(space, {}), plain);
    // Признак — по должности из профиля и по ответу /ping.
    const view = readLf('src/components/wiki/WikiView.jsx');
    assert.ok(view.includes('const trainersOnly = isRestrictedTrainee(user) || Boolean(state?.trainers_only);'));
    assert.ok(view.includes('effectiveFeatures(activeSpace, { trainersOnly })'));
});

test('вики стажёра — за QR, шарика помощника нет', () => {
    assert.ok(appSource.includes('const traineeSectionQrRequiredFor = (userLike) => isRestrictedTrainee(userLike);'));
    const wikiQr = appSource.split('const wikiQrRequiredFor = (userLike) => (')[1].split(');')[0];
    assert.ok(wikiQr.includes('|| traineeSectionQrRequiredFor(userLike)'));
    assert.ok(appSource.includes('{!isMobileShell && !isRestrictedTrainee(user) && (\n                    <AssistantOrb'));
});

test('«Тренажёр» и «Термокороба» стажёру — за тем же замком', () => {
    assert.ok(appSource.includes(
        "const canAccessVoiceTrainerSection = isSuperAdmin || currentUserRole === 'trainer' || currentUserRole === 'trainee';"));
    for (const view of ['voice_trainer', 'thermoboxes']) {
        const at = appSource.indexOf(`{view === "${view}" && `);
        const block = appSource.slice(at, appSource.indexOf('</Suspense>', at));
        assert.ok(block.includes('(traineeSectionLocked ? ('), view);
        assert.ok(block.includes('approver={sensitiveGateApprover}'), view);
    }
    // Статус QR спрашиваем и при входе в эти два раздела — иначе вечное «Проверяем доступ…».
    assert.ok(appSource.includes("|| view === 'thermoboxes' || view === 'voice_trainer'\n"));
    const gate = readLf('src/components/common/SensitiveSectionGate.jsx');
    assert.ok(gate.includes("'Покажите его тренеру.'"));
    assert.ok(gate.includes("const steps = approver === 'trainer' ? TRAINER_STEPS : STEPS;"));
});

test('тренер: «Термокороба» и «QR доступ» в его разделах, сканер — про стажёров', () => {
    const trainerViews = appSource.split('const TRAINER_ALLOWED_VIEWS = Object.freeze([')[1].split(']);')[0];
    assert.match(trainerViews, /\n\s*'thermoboxes',\n/);
    assert.match(trainerViews, /\n\s*'qr_access',\n/);
    // Пункт меню — в блоке тренера, после его «Учета сотрудников».
    const block = appSource.split('{isPlainTrainer && (\n')[1].split('{renderDividerIfInner(menuStaffBlockHasItems')[0];
    assert.ok(block.includes("handleSidebarViewNavigation(e, 'qr_access')"));
    // Бар телефона: «QR» первым у тренера.
    assert.ok(appSource.includes("                        || isPlainTrainer,\n"));
    assert.ok(appSource.includes("audience={isPlainTrainer ? 'trainees' : undefined}"));
    const scanner = readLf('src/components/qr/QrAccessView.jsx');
    assert.ok(scanner.includes("const forTrainees = audience === 'trainees';"));
    assert.ok(scanner.includes("candidate.operator_role === 'trainee' ? OPENS_FOR_TRAINEE : OPENS_FOR_STAFF"));
});

test('бар телефона стажёра — из его разделов', () => {
    const declarationOf = (name) => {
        const at = appSource.indexOf(`const ${name} `);
        let depth = 0;
        for (let i = at; i < appSource.length; i += 1) {
            const ch = appSource[i];
            if (ch === '(' || ch === '[' || ch === '{') depth += 1;
            else if (ch === ')' || ch === ']' || ch === '}') depth -= 1;
            else if (ch === ';' && depth === 0) return appSource.slice(at, i + 1);
        }
        throw new Error(name);
    };
    const { pickMobileTabs } = new Function(
        `${['MOBILE_TAB_SECTIONS', 'MOBILE_TAB_LIMIT', 'pickMobileTabs'].map(declarationOf).join('\n')}
         return { pickMobileTabs };`,
    )();
    const traineeBar = pickMobileTabs({
        wiki: true, traineeVoiceTrainer: true, traineeBaiga: true, traineeThermoboxes: true,
    });
    assert.deepEqual(traineeBar.map((tab) => tab.view), FOUR);
    // У тренера эти флаги не взводятся — его бар прежний.
    assert.ok(appSource.includes('traineeVoiceTrainer: isRestrictedTrainee(user) && canAccessVoiceTrainerSection,'));
});

test('лист «Доступ» «Байги»: строка стажёров — своей секцией и в сводке', () => {
    const circle = [
        { slot: 'super_admin', kind: 'super_admin', level: 'full', qr: false, locked: true },
        { slot: 'staff:op', kind: 'staff', code: 'op', department: 'Отдел продаж', level: 'read', qr: true, locked: false },
        { slot: 'trainee:all', kind: 'trainee', code: null, department: null, level: 'read', qr: true, locked: false },
        { slot: 'named:540', kind: 'named', person: 'Аналитик', level: 'full', qr: false, locked: false },
    ];
    const sections = circleSections(circle);
    assert.deepEqual(sections.map((section) => section.title), ['', 'Отдел продаж', 'Стажёры', 'Поимённо']);
    const trainees = sections.find((section) => section.key === 'trainee');
    assert.equal(trainees.rows[0].title, 'Все стажёры');
    assert.equal(trainees.rows[0].value, 'Чтение · после QR');
    assert.equal(slotTitle(circle[2]), 'Все стажёры');
    assert.equal(circleSummary(circle), 'супер-админы, Отдел продаж, стажёры');
    // Закрытую строку стажёров сводка не называет.
    assert.equal(circleSummary(circle.map((row) => (row.kind === 'trainee' ? { ...row, level: 'none' } : row))),
        'супер-админы, Отдел продаж');
});

test('окно QR, «История» и обложка вики говорят стажёру о его разделах', () => {
    // Окно с кодом: «Покажите этот QR тренеру» и его четыре раздела.
    const modal = appSource.split('QR-подтверждение доступа</h3>')[1].split('</p>')[0];
    assert.ok(modal.includes('{isRestrictedTrainee(user)'));
    assert.ok(modal.includes("'Покажите этот QR тренеру. После подтверждения откроются «Вики» с тренажёрами,"
        + ' «Тренажёр», «Списки Байги» и «Термокороба» — только в вашей текущей сессии.'));
    // «История» статьи — по признаку сервера: стажёру её дверь закрыта.
    const article = readLf('src/components/wiki/WikiArticle.jsx');
    assert.ok(article.includes('{!article.guest_access && article.can_view_history !== false && ('));
    // Обложка главной: «Тренажёры для обучения», а не «Все статьи вики».
    const library = readLf('src/components/wiki/WikiLibrary.jsx');
    assert.ok(library.includes('trainersOnly = false,'));
    assert.ok(library.includes("{isEditor ? 'Режим редактора' : trainersOnly ? 'Тренажёры' : 'База знаний компании'}"));
    assert.ok(library.includes('<>Тренажёры<br className="hidden sm:block" /> для обучения.</>'));
    assert.ok(readLf('src/components/wiki/WikiView.jsx').includes('trainersOnly={trainersOnly}'));
});
