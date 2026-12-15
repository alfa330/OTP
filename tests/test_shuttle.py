# -*- coding: utf-8 -*-
"""Раздел «Шаттл» без базы: кто входит, журнал и откат — суперадмину, зеркало правила
в App.jsx, пункт меню и экран, файл выгрузки, порядок схемы.

Запросы и ручки на настоящем Postgres — tests/test_shuttle_postgres.py.
"""

import re
import unittest
from datetime import datetime
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

from shuttle import access, report

ROOT = Path(__file__).resolve().parent.parent
APP_JSX = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')


def ctx(role, department=None, headed=()):
    return {'user_id': 1, 'role': role, 'department_code': department,
            'headed_department_ids': list(range(1, len(headed) + 1)),
            'headed_department_codes': list(headed)}


# (кто, входит в раздел, журнал и откат)
CASES = [
    ('суперадмин', ctx('super_admin'), True, True),
    ('админ без отдела', ctx('admin'), True, False),
    ('глава СЗоК', ctx('admin', 'szov', headed=('szov',)), True, False),
    ('глава СЗоК из другого отдела', ctx('admin', 'it', headed=('szov',)), True, False),
    ('СВ СЗоК', ctx('sv', 'szov'), True, False),
    ('СВ СЗоК (supervisor)', ctx('supervisor', 'szov'), True, False),
    ('оператор СЗоК', ctx('operator', 'szov'), False, False),
    ('тренер СЗоК', ctx('trainer', 'szov'), False, False),
    ('стажёр СЗоК', ctx('trainee', 'szov'), False, False),
    ('СВ ОП', ctx('sv', 'op'), False, False),
    ('глава ОП', ctx('admin', 'op', headed=('op',)), False, False),
    ('незнакомая роль в СЗоК', ctx('somebody', 'szov'), False, False),
]


class AccessTests(unittest.TestCase):
    def test_who_opens_the_section_and_who_manages_exports(self):
        for name, user, opens, manages in CASES:
            with self.subTest(name):
                self.assertEqual(access.can_open_section(user), opens)
                self.assertEqual(access.can_export(user), opens)
                self.assertEqual(access.can_view_journal(user), manages)
                self.assertEqual(access.can_rollback(user), manages)

    def test_capabilities_mirror_the_rules(self):
        self.assertEqual(access.capabilities(ctx('sv', 'szov')),
                         {'export': True, 'journal': False, 'rollback': False})
        self.assertEqual(access.capabilities(ctx('super_admin')),
                         {'export': True, 'journal': True, 'rollback': True})


class FrontendMirrorTests(unittest.TestCase):
    """Пункт меню — зеркало shuttle/access.py: тот же отдел и те же роли."""

    def _predicate(self):
        start = APP_JSX.index('const canAccessShuttleSectionForUser = (userLike) => {')
        return APP_JSX[start:APP_JSX.index('\n};', start)]

    def test_predicate_names_the_same_department_and_roles(self):
        self.assertIn("const SHUTTLE_SECTION_DEPARTMENT_CODE = '%s';" % access.SECTION_DEPARTMENT_CODE,
                      APP_JSX)
        body = self._predicate()
        self.assertIn("role === 'super_admin'", body)
        self.assertIn("role === 'admin' && !isDepartmentHead(userLike)", body)
        self.assertIn('isSupervisorRole(role)', body)
        self.assertIn('aiQaHeadDepartmentCodesOf(userLike).includes(SHUTTLE_SECTION_DEPARTMENT_CODE)', body)

    def test_menu_item_is_declared_once_in_the_common_part(self):
        self.assertEqual(APP_JSX.count("handleSidebarViewNavigation(e, 'shuttle')"), 1)
        item = APP_JSX.index("handleSidebarViewNavigation(e, 'shuttle')")
        scope = APP_JSX.rindex('<SidebarDeptScope section="shuttle"', 0, item)
        self.assertIn('{canAccessShuttleSection && (', APP_JSX[scope - 200:scope])
        self.assertIn("    shuttle: ['szov'],", APP_JSX)

    def test_guards_and_screen_use_the_same_flag(self):
        self.assertIn('const canAccessShuttleSection = canAccessShuttleSectionForUser(user);', APP_JSX)
        self.assertIn("(requestedViewFromUrl !== 'shuttle' || canAccessShuttleSection) &&", APP_JSX)
        self.assertIn("if (view === 'shuttle' && canAccessShuttleSection) return;", APP_JSX)
        self.assertIn("{view === 'shuttle' && canAccessShuttleSection && (", APP_JSX)
        guard_deps = re.search(r'canAccessComplaintsSection, canAccessShuttleSection, canAccessParcelsSection', APP_JSX)
        self.assertIsNotNone(guard_deps, 'флаг в зависимостях гарда вида')

    def test_menu_icon_is_known_to_fa_icon(self):
        icons = (ROOT / 'src' / 'components' / 'common' / 'FaIcon.jsx').read_text(encoding='utf-8')
        self.assertIn('fas fa-van-shuttle', APP_JSX)
        self.assertIn("'fa-van-shuttle': 'BusFront',", icons)
        self.assertEqual(icons.count('    BusFront,\n'), 2, 'импорт и ICON_COMPONENTS')


