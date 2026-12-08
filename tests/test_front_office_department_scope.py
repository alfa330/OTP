import ast
import textwrap
import types
import unittest
from pathlib import Path
from tests import source_cache


ROOT = Path(__file__).resolve().parents[1]
BOT_PATH = source_cache.monolith_flat_path()
DATABASE_PATH = source_cache.database_flat_path()
DEPARTMENT_VIEWS_PATH = ROOT / "src" / "utils" / "departmentViews.js"
APP_PATH = ROOT / "src" / "App.jsx"
MODAL_PATH = ROOT / "src" / "components" / "modals" / "UserEditModal.jsx"
CITIES_PATH = ROOT / "src" / "utils" / "kazakhstanCities.js"


def _read(path):
    return path.read_text(encoding="utf-8-sig")


def _function_source(path, function_name):
    # Ручки разделов уезжают в <раздел>/routes.py (scripts/extract_routes.py): после
    # монолита ищем там; вложенные в строитель def выравниваем как верхнеуровневые.
    for candidate in (path, *source_cache.extracted_route_modules()):
        source = _read(candidate)
        module = source_cache.parse(source)
        function_node = next(
            (node for node in ast.walk(module)
             if isinstance(node, ast.FunctionDef) and node.name == function_name),
            None,
        )
        if function_node is not None:
            lines = source.splitlines()[function_node.lineno - 1:function_node.end_lineno]
            return textwrap.dedent("\n".join(lines))
    raise LookupError(function_name)


class FrontOfficeViewAllowlistTests(unittest.TestCase):
    """Отдел «Фронт офисы» (front_office): менеджеры — только учёт сотрудников
    и графики работы; сотрудники — профиль, «Мои смены» и «Опросы»."""

    def test_front_office_allowlist_entry(self):
        source = _read(DEPARTMENT_VIEWS_PATH)

        self.assertIn("const FRONT_OFFICE_TRAINEE_VIEWS = ['profile', 'work_schedules'];", source)
        self.assertIn(
            "const FRONT_OFFICE_OPERATOR_VIEWS = [...FRONT_OFFICE_TRAINEE_VIEWS, 'surveys'];", source
        )
        self.assertIn("const FRONT_OFFICE_MANAGER_VIEWS = ['manage_operators', 'groups', 'work_schedules'];", source)
        self.assertIn("front_office: {", source)

        entry = source.split("front_office: {", 1)[1].split("},", 1)[0]
        self.assertIn("operator: FRONT_OFFICE_OPERATOR_VIEWS", entry)
        self.assertIn("trainee: FRONT_OFFICE_TRAINEE_VIEWS", entry)
        self.assertIn("head: FRONT_OFFICE_HEAD_VIEWS", entry)
        self.assertIn("sv: FRONT_OFFICE_MANAGER_VIEWS", entry)

    def test_tasks_qr_access_and_surveys_are_open_to_the_head_only(self):
        # Пункт «Задачи» в ветке главы гейтится departmentAllowsView(user, 'tasks'),
        # поэтому раздел выдаётся не предикатом, а строкой в allowlist отдела.
        # «QR доступ» приехал туда же 20.08.2026: сотрудники фронт-офиса
        # открывают «Вики» только по подтверждению, а супервайзеров в отделе нет —
        # подтверждает глава, и без строки в allowlist пункта меню у него не будет.
        # «Опросы» — 06.10.2026: глава назначает опросы своим сотрудникам.
        # «Учет часов» — 06.11.2026: раздел целиком, в границах своего отдела
        # (их держит сервер раздела), с табелем фронт-офисов.
        source = _read(DEPARTMENT_VIEWS_PATH)

        self.assertIn(
            "const FRONT_OFFICE_HEAD_VIEWS = "
            "[...FRONT_OFFICE_MANAGER_VIEWS, 'tasks', 'qr_access', 'surveys', 'sv_hours'];", source
        )
        # У СВ набор прежний: разделы главы не должны приехать вместе с ним.
        manager_line = next(
            line for line in source.splitlines()
            if line.startswith("const FRONT_OFFICE_MANAGER_VIEWS")
        )
        self.assertNotIn("'tasks'", manager_line)
        self.assertNotIn("'qr_access'", manager_line)
        self.assertNotIn("'surveys'", manager_line)
        self.assertNotIn("'sv_hours'", manager_line)

        app = _read(APP_PATH)
        self.assertIn("{departmentAllowsView(user, 'tasks') && (", app)
        self.assertIn("{departmentAllowsView(user, 'qr_access') && (", app)
        # Оба пункта «Опросы» — у руководителя отдела и у рядового — стоят под
        # картой разделов: строка в allowlist и есть то, что их показывает.
        self.assertEqual(app.count("{departmentAllowsView(user, 'surveys') && ("), 2)


    def test_colleague_schedule_hiding_helper(self):
        source = _read(DEPARTMENT_VIEWS_PATH)

        # ООЗ в наборе с 23.10.2026 (tests/test_request_processing_department.py).
        self.assertIn(
            "const COLLEAGUE_SCHEDULES_HIDDEN_DEPARTMENTS = "
            "new Set(['front_office', 'request_processing_department', 'tez_project', 'eazy_coffee', 'eazy_go', 'development', 'aho']);",
            source,
        )
        self.assertIn("export const departmentHidesColleagueSchedules = (user) =>", source)
        self.assertIn("COLLEAGUE_SCHEDULES_HIDDEN_DEPARTMENTS.has(code)", source)

    def test_simple_employee_accounting_helper(self):
        source = _read(DEPARTMENT_VIEWS_PATH)

        # Множество растёт вместе с бэк-офисом (Бухгалтерия, HR): там тоже нет
        # ни супервайзеров, ни тренеров, см. test_back_office_department_scope.
        self.assertIn(
            "const SIMPLE_EMPLOYEE_ACCOUNTING_DEPARTMENTS = "
            "new Set(['front_office', 'accounting', 'hr', 'car_rental', 'tez_project', 'eazy_coffee', 'eazy_go', 'development', 'aho']);", source
        )
        self.assertIn("export const departmentUsesSimpleEmployeeAccounting = (user) =>", source)
        self.assertIn("SIMPLE_EMPLOYEE_ACCOUNTING_DEPARTMENTS.has(code)", source)



