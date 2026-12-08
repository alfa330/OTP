import assert from 'node:assert/strict';
import test from 'node:test';

import {
    BACK_OFFICE_EMPLOYEE_ROLES,
    DEPARTMENT_VIEW_ALLOWLIST,
    departmentAllowsView,
    departmentCodeEmployeeRole,
    departmentCodeHidesFrontOfficeTraining,
    departmentCodeHidesOperatorFields,
    departmentCodeUsesEmployeeCity,
    departmentCodeUsesEmployeeJobTitle,
    departmentHidesOperatorFields,
    departmentRestrictsViews,
    departmentUsesSimpleEmployeeAccounting,
    firstAllowedView,
} from '../src/utils/departmentViews.js';

/* Бэк-офис — отделы «Бухгалтерия» (accounting) и «HR» (hr). По решению
   владельца им оставлены «Учёт сотрудников», «Задачи» и «Вики» — и больше
   ничего. Проверяем не текст файла, а поведение предикатов: allowlist — карта
   из литералов, и опечатка в ключе роли не ломает синтаксис, она молча снимает
   ограничение (роли нет в конфиге => ограничений нет вовсе). */

const BACK_OFFICE_CODES = ['accounting', 'hr'];

const head = (code) => ({
    id: 1, role: 'admin', department_code: code, department_id: 42,
    headed_department_id: 42,
});
const supervisor = (code) => ({ id: 2, role: 'sv', department_code: code });
const employee = (code, role = 'operator') => ({ id: 3, role, department_code: code });
// Собственная роль отдела: с ней сотрудника и заводят.
const ownRole = (code) => departmentCodeEmployeeRole(code);

