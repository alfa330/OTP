"""Бэк-офис: отделы «Бухгалтерия» (accounting) и «HR» (hr).

Владелец оставил им «Учёт сотрудников», «Задачи» и «Вики». Разделы выдаются
РАЗНЫМИ механизмами, и все должны быть на месте:

* «Учёт сотрудников» и «Задачи» — строками в DEPARTMENT_VIEW_ALLOWLIST
  (поведение карты проверяет настоящий Node в
  tests/back_office_department_views.test.mjs). «Задачи» есть у ВСЕХ ролей
  отдела, но у рядового сотрудника охват личный — задачи, где он постановщик,
  поручитель или исполнитель, без приёмки за других. Карта разделов и гейт
  бэкенда обязаны совпадать; зеркало держит TasksSectionForBackOfficeTests;
* «Вики» — тумблером departments.wiki_enabled вместе с пространством вики;
  allowlist о разделе не знает вовсе.

Здесь — обвязка вокруг карты: что раздел «Вики» действительно гейтится
тумблером, что оператору бэк-офиса его открывает подтверждение QR и что
подтвердить это подтверждение есть кому; что «Настройки SIP» бэк-офису не
показываются ни на фронте, ни на бэкенде; и что в карточке сотрудника нет
полей человека на линии.
"""
import ast
import re
import shutil
import subprocess
import textwrap
import unittest
from pathlib import Path

from tests import source_cache


ROOT = Path(__file__).resolve().parents[1]
BOT_PATH = source_cache.monolith_flat_path()
DATABASE_PATH = source_cache.database_flat_path()
DEPARTMENT_VIEWS_PATH = ROOT / "src" / "utils" / "departmentViews.js"
ROLES_PATH = ROOT / "src" / "utils" / "roles.js"
WIKI_ACCESS_PATH = ROOT / "wiki" / "access.py"
APP_PATH = ROOT / "src" / "App.jsx"
MODAL_PATH = ROOT / "src" / "components" / "modals" / "UserEditModal.jsx"
QR_VIEW_PATH = ROOT / "src" / "components" / "qr" / "QrAccessView.jsx"
NODE_TEST = ROOT / "tests" / "back_office_department_views.test.mjs"


def _read(path):
    return path.read_text(encoding="utf-8-sig")


def _function_source(path, function_name):
    source = _read(path)
    module = source_cache.parse(source)
    function_node = next(
        node for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == function_name
    )
    return textwrap.dedent(ast.get_source_segment(source, function_node))


def _assignment_source(path, name):
    """Присваивание верхнего уровня целиком — константа, как она стоит в коде."""
    source = _read(path)
    module = source_cache.parse(source)
    node = next(
        node for node in module.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == name for target in node.targets)
    )
    return ast.get_source_segment(source, node)


class BackOfficeViewAllowlistRuntimeTests(unittest.TestCase):
    """Карта разделов — литералы: опечатка в ключе роли не ломает синтаксис,
    она молча снимает ограничение. Поэтому карту гоняем настоящим Node."""

    @unittest.skipUnless(shutil.which("node"), "Node.js is required")
    def test_back_office_views_runtime(self):
        completed = subprocess.run(
            [shutil.which("node") or "node", "--test", str(NODE_TEST)],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)


class BackOfficeAllowlistSourceTests(unittest.TestCase):
    """Записи отделов и наборы разделов — в исходнике, как у фронт-офисов."""

    def test_back_office_allowlist_entries(self):
        source = _read(DEPARTMENT_VIEWS_PATH)

        # 'profile' первым — это раздел по умолчанию (firstAllowedView берёт
        # allow[0]); переставив элементы, мы молча сменили бы стартовый экран.
        self.assertIn("const BACK_OFFICE_EMPLOYEE_VIEWS = ['profile', 'tasks'];", source)
        self.assertIn("const BACK_OFFICE_MANAGER_VIEWS = ['manage_operators', 'tasks', 'work_schedules'];", source)
        self.assertIn(
            "const BACK_OFFICE_HEAD_VIEWS = [...BACK_OFFICE_MANAGER_VIEWS, 'qr_access'];",
            source,
        )

        for code, own_role in (("accounting", "accounting_manager"), ("hr", "hr_manager")):
            self.assertIn(f"    {code}: {{", source)
            entry = source.split(f"    {code}: {{", 1)[1].split("},", 1)[0]
            self.assertIn("operator: BACK_OFFICE_EMPLOYEE_VIEWS", entry)
            self.assertIn("trainee: BACK_OFFICE_EMPLOYEE_VIEWS", entry)
            # Собственная роль отдела — тем же набором, что и остатки на
            # operator/trainee: набор один, разъехавшись, они дали бы одному
            # человеку раздел, а его соседу с прежней ролью — нет. Исключение —
            # кадровик (09.11.2026): он ведёт графики любого отдела, и
            # «Графики работы» у него — раздел, а у оператора были бы «Мои смены».
            if own_role == "hr_manager":
                self.assertIn("hr_manager: HR_EMPLOYEE_VIEWS", entry)
                self.assertIn(
                    "const HR_EMPLOYEE_VIEWS = [...BACK_OFFICE_EMPLOYEE_VIEWS, 'work_schedules'];",
                    source,
                )
            else:
                self.assertIn(f"{own_role}: BACK_OFFICE_EMPLOYEE_VIEWS", entry)
            self.assertIn("head: BACK_OFFICE_HEAD_VIEWS", entry)
            self.assertIn("sv: BACK_OFFICE_MANAGER_VIEWS", entry)

    def test_back_office_uses_simple_employee_accounting(self):
        # Ни супервайзеров, ни тренеров в этих отделах нет: выпадашка «Учёта
        # сотрудников» открывала бы два заведомо пустых списка.
        source = _read(DEPARTMENT_VIEWS_PATH)
        self.assertIn(
            "const SIMPLE_EMPLOYEE_ACCOUNTING_DEPARTMENTS = "
            "new Set(['front_office', 'accounting', 'hr', 'car_rental', 'tez_project', 'eazy_coffee', 'eazy_go', 'development', 'aho']);", source
        )

    def test_back_office_stays_out_of_front_office_only_sets(self):
        # «Графики работы» бэк-офису не выданы вовсе, а «Город» нужен только
        # фронт-офисам (они сидят по городам). Лишний код отдела в этих
        # множествах — правило, которое однажды сработает не там, где задумано.
        source = _read(DEPARTMENT_VIEWS_PATH)
        for const_name in (
            "COLLEAGUE_SCHEDULES_HIDDEN_DEPARTMENTS",
            "EMPLOYEE_CITY_DEPARTMENTS",
        ):
            line = next(
                line for line in source.splitlines()
                if line.startswith(f"const {const_name}")
            )
            self.assertNotIn("accounting", line, const_name)
            self.assertNotIn("'hr'", line, const_name)


class BackOfficeEmployeeCardTests(unittest.TestCase):
    """Карточка сотрудника бэк-офиса: без группы, направления и SIP-номера."""

    def test_operator_line_fields_helper(self):
        source = _read(DEPARTMENT_VIEWS_PATH)
        self.assertIn(
            "const OPERATOR_FIELDS_HIDDEN_DEPARTMENTS = new Set(['accounting', 'hr', 'marketing', 'car_rental', 'aho']);",
            source,
        )
        self.assertIn("export const departmentCodeHidesOperatorFields = (code) => {", source)
        self.assertIn(
            "export const departmentHidesOperatorFields = (user) ="
            "> departmentCodeHidesOperatorFields(departmentCodeOf(user));",
            source,
        )

    def test_front_office_training_is_hidden_for_back_office_too(self):
        source = _read(DEPARTMENT_VIEWS_PATH)
        self.assertIn(
            "const FRONT_OFFICE_TRAINING_HIDDEN_DEPARTMENTS = "
            "new Set(['front_office', 'accounting', 'hr', 'request_processing_department', 'car_rental', 'tez_project', 'eazy_coffee', 'eazy_go', 'development', 'aho']);", source
        )

    def test_modal_hides_group_direction_and_sip(self):
        modal = _read(MODAL_PATH)
        self.assertIn(
            "const showOperatorLineFields = !departmentCodeHidesOperatorFields(effectiveDeptCode);",
            modal,
        )
        # Направление и SIP у ООЗ гаснут отдельно (задача #359), но у
        # бэк-офиса оба по-прежнему выводятся из showOperatorLineFields.
        self.assertIn(
            "const showDirectionField = showOperatorLineFields && "
            "!departmentCodeHidesEmployeeDirection(effectiveDeptCode);",
            modal,
        )
        self.assertIn(
            "const showSipField = showOperatorLineFields && "
            "!departmentCodeHidesEmployeeSipInput(effectiveDeptCode);",
            modal,
        )
        # Оба режима модалки: создание и редактирование. Поле, забытое в одной
        # из веток, всплыло бы только у того, кто открыл карточку уже
        # заведённого сотрудника.
        self.assertEqual(modal.count("{showSipField && ("), 2)             # SIP-номер
        self.assertEqual(modal.count("&& showOperatorLineFields && ("), 2)  # группа
        self.assertEqual(modal.count("&& showDirectionField && ("), 2)      # направление

    def test_group_and_direction_are_not_required_for_back_office(self):
        # Без этого глава бэк-офиса не смог бы завести человека вовсе:
        # валидация требовала выбрать группу и направление, которых нет.
        modal = _read(MODAL_PATH)
        self.assertIn(
            "if (isCreateMode && isOperatorUser && showOperatorLineFields && !groupMayStayEmpty && !editedUser.group_id) {",
            modal,
        )
        self.assertIn(
            # showDirectionField выводится из showOperatorLineFields (см. выше),
            # поэтому бэк-офис по-прежнему не обязан выбирать направление.
            "if (isOperatorUser && showDirectionField && !directionMayStayEmpty && !editedUser.direction_id) {",
            modal,
        )


