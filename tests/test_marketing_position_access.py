# -*- coding: utf-8 -*-
"""Разделы «Маркетинга» по должностям — таблица владельца 08.12.2026.

Таблица «Доступ маркетинга к разделам iCORE»: по строкам разделы, по столбцам
должности (руководитель, SMM-менеджер, видеограф, таргетолог, контекстолог),
зелёным — кому раздел нужен. «Если уже есть доступ так же оставить»: правило
только ДОБАВЛЯЕТ разделы, прежние допуски (по роли, отделу, поимённые) не трогает.

Что защищаем:

  * должность узнаётся по «Должности» из карточки (как её пишет HR) и по
    главенству отдела 'marketing'; вне отдела, уволенному и неузнанной
    должности ничего сверх прежнего не выдаётся;
  * карта «раздел → должности» — ровно таблица владельца за вычетом того, что у
    людей уже было, и без «Рассылок» (владелец: «пока не открывать»);
  * сервер и портал держат один список ключей;
  * уровень внутри разделов — по ответам владельца: «Воронка ОП» только
    просмотр, «Отметки» — главе отдел, сотруднику свои, только чтение;
  * «Чаты/Заявки Syntony» — сторож списка добавляет главу, таргетолога и
    контекстолога, а SMM и видеографа — нет.

Люди выдуманы; ФИО в публичный репозиторий не кладём.
"""

import ast
import contextlib
import copy
import json
import re
import textwrap
import unittest
from pathlib import Path

from common import marketing_access as ma
from op_funnel import access as funnel_access
from op_funnel.schema import DIRECTION_CODES
from syntony_window import autogrant
from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'src' / 'App.jsx'
JS_GRANTS = ROOT / 'src' / 'utils' / 'marketingAccess.js'
GROUP_LATE_ROUTES = ROOT / 'group_late' / 'routes.py'
CHATAPP_ROUTES = ROOT / 'chatapp' / 'routes.py'
CHATAPP_VIEW = ROOT / 'src' / 'components' / 'chatapp' / 'ChatAppChatsView.jsx'
GROUP_LATE_VIEW = ROOT / 'src' / 'components' / 'group_late' / 'GroupLateBotView.jsx'


def employee(job_title, *, department='marketing', role='marketing_manager', status='working'):
    return ma.position_of(role=role, department_code=department, headed_department_codes=[],
                          job_title=job_title, status=status)


class PositionTests(unittest.TestCase):
    def test_job_titles_as_hr_writes_them(self):
        # Так «Должность» записана в файле HR и в карточках.
        cases = {
            'Маркетолог - таргетолог': ma.TARGETOLOGIST,
            'Маркетолог - контекстолог': ma.CONTEXTOLOGIST,
            'SMM': ma.SMM,
            'SMM-менеджер': ma.SMM,
            'smm менеджер': ma.SMM,
            'СММ-менеджер': ma.SMM,
            'Видеограф': ma.VIDEOGRAPHER,
            'Таргетолог': ma.TARGETOLOGIST,
            ' контекстолог ': ma.CONTEXTOLOGIST,
        }
        for title, expected in cases.items():
            with self.subTest(title):
                self.assertEqual(employee(title), expected)

    def test_unknown_title_gets_nothing_extra(self):
        for title in ('Маркетолог', '', None, 'Дизайнер'):
            with self.subTest(title=title):
                self.assertIsNone(employee(title))

    def test_head_is_any_role_heading_marketing(self):
        for role in ('admin', 'sv', 'marketing_manager'):
            with self.subTest(role=role):
                self.assertEqual(ma.position_of(role=role, department_code='marketing',
                                                headed_department_codes=['marketing']), ma.HEAD)
        # Главенство — по коду в любом регистре; своим отделом глава может числиться и не там.
        self.assertEqual(ma.position_of(role='admin', department_code='szov',
                                        headed_department_codes=[' Marketing ']), ma.HEAD)

    def test_title_outside_marketing_is_not_a_position(self):
        self.assertIsNone(employee('Таргетолог', department='hr'))
        self.assertIsNone(employee('Таргетолог', role='operator'))
        self.assertIsNone(employee('Таргетолог', role='sv'))
        # Глава другого отдела с «таргетологом» в карточке — руководитель там, не здесь.
        self.assertIsNone(ma.position_of(role='marketing_manager', department_code='marketing',
                                         headed_department_codes=['hr'], job_title='Таргетолог'))

    def test_fired_get_nothing(self):
        self.assertIsNone(employee('Таргетолог', status='fired'))
        self.assertIsNone(employee('Таргетолог', status='dismissal'))
        self.assertIsNone(ma.position_of(role='admin', headed_department_codes=['marketing'], status='fired'))