FRONT_OFFICE_ID = 909
SZOV_ID = 1
HEAD_ID = 10
STAFF_ID = 11

# Гард раздела «Опросы» и всё, чем он решает, — живое, из bot_schedule2.py.
SURVEYS_GUARD_NAMES = {
    '_normalize_user_role', 'ROLE_HIERARCHY', '_get_role_level', '_has_min_role', '_has_any_role',
    '_is_admin_role', '_is_super_admin_role', '_is_global_admin_requester',
    'MARKETING_OBSERVER_ROLE', '_normalize_surveys_role',
    '_headed_department_id', '_department_scope_id_for_requester', '_surveys_route_guard',
}
# Ручки раздела и методы базы, которым они обязаны передать границу отдела.
SURVEY_ROUTES = (
    'handle_surveys', 'survey_pending_count', 'get_survey_detail', 'delete_survey',
    'export_survey_statistics_excel',
)
SCOPED_SURVEY_DB_CALLS = {
    'get_surveys_page', 'get_survey_assignable_groups', 'get_visible_operator_ids_for_requester',
    'get_surveys_for_management', 'count_pending_surveys', 'get_survey_detail_for_requester',
}
SURVEY_BOUNDARY = "getattr(g, 'survey_scope_department_id', None)"


class _SurveysDB:
    """Ровно те два вопроса к базе, которые задаёт гард: чей отдел и свой отдел."""

    def __init__(self, headed=None, department=None):
        self._headed = headed or {}
        self._department = department or {}

    def headed_department_id_for_user(self, user_id):
        return self._headed.get(user_id)

    def get_user_department_id(self, user_id):
        return self._department.get(user_id)


def _bot_function_node(name):
    # Ручки опросов живут в surveys/routes.py: function_node сам ищет в вынесенных пакетах.
    return source_cache.function_node(str(BOT_PATH), name)