class BackOfficeSipSettingsTests(unittest.TestCase):
    """«Настройки SIP» — телефония. Бэк-офис звонков не принимает."""

    def test_frontend_gate_is_scoped_to_telephony_departments(self):
        app = _read(APP_PATH)
        self.assertIn(
            "const SIP_SETTINGS_DEPARTMENT_CODES = new Set(['szov', 'op', 'tez']);",
            app,
        )
        self.assertIn(
            "const isSipSettingsDepartmentHead = (userLike) => (\n"
            "    isDepartmentHead(userLike)\n"
            "    && aiQaHeadDepartmentCodesOf(userLike).some((code) => "
            "SIP_SETTINGS_DEPARTMENT_CODES.has(code))\n"
            ");",
            app,
        )
        # Прежний гейт пускал ЛЮБОГО главу отдела — из-за него раздел и вылез
        # у главы HR.
        self.assertNotIn(
            "const canAccessSipSettings = isAdminLikeRole || isDepartmentHeadUser",
            app,
        )
        # Раздел разъехался на два, и общего флага не осталось: «Таксопарки»
        # пускают главу отдела с локальной АТС и СВ того же отдела (продажи,
        # СЗоВ), «Tez» — только главу ТЭЗ.
        self.assertNotIn("const canAccessSipSettings =", app)
        self.assertIn(
            "const canAccessSipSettingsFleet = isAdminLikeRole\n"
            "                || isSipSettingsFleetDepartmentHead(user)\n"
            "                || isSipSettingsFleetSupervisor(user);",
            app,
        )
        # Предикат СВ — СВОЙ, а не переиспользованный: isOpSalesSupervisorForAiQa
        # раздают «ИИ-оценка» и «Касания», и расширь мы его на СЗоВ — супервайзер
        # молча получил бы ещё два чужих раздела.
        supervisor = app.split("const isSipSettingsFleetSupervisor = (userLike) => {", 1)[1].split("};", 1)[0]
        self.assertIn("SIP_SETTINGS_ASTERISK_DEPARTMENT_CODES.has(code)", supervisor)
        self.assertIn("isSupervisorRole(userLike?.role)", supervisor)
        self.assertIn(
            "const canAccessSipSettingsTez = isAdminLikeRole\n"
            "                || isSipSettingsTezDepartmentHead(user);",
            app,
        )

    def test_backend_mirror_replaces_base_admin_role_for_heads(self):
        source = _read(BOT_PATH)
        self.assertIn(
            "SIP_SETTINGS_DEPARTMENT_CODES = frozenset({'szov', 'op', 'tez'})",
            source,
        )
        guard = _function_source(BOT_PATH, "_can_manage_sip_config")
        # Роль главы отдела ЗАМЕНЯЕТ базовую: глава с role='admin' проходил
        # первой же строкой как глобальный админ.
        self.assertNotIn("if _is_admin_role(role):", guard)
        self.assertIn("_is_global_admin_requester(role, requester_id)", guard)
        self.assertIn("if _is_sip_settings_department_head(requester_id):", guard)
        self.assertNotIn("if _headed_department_id(requester_id) is not None:", guard)

        head_check = _function_source(BOT_PATH, "_is_sip_settings_department_head")
        self.assertIn("SIP_SETTINGS_DEPARTMENT_CODES", head_check)


class BackOfficeWikiSectionTests(unittest.TestCase):
    """«Вики» бэк-офису выдаёт тумблер отдела + пространство, а не allowlist."""

    def test_wiki_is_not_gated_by_the_department_allowlist(self):
        views = _read(DEPARTMENT_VIEWS_PATH)
        allowlist = views.split("export const DEPARTMENT_VIEW_ALLOWLIST", 1)[1].split("};", 1)[0]
        self.assertNotIn("'wiki'", allowlist)

        app = _read(APP_PATH)
        self.assertIn("const wikiEnabledFor = (user) => user?.wiki_enabled !== false;", app)
        self.assertIn("if (view === 'wiki' && wikiSectionEnabled) return;", app)
        self.assertIn("{wikiSectionEnabled && (", app)

    def test_profile_payload_requires_both_toggle_and_space(self):
        # Тумблер отвечает «раздел выдан?», пространство — «есть ли в нём для
        # отдела хоть что-нибудь». Новый отдел без пространства не должен
        # получить пункт меню, ведущий в пустой раздел.
        payload = _function_source(BOT_PATH, "_get_user_payload")
        self.assertIn("wiki_enabled = db.department_wiki_enabled(department_id)", payload)
        self.assertIn("wiki_enabled = db.department_has_wiki_space(", payload)
        self.assertIn('"wiki_enabled": wiki_enabled,', payload)


class BackOfficeQrAccessTests(unittest.TestCase):
    """У главы бэк-офиса есть «QR доступ» — иначе «Вики» сотрудникам не открыть."""

    def test_operator_needs_qr_confirmation_for_sensitive_sections(self):
        app = _read(APP_PATH)
        # Бухгалтерия и маркетинг здесь наравне с оператором: до появления
        # собственной должности эти люди БЫЛИ операторами, и подтверждение им
        # требовалось. Кадровика в наборе нет — снят 22.09.2026 по решению
        # владельца, см. test_hr_manager_enters_the_wiki_without_a_qr.
        #
        # Перечисление, а не isBackOfficeEmployeeRole: общий предикат не выразит
        # разницу между должностями бэк-офиса и, сняв гейт кадровику, снял бы
        # его молча всем троим.
        self.assertIn(
            "const SENSITIVE_QR_GATED_ROLES = new Set("
            "['operator', 'accounting_manager', 'marketing_manager']);",
            app,
        )
        self.assertIn(
            "    SENSITIVE_QR_GATED_ROLES.has(normalizeRole(userLike?.role))\n"
            "    && !isDepartmentHead(userLike)\n"
            ");",
            app,
        )
        self.assertIn("{departmentAllowsView(user, 'qr_access') && (", app)

    def test_department_head_may_confirm_own_employees(self):
        # Подтверждает админ, супервайзер или глава отдела. Супервайзеров в
        # бэк-офисе нет — остаётся глава, и его право ограничено своим отделом.
        approval = _function_source(BOT_PATH, "_sensitive_access_approval_error")
        self.assertIn("if headed:", approval)
        self.assertIn("if operator_department_id is not None and int(operator_department_id) in headed:", approval)


class BackOfficeHeadSidebarTests(unittest.TestCase):
    """Глава бэк-офиса ходит по ветке менеджера: один пункт «Учёт сотрудников»."""

    def test_simple_employee_accounting_sidebar_item(self):
        app = _read(APP_PATH)
        # Условие выросло исключением для кадров: у отдела HR учёт больше не
        # упрощённый — ему выдан полный набор списков (см.
        # tests/test_hr_employee_accounting_scope.py).
        self.assertIn(
            "{isDepartmentHeadUser && !isEmployeeAccountingManager "
            "&& departmentUsesSimpleEmployeeAccounting(user) && (",
            app,
        )
        self.assertIn(
            "else if (departmentUsesSimpleEmployeeAccounting(user) && "
            "['sv_list', 'manage_trainers'].includes(view)) redirectToView('manage_users');",
            app,
        )

    def test_supervisor_item_is_gated_by_the_allowlist(self):
        # У СВ бэк-офиса пункт появляется строкой 'manage_operators' в карте;
        # без гейта он приехал бы и в отделы, где раздел не выдан.
        app = _read(APP_PATH)
        self.assertIn(
            "{departmentAllowsView(user, 'manage_operators') && !isDepartmentHeadUser && (",
            app,
        )


class SipSettingsGateRuntimeTests(unittest.TestCase):
    """Гейт настроек SIP гоняем настоящим кодом, а не сверкой строк.

    Дыра, из-за которой раздел вылез у главы HR, была именно в ПОРЯДКЕ условий:
    `_is_admin_role(role)` стоял первым и пропускал главу с базовой role='admin'
    как глобального админа. Такое ловится только исполнением.
    """

    DEPARTMENTS = {
        1: {'code': 'szov'}, 367: {'code': 'op'}, 560: {'code': 'tez'},
        909: {'code': 'front_office'}, 1499: {'code': 'hr'}, 1500: {'code': 'accounting'},
    }

    def _gate(self, headed, own_department):
        """Собирает _can_manage_sip_config на двойниках зависимостей."""
        outer = self

        class _Db:
            def get_department_by_id(self, department_id):
                return outer.DEPARTMENTS.get(department_id)

            def get_user_department_id(self, user_id):
                return own_department.get(user_id)

        def _code_of(user_id):
            department = outer.DEPARTMENTS.get(own_department.get(user_id)) or {}
            return department.get('code', '')

        namespace = {
            'db': _Db(),
            '_headed_department_ids': lambda uid: frozenset(headed.get(uid, ())),
            '_headed_department_id': lambda uid: (sorted(headed[uid])[0] if headed.get(uid) else None),
            '_is_admin_role': lambda role: role in ('admin', 'super_admin'),
            '_is_super_admin_role': lambda role: role == 'super_admin',
            '_is_supervisor_role': lambda role: role == 'sv',
            '_department_code_of_user': _code_of,
            'AI_QA_OP_DEPARTMENT_ID': 367,
        }
        exec(_function_source(BOT_PATH, '_is_global_admin_requester'), namespace)
        exec("SIP_SETTINGS_DEPARTMENT_CODES = frozenset({'szov', 'op', 'tez'})", namespace)
        exec("SIP_SETTINGS_SUPERVISOR_DEPARTMENT_CODES = frozenset({'szov', 'op'})", namespace)
        exec(_function_source(BOT_PATH, '_is_sip_settings_department_head'), namespace)
        exec(_function_source(BOT_PATH, '_can_manage_sip_config'), namespace)
        return namespace['_can_manage_sip_config']

    def test_gate_lets_in_telephony_departments_only(self):
        headed = {10: {1499}, 11: {1500}, 12: {909}, 13: {1}, 14: {367}, 15: {560}}
        own = {20: 367, 21: 1499, 22: 1499, 23: 1, 24: 560, 25: 909}
        can = self._gate(headed, own)

        self.assertTrue(can(1, 'super_admin'))
        self.assertTrue(can(2, 'admin'))          # админ вне отделов

        # Ровно тот случай, с которого началась правка.
        self.assertFalse(can(10, 'admin'), 'глава HR')
        self.assertFalse(can(11, 'admin'), 'глава Бухгалтерии')
        # Фронт-офисы телефонии тоже не имеют — раздел ушёл и у них.
        self.assertFalse(can(12, 'admin'), 'глава фронт-офисов')

        self.assertTrue(can(13, 'admin'), 'глава СЗоВ')
        self.assertTrue(can(14, 'admin'), 'глава ОП')
        self.assertTrue(can(15, 'admin'), 'глава ТЭЗ')

        self.assertTrue(can(20, 'sv'), 'СВ отдела продаж')
        # СЗоВ открыт супервайзерам 21.09.2026: телефонию отдела ведут они.
        self.assertTrue(can(23, 'sv'), 'СВ СЗоВ')
        self.assertFalse(can(21, 'sv'), 'СВ бэк-офиса')
        # У Тез КЦ раздел остался у главы: супервайзеров туда не звали, и
        # заодно со СЗоВ они попасть не должны.
        self.assertFalse(can(24, 'sv'), 'СВ Тез КЦ')
        self.assertFalse(can(25, 'sv'), 'СВ фронт-офисов')
        self.assertFalse(can(22, 'operator'), 'рядовой сотрудник')

    def test_head_of_two_departments_passes_by_the_telephony_one(self):
        # Глава может возглавлять несколько отделов; хватает одного с телефонией.
        can = self._gate({30: {1499, 367}, 31: {1499, 1500}}, {})
        self.assertTrue(can(30, 'admin'))
        self.assertFalse(can(31, 'admin'))