class OwnerTableTests(unittest.TestCase):
    """Карта — таблица владельца за вычетом уже открытого (снято на стенде 08.12.2026)."""

    EXPECTED = {
        ma.HEAD: ['chatapp', 'driver_activation', 'group_late_bot', 'op_funnel', 'profile', 'syntony', 'touches'],
        ma.SMM: ['group_late_bot', 'work_schedules'],
        ma.VIDEOGRAPHER: ['group_late_bot', 'work_schedules'],
        ma.TARGETOLOGIST: ['group_late_bot', 'op_funnel', 'syntony', 'touches', 'work_schedules'],
        ma.CONTEXTOLOGIST: ['group_late_bot', 'op_funnel', 'syntony', 'touches', 'work_schedules'],
    }

    def test_sections_per_position(self):
        for position, sections in self.EXPECTED.items():
            with self.subTest(position):
                self.assertEqual(ma.sections_for(position), sections)
        self.assertEqual(ma.sections_for(None), [])

    def test_mailings_are_not_granted(self):
        # «Рассылки» главе — «пока не открывать»: в разделе нет просмотра без отправки.
        for key in ma.SECTION_POSITIONS:
            self.assertNotIn('mailing', key)

    def test_portal_mirrors_the_keys(self):
        text = JS_GRANTS.read_text(encoding='utf-8')
        block = re.search(r'MARKETING_GRANT_SECTIONS = Object\.freeze\(\[(.*?)\]\)', text, re.S)
        self.assertIsNotNone(block, 'список MARKETING_GRANT_SECTIONS не найден')
        keys = re.findall(r"'([a-z_]+)'", block.group(1))
        self.assertEqual(keys, sorted(ma.SECTION_POSITIONS))

    def test_profile_carries_the_list(self):
        payload = source_cache.read(ROOT / 'bot_schedule2.py')
        self.assertIn('"marketing_grants": marketing_grants,', payload)
        self.assertIn('marketing_access.sections_for(_marketing_position_for(user_id))', payload)


def funnel_ctx(position, **extra):
    ctx = {'user_id': 1, 'role': 'marketing_manager', 'department_code': 'marketing',
           'headed_department_ids': [], 'headed_department_codes': [],
           'supervisor_group_ids': [], 'group_directions': {}, 'direction_code': '',
           'marketing_position': position}
    ctx.update(extra)
    return ctx