class FrontOfficeSurveysBackendTests(unittest.TestCase):
    """Строка в allowlist открывает главе фронт-офисов только пункт меню. Право
    вести опросы и его граница живут на сервере: глава отдела входит в раздел
    супервайзером, а круг сотрудников и опросов режется возглавляемым отделом.

    Гард исполняется настоящий (импортировать монолит нельзя — он на старте
    поднимает пул к базе; функции достаём через ast, как test_bot_help_command).
    """

    @classmethod
    def setUpClass(cls):
        body = []
        # Гард опросов и его помощники живут в surveys/routes.py (02.11.2026), общие
        # помощники ролей — по-прежнему в монолите; вложенные в строитель функции
        # берём так же, как верхнеуровневые. Пакеты перечисляет source_cache: пока
        # раздел не вынесен, его ручки ещё в монолите, и список пакетов его не содержит.
        for path in (BOT_PATH, *source_cache.extracted_route_modules()):
            for node in ast.walk(source_cache.parse(_read(path))):
                if isinstance(node, ast.FunctionDef) and node.name in SURVEYS_GUARD_NAMES:
                    body.append(node)
                elif isinstance(node, ast.Assign):
                    if {t.id for t in node.targets if isinstance(t, ast.Name)} & SURVEYS_GUARD_NAMES:
                        body.append(node)
        module = ast.Module(body=body, type_ignores=[])
        ast.fix_missing_locations(module)
        cls._code = compile(module, "<surveys-guard>", "exec")

    def _guard(self, user_id, role, headed=None, department=None):
        """(роль в разделе, граница отдела, код отказа) для одного запроса."""
        requester = (user_id, 'login', 'Имя', role)
        ns = {
            'db': _SurveysDB(headed=headed, department=department),
            'g': types.SimpleNamespace(),
            'jsonify': lambda payload: payload,
            '_resolve_requester': lambda: (user_id, requester, None),
        }
        exec(self._code, ns)
        missing = sorted(name for name in SURVEYS_GUARD_NAMES if name not in ns)
        self.assertEqual(missing, [], "не найдено ни в bot_schedule2.py, ни в surveys/routes.py")
        _, _, section_role, _, status = ns['_surveys_route_guard']()
        return section_role, getattr(ns['g'], 'survey_scope_department_id', 'не выставлена'), status

    def test_head_runs_surveys_as_supervisor_of_the_headed_department(self):
        # Базовая роль главы и его собственный отдел в карточке границу не
        # меняют: решает назначение главой.
        for base_role in ('admin', 'sv', 'trainer', 'operator', 'trainee'):
            for own_department in (FRONT_OFFICE_ID, None, SZOV_ID):
                with self.subTest(base_role=base_role, own_department=own_department):
                    self.assertEqual(
                        self._guard(HEAD_ID, base_role, headed={HEAD_ID: FRONT_OFFICE_ID},
                                    department={HEAD_ID: own_department}),
                        ('sv', FRONT_OFFICE_ID, None),
                    )

    def test_admins_without_headship_keep_the_whole_company(self):
        self.assertEqual(self._guard(HEAD_ID, 'admin', department={HEAD_ID: FRONT_OFFICE_ID}),
                         ('admin', None, None))
        self.assertEqual(self._guard(HEAD_ID, 'super_admin', headed={HEAD_ID: FRONT_OFFICE_ID}),
                         ('super_admin', None, None))

    def test_front_office_staff_and_supervisor_stay_inside_the_department(self):
        department = {STAFF_ID: FRONT_OFFICE_ID}
        self.assertEqual(self._guard(STAFF_ID, 'operator', department=department),
                         ('operator', FRONT_OFFICE_ID, None))
        self.assertEqual(self._guard(STAFF_ID, 'sv', department=department),
                         ('sv', FRONT_OFFICE_ID, None))

    def test_trainee_is_refused_so_the_view_map_gives_him_no_menu_item(self):
        # Стажёра сервер в «Опросы» не пускает — поэтому раздела нет и в его
        # наборе FRONT_OFFICE_TRAINEE_VIEWS: пункт меню открывал бы отказ.
        for role in ('trainee', 'hr_manager', 'accounting_manager'):
            with self.subTest(role=role):
                section_role, boundary, status = self._guard(
                    STAFF_ID, role, department={STAFF_ID: FRONT_OFFICE_ID})
                self.assertEqual((section_role, status), (None, 403))
                self.assertEqual(boundary, 'не выставлена')

    def test_every_survey_route_hands_the_boundary_to_the_data_layer(self):
        # Граница, которую гард положил в g, ничего не стоит, пока ручка не
        # отдала её базе: забытый аргумент показал бы главе опросы всей компании.
        seen = set()
        for route in SURVEY_ROUTES:
            node = _bot_function_node(route)
            assigned = {}
            for statement in ast.walk(node):
                if isinstance(statement, ast.Assign):
                    for target in statement.targets:
                        if isinstance(target, ast.Name):
                            assigned.setdefault(target.id, set()).add(ast.unparse(statement.value))
            carriers = {name for name, values in assigned.items() if values == {SURVEY_BOUNDARY}}
            for call in ast.walk(node):
                if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name) and call.func.value.id == 'db'
                        and call.func.attr in SCOPED_SURVEY_DB_CALLS):
                    continue
                where = f"{route}: db.{call.func.attr}"
                keyword = next((k for k in call.keywords if k.arg == 'scope_department_id'), None)
                self.assertIsNotNone(keyword, where)
                value = ast.unparse(keyword.value)
                self.assertTrue(value == SURVEY_BOUNDARY or value in carriers, f"{where}: {value}")
                seen.add(call.func.attr)
        self.assertEqual(seen, SCOPED_SURVEY_DB_CALLS)

    def test_supervisor_assigns_only_people_inside_the_boundary(self):
        # Создание и правка: у роли 'sv' (в ней и приходит глава отдела) состав
        # режется до видимых ей сотрудников — чужого человека назначить нельзя.
        for route in ('handle_surveys', 'delete_survey'):
            filters = [
                statement for statement in ast.walk(_bot_function_node(route))
                if isinstance(statement, ast.If) and ast.unparse(statement.test) == "requester_role == 'sv'"
            ]
            self.assertEqual(len(filters), 1, route)
            body = '\n'.join(ast.unparse(statement) for statement in filters[0].body)
            self.assertIn('db.get_visible_operator_ids_for_requester(', body, route)
            self.assertIn(
                'operator_ids = [op_id for op_id in operator_ids if op_id in visible_operator_ids]',
                body, route,
            )