class EmployeeJobTitleFieldTests(unittest.TestCase):
    """«Должность» для бэк-офиса — устроена как «Город» у фронт-офисов:
    обычная колонка users + дубль в user_hr_profiles, показ по коду отдела
    СОТРУДНИКА.

    Колонка называется job_title, а не position: position — ключевое слово
    Postgres, а SQL здесь местами собирается строкой (в update_user —
    f"SELECT role, {field} FROM users").
    """

    def test_schema_adds_the_column_to_both_tables(self):
        source = _read(DATABASE_PATH)
        self.assertIn("job_title VARCHAR(255),", source)          # CREATE TABLE users
        self.assertIn("job_title VARCHAR(255)\n", source)         # CREATE user_hr_profiles
        self.assertEqual(
            2, source.count("ADD COLUMN IF NOT EXISTS job_title VARCHAR(255);"),
            "ALTER нужен и для users, и для user_hr_profiles",
        )
        # position закрыт намеренно — проверяем, что его не завезли обратно.
        self.assertNotIn("ADD COLUMN IF NOT EXISTS position ", source)

    def test_field_is_writable_through_both_paths(self):
        source = _read(DATABASE_PATH)
        # Точечное обновление поля кладёт его в кадровую карточку, а не только
        # в users: иначе users и user_hr_profiles разъедутся.
        self.assertIn("'card_number', 'city', 'job_title'", source)
        # Массовое создание.
        self.assertIn("        job_title=None,", source)

        bot = _read(BOT_PATH)
        self.assertIn(
            "        job_title = str(data.get('job_title') or '').strip() or None",
            bot,
        )
        self.assertIn("            job_title=job_title,", bot)

    def test_lists_append_the_column_at_the_end(self):
        # Оба списка читаются по ИНДЕКСАМ, поэтому колонку дописывают в конец;
        # вставка в середину молча сдвинула бы все поля ниже.
        bot = _read(BOT_PATH)
        self.assertIn('"city": row[51] or "",\n                        "job_title": row[52] or ""', bot)
        self.assertIn('"city": sv[40] or "",\n                        "job_title": sv[41] or ""', bot)

    def test_frontend_helper_and_card(self):
        views = _read(DEPARTMENT_VIEWS_PATH)
        self.assertIn(
            "const EMPLOYEE_JOB_TITLE_DEPARTMENTS = "
            "new Set(['accounting', 'hr', 'marketing', 'request_processing_department', 'car_rental', 'tez_project', 'eazy_coffee', 'eazy_go', 'development', 'aho']);",
            views,
        )
        self.assertIn("export const departmentCodeUsesEmployeeJobTitle = (code) => {", views)

        # Форма спрашивает должность ещё и у фронт-офисов (колонка табеля,
        # 06.11.2026) — отдельным признаком, списки по-прежнему на наборе выше.
        self.assertIn("export const departmentCodeAsksEmployeeJobTitle = (code) => {", views)
        # С 16.11.2026 — ещё СЗоВ, ОП, IT и финаналитика: должности по «Списку
        # работников» владельца записаны всем, а поправить их в карточке было негде.
        self.assertIn(
            "const EMPLOYEE_JOB_TITLE_FORM_ONLY_DEPARTMENTS = "
            "new Set(['front_office', 'szov', 'op', 'it', 'analytik']);",
            views,
        )
        modal = _read(MODAL_PATH)
        self.assertIn(
            "const showEmployeeJobTitle = departmentCodeAsksEmployeeJobTitle(effectiveDeptCode);",
            modal,
        )
        # Поле в обоих режимах модалки.
        self.assertEqual(2, modal.count(">Должность</label>"))
        self.assertEqual(2, modal.count("job_title: e.target.value"))

    def test_frontend_sends_and_diffs_the_field(self):
        app = _read(APP_PATH)
        self.assertIn("job_title: normalizeTextForApi(editedUser.job_title),", app)
        self.assertIn("field: 'job_title',", app)
        self.assertIn("label: 'Должность',", app)

    def test_name_field_is_labelled_fio(self):
        # Поле одно (editedUser.name) и хранит ФИО целиком — подпись обязана
        # совпадать в обоих режимах, иначе карточка только что заведённого
        # сотрудника называет его иначе, чем форма создания.
        modal = _read(MODAL_PATH)
        self.assertNotIn(">Имя</label>", modal)
        self.assertIn('setModalError("ФИО обязательно.");', modal)


class CreateUserSqlBalanceTests(unittest.TestCase):
    """В create_user запросы собраны руками: колонки, плейсхолдеры и кортеж
    параметров живут в трёх разных местах. Забытый параметр — не синтаксис, а
    сдвиг значений по колонкам, и находят его уже в данных."""

    def test_placeholders_match_parameters(self):
        source = _read(DATABASE_PATH)
        module = source_cache.parse(source)
        create_user = next(
            node for node in ast.walk(module)
            if isinstance(node, ast.FunctionDef) and node.name == "create_user"
        )

        checked = 0
        for call in ast.walk(create_user):
            if not (isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "execute"
                    and len(call.args) == 2):
                continue
            sql_node, params_node = call.args
            if not (isinstance(sql_node, ast.Constant) and isinstance(sql_node.value, str)):
                continue
            if not isinstance(params_node, ast.Tuple):
                continue
            sql = sql_node.value
            if "INSERT INTO" not in sql and "UPDATE " not in sql:
                continue
            checked += 1
            self.assertEqual(
                sql.count("%s"), len(params_node.elts),
                f"строка {call.lineno}: плейсхолдеров и параметров разное число",
            )

        # Страховка от «тест ничего не проверил»: запросов в create_user много.
        self.assertGreaterEqual(checked, 6)

    def test_users_insert_lists_job_title_next_to_city(self):
        # Порядок — единственное, чего счётчик выше не ловит.
        source = _read(DATABASE_PATH)
        self.assertIn("card_number, city, job_title, internship_in_company", source)
        self.assertIn(
            "                    card_number,\n"
            "                    city,\n"
            "                    job_title,\n",
            source,
        )
        self.assertEqual(
            2, source.count("card_number, city, job_title, internship_in_company_value"),
            "обе UPDATE-ветки create_user (по имени и по telegram_id)",
        )