class OpFunnelViewerTests(unittest.TestCase):
    def test_analysts_see_all_directions_read_only(self):
        for position in (ma.HEAD, ma.TARGETOLOGIST, ma.CONTEXTOLOGIST):
            with self.subTest(position):
                ctx = funnel_ctx(position)
                self.assertTrue(funnel_access.can_open_section(ctx))
                self.assertEqual(funnel_access.visible_directions(ctx), DIRECTION_CODES)
                self.assertTrue(funnel_access.can_export(ctx))
                for action in (funnel_access.can_sync, funnel_access.can_map_operators,
                               funnel_access.can_edit_targets, funnel_access.can_import_manual):
                    self.assertFalse(action(ctx), action.__name__)
                self.assertTrue(funnel_access.capabilities(ctx)['read_only'])

    def test_smm_and_videographer_stay_out(self):
        for position in (ma.SMM, ma.VIDEOGRAPHER, None):
            with self.subTest(position):
                ctx = funnel_ctx(position)
                self.assertFalse(funnel_access.can_open_section(ctx))
                self.assertEqual(funnel_access.visible_directions(ctx), ())

    def test_sales_head_keeps_full_rights(self):
        # Глава ОП — не «зритель», даже если строка должности пришла.
        ctx = funnel_ctx(ma.HEAD, role='admin', department_code='op',
                         headed_department_ids=[367], headed_department_codes=['op'])
        self.assertFalse(funnel_access.is_marketing_viewer(ctx))
        self.assertTrue(funnel_access.can_sync(ctx))
        self.assertTrue(funnel_access.can_edit_targets(ctx))


class SyntonyAutograntTests(unittest.TestCase):
    """Окно Syntony «по должности» — сторож списка добавляет троих, как сотрудников ОП и СЗоВ."""

    PEOPLE = [
        {'id': 10, 'name': 'Глава', 'card_email': 'head@x.kz', 'role': 'admin', 'department_code': 'marketing',
         'job_title': None, 'status': 'working', 'headed_codes': ['marketing']},
        {'id': 11, 'name': 'SMM', 'card_email': '', 'role': 'marketing_manager', 'department_code': 'marketing',
         'job_title': 'SMM', 'status': 'working', 'headed_codes': []},
        {'id': 12, 'name': 'Видео', 'card_email': '', 'role': 'marketing_manager', 'department_code': 'marketing',
         'job_title': 'Видеограф', 'status': 'working', 'headed_codes': []},
        {'id': 13, 'name': 'Таргет', 'card_email': 't@x.kz', 'role': 'marketing_manager',
         'department_code': 'marketing', 'job_title': 'Маркетолог - таргетолог', 'status': 'working',
         'headed_codes': []},
        {'id': 14, 'name': 'Контекст', 'card_email': '', 'role': 'marketing_manager',
         'department_code': 'marketing', 'job_title': 'Маркетолог - контекстолог', 'status': 'working',
         'headed_codes': []},
    ]

    class Store:
        def __init__(self, people):
            self.people = people

        def new_marketing_staff(self, cursor):
            return list(self.people)

    def test_only_head_and_analysts_are_picked(self):
        picked = autogrant._marketing_candidates(self.Store(self.PEOPLE), object(), 10)
        self.assertEqual([p['id'] for p in picked], [10, 13, 14])

    def test_batch_counts_only_picked(self):
        picked = autogrant._marketing_candidates(self.Store(self.PEOPLE), object(), 2)
        self.assertEqual([p['id'] for p in picked], [10, 13])
        self.assertEqual(autogrant._marketing_candidates(self.Store(self.PEOPLE), object(), 0), [])

    def test_store_without_marketing_query_is_untouched(self):
        self.assertEqual(autogrant._marketing_candidates(object(), object(), 10), [])

    def test_candidates_query_skips_listed_and_revoked(self):
        source = source_cache.read(ROOT / 'syntony_window' / 'queries.py')
        body = source.split('def new_marketing_staff(', 1)[1].split('\ndef ', 1)[0]
        self.assertIn('NOT EXISTS (SELECT 1 FROM syntony_window_access a WHERE a.user_id = u.id)', body)
        self.assertIn("l.action = 'revoke'", body)


# ── «Отметки»: круг «Маркетинга» ──────────────────────────────────────────────

def _nested_function(path, name):
    tree = ast.parse(source_cache.read(path))
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
    return textwrap.dedent(ast.get_source_segment(source_cache.read(path), node))