for (const code of BACK_OFFICE_CODES) {
    test(`${code}: у главы учёт сотрудников, задачи и QR доступ`, () => {
        const user = head(code);
        assert.equal(departmentRestrictsViews(user), true);

        assert.equal(departmentAllowsView(user, 'manage_operators'), true);
        // Псевдонимы: пункты выпадашки главы ведут в manage_users/sv_list.
        assert.equal(departmentAllowsView(user, 'manage_users'), true);
        assert.equal(departmentAllowsView(user, 'sv_list'), true);
        // «QR доступ» — не украшение: без него оператору бэк-офиса не открыть
        // «Вики» (подтверждает админ, СВ или глава, а СВ в отделе нет).
        assert.equal(departmentAllowsView(user, 'qr_access'), true);
        assert.equal(departmentAllowsView(user, 'tasks'), true);
        // «Графики работы» — с 09.11.2026: график ведут всем отделам.
        assert.equal(departmentAllowsView(user, 'work_schedules'), true);

        for (const denied of [
            'sv_hours', 'groups', 'salary', 'surveys',
            'call_evaluation', 'call_division', 'monitoring_scale', 'ai_qa',
            'trainings', 'technical_issues', 'shift_auction', 'contests',
            'resource_fte', 'departments', 'manage_admins',
        ]) {
            assert.equal(departmentAllowsView(user, denied), false, denied);
        }

        // Раздел по умолчанию — учёт сотрудников; App.jsx переводит его в
        // 'manage_users' (упрощённый учёт).
        assert.equal(firstAllowedView(user, []), 'manage_operators');
        assert.equal(departmentUsesSimpleEmployeeAccounting(user), true);
    });

    test(`${code}: у рядового сотрудника профиль и задачи`, () => {
        // Собственная роль отдела — рядом с operator: людей, заведённых до её
        // появления, никто не переписывал, и ограничение обязано действовать на
        // обоих одинаково. Стажёра с 08.12.2026 ведёт набор его должности
        // (четыре раздела, «на данный момент») — сильнее карты отдела.
        const trainee = employee(code, 'trainee');
        assert.equal(departmentAllowsView(trainee, 'profile'), false);
        assert.equal(firstAllowedView(trainee, []), 'wiki');
        for (const role of ['operator', ownRole(code)]) {
            const user = employee(code, role);
            assert.equal(departmentRestrictsViews(user), true);
            assert.equal(departmentAllowsView(user, 'profile'), true);
            // «Задачи» есть у ВСЕХ ролей отдела, а не только у главы и СВ.
            // Охват рядового считает бэкенд — здесь только видимость пункта.
            // Кроме стажёра (08.12.2026, ТЗ IC-355): у него свой набор — «Профиль», «Вики»,
            // «Тренажёр», «Списки Байги», «Задач» в нём нет.
            assert.equal(departmentAllowsView(user, 'tasks'), role !== 'trainee', `${role}/tasks`);
            // Раздел по умолчанию обязан остаться профилем: firstAllowedView
            // берёт первый элемент набора, и порядок в нём — не косметика.
            assert.equal(firstAllowedView(user, []), 'profile');

            // Кадровик ведёт графики любого отдела (владелец 09.11.2026) — только
            // своей должностью: у оператора HR «Графики работы» были бы «Моими
            // сменами», а бухгалтерии раздел не выдавали.
            const keepsSchedules = code === 'hr' && role === 'hr_manager';
            assert.equal(departmentAllowsView(user, 'work_schedules'), keepsSchedules, `${role}/work_schedules`);

            for (const denied of [
                'hours', 'salary', 'evaluation', 'surveys',
                'manage_operators', 'manage_users', 'sv_list', 'qr_access',
            ]) {
                assert.equal(departmentAllowsView(user, denied), false, `${role}/${denied}`);
            }
        }
    });

    test(`${code}: у супервайзера учёт сотрудников без QR доступа`, () => {
        // Супервайзеров в бэк-офисе не планируется, но роль обязана быть в
        // конфиге: без неё ограничение снимается целиком, и первый же
        // заведённый СВ увидел бы всё меню отдела продаж.
        const user = supervisor(code);
        assert.equal(departmentRestrictsViews(user), true);
        assert.equal(departmentAllowsView(user, 'manage_operators'), true);
        assert.equal(departmentAllowsView(user, 'tasks'), true);
        assert.equal(departmentAllowsView(user, 'qr_access'), false);
        assert.equal(departmentAllowsView(user, 'groups'), false);
        // «Графики работы» — с 09.11.2026, как у главы: график ведут всем отделам.
        assert.equal(departmentAllowsView(user, 'work_schedules'), true);
        // Псевдоним manage_users работает только у главы.
        assert.equal(departmentAllowsView(user, 'manage_users'), false);
        assert.equal(firstAllowedView(user, []), 'manage_operators');
    });

    test(`${code}: «Ивенты» остаются общими`, () => {
        // UNIVERSAL_VIEWS: пункт рендерится вне ролевых ветвей, и без
        // исключения гард видимости выкидывал бы человека обратно в профиль.
        assert.equal(departmentAllowsView(employee(code), 'events'), true);
        assert.equal(departmentAllowsView(head(code), 'events'), true);
    });

    test(`${code}: «Вики» выдаётся не этой картой`, () => {
        // Раздел даёт отделу тумблер departments.wiki_enabled вместе с
        // пространством вики (wikiEnabledFor в App.jsx). Строка 'wiki' в
        // allowlist'е была бы второй проверкой того же — и однажды разошлась
        // бы с первой. Тест держит инвариант: здесь её нет.
        assert.equal(departmentAllowsView(head(code), 'wiki'), false);
        assert.equal(departmentAllowsView(employee(code), 'wiki'), false);
        for (const roleViews of Object.values(DEPARTMENT_VIEW_ALLOWLIST[code])) {
            assert.equal(roleViews.includes('wiki'), false);
        }
    });

    test(`${code}: в карточке нет операторских полей и отметки об обучении`, () => {
        // Группа, направление и SIP-номер — поля человека на линии; их в
        // бэк-офисе нет вовсе, и валидация «Группа обязательна» не давала бы
        // завести сотрудника. Отметку «Был во фронт офисе на обучении» тоже не
        // спрашиваем: бэк-офис на линию не выходит.
        assert.equal(departmentCodeHidesOperatorFields(code), true);
        assert.equal(departmentHidesOperatorFields(employee(code)), true);
        assert.equal(departmentCodeHidesFrontOfficeTraining(code), true);
        // «Город» — только у фронт-офисов: бэк-офис сидит в головном офисе.
        assert.equal(departmentCodeUsesEmployeeCity(code), false);
        // Зато есть «Должность»: ею в бэк-офисе и различают людей — направления
        // и группы, которыми различают на линии, там не заведены вовсе.
        assert.equal(departmentCodeUsesEmployeeJobTitle(code), true);
    });

    test(`${code}: админ без своего отдела и супер-админ не ограничиваются`, () => {
        assert.equal(departmentRestrictsViews({ id: 4, role: 'admin', department_code: code }), false);
        assert.equal(departmentRestrictsViews({ id: 5, role: 'super_admin', department_code: code }), false);
    });

    test(`${code}: роли 'trainer' в конфиге нет намеренно`, () => {
        // Тренеру ограничение выдавать нельзя: TRAINER_ALLOWED_VIEWS не
        // содержит ни 'profile', ни 'manage_users', и два гарда в App.jsx
        // (тренерский → 'surveys', отдельский → firstAllowedView) начали бы
        // перекидывать вид друг другу без остановки.
        assert.equal('trainer' in DEPARTMENT_VIEW_ALLOWLIST[code], false);
        assert.equal(departmentRestrictsViews({ id: 6, role: 'trainer', department_code: code }), false);
    });
}