class BackOfficeUserCreationBackendTests(unittest.TestCase):
    """Сервер тоже не должен требовать направление у бэк-офиса.

    Скрыть поле на фронте мало: ручка создания сотрудника проверяет
    direction_id сама и отвечала «Missing required field: direction_id».
    """

    def test_department_is_resolved_before_the_direction_check(self):
        # Суть бага была в ПОРЯДКЕ: отдел разбирался ниже проверки направления,
        # поэтому проверка не могла знать, что направлений у отдела нет.
        source = _read(BOT_PATH)
        endpoint = _function_source(BOT_PATH, "add_user")

        resolved_at = endpoint.index("line_fields_hidden = _department_hides_operator_line_fields(department_id)")
        checked_at = endpoint.index('"error": "Missing required field: direction_id"')
        self.assertLess(
            resolved_at, checked_at,
            "отдел обязан разбираться ДО проверки направления",
        )
        # Отдел разбирается один раз: второй копии этого блока быть не должно.
        self.assertEqual(1, endpoint.count("department_id = requester_dept_id"))
        self.assertEqual(1, source.count("line_fields_hidden = _department_hides_operator_line_fields"))

    def test_direction_is_optional_only_for_back_office(self):
        endpoint = _function_source(BOT_PATH, "add_user")
        # direction_hidden = бэк-офис ИЛИ отдел без направлений (ООЗ, #359):
        # первое слагаемое — ровно прежнее условие, бэк-офис не потерян.
        self.assertIn(
            "direction_hidden = line_fields_hidden or _department_hides_employee_direction(department_id)",
            endpoint,
        )
        # direction_skipped = direction_hidden ИЛИ необязательное направление не
        # выбрали (отдел аналитики, 06.10.2026): первое слагаемое — прежнее
        # условие целиком, бэк-офис и ООЗ не потеряны. Сам отдел аналитики
        # проверяет tests/test_analytics_department_direction.py.
        self.assertIn(
            "direction_skipped = direction_hidden or (\n"
            "            not data.get('direction_id')\n"
            "            and _department_has_optional_employee_direction(department_id)\n"
            "        )",
            endpoint,
        )
        self.assertIn(
            "if role == 'operator' and not direction_skipped and not data.get('direction_id'):",
            endpoint,
        )
        self.assertIn("                if direction_skipped:\n                    direction_id = None", endpoint)
        # Фолбэк «СВ наследует своё направление» бэк-офису тоже не нужен.
        self.assertIn(
            "if role == 'operator' and not direction_id and not direction_skipped:",
            endpoint,
        )
        # Три перехода читают один и тот же признак: прежнего имени в них нет.
        self.assertEqual(2, endpoint.count("direction_hidden"))
        # Старое условие не должно остаться нигде: иначе один из трёх
        # переходов снова требовал бы направление у ООЗ.
        self.assertNotIn("not line_fields_hidden", endpoint)

    def test_helper_matches_the_frontend_set(self):
        source = _read(BOT_PATH)
        self.assertIn(
            "OPERATOR_FIELDS_HIDDEN_DEPARTMENT_CODES = frozenset({'accounting', 'hr', 'marketing', 'car_rental', 'aho'})",
            source,
        )
        views = _read(DEPARTMENT_VIEWS_PATH)
        self.assertIn(
            "const OPERATOR_FIELDS_HIDDEN_DEPARTMENTS = new Set(['accounting', 'hr', 'marketing', 'car_rental', 'aho']);",
            views,
        )

    def test_helper_runtime(self):
        departments = {
            1: {'code': 'szov'}, 367: {'code': 'op'}, 560: {'code': 'tez'},
            909: {'code': 'front_office'}, 1499: {'code': 'hr'}, 1500: {'code': 'accounting'},
        }

        class _Db:
            def get_department_by_id(self, department_id):
                return departments.get(department_id)

        namespace = {'db': _Db()}
        exec("OPERATOR_FIELDS_HIDDEN_DEPARTMENT_CODES = frozenset({'accounting', 'hr', 'marketing'})", namespace)
        exec(_function_source(BOT_PATH, "_department_hides_operator_line_fields"), namespace)
        hides = namespace["_department_hides_operator_line_fields"]

        self.assertTrue(hides(1499), 'HR')
        self.assertTrue(hides(1500), 'Бухгалтерия')
        self.assertTrue(hides('1500'), 'id строкой из JSON')
        for department_id in (1, 367, 560, 909):
            self.assertFalse(hides(department_id), departments[department_id]['code'])
        # Отдел неизвестен — проверку не снимаем: это операторы на линии.
        self.assertFalse(hides(None))
        self.assertFalse(hides(999999))
        self.assertFalse(hides('не число'))


class BackOfficeEmployeeRoleTests(unittest.TestCase):
    """Рядовой сотрудник бэк-офиса заводится не оператором.

    'operator' в этой системе означает человека НА ЛИНИИ — с направлением,
    группой, часами и оценками. Бухгалтеру и кадровику эта роль давала бы
    разделы и поля, которых у них нет.
    """

    ROLES = ('hr_manager', 'accounting_manager')

    def test_role_is_known_everywhere_at_operator_level(self):
        # Шкала ролей продублирована в четырёх местах. Пропуск в любом из них
        # НЕ падает — он молча роняет уровень до нуля, а нулевой уровень в вике
        # не проходит ни одного min_role_level: раздел просто окажется пустым.
        for path in (BOT_PATH, DATABASE_PATH, ROLES_PATH, WIKI_ACCESS_PATH):
            source = _read(path)
            for role in self.ROLES:
                self.assertRegex(
                    source, rf"'?{role}'?:\s*10\b",
                    f"{path.name}: {role} должен быть на уровне оператора",
                )

    def test_db_check_and_column_width(self):
        source = _read(DATABASE_PATH)
        # CHECK пересобирается целиком — ALTER ... ADD CONSTRAINT не «дополняет».
        self.assertIn("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check;", source)
        self.assertIn("'operator', 'trainee', 'hr_manager', 'accounting_manager'", source)
        # 'accounting_manager' — 18 символов; в прежний VARCHAR(20) влезало впритык.
        self.assertEqual(18, len('accounting_manager'))
        self.assertIn("ALTER TABLE users ALTER COLUMN role TYPE VARCHAR(32);", source)
        self.assertIn("role VARCHAR(32) NOT NULL CHECK(role IN (", source)

    def test_backend_lets_the_head_create_the_role(self):
        endpoint = _function_source(BOT_PATH, "add_user")
        self.assertIn("'hr_manager', 'accounting_manager', 'marketing_manager'):", endpoint)
        # Прежняя формулировка пускала главу только к операторам и стажёрам —
        # то есть ни к кому из тех, кто у него есть.
        self.assertNotIn(
            "and role not in ('operator', 'trainee'):\n"
            '            return jsonify({"error": "Scoped managers can create only operators or trainees"}), 403',
            endpoint,
        )
        self.assertIn("role not in BACK_OFFICE_EMPLOYEE_ROLES", endpoint)

    def test_role_is_bound_to_its_department(self):
        # Роль вне своего отдела — дыра в правах, а не опечатка: в чужом отделе
        # её нет в DEPARTMENT_VIEW_ALLOWLIST, а роль вне конфига ограничений не
        # получает вовсе.
        endpoint = _function_source(BOT_PATH, "add_user")
        guard = "if role in BACK_OFFICE_EMPLOYEE_ROLES and _back_office_employee_role(department_id) != role:"
        self.assertIn(guard, endpoint)
        # Отдел обязан быть разобран ДО проверки.
        self.assertLess(endpoint.index("department_id = requester_dept_id"), endpoint.index(guard))

    def test_employee_lists_include_the_new_roles(self):
        # Без этого глава открывает «Учёт сотрудников» и видит пустой список:
        # люди в базе есть, а оба фильтра — серверный и клиентский — их режут.
        bot = _read(BOT_PATH)
        self.assertIn(
            "visible_roles = ['operator', 'trainee', 'trainer', *sorted(BACK_OFFICE_EMPLOYEE_ROLES)]",
            bot,
        )
        app = _read(APP_PATH)
        self.assertIn(
            "const RANK_AND_FILE_ROLES = Object.freeze(['operator', 'trainee', ...BACK_OFFICE_EMPLOYEE_ROLES]);",
            app,
        )
        self.assertIn("isRankAndFileRole(employee?.role)", app)
        # Ветки меню и рендера рядового сотрудника — обе.
        self.assertEqual(2, app.count("{isRankAndFileRole(currentUserRole) && !isScopedDepartmentHead && ("))
        self.assertNotIn("(currentUserRole === 'operator' || currentUserRole === 'trainee') && !isScopedDepartmentHead", app)

    def test_qr_gate_survives_the_rename(self):
        # До появления своей роли эти люди были операторами и подтверждение QR
        # для «Вики» им требовалось. Переименование должности не повод снять его —
        # бухгалтерия и маркетинг проходят подтверждение по-прежнему.
        wiki = _read(WIKI_ACCESS_PATH)
        self.assertIn(
            "QR_GATED_ROLES = frozenset({'operator', 'accounting_manager', 'marketing_manager'})",
            wiki,
        )
        self.assertIn("return normalize_role(otp_role) in QR_GATED_ROLES", wiki)

    def test_hr_manager_enters_the_wiki_without_a_qr(self):
        """22.09.2026 владелец снял подтверждение ИМЕННО у кадровиков.

        Дословно: «убери данное подтверждение, пусть будет доступ без него
        именно у hr менеджеров». Снято только у одной должности: подтвердить
        доступ кадровику было некому — супервайзеров в отделе нет, оставался
        один глава.

        Оба набора проверяем вместе: фронт и бэкенд обязаны совпадать, иначе
        экран покажет замок там, где сервер пускает.
        """
        wiki = _read(WIKI_ACCESS_PATH)
        self.assertNotIn("'hr_manager'", wiki.split("QR_GATED_ROLES = frozenset(")[1].split(')')[0])
        app = _read(APP_PATH)
        gated = app.split("const SENSITIVE_QR_GATED_ROLES = new Set(")[1].split(');')[0]
        self.assertNotIn("hr_manager", gated)
        # Бухгалтерию и маркетинг снятие не задело.
        for role in ("accounting_manager", "marketing_manager"):
            with self.subTest(role=role):
                self.assertIn(role, gated)
                self.assertIn(role, wiki.split("QR_GATED_ROLES = frozenset(")[1].split(')')[0])

    def test_helper_runtime(self):
        departments = {
            1: {'code': 'szov'}, 909: {'code': 'front_office'},
            1499: {'code': 'hr'}, 1500: {'code': 'accounting'},
        }

        class _Db:
            def get_department_by_id(self, department_id):
                return departments.get(department_id)

        namespace = {'db': _Db()}
        exec("BACK_OFFICE_EMPLOYEE_ROLE_BY_DEPARTMENT_CODE = "
             "{'accounting': 'accounting_manager', 'hr': 'hr_manager'}", namespace)
        exec(_function_source(BOT_PATH, "_back_office_employee_role"), namespace)
        role_of = namespace["_back_office_employee_role"]

        self.assertEqual('hr_manager', role_of(1499))
        self.assertEqual('accounting_manager', role_of(1500))
        self.assertEqual('accounting_manager', role_of('1500'))   # id строкой из JSON
        for department_id in (1, 909, None, 999999, 'не число'):
            self.assertIsNone(role_of(department_id), repr(department_id))