def _db_methods():
    """Настоящие _glb_name_keys / _glb_index_put и словарь складывания букв."""
    flat = source_cache.database_flat_path()
    tree = source_cache.parse(flat.read_text(encoding='utf-8-sig'))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Database')
    body = [copy.deepcopy(n) for n in cls.body
            if (isinstance(n, ast.FunctionDef) and n.name in ('_glb_name_keys', '_glb_index_put'))
            or (isinstance(n, ast.Assign) and any(getattr(t, 'id', None) == '_GLB_NAME_FOLD' for t in n.targets))]
    stub = ast.ClassDef(name='StubDb', bases=[], keywords=[], body=body, decorator_list=[])
    module = ast.Module(body=[stub], type_ignores=[])
    ast.fix_missing_locations(module)
    namespace = {'re': re}
    exec(compile(module, str(flat), 'exec'), namespace)
    return namespace['StubDb']


class _Cursor:
    def __init__(self, users, links):
        self.users, self.links, self.result = users, links, []

    def execute(self, sql, params=None):
        if 'FROM users' in sql:
            wanted = set(params[0])
            self.result = [(uid, name) for uid, name in self.users.items() if uid in wanted]
        elif 'glb_employee_links' in sql:
            self.result = list(self.links.items())
        else:
            raise AssertionError(sql)

    def fetchall(self):
        return self.result


def _matcher_factory(users, links):
    base = _db_methods()

    class Db(base):
        @contextlib.contextmanager
        def _get_cursor(self):
            yield _Cursor(users, links)

    namespace = {'db': Db()}
    exec(_nested_function(GROUP_LATE_ROUTES, '_group_late_people_matcher'), namespace)
    return namespace['_group_late_people_matcher']


class MarksMatcherTests(unittest.TestCase):
    USERS = {1: 'Иванов Пётр Сергеевич', 2: 'Сейтжанова Айгерим', 3: 'Ким Алексей'}

    def test_own_card_by_name_and_by_link(self):
        belongs = _matcher_factory(self.USERS, {'clockster:77': 3})({1, 3})
        self.assertTrue(belongs('wp:1', 'ИВАНОВ ПЁТР СЕРГЕЕВИЧ'))       # полное ФИО, регистр
        self.assertTrue(belongs('wp:2', 'Иванов Петр'))                  # «Фамилия Имя», ё/е
        self.assertTrue(belongs('clockster:77', 'Совсем другое имя'))    # ручная привязка
        self.assertFalse(belongs('wp:3', 'Сейтжанова Айгерим'))          # человек вне круга

    def test_manual_link_beats_the_name(self):
        # Карточка с тем же ФИО отдана другому или помечена «не наш» — не наша.
        belongs = _matcher_factory(self.USERS, {'wp:9': 2, 'wp:10': None})({1})
        self.assertFalse(belongs('wp:9', 'Иванов Пётр Сергеевич'))
        self.assertFalse(belongs('wp:10', 'Иванов Пётр Сергеевич'))

    def test_no_fuzzy_surnames_across_the_company(self):
        # Опечатка в одну букву у человека из ДРУГОГО отдела отметок не открывает.
        belongs = _matcher_factory(self.USERS, {})({1})
        self.assertFalse(belongs('wp:5', 'Иванав Пётр'))

    def test_namesakes_inside_the_circle_do_not_leak(self):
        users = {1: 'Ким Алексей Петрович', 2: 'Ким Алексей Иванович'}
        belongs = _matcher_factory(users, {})({1, 2})
        # Полные ФИО различны — каждый находит себя; «Фамилия Имя» у тёзок обнулён.
        self.assertTrue(belongs('wp:1', 'Ким Алексей Петрович'))
        self.assertFalse(belongs('wp:2', 'Ким Алексей'))


class _Req:
    def __init__(self, method):
        self.method = method