class FrontOfficeHeadSidebarTests(unittest.TestCase):
    """Глава front_office: упрощённый «Учёт сотрудников» (один пункт, без
    «Супервайзеры»/«Тренеры»), раздел «Группы» своего отдела, без ChatApp."""

    def test_chatapp_gate_excludes_foreign_department_heads(self):
        app = _read(APP_PATH)
        self.assertIn("if (role === 'admin' && !isDepartmentHead(userLike)) return true;", app)
        gate_start = app.index("const canAccessChatAppForUser =")
        gate = app[gate_start:app.index("};", gate_start)]
        self.assertNotIn("role === 'super_admin' || role === 'admin'", gate)

        guard = _function_source(BOT_PATH, "_chatapp_guard")
        self.assertIn("_is_global_admin_requester(role, requester_id)", guard)
        self.assertNotIn("if _is_admin_role(role):", guard)

    def test_simple_employee_accounting_sidebar_and_labels(self):
        app = _read(APP_PATH)
        self.assertIn(
            "{isDepartmentHeadUser && !isEmployeeAccountingManager "
            "&& departmentUsesSimpleEmployeeAccounting(user) && (",
            app,
        )
        self.assertIn(
            "{isDepartmentHeadUser && !isEmployeeAccountingManager "
            "&& !departmentUsesSimpleEmployeeAccounting(user) && (",
            app,
        )
        self.assertIn(
            "else if (departmentUsesSimpleEmployeeAccounting(user) && ['sv_list', 'manage_trainers'].includes(view)) redirectToView('manage_users');",
            app,
        )
        # Подписи развилкой больше не выбираются: владелец 09.09.2026 назвал
        # раздел «Сотрудниками» для всех отделов. Предикат остался нужен для
        # СТРУКТУРЫ — выпадашка сайдбара против одного пункта (гейты выше).
        self.assertIn('text-gray-800">Сотрудники</h2>', app)
        self.assertIn('<FaIcon className="fas fa-user-plus"></FaIcon> Добавить сотрудника', app)
        self.assertNotIn("? 'Сотрудники' : 'Операторы'", app)
        self.assertNotIn("? 'Добавить сотрудника' : 'Добавить оператора'", app)

    def test_groups_section_for_restricted_department_head(self):
        app = _read(APP_PATH)
        self.assertIn(
            "{isDepartmentHeadUser && departmentRestrictsViews(user) && departmentAllowsView(user, 'groups') && (",
            app,
        )
        self.assertIn(
            "view === \"groups\" && !isAdminLikeRole && isDepartmentHeadUser && departmentRestrictsViews(user) && departmentAllowsView(user, 'groups')",
            app,
        )

    def test_planner_sync_actions_hidden_for_front_office(self):
        """Синхронизации в «⋮» скрыты по ВЫБРАННОМУ в шапке отделу.

        Раньше признак брался из отдела зрителя (plannerDepartmentCode), и
        супер-админ, у которого своего отдела нет, видел кнопки всех отделов
        разом. Теперь решает plannerScopeDepartmentCode — код отдела, чей
        график открыт, — а роль на состав кнопок больше не влияет.
        """
        app = _read(APP_PATH)
        # Плюс кадровик (09.11.2026): он ведёт графики, а статусы телефонии нужны
        # руководителю линии — сервер синхронизации пускает только админа и СВ.
        self.assertIn(
            "const plannerSyncActionsHidden = plannerScopeDepartmentCode === 'front_office' || plannerViewerIsHrScheduler;",
            app,
        )
        self.assertIn("const isTezPlanner = plannerScopeDepartmentCode === 'tez';", app)
        # Binotel — только TEZ (и «Все отделы», где показываем объединение).
        self.assertIn(
            "const plannerShowBinotelSync = !plannerSyncActionsHidden"
            " && (isTezPlanner || !plannerScopeDepartmentCode);",
            app,
        )
        # Oktell и Chat2Desk — все, кроме TEZ и фронт-офисов.
        self.assertIn(
            "const plannerShowTelephonySync = !plannerSyncActionsHidden && !isTezPlanner;",
            app,
        )
        self.assertEqual(app.count("{plannerShowTelephonySync && ("), 3)
        self.assertEqual(app.count("{plannerShowBinotelSync && ("), 1)
        # Заголовок группы не должен висеть над пустотой.
        self.assertIn(
            "const plannerShowSyncGroup = plannerShowBinotelSync || plannerShowTelephonySync;",
            app,
        )

    def test_break_rules_read_is_scoped_for_department_heads(self):
        endpoint = _function_source(BOT_PATH, "get_work_schedule_break_rules")
        self.assertIn("_is_global_admin_requester(role, requester_id)", endpoint)
        self.assertNotIn("if _is_admin_role(role):", endpoint)
        self.assertIn("db.get_work_schedule_break_rules(department_id=scope_dept)", endpoint)