class ProfileSectionTests(unittest.TestCase):
    """«Профиль»: без плашки роли у всех, без операторского — у бэк-офиса.

    С 25.09.2026 разметка профиля — ProfileView.jsx; App.jsx решает, что ему
    отдать, по тому же флагу profileHidesOperatorBlocks."""

    PROFILE_VIEW = ROOT / "src" / "components" / "profile" / "ProfileView.jsx"

    def test_role_badge_is_gone_for_everyone(self):
        # Плашка печатала СЫРОЕ значение из базы («operator», «sv») латиницей,
        # с фолбэком «Оператор», который у любой другой должности просто неверен.
        app = _read(APP_PATH)
        self.assertNotIn("{profileData.role || 'Оператор'}", app)
        self.assertNotIn('fas fa-user-tag"></FaIcon> {profileData.role', app)
        view = _read(self.PROFILE_VIEW)
        self.assertNotIn("profile.role", view)
        self.assertNotIn("profile?.role", view)

    def test_operator_blocks_are_gated(self):
        app = _read(APP_PATH)
        self.assertIn(
            # Стажёру — тоже (08.12.2026): часов, оценок и тренингов у него нет, ручки ему закрыты.
            "const profileHidesOperatorBlocks = departmentHidesOperatorFields(user) || isTraineeViewer;",
            app,
        )
        # Показатели оценок/часов, смена ставки и её строка — всё, что ведёт в
        # разделы, которых у бэк-офиса нет, — App.jsx не отдаёт вовсе.
        # Одни и те же пропсы для обоих видов «Профиля» (новый — СЗоВ, ОП и
        # Тез КЦ; прежний — остальным), собраны в profileViewProps.
        self.assertIn("hidesOperatorBlocks: profileHidesOperatorBlocks,", app)
        self.assertIn("stats: profileHidesOperatorBlocks ? null : buildProfileStats(),", app)
        self.assertIn("rateBanner: profileHidesOperatorBlocks ? null : (", app)
        self.assertIn("onChangeRate: !profileHidesOperatorBlocks && user?.role === 'operator'", app)

        view = _read(self.PROFILE_VIEW)
        # Полоса показателей — только при открытых операторских блоках.
        self.assertIn("{!hidesOperatorBlocks && Array.isArray(stats) && stats.length > 0 && <StatStrip", view)
        # Взамен супервайзера и ставки — отдел; должность — строкой под именем.
        work = view.partition('title="Работа">')[2]
        gated, _, _ = work.partition("workRow('Дата найма'")
        branch, _, operator = gated.partition(") : (")
        self.assertIn("workRow('Отдел', profile?.department_name)", branch)
        # Подпись — по роли (03.11.2026): у оператора «Супервайзер», у СВ и выше «Руководитель».
        self.assertIn("workRow(supervisorLabel, profile?.supervisor_name)", operator)
        self.assertIn("workRow('Ставка', rateLabel", operator)
        self.assertIn("const subtitle = hidesOperatorBlocks ? profile?.job_title : profile?.direction;", view)

        # Компьютер (стиль macOS, 25.09.2026): те же решения строками «Работы».
        desktop = view.partition("function DesktopTop(")[2]
        self.assertIn("{!hidesOperatorBlocks && Array.isArray(stats) && stats.length > 0 && <StatCards", desktop)
        rows = desktop.partition("const workRows = hidesOperatorBlocks ? [")[2]
        back_office, _, operator = rows.partition("] : [")
        self.assertIn("label: 'Должность'", back_office)
        self.assertIn("label: 'Отдел'", back_office)
        self.assertIn("label: supervisorLabel", operator.partition("label: 'Дата найма'")[0])
        self.assertIn("label: 'Ставка'", operator.partition("label: 'Дата найма'")[0])
        self.assertIn("hidesOperatorBlocks ? profile.job_title : profile.direction,", desktop)

    def test_backend_sends_job_title_and_department(self):
        endpoint = _function_source(BOT_PATH, "get_user_profile")
        self.assertIn("profile_data.update(db.get_user_hr_card(user[0]))", endpoint)
        card = _function_source(DATABASE_PATH, "get_user_hr_card") if False else _read(DATABASE_PATH)
        self.assertIn("def get_user_hr_card(self, user_id):", card)
        self.assertIn('return {"job_title": row[0], "department_name": row[1]}', card)

    def test_columns_use_the_staff_variant_for_back_office(self):
        # «Супервайзер», «Направление», «Ставка», «SIP» и «Вод. права» —
        # операторские колонки; вариант 'staff' их уже не рисует.
        #
        # Этот набор кормит «Операторов» у СВ и тренера (manage_operators) и
        # списки супервайзеров/тренеров/админов — экраны, где отдел один и
        # берётся у смотрящего. У «Учета сотрудников» с его фильтром по
        # отделу — свой набор, см. EmployeeSectionDeptScopedColumnsTests.
        app = _read(APP_PATH)
        self.assertIn(
            "const employeeSectionColumns = buildEmployeeSectionColumns(\n"
            "                departmentHidesOperatorFields(user) ? 'staff' : 'operator'\n"
            "            );",
            app,
        )


class EmployeeSectionDeptScopedColumnsTests(unittest.TestCase):
    """Колонки «Учета сотрудников» следуют за ОТДЕЛОМ, ВЫБРАННЫМ в фильтре.

    До 09.09.2026 набор полей задавал отдел СМОТРЯЩЕГО. У админа своего кода
    из {accounting, hr, marketing, front_office} нет — значит он никогда не
    видел «Должность» и «Город» ни при каком фильтре, зато всегда видел
    «Супервайзера», «Направление», «Ставку» и «SIP», пустые у половины строк.
    Владелец потребовал обратного: при «Все отделы» — только общие поля, а
    отдельские — когда отдел в фильтре выбран.
    """

    def test_selected_department_has_three_branches(self):
        # «Не выбран» и «не может выбрать» — разные вещи. Без третьей ветки
        # глава фронт-офиса потерял бы «Город», глава Бухгалтерии —
        # «Должность», а СВ — «Супервайзера»: фильтр им не рисуется вовсе,
        # и значение фильтра у них навсегда пустое.
        app = _read(APP_PATH)
        self.assertIn("const manageUsersSelectedDeptCode = (() => {", app)
        self.assertIn("                if (manageUsersDeptFilter) {", app)
        self.assertIn("                if (canFilterByDepartment) return null;", app)
        # Фолбэк на собственный отдел: isScopedDepartmentHead считается по
        # headed_department_ID, а код — отдельное поле профиля. Пустой код без
        # фолбэка молча дал бы главе набор «Все отделы».
        self.assertIn(
            "                if (isScopedDepartmentHead) {\n"
            "                    return user?.headed_department_code ?? user?.headedDepartmentCode ?? ownDeptCode;\n"
            "                }\n"
            "                return ownDeptCode;",
            app,
        )

    def test_all_departments_hides_every_department_field(self):
        # На null все departmentCode* возвращают false, поэтому «прячь
        # операторские поля» и «отдел не выбран» предикатами не различаются —
        # нужен явный Boolean(code) в каждом поле, иначе при «Все отделы»
        # вернулись бы «Супервайзер» с «Направлением».
        app = _read(APP_PATH)
        for field in (
            "operatorFields: Boolean(code) && !departmentCodeHidesOperatorFields(code),",
            "supervisor: Boolean(code) && !departmentCodeHidesEmployeeSupervisor(code),",
            "sip: Boolean(code) && !departmentCodeHidesEmployeeSip(code),",
            "jobTitle: Boolean(code) && departmentCodeUsesEmployeeJobTitle(code),",
            "city: Boolean(code) && departmentCodeUsesEmployeeCity(code),",
            "frontOfficeTraining: Boolean(code) && !departmentCodeHidesFrontOfficeTraining(code),",
        ):
            self.assertIn(f"                {field}", app, field)
        # Вариант обязан учитывать набор полей: иначе call-site с 'operator'
        # вернул бы операторские колонки и при «Все отделы».
        self.assertIn(
            "const isOperatorVariant = variant === 'operator' && employeeDeptFields.operatorFields;",
            app,
        )

    def test_legacy_screens_keep_the_viewer_department(self):
        # Второй аргумент необязателен: списки СВ/тренеров/админов
        # (renderEmployeeDirectorySection) его не передают, и набор полей у
        # них остаётся прежним — иначе три экрана потеряли бы колонки молча.
        app = _read(APP_PATH)
        self.assertIn(
            "const buildEmployeeSectionColumns = (variant = 'operator', deptFields = null) => {",
            app,
        )
        self.assertIn(
            "const employeeDeptFields = deptFields || employeeDeptFieldsOfViewer();",
            app,
        )
        self.assertIn(
            "            const employeeDeptFieldsOfViewer = () => ({\n"
            "                operatorFields: !departmentHidesOperatorFields(user),\n"
            "                supervisor: !departmentHidesEmployeeSupervisor(user),\n"
            "                sip: !departmentHidesEmployeeSip(user),\n"
            "                jobTitle: departmentUsesEmployeeJobTitle(user),\n"
            "                city: departmentUsesEmployeeCity(user),\n"
            "                frontOfficeTraining: !departmentHidesFrontOfficeTraining(user),\n"
            "                direction: !departmentHidesEmployeeDirection(user),\n"
            "                internship: !departmentHidesEmployeeInternship(user),\n"
            "                taxiproId: !departmentHidesEmployeeTaxiproId(user),\n"
            "            });",
            app,
        )
        # Шаблон списков берёт вариант по роли и поля отдела смотрящего, пока список не задал своих: их задаёт только
        # «Стажёры» (владелец 07.12.2026) — по фильтру отдела, как «Сотрудники»; СВ, тренеры и админы — как раньше.
        self.assertIn("const columnsVariant = variant || (role === 'operator' ? 'operator' : 'staff');", app)
        self.assertIn('const columns = buildEmployeeSectionColumns(columnsVariant, deptFields);', app)
        directory = app.split('const renderEmployeeDirectorySection = ({', 1)[1].split('}) => {', 1)[0]
        self.assertIn('                deptFields = null,', directory)
        self.assertIn('                variant = null,', directory)
        # Вызовы шаблона — в разметке ({… && renderEmployeeDirectorySection({…})}) и экран «Стажёры» функцией
        # renderTraineesSection (… = () => renderEmployeeDirectorySection({…});) — он один на два блока (08.12.2026).
        def body_of(call):
            return call[:min(at for at in (call.find('})}'), call.find('});')) if at != -1)]

        calls = [body_of(call) for call in app.split('renderEmployeeDirectorySection({')[1:]]
        self.assertEqual(len(calls), 4)
        passing = [call.split("title: '", 1)[1].split("'", 1)[0] for call in calls if 'deptFields:' in call]
        self.assertEqual(passing, ['Стажёры'])

    def test_section_table_reads_its_own_columns(self):
        # Один набор кормил два раздела с ДВУМЯ разными фильтрами отдела.
        # Все три точки таблицы «Учета сотрудников» — шапка, строки и
        # colSpan подвала — обязаны читать свой.
        app = _read(APP_PATH)
        section = app.split("{(view === 'manage_users' || view === 'employees') && (", 1)[1]
        section = section.split("{view === 'manage_admins'", 1)[0]
        self.assertEqual(3, section.count("manageUsersSectionColumns"))
        self.assertNotIn("employeeSectionColumns", section)
        # Отказ /api/admin/departments не должен стоить админу колонок:
        # выбрать отдел без списка нельзя, и без этой ветки он до перезагрузки
        # остался бы с набором «Все отделы».
        self.assertIn(
            "            const manageUsersDeptFields = (canFilterByDepartment && (departments || []).length === 0)\n"
            "                ? employeeDeptFieldsOfViewer()\n"
            "                : employeeDeptFieldsForCode(manageUsersSelectedDeptCode);",
            app,
        )