for (const code of BACK_OFFICE_CODES) {
    test(`${code}: своя роль сотрудника и её граница`, () => {
        const role = ownRole(code);
        assert.ok(role, 'у отдела бэк-офиса обязана быть своя роль');
        assert.equal(BACK_OFFICE_EMPLOYEE_ROLES.includes(role), true);
        // Роль читается в нижнем регистре и с пробелами по краям — она приходит
        // из базы и из черновика модалки.
        assert.equal(departmentCodeEmployeeRole(code.toUpperCase()), role);
        assert.equal(departmentCodeEmployeeRole(` ${code} `), role);

        // Ключ роли ОБЯЗАН быть в конфиге отдела: роли, которой в нём нет,
        // ограничения не касаются вовсе — человек увидел бы всё меню.
        assert.equal(role in DEPARTMENT_VIEW_ALLOWLIST[code], true);
        assert.equal(departmentRestrictsViews(employee(code, role)), true);
        assert.equal(firstAllowedView(employee(code, role), []), 'profile');
    });
}

test('роль бэк-офиса не даёт прав в чужом отделе', () => {
    // Здесь она в конфиг не вписана, поэтому ограничений НЕ получает — и это
    // ровно та причина, по которой сервер не даёт завести её вне своего отдела
    // (_back_office_employee_role в add_user). Тест фиксирует связку: пока это
    // так, серверная проверка обязана стоять.
    for (const code of ['szov', 'op', 'tez', 'front_office']) {
        assert.equal(departmentCodeEmployeeRole(code), null, code);
        for (const role of BACK_OFFICE_EMPLOYEE_ROLES) {
            assert.equal(departmentRestrictsViews(employee(code, role)), false, `${code}/${role}`);
        }
    }
});

test('роли отделов не пересекаются', () => {
    const roles = [...BACK_OFFICE_CODES, MARKETING_CODE].map(ownRole);
    assert.equal(new Set(roles).size, roles.length, 'у каждого отдела своя роль');
    assert.deepEqual([...BACK_OFFICE_EMPLOYEE_ROLES].sort(), [...roles].sort());
});

test('бэк-офис не задел остальные отделы', () => {
    assert.deepEqual(
        Object.keys(DEPARTMENT_VIEW_ALLOWLIST),
        // ООЗ — задача #359, свой тест: tests/request_processing_department_views.test.mjs.
        // Аренда авто — #391, тоже свой: tests/car_rental_department_views.test.mjs.
        // Отделы-проекты и АХО (09.11.2026) — tests/project_department_views.test.mjs.
        ['tez', 'op', 'front_office', 'accounting', 'hr', 'marketing', 'request_processing_department', 'car_rental',
            'tez_project', 'eazy_coffee', 'eazy_go', 'development', 'aho'],
    );
    // Упрощённый учёт — у бэк-офиса и фронт-офисов; у ОП и ТЭЗ выпадашка
    // со «Супервайзерами» и «Тренерами» остаётся.
    assert.equal(departmentUsesSimpleEmployeeAccounting(head('front_office')), true);
    assert.equal(departmentUsesSimpleEmployeeAccounting(head('op')), false);
    assert.equal(departmentUsesSimpleEmployeeAccounting(head('tez')), false);
    // Регистр кода отдела не важен: departmentCodeOf приводит его к нижнему.
    assert.equal(departmentUsesSimpleEmployeeAccounting(head('HR')), true);
    assert.equal(departmentAllowsView(head('Accounting'), 'manage_operators'), true);
    // Отделы на линии операторские поля сохраняют: скрытие адресное, а не
    // «у всех, кроме ОП».
    for (const code of ['szov', 'op', 'tez', 'front_office']) {
        assert.equal(departmentCodeHidesOperatorFields(code), false, code);
        assert.equal(departmentCodeUsesEmployeeJobTitle(code), false, code);
    }
});