class FrontOfficeMyShiftsFrontendTests(unittest.TestCase):
    """«Мои смены» оператора front_office: без табов «Замены»/«Смены коллег»
    и без кнопок «Обменять» — оператор видит только собственные смены."""

    def test_app_derives_hidden_flag_from_department(self):
        source = _read(APP_PATH)

        self.assertIn(
            "import { BACK_OFFICE_EMPLOYEE_ROLES, departmentAllowsView, departmentCodeEmployeeRole,"
            " departmentCodeHidesEmployeeDirection, departmentCodeHidesEmployeeInternship,"
            " departmentCodeHidesEmployeeSip, departmentCodeHidesEmployeeSupervisor,"
            " departmentCodeHidesEmployeeTaxiproId,"
            " departmentCodeHidesFrontOfficeTraining, departmentCodeHidesOperatorFields,"
            " departmentCodeUsesEmployeeCity, departmentCodeUsesEmployeeJobTitle,"
            " departmentEmployeeRole, departmentHidesColleagueSchedules,"
            " departmentHidesEmployeeDirection, departmentHidesEmployeeInternship,"
            " departmentHidesEmployeeSip, departmentHidesEmployeeSupervisor,"
            " departmentHidesEmployeeTaxiproId,"
            " departmentHidesFrontOfficeTraining, departmentHidesOperatorFields, departmentRestrictsViews,"
            " departmentUsesEmployeeCity, departmentUsesEmployeeJobTitle,"
            " departmentsOutsideEmployeeAccounting, departmentUsesSimpleEmployeeAccounting,"
            " EMPLOYEE_ACCOUNTING_LISTS_SCOPE, firstAllowedView, hasEmployeeAccountingUserGrant,"
            " hasFullEmployeeAccounting, isBackOfficeEmployeeRole, isRestrictedTrainee, keepOutsideEmployeeAccounting,"
            " managesEmployeeAccounting, outsideEmployeeAccountingDepartmentIds, personalViewsAllow,"
            " rankAndFileTasksAllowed, traineeViewsAllow }"
            " from './utils/departmentViews';",
            source,
        )
        self.assertIn(
            "const operatorColleagueShiftsHidden = isOperatorSelfSchedules && departmentHidesColleagueSchedules(user);",
            source,
        )

    def test_tabs_and_swap_buttons_are_hidden(self):
        source = _read(APP_PATH)

        # Скрыты именно «Замены» и «Смены коллег», а не переключатель целиком:
        # рядом с ними живут «Смены» и «Запросы», которые фронт-офису доступны
        # (заявка на изменение своей смены чужих смен не показывает).
        for label in ("Замены", "Смены коллег"):
            tab_at = source.index("                                                    %s\n" % label)
            self.assertIn(
                "{!operatorColleagueShiftsHidden && (",
                source[tab_at - 900:tab_at],
                "таб «%s» перестал быть скрыт у фронт-офиса" % label,
            )

        # Обе кнопки «Обменять» обёрнуты в гвард.
        self.assertGreaterEqual(source.count("{!operatorColleagueShiftsHidden && ("), 3)
        button_positions = []
        search_from = 0
        while True:
            pos = source.find("onClick={() => handleOpenSwapModalForOwnShift(dayCard, seg)}", search_from)
            if pos == -1:
                break
            button_positions.append(pos)
            search_from = pos + 1
        self.assertEqual(len(button_positions), 2)
        for pos in button_positions:
            self.assertIn("{!operatorColleagueShiftsHidden && (", source[pos - 400:pos])

    def test_hidden_operator_cannot_stay_on_colleague_tabs(self):
        source = _read(APP_PATH)

        # «Запросы» из этого правила исключены намеренно: там оператор просит
        # про СВОЮ смену у своего руководителя и ничьих чужих смен не видит,
        # то есть скрывать нечего. Скрыты по-прежнему «Замены» и «Смены коллег».
        self.assertIn(
            "if (operatorColleagueShiftsHidden\n"
            "                    && operatorSelfTab !== 'schedule'\n"
            "                    && operatorSelfTab !== 'requests') {",
            source.replace("\r\n", "\n"),
        )
        self.assertIn("setOperatorSelfTab('schedule');", source)

    def test_colleague_data_is_not_fetched_when_hidden(self):
        source = _read(APP_PATH)

        # Два места: запросы на замену и кандидаты обмена. Кандидатов форма
        # просит сразу при входе в «Мои смены» — без условия скрытому отделу
        # каждый вход приносил бы 403.
        guard = "if (!isOperatorSelfSchedules || !user || operatorColleagueShiftsHidden) return;"
        self.assertEqual(source.count(guard), 2)
        candidates_at = source.index("/api/work_schedules/shift_swap/candidates?")
        effect_at = source.rindex("useEffect(() => {", 0, candidates_at)
        self.assertIn(guard, source[effect_at:candidates_at])
        deps_at = source.index("}, [", source.index("loadCandidates();", candidates_at))
        deps = source[deps_at:source.index("]);", deps_at)]
        self.assertIn("operatorColleagueShiftsHidden,", deps)
        self.assertIn(
            "if (!isOperatorSelfSchedules || !user || operatorColleagueShiftsHidden || operatorSelfTab !== 'direction') return;",
            source,
        )