class EmployeeSectionWordingTests(unittest.TestCase):
    """В разделе «Учет сотрудников» слова «операторы» нет вовсе.

    Сначала заголовок и кнопку «Добавить» переключал
    departmentUsesSimpleEmployeeAccounting: отделам без линии показывали
    «Сотрудников», остальным — «Операторов». Владелец 09.09.2026 отменил
    развилку: раздел называется «Сотрудники» для всех, потому что портал
    ведёт и бэк-офис, и фронт-офисы, и маркетинг, а не только линию.
    Предикат остался жив для СТРУКТУРЫ (выпадашка сайдбара, набор полей),
    но подписей больше не выбирает.
    """

    def test_no_operator_wording_in_the_section(self):
        app = _read(APP_PATH)
        section = app.split("{(view === 'manage_users' || view === 'employees') && (", 1)[1]
        section = section.split("{view === 'manage_admins'", 1)[0]

        # Ни под предикатом, ни без него: в разделе этих слов быть не должно.
        for phrase in ("'Операторы'", "Операторы<", "'Добавить оператора'",
                       "Добавить оператора", "'Операторы не найдены.'",
                       "Операторы не найдены."):
            self.assertNotIn(phrase, section, phrase)

        # И то, что должно стоять на их месте.
        self.assertIn('text-gray-800">Сотрудники</h2>', section)
        self.assertIn('<FaIcon className="fas fa-user-plus"></FaIcon> Добавить сотрудника', section)
        self.assertIn("Сотрудники не найдены.", section)

    def test_sidebar_dropdown_item_is_named_employees(self):
        # Пункт, которым владелец и открывает раздел: две ветки выпадашки —
        # админская и главы отдела (см. sidebar-item-must-be-in-two-branches).
        app = _read(APP_PATH)
        self.assertEqual(
            2, app.count('<FaIcon className="fas fa-user-cog mr-2"></FaIcon> Сотрудники')
        )
        self.assertNotIn('<FaIcon className="fas fa-user-cog mr-2"></FaIcon> Операторы', app)

    def test_birthdays_widget_caption_and_sublabel(self):
        app = _read(APP_PATH)
        # Подпись виджета — та, что владелец увидел как «ОПЕРАТОРЫ»
        # (renderUpcomingBirthdaysCard рисует её капсом).
        self.assertIn(
            "                                    {renderUpcomingBirthdaysCard(\n"
            "                                        upcomingManageUsersBirthdays,\n"
            "                                        'Сотрудники',\n"
            "                                    )}",
            app,
        )
        # Подстрочник карточки: направления у бэк-офиса нет, есть должность.
        # Признак — по отделу САМОГО СОТРУДНИКА: карточка фильтр отдела не
        # применяет, и по отделу смотрящего (или по выбранному в фильтре)
        # половина строк получала бы подпись чужого отдела.
        self.assertIn("const manageUsersBirthdayLabel = useCallback((employee) => {", app)
        self.assertIn(
            "                const employeeDeptCode = (departments || []).find(\n"
            "                    (dep) => Number(dep?.id) === Number(employee?.department_id),\n"
            "                )?.code ?? null;\n"
            "                return departmentCodeUsesEmployeeJobTitle(employeeDeptCode)",
            app,
        )
        self.assertIn("? (employee?.job_title || 'Должность не указана')", app)
        self.assertIn(": (employee?.direction || 'Без направления')", app)
        # Отдел смотрящего из подстрочника ушёл совсем.
        self.assertNotIn("                departmentHidesOperatorFields(user)\n", app)
        self.assertNotIn(
            "buildUpcomingBirthdays(operatorUsers, (employee) => employee?.direction || 'Без направления', 14)",
            app,
        )

    def test_search_covers_job_title(self):
        # У бэк-офиса нет ни направления, ни супервайзера — без должности поиск
        # работал бы только по имени, а плейсхолдер обещал бы несуществующее.
        app = _read(APP_PATH)
        self.assertIn("String(employee?.job_title || '').toLowerCase().includes(q) ||", app)
        self.assertIn('? "Поиск по имени или должности..."', app)

    def test_qr_screen_talks_about_employees(self):
        # Экран раздела — один компонент (10.09.2026): в App.jsx его разметка
        # лежала ДВУМЯ копиями, и слово из подписи приходилось считать по две
        # штуки. У бэк-офиса линии нет вовсе, поэтому «оператора» на экране
        # быть не должно ни в одном падеже.
        app = _read(APP_PATH)
        view = _read(QR_VIEW_PATH)
        self.assertNotIn("Отсканируйте QR оператора", app)
        self.assertNotIn("оператор", view.lower())
        self.assertIn("код сотрудника", view)

    def test_bulk_panel_drops_group_and_direction(self):
        # Оба списка у бэк-офиса пустые: групп и направлений в отделе нет.
        # Гейт теперь по ОТДЕЛУ, ВЫБРАННОМУ в фильтре, а не по отделу
        # смотрящего: при «Все отделы» одна группа с одним направлением
        # подошли бы не всем, и селекты уходят вместе с колонками.
        app = _read(APP_PATH)
        # Три колонки — у ООЗ (#359): группа есть, направления нет.
        self.assertIn(
            "<div className={`grid grid-cols-1 gap-3 ${!manageUsersDeptFields.operatorFields "
            "? 'md:grid-cols-2' : (manageUsersDeptFields.direction ? 'md:grid-cols-4' : 'md:grid-cols-3')}`}>",
            app,
        )
        bulk = app.split("Зажмите <span className=\"font-semibold\">Ctrl</span>", 1)[1]
        bulk = bulk.split("Применить массово", 1)[0]
        self.assertEqual(1, bulk.count("{manageUsersDeptFields.operatorFields && ("))
        self.assertEqual(
            1, bulk.count("{manageUsersDeptFields.operatorFields && manageUsersDeptFields.direction && ("))
        # Ставка остаётся — она есть у всех.
        self.assertIn("Ставка: не менять", bulk)

    def test_bulk_draft_resets_when_the_department_filter_changes(self):
        # Выбор строк подрезается только по operatorUsers, а он по отделу не
        # фильтрован: без сброса можно было применить правку к строкам,
        # которых на экране уже нет, и увезти на сервер значение селекта,
        # который при «Все отделы» с экрана ушёл.
        app = _read(APP_PATH)
        self.assertIn(
            "            useEffect(() => {\n"
            "                setSelectedManageUsersIds((prev) => (prev.size ? new Set() : prev));\n"
            "                setBulkManageUsersChanges((prev) => (\n"
            "                    (prev.group_id || prev.direction_id || prev.rate)\n"
            "                        ? { group_id: '', direction_id: '', rate: '' }\n"
            "                        : prev\n"
            "                ));\n"
            "            }, [manageUsersDeptFilter]);",
            app,
        )