class ReportTests(unittest.TestCase):
    ITEM = {
        'id': 41, 'created_at': datetime(2026, 12, 15, 16, 40), 'created_by_name': 'Операторов Олег',
        'driver_name': 'Иванов Иван Иванович', 'driver_id': '0253f79a86d14b7ab9ac1d5d3017be47',
        'driver_licence': '0012345', 'driver_car': 'Hyundai Staria · 123ABC02', 'driver_park': 'Tez Taxi',
        'driver_phone': '+7 701 123 45 67',
    }

    def test_columns_in_owner_order_and_text_where_numbers_lose_zeros(self):
        stream = report.build_workbook([self.ITEM])
        sheet = load_workbook(BytesIO(stream.getvalue())).active
        rows = list(sheet.iter_rows(values_only=True))
        self.assertEqual(rows[0][2:8], ('ФИО водителя', 'driver_id', 'Номер ВУ', 'Машина', 'Таксопарк',
                                        'Телефон водителя'))
        self.assertEqual(rows[1][4], '0012345')
        self.assertEqual(sheet.cell(row=2, column=4).number_format, '@')
        # Строчными: Quick Look читает 'DD' как день года.
        self.assertEqual(sheet.cell(row=2, column=2).number_format, 'dd.mm.yyyy hh:mm')
        self.assertEqual(sheet.title, 'Шаттл')

    def test_ignored_errors_cover_each_text_column(self):
        self.assertEqual(report.text_ranges(5), 'D2:D6 E2:E6 H2:H6')
        calls = []

        def patch(stream, sqref, sheet_path='xl/worksheets/sheet1.xml'):
            calls.append(sqref)
            return stream

        report.build_workbook([self.ITEM, self.ITEM], text_warning_patch=patch)
        self.assertEqual(calls, ['D2:D3 E2:E3 H2:H3'])

    def test_file_name_has_no_colon(self):
        self.assertEqual(report.filename(12, datetime(2026, 12, 15, 16, 40)),
                         'Шаттл — выгрузка 12 от 15.12.2026 16-40.xlsx')


class IntakeContractTests(unittest.TestCase):
    """Доска читает обращения тематики «Обращений» по ключу и ответам: переименуй их
    там — доска молча опустеет. Сверяем с самой тематикой."""

    def test_scenario_and_answer_keys_exist_in_crm(self):
        from crm import scenarios
        from shuttle import queries

        scenario = scenarios.get(queries.SCENARIO_KEY)
        self.assertIsNotNone(scenario, 'тематика %s есть в crm/scenarios.py' % queries.SCENARIO_KEY)
        steps = {item['key'] for item in scenario['steps']}
        self.assertEqual(set(queries.ANSWER_KEYS) - steps, set())


class SchemaOrderTests(unittest.TestCase):
    def test_shuttle_schema_runs_after_crm(self):
        source = (ROOT / 'db' / 'schema.py').read_text(encoding='utf-8')
        self.assertLess(source.index('self._init_crm_schema_tx(cursor)'),
                        source.index('self._init_shuttle_schema_tx(cursor)'))

    def test_blueprint_is_registered(self):
        source = (ROOT / 'bot_schedule2.py').read_text(encoding='utf-8')
        self.assertIn('from shuttle.routes import build_shuttle_blueprint', source)


if __name__ == '__main__':
    unittest.main()