/* ─── Маркетинг ───────────────────────────────────────────────────────────
   Отдел устроен как бэк-офис (нет линии, есть «Должность»), но набор разделов
   у него свой, и в цикл BACK_OFFICE_CODES он не входит намеренно: тот цикл
   проверяет ОТКАЗ в «Опросах», «Журнале оценок», «Делении звонков» и
   «ИИ-оценке» — ровно в тех разделах, которые маркетингу и открыты. */

const MARKETING_CODE = 'marketing';
const MARKETING_VIEWS = ['profile', 'tasks', 'surveys', 'lms', 'call_evaluation', 'call_division'];

test('маркетинг: рядовому открыты ровно шесть разделов', () => {
    const user = employee(MARKETING_CODE, ownRole(MARKETING_CODE));
    assert.equal(ownRole(MARKETING_CODE), 'marketing_manager');
    assert.equal(departmentRestrictsViews(user), true);
    for (const viewKey of MARKETING_VIEWS) {
        assert.equal(departmentAllowsView(user, viewKey), true, viewKey);
    }
    // Разделы соседних отделов остались закрыты.
    for (const viewKey of ['manage_operators', 'qr_access', 'hours', 'work_schedules',
                           'salary', 'contests', 'monitoring_scale', 'trainings']) {
        assert.equal(departmentAllowsView(user, viewKey), false, viewKey);
    }
    // «Профиль» первым: firstAllowedView берёт allow[0], и это раздел по
    // умолчанию. Только в нём сотрудник видит собственную «Должность».
    assert.equal(firstAllowedView(user, []), 'profile');
});

test('маркетинг: «Вики», «Ивенты» и «Лиды OLX» выдаются не этой картой', () => {
    const user = employee(MARKETING_CODE, ownRole(MARKETING_CODE));
    // «Ивенты» — UNIVERSAL_VIEWS: раздел общий для всех ролей.
    assert.equal(departmentAllowsView(user, 'events'), true);
    // «Вики» — тумблер departments.wiki_enabled, «Лиды OLX» и «ИИ-оценка» —
    // свои предикаты в App.jsx. Карта разделов о них знать не должна.
    for (const viewKey of ['wiki', 'olx_leads', 'ai_qa']) {
        assert.equal(departmentAllowsView(user, viewKey), false, viewKey);
    }
});

test('маркетинг: ограничение легло ТОЛЬКО на свою должность', () => {
    // Решение владельца: людей, заведённых в отделе до появления должности,
    // ограничение не касается, и глава отдела остаётся без ограничений.
    // Стажёра (08.12.2026) ограничивает не карта отдела, а набор его должности.
    for (const role of ['operator', 'sv']) {
        assert.equal(departmentRestrictsViews(employee(MARKETING_CODE, role)), false, role);
    }
    assert.equal(departmentRestrictsViews(employee(MARKETING_CODE, 'trainee')), true, 'стажёр');
    assert.equal(departmentRestrictsViews(head(MARKETING_CODE)), false, 'глава');
});

test('маркетинг: карточка сотрудника как у бэк-офиса', () => {
    assert.equal(departmentCodeUsesEmployeeJobTitle(MARKETING_CODE), true);
    assert.equal(departmentCodeHidesOperatorFields(MARKETING_CODE), true);
    assert.equal(departmentHidesOperatorFields(employee(MARKETING_CODE, 'marketing_manager')), true);
    // «Город» — признак фронт-офисов, маркетингу он не нужен.
    assert.equal(departmentCodeUsesEmployeeCity(MARKETING_CODE), false);
});