class RankAndFileGatesTests(unittest.TestCase):
    """Гейты, написанные литералом 'operator' там, где имелся в виду «рядовой
    сотрудник». Пока роль была одна, литерал и смысл совпадали — с появлением
    hr_manager разошлись, и сломались сразу три экрана.
    """

    def test_profile_data_is_fetched_for_every_rank_and_file_role(self):
        # Эффект гейтился списком ['operator','trainee'] — для hr_manager он
        # выходил сразу, profileData оставался null, и раздел показывал
        # «Нету информации о профиле».
        app = _read(APP_PATH)
        # CHATS_EMBED — окно «Чатов ОП» в CRM: данных разделов портала оно не грузит (23.10.2026).
        self.assertIn(
            "                if (!user || !user.id || CHATS_EMBED || !isRankAndFileRole(currentUserRole) "
            "|| isScopedDepartmentHead) return;\n"
            "\n"
            "                if (view === 'profile') {\n"
            "                    fetchProfileData();",
            app,
        )
        # Часы/оценки/тренинги — только тем, у кого эти плитки в профиле есть.
        self.assertIn("                    if (!profileHidesOperatorBlocks) {\n"
                      "                        fetchHoursData();", app)
        self.assertIn("profileHidesOperatorBlocks, isTraineeViewer, traineeViews]);", app)

    def test_salary_calculator_is_not_offered_to_rank_and_file(self):
        # Пункт стоял под ЗАПРЕЩАЮЩИМ списком: любая роль, которую забыли
        # перечислить, проваливалась внутрь и получала калькулятор.
        app = _read(APP_PATH)
        self.assertNotIn(
            "currentUserRole !== 'sv' && currentUserRole !== 'operator' "
            "&& currentUserRole !== 'trainer' && currentUserRole !== 'trainee' && (",
            app,
        )
        self.assertIn(
            "{!isAdminLikeRole && !isScopedDepartmentHead && !isRankAndFileRole(currentUserRole) "
            "&& currentUserRole !== 'sv' && currentUserRole !== 'trainer' && (",
            app,
        )

    def test_qr_modal_closes_when_access_is_granted(self):
        # После подтверждения окно с QR оставалось висеть, а опрос статуса
        # продолжал ходить на сервер: закрытие стояло на литерале 'operator'.
        # С 08.09.2026 здесь `sensitiveQrAvailableFor` — объединение замков:
        # у стажёра гейт есть только в «Чатах водителей», и на прежнем предикате
        # его окно после подтверждения снова висело бы.
        # С 10.12.2026 (зоны доступа) окно закрывается по самому QR (qr_granted), а не по
        # granted: когда доступ держит место, код уже подтверждён, и дальше экран раздела
        # просит геопозицию. Старый сервер qr_granted не шлёт — тогда QR = granted.
        app = _read(APP_PATH)
        self.assertIn(
            "const qrGranted = data.qr_granted == null ? !!data.granted : !!data.qr_granted;",
            app,
        )
        self.assertIn(
            "                        if (sensitiveQrAvailableFor(user) && qrGranted) {\n"
            "                            clearSensitiveQrPolling();\n"
            "                            setShowSensitiveQrModal(false);",
            app,
        )
        self.assertNotIn("if (user.role === 'operator' && data.granted) {", app)

    def test_whole_qr_flow_shares_one_predicate(self):
        """Кнопка QR и закрытие окна обязаны покрывать КАЖДЫЙ замок.

        Правило поменялось 08.09.2026, и вот почему. Замков стало два: общий
        (вики, «Обращения», «Посылки») и свой у «Чатов водителей» — там гейт
        шире на стажёра, потому что на кону переписка водителя целиком.
        Требовать «один предикат на всё» стало нельзя: добавь стажёра в общий —
        и он получит замок в разделах, куда сервер его пускает.

        Вместо этого инвариант такой: кнопка и закрытие смотрят в
        `sensitiveQrAvailableFor`, а он ОБЪЕДИНЯЕТ оба замка. Разойдись они —
        снова экран, который показан, но не работает (ровно этот дефект и был у
        бэк-офиса с литералом 'operator').
        """
        app = _read(APP_PATH)
        self.assertIn(
            "const sensitiveQrAvailableFor = (userLike) => (\n"
            "    sensitiveSectionQrRequiredFor(userLike) || driverChatsQrRequiredFor(userLike)\n"
            ");",
            app,
            'предикат выдачи обязан быть объединением ВСЕХ замков',
        )
        for site in (
            # общий замок
            "const sensitiveSectionsLocked = sensitiveSectionQrRequiredFor(user) && !sensitiveAccess.granted;",
            # замок «Чатов водителей»
            "const driverChatsLocked = driverChatsQrRequiredFor(user) && !sensitiveAccess.granted;",
            # закрытие окна и кнопка — по объединению (окно — по самому QR, см. выше)
            "if (sensitiveQrAvailableFor(user) && qrGranted) {",
            "if (!user || !sensitiveQrAvailableFor(user)) return;",
        ):
            self.assertIn(site, app)

    def test_qr_button_works_for_everyone_the_lock_is_shown_to(self):
        # Замок рисовался, а кнопка в нём выходила на литерале 'operator' —
        # то есть молча не делала ничего. С двумя замками проверка та же по
        # смыслу: кнопка спрашивает объединение, а не один из них.
        app = _read(APP_PATH)
        self.assertIn(
            "            const requestSensitiveQrAccess = async () => {",
            app,
        )
        self.assertIn("if (!user || !sensitiveQrAvailableFor(user)) return;", app)
        self.assertNotIn("if (!user || user.role !== 'operator') return;", app)


class SensitiveQrRolesSingleSourceTests(unittest.TestCase):
    """Список ролей под QR — ОДИН на сервер и раздел «Вики».

    Копия здесь была бы четвёртой и разошлась бы молча: bot_schedule2 ответил бы
    «подтверждение не требуется», а wiki/access.py всё равно отказал бы — раздел
    просто не открывался бы, ничего не объясняя.
    """

    def test_backend_builds_the_list_from_the_sections_instead_of_copying(self):
        """Список ролей монолит СОБИРАЕТ из списков самих разделов.

        Раньше он просто импортировал список вики. 08.09.2026 это пришлось
        поменять: «Чаты водителей» спрашивают QR ещё и у стажёра, а портал о
        нём не знал — раздел требовал подтверждение, ручка выдачи отвечала
        «этой роли подтверждение не требуется», и снять замок было нечем.

        Теперь это объединение двух ИМПОРТОВ. Литерала с ролями по-прежнему
        быть не должно: копия разошлась бы молча, ради чего правило и заводили.
        """
        source = _read(BOT_PATH)
        self.assertIn("from wiki.access import QR_GATED_ROLES as _WIKI_QR_GATED_ROLES", source)
        self.assertIn(
            "from driver_chats.access import QR_GATED_ROLES as _DRIVER_CHATS_QR_GATED_ROLES",
            source,
        )
        self.assertIn(
            "SENSITIVE_QR_GATED_ROLES = frozenset(_WIKI_QR_GATED_ROLES) "
            "| frozenset(_DRIVER_CHATS_QR_GATED_ROLES)",
            source,
        )
        # Ни одной роли, набранной руками, в этой строке нет.
        line = next(l for l in source.splitlines()
                    if l.startswith('SENSITIVE_QR_GATED_ROLES ='))
        for role in ("'operator'", "'trainee'", "'hr_manager'", "'accounting_manager'"):
            self.assertNotIn(role, line)

    def test_every_endpoint_uses_it(self):
        # Подтверждение и предпросмотр («кому открываем?») сверяют роль не
        # сами: обе ручки ходят через общий _resolve_sensitive_qr_target, и
        # список читает он. Своя проверка в любой из них — это ровно та копия,
        # ради ухода от которой правило и заведено.
        for name in ("request_sensitive_access_qr", "get_sensitive_access_status",
                     "_resolve_sensitive_qr_target"):
            endpoint = _function_source(BOT_PATH, name)
            self.assertIn("SENSITIVE_QR_GATED_ROLES", endpoint, name)
            self.assertNotIn("== 'operator'", endpoint, name)
            self.assertNotIn("!= 'operator'", endpoint, name)

        for name in ("approve_sensitive_access", "preview_sensitive_access_qr"):
            endpoint = _function_source(BOT_PATH, name)
            self.assertIn("_resolve_sensitive_qr_target", endpoint, name)
            self.assertNotIn("SENSITIVE_QR_GATED_ROLES", endpoint, name)
            self.assertNotIn("== 'operator'", endpoint, name)
            self.assertNotIn("!= 'operator'", endpoint, name)

    def test_list_is_importable_on_its_own(self):
        # wiki.access не должен тянуть за собой ни Flask, ни пул к базе:
        # bot_schedule2 импортирует его на старте.
        import importlib
        import sys as _sys
        module = importlib.import_module("wiki.access")
        self.assertEqual(
            {"operator", "accounting_manager", "marketing_manager"},
            set(module.QR_GATED_ROLES),
        )
        self.assertNotIn("bot_schedule2", _sys.modules)