def _guard_factory(base_result, people, method='GET'):
    namespace = {
        '_group_late_bot_guard': lambda: base_result,
        '_marks_people': (lambda uid: people) if people is not ... else None,
        'request': _Req(method),
        'jsonify': lambda body: json.dumps(body, ensure_ascii=False),
        'logging': __import__('logging'),
    }
    exec(_nested_function(GROUP_LATE_ROUTES, '_group_late_marks_guard'), namespace)
    return namespace['_group_late_marks_guard']


class MarksGuardTests(unittest.TestCase):
    FORBIDDEN = ('{"error": "forbidden"}', 403)

    def test_section_owner_keeps_the_section(self):
        guard = _guard_factory((5, 'Регионы', None), {1, 2})
        self.assertEqual(guard(), (5, 'Регионы', None, None))

    def test_marketing_gets_people_and_read_only(self):
        guard = _guard_factory((5, None, self.FORBIDDEN), {5, 6})
        self.assertEqual(guard(), (5, None, frozenset({5, 6}), None))
        _uid, _scope, people, err = _guard_factory((5, None, self.FORBIDDEN), {5}, method='POST')()
        self.assertIsNone(people)
        self.assertEqual(err[1], 403)

    def test_nobody_else_gets_in(self):
        for people in (None, set(), ...):
            with self.subTest(people=people):
                _uid, _scope, got, err = _guard_factory((5, None, self.FORBIDDEN), people)()
                self.assertIsNone(got)
                self.assertEqual(err, self.FORBIDDEN)

    def test_only_marks_and_directory_use_the_circle(self):
        """Бот, отбивки, графики, отчёты, фото — по-прежнему за обычной границей."""
        source = source_cache.read(GROUP_LATE_ROUTES)
        users = re.findall(r'def (api_group_late_bot_\w+)\(.*?\n(?:.*\n){0,25}?\s+.*_group_late_marks_guard\(\)',
                           source)
        self.assertEqual(sorted(set(users)), ['api_group_late_bot_attendance', 'api_group_late_bot_directory'])
        self.assertIn('refresh = (people is None', source)


class PortalWiringTests(unittest.TestCase):
    app = source_cache.read(APP)

    def test_head_profile_item_and_screen(self):
        self.assertIn("{marketingGrantAllows(user, 'profile') && (", self.app)
        # Данные профиля главе грузит свой эффект: эффект рядовых его не пускает.
        self.assertIn("if (!user?.id || CHATS_EMBED || view !== 'profile') return;\n"
                      "                if (isRankAndFileRole(currentUserRole) && !isScopedDepartmentHead) return;\n"
                      "                if (!marketingGrantAllows(user, 'profile')) return;\n"
                      "                fetchProfileData();", self.app)
        self.assertIn("{view === 'profile' && marketingGrantAllows(user, 'profile')\n"
                      "                            && !(isRankAndFileRole(currentUserRole) && !isScopedDepartmentHead) && (",
                      self.app)

    def test_read_only_screens(self):
        self.assertIn('readOnly={chatAppReadOnly}', self.app)
        self.assertIn('marksOnly={groupLateMarksOnly}', self.app)
        self.assertIn('canEdit={canManageDriverActivationSection}', self.app)
        view = source_cache.read(CHATAPP_VIEW)
        self.assertIn("readOnly = false } = props;", view)
        self.assertIn('{!readOnly && (\n                    <button onClick={runSync}', view)
        marks = source_cache.read(GROUP_LATE_VIEW)
        self.assertIn('marksOnly = false })', marks)
        self.assertIn('if (marksOnly) return;', marks)

    def test_chatapp_server_is_read_only_for_marketing(self):
        source = source_cache.read(CHATAPP_ROUTES)
        self.assertIn("_marketing_grant(requester_id, 'chatapp')", source)
        self.assertIn("if request.method in ('GET', 'HEAD'):", source)

    def test_own_department_schedule_view(self):
        self.assertIn("marketingGrantAllows(user, 'work_schedules');", self.app)
        self.assertIn('|| workSchedulesOwnDepartmentView;', self.app)


if __name__ == '__main__':
    unittest.main()