class FrontOfficeEmployeeCardFieldsTests(unittest.TestCase):
    """Карточка сотрудника front_office: есть «Город» (офисы в разных городах),
    нет отметки «Был во фронт офисе на обучении» — они и есть фронт офис."""

    def test_department_field_helpers(self):
        source = _read(DEPARTMENT_VIEWS_PATH)

        self.assertIn("const EMPLOYEE_CITY_DEPARTMENTS = new Set(['front_office']);", source)
        self.assertIn("export const departmentCodeUsesEmployeeCity = (code) => {", source)
        self.assertIn(
            "export const departmentUsesEmployeeCity = (user) => departmentCodeUsesEmployeeCity(departmentCodeOf(user));",
            source,
        )

        # Множество растёт вместе с бэк-офисом (Бухгалтерия, HR) и ООЗ (#359):
        # они на линию не выходят, см. test_back_office_department_scope.
        self.assertIn(
            "const FRONT_OFFICE_TRAINING_HIDDEN_DEPARTMENTS = "
            "new Set(['front_office', 'accounting', 'hr', 'request_processing_department', 'car_rental', 'tez_project', 'eazy_coffee', 'eazy_go', 'development', 'aho']);", source
        )
        self.assertIn("export const departmentCodeHidesFrontOfficeTraining = (code) => {", source)
        self.assertIn(
            "export const departmentHidesFrontOfficeTraining = (user) ="
            "> departmentCodeHidesFrontOfficeTraining(departmentCodeOf(user));",
            source,
        )

    def test_modal_gates_both_fields_by_employee_department(self):
        modal = _read(MODAL_PATH)

        self.assertIn(
            "import { departmentCodeHasOptionalEmployeeDirection,"
            " departmentCodeHasOptionalEmployeeGroup,"
            " departmentCodeHidesEmployeeDirection, departmentCodeHidesEmployeeInternship,"
            " departmentCodeHidesEmployeeSipInput, departmentCodeHidesEmployeeTaxiproId,"
            " departmentCodeHidesFrontOfficeTraining, departmentCodeHidesOperatorFields,"
            " departmentCodeUsesEmployeeCity, departmentCodeAsksEmployeeJobTitle,"
            " departmentCodeEmployeeJobTitlePlaceholder, hasFullEmployeeAccounting }"
            " from '../../utils/departmentViews';",
            modal,
        )
        self.assertIn("const showEmployeeCity = departmentCodeUsesEmployeeCity(effectiveDeptCode);", modal)
        # «Должность» у фронт-офиса — в форме, ради колонки табеля (06.11.2026).
        self.assertIn("const showEmployeeJobTitle = departmentCodeAsksEmployeeJobTitle(effectiveDeptCode);", modal)
        self.assertEqual(modal.count("{showEmployeeJobTitle && ("), 2)
        self.assertIn(
            "const showFrontOfficeTraining = !departmentCodeHidesFrontOfficeTraining(effectiveDeptCode);",
            modal,
        )

        # Оба режима модалки (создание и редактирование) гейтятся одинаково.
        self.assertEqual(modal.count("{showEmployeeCity && ("), 2)
        self.assertEqual(modal.count("{showFrontOfficeTraining && ("), 2)
        self.assertEqual(modal.count("<span>Был во фронт офисе на обучении</span>"), 2)

    def test_city_is_picked_from_the_shared_custom_select(self):
        modal = _read(MODAL_PATH)
        cities = _read(CITIES_PATH)

        self.assertIn(
            "import { KAZAKHSTAN_CITY_OPTIONS, isKnownKazakhstanCity }"
            " from '../../utils/kazakhstanCities';",
            modal,
        )
        # Общий примитив проекта: поиск, клавиатура и группы уже внутри него.
        self.assertEqual(modal.count('searchPlaceholder="Поиск по городам…"'), 2)
        self.assertEqual(modal.count("options={cityOptions}"), 2)
        self.assertNotIn("city: e.target.value", modal)

        # Город, введённый текстом до справочника, сохранением не стирается.
        self.assertIn("!isKnownKazakhstanCity(currentCity)", modal)
        self.assertIn("groupLabel: 'Введено вручную'", modal)

        self.assertIn("export const KAZAKHSTAN_CITY_OPTIONS", cities)
        self.assertIn("'Астана', 'Алматы', 'Шымкент'", cities)

    def test_modal_falls_back_to_requester_department_code(self):
        # /api/admin/departments супервайзеру отдаёт 403 — без фолбэка у СВ
        # фронт-офисов «Город» бы не показался.
        modal = _read(MODAL_PATH)

        self.assertIn("const requesterScopeDeptCode = isScopedDepartmentHeadRequester", modal)
        self.assertIn(
            "?? (isDeptScoped && Number(effectiveDeptId) === Number(requesterScopeDeptId)"
            " ? requesterScopeDeptCode : null);",
            modal,
        )

    def test_modal_requires_training_date_only_when_field_is_shown(self):
        modal = _read(MODAL_PATH)

        self.assertIn(
            "if (showFrontOfficeTraining && editedUser?.front_office_training"
            " && !toDateInputValue(editedUser?.front_office_training_date)) {",
            modal,
        )

    def test_app_sends_city_on_create_and_edit(self):
        app = _read(APP_PATH)

        self.assertIn("city: normalizeTextForApi(editedUser.city),", app)
        self.assertIn("const nextCity = normalizeTextForApi(editedUser?.city);", app)
        self.assertIn("const prevCity = normalizeTextForApi(userToEdit?.city);", app)
        self.assertIn("field: 'city',", app)

    def test_employee_table_swaps_columns_for_front_office(self):
        app = _read(APP_PATH)

        # Гейты берут набор полей ОТДЕЛА (employeeDeptFieldsForCode для
        # «Учета сотрудников», отдел смотрящего — для остальных экранов), а
        # не предикат по user: иначе «Город» показывался бы главе
        # фронт-офиса, но не админу, выбравшему этот отдел в фильтре.
        self.assertIn("...(employeeDeptFields.city ? [", app)
        self.assertIn("label: 'Город',", app)
        self.assertIn("...(employeeDeptFields.frontOfficeTraining ? [", app)
        self.assertIn("...(employeeDeptFields.jobTitle ? [", app)

    def test_front_office_has_no_supervisor_and_no_sip_columns(self):
        """У фронт-офисов нет ни супервайзеров, ни телефонии — но есть направление.

        Отдел устроен как линия во всём остальном (направления, группы,
        графики, ставка), поэтому в OPERATOR_FIELDS_HIDDEN_DEPARTMENTS он не
        входит и до 09.09.2026 получал ВСЕ операторские колонки: «Супервайзер»
        и «SIP» стояли пустыми у всех 22 сотрудников. Владелец это и увидел.
        """
        views = _read(DEPARTMENT_VIEWS_PATH)
        app = _read(APP_PATH)

        # Фронт-офисы в оба набора входят, а операторские поля целиком у них
        # НЕ сняты — иначе ушло бы и направление, которое у них есть.
        self.assertIn(
            "const EMPLOYEE_SUPERVISOR_HIDDEN_DEPARTMENTS = "
            "new Set(['front_office', 'accounting', 'hr', 'marketing', 'car_rental', 'tez_project', 'eazy_coffee', 'eazy_go', 'development', 'aho']);", views)
        self.assertIn(
            "const EMPLOYEE_SIP_HIDDEN_DEPARTMENTS = "
            "new Set(['front_office', 'accounting', 'hr', 'marketing', 'request_processing_department', 'car_rental', 'tez_project', 'eazy_coffee', 'eazy_go', 'development', 'aho']);", views)
        self.assertIn(
            "const OPERATOR_FIELDS_HIDDEN_DEPARTMENTS = new Set(['accounting', 'hr', 'marketing', 'car_rental', 'aho']);",
            views)

        # Колонки: «Супервайзер» и «SIP» — своими гейтами, «Направление» и
        # «Ставка» — общим операторским.
        self.assertIn("...(isOperatorVariant && employeeDeptFields.supervisor ? [", app)
        self.assertIn("...(isOperatorVariant && employeeDeptFields.sip ? [", app)
        # Направление осталось за пределами гейта супервайзера: между ними
        # обязан быть закрывающий `] : []),`, иначе оба уедут вместе.
        # Срез — по блоку колонок «Общего», иначе index() найдёт «Направление»
        # в другом разделе файла.
        general = app.split("const generalColumns = [", 1)[1].split("return generalColumns;", 1)[0]
        supervisor_at = general.index("label: 'Супервайзер',")
        direction_at = general.index("label: 'Направление',")
        self.assertLess(supervisor_at, direction_at)
        self.assertIn("] : []),", general[supervisor_at:direction_at])

        # Плейсхолдер поиска супервайзера фронт-офисам больше не обещает:
        # это последняя ветвь цепочки, поэтому начинается с «:», не с «?».
        self.assertIn('                                                    : "Поиск по имени или направлению..."', app)
        self.assertIn("                                                    : manageUsersDeptFields.supervisor", app)

    def test_front_office_still_has_direction_and_rate(self):
        # Страховка от чрезмерной правки: направление заполнено у 21 из 22
        # сотрудников отдела, ставка есть у всех — убирать их нельзя.
        app = _read(APP_PATH)
        general = app.split("const generalColumns = [", 1)[1].split("return generalColumns;", 1)[0]
        self.assertIn("label: 'Направление',", general)
        self.assertIn("label: 'Ставка',", general)
        # «Город» остаётся ровно у фронт-офисов, «Должность» — у бэк-офиса:
        # набор полей по-прежнему решают карты в departmentViews.
        views = _read(DEPARTMENT_VIEWS_PATH)
        self.assertIn("const EMPLOYEE_CITY_DEPARTMENTS = new Set(['front_office']);", views)

    def test_backend_stores_and_returns_city(self):
        bot = _read(BOT_PATH)
        database = _read(DATABASE_PATH)

        # Миграция и обе таблицы-приёмника кадровых данных.
        self.assertIn("ADD COLUMN IF NOT EXISTS city VARCHAR(255);", database)
        self.assertIn("'card_number', 'city'", database)

        # update_user пропускает поле и чистит пустую строку в NULL.
        self.assertIn("            'city',\n", database)
        update_field_list = bot.split("elif field in [\n            'phone',", 1)[1].split("]:", 1)[0]
        self.assertIn("'city',", update_field_list)

        # add_user принимает город и передаёт его в create_user.
        add_user = _function_source(BOT_PATH, "add_user")
        self.assertIn("city = str(data.get('city') or '').strip() or None", add_user)
        self.assertIn("city=city,", add_user)

        # Списки сотрудников и супервайзеров отдают город.
        self.assertIn('"city": row[51] or ""', bot)
        self.assertIn('"city": sv[40] or ""', bot)

    def test_users_report_adds_city_column_only_when_filled(self):
        database = _read(DATABASE_PATH)

        self.assertIn(
            "include_city_column = city_column_index is not None and any(",
            database,
        )
        self.assertIn('*(["Город"] if include_city_column else []),', database)
        self.assertIn('*([city or ""] if include_city_column else []),', database)