class TasksSectionForBackOfficeTests(unittest.TestCase):
    """«Задачи» у ВСЕХ ролей бэк-офиса, а не только у главы и СВ.

    Раздел гейтится в шести независимых местах, и пять из них отказывают МОЛЧА
    (пустой список, пустой экран, ноль в колоколе). Поэтому проверяем не сами
    правки, а инвариант шире их: кому раздел выдала КАРТА отделов, того обязан
    пускать бэкенд, — иначе пункт меню есть, а за ним пустота.
    """

    BACK_OFFICE = {"hr": "hr_manager", "accounting": "accounting_manager"}

    @classmethod
    def _js_views(cls, source, name):
        """Значение набора разделов из departmentViews.js, со спредами."""
        line = next(row for row in source.splitlines() if row.startswith(f"const {name} = ["))
        views = []
        for spread in re.findall(r"\.\.\.([A-Z_]+)", line):
            views.extend(cls._js_views(source, spread))
        views.extend(re.findall(r"'([a-z_]+)'", line))
        return views

    def _roles_granted_tasks(self):
        """Роли, которым карта отделов выдала «Задачи», — прямо из исходника."""
        source = _read(DEPARTMENT_VIEWS_PATH)
        granted = {}
        for code in self.BACK_OFFICE:
            entry = source.split(f"    {code}: {{", 1)[1].split("},", 1)[0]
            for role, const in re.findall(r"(\w+): ([A-Z_]+)", entry):
                if "tasks" in self._js_views(source, const):
                    granted.setdefault(code, []).append(role)
        return granted

    def test_map_grants_tasks_to_every_role_of_the_department(self):
        granted = self._roles_granted_tasks()
        for code, own_role in self.BACK_OFFICE.items():
            self.assertEqual(
                {"operator", "trainee", own_role, "head", "sv"},
                set(granted.get(code, [])),
                code,
            )

    def _can_access_tasks(self, departments, user_departments, heads):
        """Настоящий _can_access_tasks с подставленной базой."""

        class _Db:
            def get_department_by_id(self, department_id):
                return departments.get(int(department_id))

            def get_user_department_id(self, user_id):
                return user_departments.get(int(user_id))

            def get_user_department(self, user_id):
                # Как db.get_user_department: (id отдела, его код) одним запросом.
                department_id = user_departments.get(int(user_id))
                department = departments.get(int(department_id)) if department_id is not None else None
                return department_id, (department or {}).get("code")

        namespace = {
            "db": _Db(),
            "ROLE_HIERARCHY": {
                "operator": 10, "trainee": 10, "hr_manager": 10, "accounting_manager": 10,
                "trainer": 20, "sv": 30, "admin": 40, "super_admin": 50,
            },
            "_headed_department_id": lambda requester_id: dict(heads).get(requester_id),
        }
        exec("BACK_OFFICE_EMPLOYEE_ROLE_BY_DEPARTMENT_CODE = "
             "{'accounting': 'accounting_manager', 'hr': 'hr_manager'}", namespace)
        exec("BACK_OFFICE_EMPLOYEE_ROLES = frozenset("
             "BACK_OFFICE_EMPLOYEE_ROLE_BY_DEPARTMENT_CODE.values())", namespace)
        exec("BACK_OFFICE_TASK_EMPLOYEE_ROLES = "
             "BACK_OFFICE_EMPLOYEE_ROLES | {'operator', 'trainee'}", namespace)
        exec(_assignment_source(BOT_PATH, "TASK_EMPLOYEE_DEPARTMENT_CODES"), namespace)
        exec(_assignment_source(BOT_PATH, "TASK_EMPLOYEE_USER_GRANTS"), namespace)
        for name in ("_normalize_user_role", "_get_role_level", "_has_min_role",
                     "_is_admin_role", "_back_office_employee_role", "_task_employee_user_granted",
                     "_back_office_task_employee_role", "_can_access_tasks"):
            exec(_function_source(BOT_PATH, name), namespace)
        return namespace["_can_access_tasks"]

    def test_backend_lets_in_everyone_the_map_did(self):
        # 1499 — HR, 1500 — Бухгалтерия, 1 — СЗоВ (отдел с линией).
        departments = {1: {"code": "szov"}, 1499: {"code": "hr"}, 1500: {"code": "accounting"}}
        can = self._can_access_tasks(departments, {10: 1499, 20: 1500, 30: 1}, heads={})
        granted = self._roles_granted_tasks()

        for user_id, code in ((10, "hr"), (20, "accounting")):
            for role in granted[code]:
                if role == "head":
                    continue  # глава — не роль, его пускает _headed_department_id
                self.assertTrue(can(role, user_id), f"{code}/{role}")

    def test_line_operator_does_not_get_tasks_along_the_way(self):
        # Роль 'operator' у кадровика и у оператора линии — одна и та же строка,
        # различает их только отдел. Проверка по роли открыла бы раздел всей линии.
        departments = {1: {"code": "szov"}, 1499: {"code": "hr"}}
        can = self._can_access_tasks(departments, {30: 1, 40: None}, heads={})
        self.assertFalse(can("operator", 30))
        self.assertFalse(can("trainee", 30))
        self.assertFalse(can("operator", 40))
        # И обратное: роль бэк-офиса в чужом отделе раздела не получает —
        # ровно как в add_user, где роль сверяется с отделом.
        self.assertFalse(can("hr_manager", 30))

    def test_it_rank_and_file_gets_in_by_department(self):
        # IT (решение владельца 16.11.2026): своей должности у отдела нет, и
        # рядовой там 'operator'/'trainee' — та же строка, что у оператора
        # линии. Пускает ОТДЕЛ, а не роль.
        departments = {1: {"code": "szov"}, 1933: {"code": "it"}, 7: {"code": " IT "}}
        can = self._can_access_tasks(departments, {80: 1933, 81: 1, 82: 7}, heads={})
        self.assertTrue(can("operator", 80))
        self.assertTrue(can("trainee", 80))
        self.assertTrue(can("operator", 82), "код отдела сверяется без регистра и пробелов")
        self.assertFalse(can("operator", 81), "оператор линии")
        # Должность бэк-офиса в IT раздела не даёт — как и в любом чужом отделе.
        self.assertFalse(can("hr_manager", 80))
        self.assertFalse(can("marketing_manager", 80))

    def test_managers_and_department_heads_still_get_in(self):
        can = self._can_access_tasks({1: {"code": "szov"}}, {50: 1, 60: 1, 70: 1}, heads={50: 1})
        self.assertTrue(can("admin", 50))   # глава отдела
        self.assertTrue(can("sv", 60))
        self.assertTrue(can("trainer", 70))

    def test_bell_asks_the_same_predicate_as_the_route_guard(self):
        # Разъехавшись, они дают худший из отказов: уведомление в колоколе есть,
        # а раздел за ним не открывается — и наоборот.
        guard = _function_source(BOT_PATH, "_task_route_guard")
        viewer = _function_source(BOT_PATH, "_notifications_viewer_context")
        self.assertIn("_can_access_tasks(requester_role, requester_id)", guard)
        self.assertIn("_can_access_tasks(role, requester_id)", viewer)
        # Своей копии списка ролей у колокола больше нет.
        self.assertNotIn("role in ('sv', 'trainer')", viewer)

    def test_data_layer_shares_one_list_of_personally_scoped_roles(self):
        source = _read(DATABASE_PATH)
        namespace = {}
        for name in ("BACK_OFFICE_EMPLOYEE_ROLES", "TASK_EMPLOYEE_DEPARTMENT_CODES",
                     "TASK_EMPLOYEE_ROLES", "TASK_PERSONAL_SCOPE_ROLES",
                     "TASK_RECIPIENT_ROLES"):
            line = next(row for row in source.splitlines() if row.startswith(f"{name} = "))
            exec(line, namespace)

        self.assertEqual({"hr_manager", "accounting_manager", "marketing_manager"},
                         set(namespace["BACK_OFFICE_EMPLOYEE_ROLES"]))
        # Охват личный: постановщик / поручитель / исполнитель — тот же, что у СВ.
        # 'operator' и 'trainee' — ради рядового IT: оператора линии гард в
        # раздел не пускает (_can_access_tasks), и с этой ролью сюда доходит
        # только рядовой из TASK_EMPLOYEE_DEPARTMENT_CODES.
        self.assertEqual({"sv", "trainer", "hr_manager", "accounting_manager", "marketing_manager",
                          "operator", "trainee"},
                         set(namespace["TASK_PERSONAL_SCOPE_ROLES"]))
        self.assertEqual({"operator", "trainee"}, set(namespace["TASK_EMPLOYEE_ROLES"]))
        # Рядовой отдела без линии обязан быть и в ПОЛУЧАТЕЛЯХ: иначе задачу ему
        # не поручит ни глава отдела, ни админ, и раздел покажет только своё.
        # Порядок значим — он попадает в SQL-литерал _TASK_RECIPIENT_ROLES_SQL.
        self.assertEqual(("super_admin", "admin", "sv", "accounting_manager",
                          "hr_manager", "marketing_manager"),
                         tuple(namespace["TASK_RECIPIENT_ROLES"]))

        # Три места, где список ролей раньше был переписан заново. Охват списка с
        # 01.12.2026 общий и для админа раздела: всё видит только суперадмин.
        self.assertIn("        elif role_has_min(role, 'admin') or role in TASK_PERSONAL_SCOPE_ROLES:", source)
        self.assertIn("            if role_has_min(role, 'admin') or role in TASK_PERSONAL_SCOPE_ROLES:", source)
        # Рядовой IT в получателях — по роли И отделу, внутри той же границы
        # отдела, что и роли из списка.
        self.assertIn("((u.role IN ({_TASK_RECIPIENT_ROLES_SQL})\n"
                      "                            OR {_TASK_EMPLOYEE_SQL}) {scope_filter})", source)

    def test_personal_scope_has_no_default_department(self):
        # Отдел задачи — это отдел ПОСТАНОВЩИКА. Подставив рядовому его
        # собственный отдел, переключатель молча спрятал бы всё, что поручили
        # извне, — например задачу от админа из другого отдела.
        guard = _function_source(BOT_PATH, "_task_route_guard")
        endpoint = _function_source(BOT_PATH, "get_task_departments")
        self.assertIn("g.task_scope_is_personal = back_office_role is not None", guard)
        self.assertIn("None if getattr(g, 'task_scope_is_personal', False)", endpoint)

    def test_menu_item_and_screen_live_in_the_same_branch(self):
        # Пункт меню и экран объявлены в РАЗНЫХ ветках дерева, и забыть вторую
        # значит выдать раздел, который открывается в пустую область.
        app = _read(APP_PATH)
        marker = "{isRankAndFileRole(currentUserRole) && !isScopedDepartmentHead && ("
        self.assertEqual(2, app.count(marker))
        menu_branch = app.split(marker, 1)[1]
        screen_branch = app.split(marker, 2)[2]
        # Гейт пункта — общий предикат rankAndFileTasksAllowed (departmentViews.js).
        # Одного departmentAllowsView мало: у отдела без ограничений (СЗоВ)
        # allowlist'а нет вовсе, и departmentAllowsView возвращает true на любой
        # ключ — оператор линии получал пункт «Задачи», который сам раздел
        # (canAccessTasks в TasksView.jsx) и бэкенд (_can_access_tasks) ему
        # закрывают. Поведение предиката гоняет sidebar_department_filter.test.mjs.
        self.assertIn("{rankAndFileTasksAllowed(user) && (", menu_branch)
        self.assertIn("{renderTasksSidebarButtonInner()}", menu_branch)
        self.assertIn('{( view === "tasks" && (', screen_branch)
        self.assertIn("<TasksView", screen_branch)

    def test_section_gate_asks_the_map_not_a_list_of_roles(self):
        view = _read(ROOT / "src" / "components" / "tasks" / "TasksView.jsx")
        # То же правило, что у пункта меню: карта отдела (бэк-офис) или набор
        # TASK_EMPLOYEE_DEPARTMENTS (IT) — одним предикатом, а не своей копией.
        self.assertIn("    || rankAndFileTasksAllowed(user);", view)
        self.assertIn(
            "import { rankAndFileTasksAllowed } from '../../utils/departmentViews';",
            view,
        )
        # Сырой код роли в выпадашке исполнителей — тот самый шум, который
        # появляется, как только бэк-офис попадает в получатели.
        self.assertIn("hr_manager: 'HR',", view)
        self.assertIn("accounting_manager: 'Бухгалтерия',", view)


if __name__ == "__main__":
    unittest.main()