class FrontOfficeBackendScopeTests(unittest.TestCase):
    """Бэкенд зеркалит фронтовое скрытие: операторам front_office эндпоинты
    смен направления и обменов сменами возвращают 403."""

    def test_hidden_departments_helper(self):
        source = _read(BOT_PATH)
        self.assertIn(
            "COLLEAGUE_SCHEDULES_HIDDEN_DEPARTMENT_CODES = {'front_office', 'request_processing_department', 'tez_project', 'eazy_coffee', 'eazy_go', 'development', 'aho'}",
            source,
        )

        helper = _function_source(BOT_PATH, "_operator_colleague_schedules_hidden")
        self.assertIn("db.get_user_department(requester_id)", helper)
        self.assertIn("COLLEAGUE_SCHEDULES_HIDDEN_DEPARTMENT_CODES", helper)

    def test_direction_and_swap_endpoints_are_blocked(self):
        for function_name in (
            "get_direction_work_schedules",
            "get_shift_swap_candidates",
            "shift_swap_requests",
            "respond_shift_swap_request",
        ):
            with self.subTest(function=function_name):
                endpoint = _function_source(BOT_PATH, function_name)
                self.assertIn("_operator_colleague_schedules_hidden(requester_id)", endpoint)
                self.assertIn("403", endpoint)

    def test_own_schedule_endpoint_stays_available(self):
        endpoint = _function_source(BOT_PATH, "get_my_work_schedules")
        self.assertNotIn("_operator_colleague_schedules_hidden", endpoint)


if __name__ == "__main__":
    unittest.main()
