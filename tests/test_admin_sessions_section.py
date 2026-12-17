# -*- coding: utf-8 -*-
"""Раздел «Сессии»: список по людям, фильтры и журнал выдачи доступа.

Задача #238. Раздел показывает по строке на СОТРУДНИКА, а не на сессию: у
одного человека живых сессий бывает четыре десятка, и список из них ничего не
сообщал — одно имя занимало весь экран. Сессии переехали внутрь его карточки,
и там же видно, кому открыт доступ к чувствительным данным, кем и когда.

Отдельно сторожатся вещи, которые ломаются молча:

  * плашки считаются по поиску, но БЕЗ выбранного фильтра — иначе, нажав
    «Админы», пользователь увидит нули у остальных и не сможет выйти обратно;
  * фильтр устройства применяется к ЧЕЛОВЕКУ («есть живая сессия с телефона»),
    а не к отдельной сессии: строка списка не может исчезнуть наполовину;
  * отдел белым списком не задать — отделы заводят в портале, — поэтому его id
    уходит в SQL ЗНАЧЕНИЕМ параметра, а чужую строку отбивает ручка; выбранный
    отдел обязан оставаться в пикере, даже когда поиск не оставил в нём людей,
    иначе снять фильтр будет нечем;
  * поиск по IP или ID сессии обязан возвращать человека ЦЕЛИКОМ, со всеми его
    сессиями, иначе счётчик в строке врёт;
  * белые списки. `sort`, `role` и `device` попадают в SQL как имя колонки и
    значения, поэтому берутся ТОЛЬКО из словарей класса;
  * разбор user-agent живёт в SQL, а вторая копия на клиенте только рисует.
"""

import ast
import copy
import json
import logging
import textwrap
import typing
import unittest
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from tests import prod_db, source_cache
from wiki.access import QR_GATED_ROLES

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = source_cache.database_flat_path()
BOT_PATH = source_cache.monolith_flat_path()

_DB_METHODS = {
    '_active_session_device_sql', '_live_sessions_cte', '_live_search_predicate',
    '_people_row', '_people_filter_sql', '_people_order_by', '_summary_from_row',
    '_department_filter', '_departments_from_json',
    'get_active_session_people_page', 'get_active_session_user_detail',
    'list_active_session_ids_for_user', 'list_active_session_ids_for_users', 'set_session_sensitive_access',
    'list_session_access_events',
}
_DB_CONSTANT_PREFIXES = ('_UA_', 'ACTIVE_SESSION', '_PEOPLE', '_ROLE_FILTER', '_SESSION_COLUMNS',
                         '_SUMMARY', '_DEPARTMENT')


def _sessions_api():
    """Методы раздела из `database.py` без подъёма пула к боевой базе."""
    module = source_cache.parse(DB_PATH.read_text(encoding='utf-8-sig'))
    cls = next(n for n in module.body
               if isinstance(n, ast.ClassDef) and n.name == 'Database')
    body = [
        node for node in cls.body
        if (isinstance(node, ast.Assign)
            and any(getattr(t, 'id', '').startswith(_DB_CONSTANT_PREFIXES) for t in node.targets))
        or (isinstance(node, ast.FunctionDef) and node.name in _DB_METHODS)
    ]
    stub = ast.ClassDef(name='SessionsApi', bases=[], keywords=[],
                        body=copy.deepcopy(body), decorator_list=[])
    # «QR открыт сейчас» (флаг и срок телефона Тез КЦ) — модульная формула db/core.py: её зовёт CTE.
    open_sql = [copy.deepcopy(node) for node in module.body
                if isinstance(node, ast.Assign)
                and any(getattr(t, 'id', '') == 'SESSION_QR_OPEN_SQL' for t in node.targets)]
    namespace = {'Optional': typing.Optional, 'List': typing.List, 'Any': typing.Any}
    exec(compile(ast.fix_missing_locations(ast.Module(body=open_sql + [stub], type_ignores=[])),
                 str(DB_PATH), 'exec'), namespace)
    return namespace['SessionsApi']


SessionsApi = _sessions_api()


class SearchPredicateTests(unittest.TestCase):
    """Поиск идёт и по человеку, и по любой его сессии."""

    def test_empty_search_adds_nothing(self):
        sql, params = SessionsApi._live_search_predicate('   ')
        self.assertEqual((sql, params), ('', []))

    def test_search_covers_person_and_session_columns(self):
        sql, params = SessionsApi._live_search_predicate('  ай  ')
        self.assertEqual(params, ['%ай%'] * 6)
        for column in ('session_id', 'ip_address', 'user_agent',
                       'user_name', 'user_login', 'supervisor_name'):
            self.assertIn(column, sql)

    def test_pattern_is_a_value_not_sql(self):
        _, params = SessionsApi._live_search_predicate("'; DROP TABLE users--")
        self.assertEqual(params[0], "%'; DROP TABLE users--%")


class LiveCteMaterializationTests(unittest.TestCase):
    """MATERIALIZED нужен списку и вреден карточке одного человека.

    Списку без него Postgres встраивает CTE, и разбор user-agent пересчитывается
    под каждый счётчик устройства. Карточке, наоборот, он запрещает пробросить
    `WHERE user_id = %s` внутрь CTE: вместо попадания по `idx_user_sessions_user_id`
    строится весь набор живых сессий ради трёх строк (замер на боевой базе:
    32 мс против 2 мс).
    """

    def setUp(self):
        self.api = SessionsApi()

    def test_list_cte_is_materialized(self):
        self.assertIn('live AS MATERIALIZED (', self.api._live_sessions_cte())

    def test_card_cte_is_not_materialized(self):
        cte = self.api._live_sessions_cte(materialized=False)
        self.assertIn('live AS (', cte)
        self.assertNotIn('MATERIALIZED', cte)

    def test_both_variants_select_the_same_columns(self):
        strip = lambda text: text.replace('MATERIALIZED ', '')
        self.assertEqual(strip(self.api._live_sessions_cte()),
                         self.api._live_sessions_cte(materialized=False))


class PeopleFilterTests(unittest.TestCase):
    """Фильтры применяются к человеку, а не к отдельной сессии."""

    def setUp(self):
        self.api = SessionsApi()

    def test_no_filters(self):
        sql, params = self.api._people_filter_sql()
        self.assertEqual((sql, params), ('TRUE', []))

    def test_admin_filter_includes_super_admin(self):
        _, params = self.api._people_filter_sql(role='admin')
        self.assertEqual(params, [['admin', 'super_admin']])

    def test_supervisor_filter_covers_both_spellings(self):
        _, params = self.api._people_filter_sql(role='sv')
        self.assertEqual(params, [['sv', 'supervisor']])

    def test_unknown_role_is_ignored_not_injected(self):
        sql, params = self.api._people_filter_sql(role="admin'; DROP TABLE users--")
        self.assertEqual((sql, params), ('TRUE', []))
        self.assertNotIn('DROP TABLE', sql)

    def test_device_filter_asks_for_at_least_one_such_session(self):
        sql, params = self.api._people_filter_sql(device='mobile')
        self.assertEqual(sql, 'p.mobile_count > 0')
        self.assertEqual(params, [], 'имя колонки — не параметр, оно из белого списка')

    def test_unknown_device_is_ignored(self):
        sql, _ = self.api._people_filter_sql(device='watch')
        self.assertEqual(sql, 'TRUE')

    def test_every_whitelisted_device_maps_to_a_counter(self):
        for device in SessionsApi.ACTIVE_SESSION_DEVICE_FILTERS:
            sql, _ = self.api._people_filter_sql(device=device)
            self.assertEqual(sql, f'p.{device}_count > 0', device)

    def test_filters_stack(self):
        sql, params = self.api._people_filter_sql(role='operator', device='desktop')
        self.assertIn('p.user_role = ANY(%s)', sql)
        self.assertIn('p.desktop_count > 0', sql)
        self.assertEqual(params, [['operator']])

    def test_department_goes_to_sql_as_a_value(self):
        sql, params = self.api._people_filter_sql(department=367)
        self.assertEqual(sql, 'p.department_id = %s')
        self.assertEqual(params, [367], 'id отдела — параметр, а не текст запроса')

    def test_department_arrives_from_the_client_as_a_string(self):
        sql, params = self.api._people_filter_sql(department=' 367 ')
        self.assertEqual((sql, params), ('p.department_id = %s', [367]))

    def test_people_without_a_department_are_a_choice_of_their_own(self):
        sql, params = self.api._people_filter_sql(department='none')
        self.assertEqual((sql, params), ('p.department_id IS NULL', []))

    def test_all_and_empty_mean_no_department_filter(self):
        for value in ('all', '', '   ', None):
            self.assertEqual(self.api._people_filter_sql(department=value), ('TRUE', []), value)

    def test_garbage_department_is_ignored_not_injected(self):
        sql, params = self.api._people_filter_sql(department='1 OR TRUE; DROP TABLE users--')
        self.assertEqual((sql, params), ('TRUE', []))
        self.assertNotIn('DROP TABLE', sql)

    def test_department_stacks_with_role_and_device(self):
        sql, params = self.api._people_filter_sql(role='operator', device='mobile', department=2)
        self.assertIn('p.user_role = ANY(%s)', sql)
        self.assertIn('p.mobile_count > 0', sql)
        self.assertIn('p.department_id = %s', sql)
        self.assertEqual(params, [['operator'], 2], 'порядок значений — порядок %s в запросе')

    def test_the_filter_and_the_picker_read_the_value_the_same_way(self):
        """Разъехавшись, они дали бы пустой пикер ровно на выбранном отделе."""
        for value, expected in (('367', 367), (367, 367), ('none', 'none'),
                                ('all', None), ('', None), ('да', None), (None, None)):
            self.assertEqual(self.api._department_filter(value), expected, value)


class OrderByTests(unittest.TestCase):
    """Сортировка — имя колонки в тексте запроса, поэтому только из словаря."""

    def setUp(self):
        self.api = SessionsApi()

    def test_default_is_freshest_activity_first(self):
        self.assertIn('p.last_seen_at DESC', self.api._people_order_by())

    def test_unknown_key_falls_back_to_default(self):
        sql = self.api._people_order_by('u.name; DROP TABLE users--', 'asc')
        self.assertIn('p.last_seen_at DESC', sql)
        self.assertNotIn('DROP TABLE', sql)

    def test_unknown_direction_falls_back_to_desc(self):
        self.assertIn('DESC', self.api._people_order_by('user_name', 'вверх'))

    def test_every_whitelisted_key_maps_to_a_column(self):
        for key, column in SessionsApi.ACTIVE_SESSION_SORT_KEYS.items():
            self.assertIn(column, self.api._people_order_by(key, 'asc'), key)

    def test_order_is_stable_between_pages(self):
        """Без второго ключа люди с одинаковым значением прыгают при догрузке."""
        self.assertTrue(self.api._people_order_by().rstrip().endswith('p.user_id ASC'))


# ── Синтетические данные для боевого SQL ────────────────────────────────────
# id, имя, логин, роль, supervisor_id, department_id
USER_FIXTURES = [
    (1, 'Ядигаров Руслан', 'ruslan', 'super_admin', None, 1),
    (2, 'Хайрихан Шерзад', 'sherzad', 'admin', None, 1),
    (3, 'Супервайзер Айгуль', 'aigul', 'sv', None, 1),
    (4, 'Оператор Асель', 'asel', 'operator', 3, 1),
    (5, 'Оператор Бота', 'bota', 'operator', 3, 2),
    (6, 'Без сессий Ерлан', 'erlan', 'operator', 3, 2),
]

# session_id, user_id, ua, ip, минут с активности, срок жизни в днях, отозвана, доступ открыт, кем
SESSION_FIXTURES = [
    ('11111111-1111-1111-1111-111111111111', 1,
     'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/126 Safari/537.36', '10.0.0.1', 1, 10, False, False, None),
    ('22222222-2222-2222-2222-222222222222', 2,
     'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/125', '10.0.0.2', 5, 10, False, False, None),
    ('33333333-3333-3333-3333-333333333333', 3,
     'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148 Safari', '10.0.0.3', 2, 10, False, False, None),
    ('44444444-4444-4444-4444-444444444444', 4,
     'Mozilla/5.0 (Linux; Android 13; SM-A536E) Mobile Chrome/124', '10.0.0.4', 9, 10, False, True, 3),
    ('55555555-5555-5555-5555-555555555555', 5,
     'Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) Safari', '10.0.0.5', 3, 10, False, False, None),
    ('66666666-6666-6666-6666-666666666666', 5, '', '10.0.0.6', 4, 10, False, False, None),
    ('77777777-7777-7777-7777-777777777777', 4,
     'Googlebot/2.1 (+http://www.google.com/bot.html)', '10.0.0.7', 6, 10, False, False, None),
    ('88888888-8888-8888-8888-888888888888', 4,
     'Mozilla/5.0 (Windows NT 10.0) Chrome/120', '10.0.0.8', 7, -1, False, False, None),   # истекла
    ('99999999-9999-9999-9999-999999999999', 4,
     'Mozilla/5.0 (Windows NT 10.0) Chrome/120', '10.0.0.9', 8, 10, True, False, None),    # прервана
    ('aaaaaaaa-0000-0000-0000-00000000000a', 4,
     'Mozilla/5.0 (Windows NT 10.0) Chrome/126', '10.0.0.4', 10, 10, False, False, None),  # тот же IP, что у 4444
]


def _lit(value):
    if value is None:
        return 'NULL'
    if isinstance(value, bool):
        return 'TRUE' if value else 'FALSE'
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _stub_cte(user_rows=None, session_rows=None):
    """Синтетические таблицы поверх боевых: реальные данные не читаются."""
    users = ', '.join(
        '({}, {}, {}, {}, {}, {})'.format(uid, _lit(name), _lit(login), _lit(role), _lit(sv), _lit(dep))
        for uid, name, login, role, sv, dep in (user_rows or USER_FIXTURES)
    )
    sessions = ', '.join(
        "({}::uuid, {}, {}, {}, (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') - make_interval(mins => {}),"
        " (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') - make_interval(days => 30),"
        " (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') + make_interval(days => {}), {}, {}, {}, {})".format(
            _lit(sid), uid, _lit(ua), _lit(ip), minutes, days,
            "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')" if revoked else 'NULL::timestamp',
            _lit(unlocked),
            "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')" if unlocked else 'NULL::timestamp',
            _lit(by))
        for sid, uid, ua, ip, minutes, days, revoked, unlocked, by in (session_rows or SESSION_FIXTURES)
    )
    return textwrap.dedent(f"""
        WITH users AS (
            SELECT id, name, login, role, supervisor_id::int AS supervisor_id,
                   department_id::int AS department_id,
                   NULL::text AS avatar_bucket, NULL::text AS avatar_blob_path,
                   'working'::text AS status, NULL::bigint AS telegram_id
              FROM (VALUES {users}) AS t(id, name, login, role, supervisor_id, department_id)
        ),
        departments AS (
            SELECT * FROM (VALUES (1, 'СЗоВ'), (2, 'ОП')) AS t(id, name)
        ),
        user_sessions AS (
            SELECT session_id, user_id, user_agent, ip_address, last_seen_at, created_at,
                   expires_at, revoked_at, sensitive_data_unlocked,
                   sensitive_data_unlocked_at, sensitive_data_unlocked_by
              FROM (VALUES {sessions})
                   AS t(session_id, user_id, user_agent, ip_address, last_seen_at, created_at,
                        expires_at, revoked_at, sensitive_data_unlocked,
                        sensitive_data_unlocked_at, sensitive_data_unlocked_by)
        ),
        session_access_events AS (
            SELECT * FROM (VALUES
                (1, '44444444-4444-4444-4444-444444444444'::uuid, 4, 'granted', 3, 'sv', '10.0.0.99',
                 (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'))
            ) AS t(id, session_id, user_id, action, actor_id, actor_role, ip_address, created_at)
        ),
    """).strip()


class _StubCursor:
    """Курсор, подменяющий боевые таблицы синтетическими данными."""

    def __init__(self, cursor, stub=None):
        self._cursor = cursor
        self._stub = stub or _stub_cte()

    def execute(self, sql, params=None):
        text = sql.lstrip()
        if text.upper().startswith('WITH'):
            text = self._stub + ' ' + text[len('WITH'):].lstrip()
        else:
            text = self._stub.rstrip(',') + '\n' + text
        return self._cursor.execute(text, params)

    def fetchall(self):
        return self._cursor.fetchall()

    def fetchone(self):
        return self._cursor.fetchone()


def _api_on(cursor):
    import contextlib

    class _Api(SessionsApi):
        def _get_cursor(self):
            @contextlib.contextmanager
            def ctx():
                yield cursor
            return ctx()

    return _Api()


class PeoplePageSqlTests(unittest.TestCase):
    """Боевой SQL на синтетических данных."""

    @classmethod
    def setUpClass(cls):
        reason = prod_db.skip_reason()
        if reason:
            raise unittest.SkipTest(reason)
        cls.raw = prod_db.connection().cursor()
        cls.api = _api_on(_StubCursor(cls.raw))

    def tearDown(self):
        prod_db.rollback()

    def test_one_row_per_person_not_per_session(self):
        page = self.api.get_active_session_people_page(limit=50)
        self.assertEqual(page['matched_people'], 5, 'Ерлан без сессий в списке не появляется')
        self.assertEqual(page['matched_sessions'], 8)
        self.assertEqual(len({p['user_id'] for p in page['people']}), 5)

    def test_expired_and_revoked_sessions_are_not_counted(self):
        page = self.api.get_active_session_people_page(limit=50)
        asel = next(p for p in page['people'] if p['user_id'] == 4)
        self.assertEqual(asel['sessions_count'], 3, 'истёкшая и прерванная не в счёт')

    def test_devices_and_addresses_are_summed_per_person(self):
        page = self.api.get_active_session_people_page(limit=50)
        asel = next(p for p in page['people'] if p['user_id'] == 4)
        self.assertEqual(asel['device_counts'],
                         {'desktop': 1, 'mobile': 1, 'tablet': 0, 'bot': 1, 'unknown': 0})
        self.assertEqual(asel['ip_count'], 2, 'две сессии с одного адреса — один адрес')

    def test_role_filter_narrows_the_list_but_not_the_tiles(self):
        """Плашки продолжают считать всех — иначе из фильтра не выйти."""
        page = self.api.get_active_session_people_page(limit=50, role='operator')
        self.assertEqual({p['user_role'] for p in page['people']}, {'operator'})
        self.assertEqual(page['matched_people'], 2)
        self.assertEqual(page['matched_sessions'], 5)
        self.assertEqual(page['summary']['total_people'], 5)
        self.assertEqual(page['summary']['role_counts'], {'admin': 2, 'sv': 1, 'operator': 2})

    def test_device_filter_means_person_has_such_a_session(self):
        page = self.api.get_active_session_people_page(limit=50)
        for device, expected in page['summary']['device_counts'].items():
            filtered = self.api.get_active_session_people_page(limit=50, device=device)
            self.assertEqual(filtered['matched_people'], expected, device)
            for person in filtered['people']:
                self.assertGreater(person['device_counts'][device], 0, device)

    def test_person_with_a_bot_session_keeps_all_his_sessions(self):
        """Фильтр отбирает людей, а не режет их сессии."""
        page = self.api.get_active_session_people_page(limit=50, device='bot')
        self.assertEqual([p['user_id'] for p in page['people']], [4])
        self.assertEqual(page['people'][0]['sessions_count'], 3)

    def test_search_by_ip_returns_the_whole_person(self):
        page = self.api.get_active_session_people_page(limit=50, search='10.0.0.3')
        self.assertEqual([p['user_name'] for p in page['people']], ['Супервайзер Айгуль'])
        self.assertEqual(page['people'][0]['sessions_count'], 1)

    def test_search_by_session_id_finds_its_owner(self):
        page = self.api.get_active_session_people_page(limit=50, search='44444444')
        self.assertEqual([p['user_id'] for p in page['people']], [4])
        self.assertEqual(page['people'][0]['sessions_count'], 3,
                         'нашли по одной сессии — показываем человека целиком')

    def test_search_by_supervisor_name(self):
        page = self.api.get_active_session_people_page(limit=50, search='Айгуль')
        self.assertEqual({p['user_id'] for p in page['people']}, {3, 4, 5})
        self.assertEqual(page['matched_sessions'], 6, 'у найденных людей считаются ВСЕ сессии')

    def test_search_narrows_the_tiles_too(self):
        page = self.api.get_active_session_people_page(limit=50, search='Айгуль')
        self.assertEqual(page['summary']['total_people'], 3)
        self.assertEqual(page['summary']['role_counts'], {'admin': 0, 'sv': 1, 'operator': 2})

    def test_filters_stack_with_search(self):
        page = self.api.get_active_session_people_page(limit=50, search='Айгуль', role='operator')
        self.assertEqual(page['matched_people'], 2)
        self.assertEqual(page['summary']['total_people'], 3)

    def test_pagination_counts_people_and_pages_do_not_overlap(self):
        first = self.api.get_active_session_people_page(limit=2)
        second = self.api.get_active_session_people_page(limit=2, offset=2)
        third = self.api.get_active_session_people_page(limit=2, offset=4)
        self.assertTrue(first['has_more'])
        self.assertTrue(second['has_more'])
        self.assertFalse(third['has_more'])
        seen = [p['user_id'] for p in first['people'] + second['people'] + third['people']]
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(len(seen), 5)

    def test_page_beyond_the_end_still_reports_the_real_count(self):
        """Догрузка за хвост не имеет права обнулять «сколько всего нашли».

        Список догружается по offset, а выборка тем временем усыхает: сессии
        истекают, соседний админ прерывает пачку. Если счётчик считать оконной
        функцией по строкам страницы, пустой хвост молча даёт ноль, и подвал
        пишет «0 сотрудников» под полусотней видимых строк.
        """
        page = self.api.get_active_session_people_page(limit=2, offset=100)
        self.assertEqual(page['people'], [])
        self.assertEqual(page['matched_people'], 5)
        self.assertEqual(page['matched_sessions'], 8)
        self.assertEqual(page['summary']['total_people'], 5)
        self.assertFalse(page['has_more'])

    def test_page_beyond_the_end_keeps_the_filter_in_the_count(self):
        page = self.api.get_active_session_people_page(limit=2, offset=100, role='operator')
        self.assertEqual(page['people'], [])
        self.assertEqual(page['matched_people'], 2)
        self.assertEqual(page['summary']['total_people'], 5, 'плашки по-прежнему по всем')

    def test_filter_without_matches_keeps_the_tiles_alive(self):
        """Из фильтра, не давшего ни одной строки, должно быть чем выйти."""
        page = self.api.get_active_session_people_page(limit=50, search='Ядигаров', device='bot')
        self.assertEqual(page['people'], [])
        self.assertEqual(page['matched_people'], 0)
        self.assertEqual(page['summary']['total_people'], 1)
        self.assertEqual(page['summary']['role_counts']['admin'], 1)

    def test_empty_result_is_zero_not_stale(self):
        page = self.api.get_active_session_people_page(limit=50, search='нет-такого-человека')
        self.assertEqual((page['matched_people'], page['matched_sessions']), (0, 0))
        self.assertFalse(page['has_more'])
        self.assertEqual(page['people'], [])

    def test_sorting_is_done_by_the_server(self):
        asc = self.api.get_active_session_people_page(limit=50, sort_key='user_name', sort_dir='asc')
        names = [p['user_name'] for p in asc['people']]
        self.assertEqual(names, sorted(names))
        desc = self.api.get_active_session_people_page(limit=50, sort_key='user_name', sort_dir='desc')
        self.assertEqual([p['user_name'] for p in desc['people']], sorted(names, reverse=True))

    def test_sorting_by_session_count(self):
        page = self.api.get_active_session_people_page(limit=50, sort_key='sessions_count', sort_dir='desc')
        counts = [p['sessions_count'] for p in page['people']]
        self.assertEqual(counts, sorted(counts, reverse=True))
        self.assertEqual(page['people'][0]['user_id'], 4)

    def test_open_access_and_its_granter_are_in_the_list_row(self):
        """Главный вопрос раздела виден сразу, без открытия карточки."""
        page = self.api.get_active_session_people_page(limit=50)
        asel = next(p for p in page['people'] if p['user_id'] == 4)
        self.assertEqual(asel['sensitive_open_count'], 1)
        self.assertEqual(asel['sensitive_last_granted_by_name'], 'Супервайзер Айгуль')
        self.assertEqual(asel['sensitive_last_granted_by_role'], 'sv')
        self.assertIsNotNone(asel['sensitive_last_granted_at'])

        others = [p for p in page['people'] if p['user_id'] != 4]
        self.assertTrue(all(p['sensitive_open_count'] == 0 for p in others))
        self.assertEqual(page['summary']['sensitive_people'], 1)
        self.assertEqual(page['summary']['sensitive_sessions'], 1)


# Отделу нужен свой стенд: человек БЕЗ отдела в базовом наборе не нужен, а
# добавленный в него сдвинул бы счётчики во всех тестах выше.
DEPARTMENT_USER_FIXTURES = USER_FIXTURES + [
    (7, 'Новичок Дана', 'dana', 'operator', None, None),   # отдел ещё не выбран
]
DEPARTMENT_SESSION_FIXTURES = SESSION_FIXTURES + [
    ('bbbbbbbb-0000-0000-0000-00000000000b', 7,
     'Mozilla/5.0 (Windows NT 10.0) Chrome/126', '10.0.0.11', 12, 10, False, False, None),
]


class DepartmentFilterSqlTests(unittest.TestCase):
    """Пикер отдела: боевой SQL на синтетических данных.

    Отдел — единственный фильтр раздела, значения которого нельзя перечислить
    в коде: отделы заводят в портале. Поэтому сторожится и сам отбор, и список
    отделов, из которого выбирают.
    """

    @classmethod
    def setUpClass(cls):
        reason = prod_db.skip_reason()
        if reason:
            raise unittest.SkipTest(reason)
        cls.raw = prod_db.connection().cursor()
        cls.api = _api_on(_StubCursor(
            cls.raw, stub=_stub_cte(DEPARTMENT_USER_FIXTURES, DEPARTMENT_SESSION_FIXTURES)))

    def tearDown(self):
        prod_db.rollback()

    def _ids(self, page):
        return {person['user_id'] for person in page['people']}

    def test_department_filter_narrows_the_list(self):
        self.assertEqual(self._ids(self.api.get_active_session_people_page(limit=50, department=1)),
                         {1, 2, 3, 4})
        self.assertEqual(self._ids(self.api.get_active_session_people_page(limit=50, department=2)),
                         {5})

    def test_people_without_a_department_are_reachable(self):
        """Иначе новичок, которому отдел ещё не выбрали, доступен только поиском."""
        page = self.api.get_active_session_people_page(limit=50, department='none')
        self.assertEqual(self._ids(page), {7})
        self.assertEqual(page['matched_people'], 1)

    def test_department_narrows_the_list_but_not_the_tiles(self):
        """То же правило, что у роли: из фильтра должно быть чем выйти."""
        page = self.api.get_active_session_people_page(limit=50, department=2)
        self.assertEqual(page['matched_people'], 1)
        self.assertEqual(page['summary']['total_people'], 6)
        self.assertEqual(page['summary']['role_counts'], {'admin': 2, 'sv': 1, 'operator': 3})

    def test_department_stacks_with_role_and_search(self):
        page = self.api.get_active_session_people_page(limit=50, department=1, role='admin')
        self.assertEqual(self._ids(page), {1, 2})
        page = self.api.get_active_session_people_page(limit=50, department=1, search='Айгуль')
        self.assertEqual(self._ids(page), {3, 4})

    def test_picker_lists_every_department_in_sight(self):
        departments = self.api.get_active_session_people_page(limit=50)['summary']['departments']
        self.assertEqual([item['department_id'] for item in departments], [2, 1, None],
                         'по названию, «без отдела» — в конце')
        self.assertEqual([item['department_name'] for item in departments], ['ОП', 'СЗоВ', None])

    def test_picker_follows_the_search(self):
        """Список отделов — по поиску: в выборке из одного человека их не три."""
        page = self.api.get_active_session_people_page(limit=50, search='Ядигаров')
        self.assertEqual(page['summary']['departments'],
                         [{'department_id': 1, 'department_name': 'СЗоВ'}])

    def test_selected_department_stays_in_the_picker_without_people(self):
        """Иначе пикер пишет «Все отделы», хотя фильтр включён, и снять его нечем."""
        page = self.api.get_active_session_people_page(limit=50, search='Ядигаров', department=2)
        self.assertEqual(page['people'], [])
        self.assertEqual(page['matched_people'], 0)
        self.assertIn({'department_id': 2, 'department_name': 'ОП'}, page['summary']['departments'])
        self.assertEqual(page['summary']['total_people'], 1, 'плашки по-прежнему по поиску')

    def test_selected_department_is_not_listed_twice(self):
        page = self.api.get_active_session_people_page(limit=50, department=1)
        ids = [item['department_id'] for item in page['summary']['departments']]
        self.assertEqual(ids.count(1), 1)

    def test_picker_survives_a_page_past_the_end(self):
        """Строка-заглушка от LEFT JOIN не должна оставлять пикер пустым."""
        page = self.api.get_active_session_people_page(limit=2, offset=100)
        self.assertEqual(page['people'], [])
        self.assertEqual([item['department_id'] for item in page['summary']['departments']],
                         [2, 1, None])

    def test_departments_arrive_as_rows_not_as_text(self):
        departments = self.api.get_active_session_people_page(limit=1)['summary']['departments']
        self.assertTrue(all(isinstance(item, dict) for item in departments))
        self.assertEqual(set(departments[0]), {'department_id', 'department_name'})


class UserDetailSqlTests(unittest.TestCase):
    """Карточка человека: все его живые сессии и общий журнал."""

    @classmethod
    def setUpClass(cls):
        reason = prod_db.skip_reason()
        if reason:
            raise unittest.SkipTest(reason)
        cls.raw = prod_db.connection().cursor()
        cls.api = _api_on(_StubCursor(cls.raw))

    def tearDown(self):
        prod_db.rollback()

    def test_card_query_lets_the_index_do_the_work(self):
        """Карточка обязана искать по user_id, а не строить весь набор живых сессий."""
        self.raw.execute(
            f"""EXPLAIN WITH {self.api._live_sessions_cte(materialized=False)}
                SELECT session_id FROM live WHERE user_id = %s""", (4,))
        plan = ' '.join(row[0] for row in self.raw.fetchall())
        self.assertNotIn('CTE Scan on live', plan,
                         'MATERIALIZED здесь запрещает пробросить предикат внутрь CTE')

    def test_card_gathers_all_live_sessions_of_the_person(self):
        detail = self.api.get_active_session_user_detail(4)
        self.assertEqual(detail['user']['user_name'], 'Оператор Асель')
        self.assertEqual(detail['user']['department_name'], 'СЗоВ')
        self.assertEqual(detail['user']['supervisor_name'], 'Супервайзер Айгуль')
        self.assertEqual(len(detail['sessions']), 3)
        self.assertEqual(detail['user']['active_sessions'], 3)
        self.assertEqual(detail['user']['total_sessions'], 5, 'счётчик «за всё время» видит и мёртвые')

    def test_card_says_who_opened_the_data_and_when(self):
        detail = self.api.get_active_session_user_detail(4)
        opened = [s for s in detail['sessions'] if s['sensitive_data_unlocked']]
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0]['sensitive_data_unlocked_by_name'], 'Супервайзер Айгуль')
        self.assertEqual(opened[0]['sensitive_data_unlocked_by_role'], 'sv')
        self.assertIsNotNone(opened[0]['sensitive_data_unlocked_at'])

    def test_journal_is_attached_to_its_own_session(self):
        detail = self.api.get_active_session_user_detail(4)
        self.assertEqual(len(detail['access_events']), 1)
        with_events = [s for s in detail['sessions'] if s['access_events']]
        self.assertEqual(len(with_events), 1)
        self.assertEqual(with_events[0]['session_id'], '44444444-4444-4444-4444-444444444444')
        self.assertEqual(with_events[0]['access_events'][0]['actor_name'], 'Супервайзер Айгуль')

    def test_person_without_sessions_still_opens(self):
        detail = self.api.get_active_session_user_detail(6)
        self.assertEqual(detail['user']['user_name'], 'Без сессий Ерлан')
        self.assertEqual(detail['sessions'], [])
        self.assertEqual(detail['user']['active_sessions'], 0)

    def test_unknown_user_and_garbage_id(self):
        self.assertIsNone(self.api.get_active_session_user_detail(999))
        self.assertIsNone(self.api.get_active_session_user_detail('мусор'))
        self.assertIsNone(self.api.get_active_session_user_detail(None))

    def test_revoke_all_takes_only_live_sessions(self):
        self.assertEqual(len(self.api.list_active_session_ids_for_user(4)), 3)
        self.assertEqual(self.api.list_active_session_ids_for_user('мусор'), [])

    def test_bulk_revoke_collects_sessions_of_everyone_at_once(self):
        """Пачка собирается ОДНИМ запросом, а не циклом по человеку.

        Цикл «по человеку за запрос» пропускал выбранных, которых не было в
        загруженной странице, и обрывался на собственном разлогине админа.
        """
        ids = self.api.list_active_session_ids_for_users([4, 5, 6])
        self.assertEqual(len(ids), 5, 'три сессии Асель, две Боты, у Ерлана ни одной')
        self.assertEqual(len(set(ids)), 5)

    def test_bulk_revoke_ignores_garbage_ids(self):
        self.assertEqual(self.api.list_active_session_ids_for_users([]), [])
        self.assertEqual(self.api.list_active_session_ids_for_users(None), [])
        self.assertEqual(self.api.list_active_session_ids_for_users(['мусор', None]), [])
        self.assertEqual(len(self.api.list_active_session_ids_for_users(['4', 'мусор'])), 3,
                         'число строкой — нормальный ввод, мусор рядом не должен ронять запрос')


class DeviceClassificationParityTests(unittest.TestCase):
    """SQL и клиент обязаны звать одно и то же устройство одинаково.

    Правила разбора user-agent живут в двух местах: в SQL (по нему фильтруют и
    считают плашки) и в `src/components/sessions/userAgent.js` (по нему рисуют
    строку). Корпус общий с `tests/session_user_agent.test.mjs` — расхождение
    видно с обеих сторон, а не всплывает плашкой «Планшет 12» с пустым списком.
    """

    @classmethod
    def setUpClass(cls):
        reason = prod_db.skip_reason()
        if reason:
            raise unittest.SkipTest(reason)
        cls.cursor = prod_db.connection().cursor()
        corpus = json.loads((ROOT / 'tests' / 'data' / 'session_user_agents.json')
                            .read_text(encoding='utf-8'))
        cls.cases = corpus['cases']

    def tearDown(self):
        prod_db.rollback()

    def test_sql_agrees_with_the_shared_corpus(self):
        expression = SessionsApi._active_session_device_sql("LOWER(COALESCE(t.ua, ''))")
        self.cursor.execute(
            f"SELECT t.ua, ({expression}) FROM unnest(%s::text[]) AS t(ua)",
            ([case['ua'] for case in self.cases],))
        actual = dict(self.cursor.fetchall())
        for case in self.cases:
            self.assertEqual(actual[case['ua']], case['type'], case['ua'] or '(пустой user-agent)')


def _route(name, namespace):
    module = source_cache.parse(BOT_PATH.read_text(encoding='utf-8-sig'))
    nodes = []
    for target in (name, '_admin_sessions_guard'):
        node = copy.deepcopy(next(n for n in module.body
                                  if isinstance(n, ast.FunctionDef) and n.name == target))
        node.decorator_list = []
        nodes.append(node)
    scope = dict(namespace)
    exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])),
                 str(BOT_PATH), 'exec'), scope)
    return scope[name]


class _RouteDB:
    ACTIVE_SESSION_ROLE_FILTERS = SessionsApi.ACTIVE_SESSION_ROLE_FILTERS
    ACTIVE_SESSION_DEVICE_FILTERS = SessionsApi.ACTIVE_SESSION_DEVICE_FILTERS
    ACTIVE_SESSION_DEPARTMENT_NONE = SessionsApi.ACTIVE_SESSION_DEPARTMENT_NONE
    ACTIVE_SESSION_SORT_KEYS = SessionsApi.ACTIVE_SESSION_SORT_KEYS

    def __init__(self):
        self.calls = []

    def get_user(self, id):  # noqa: A002 — сигнатура монолита
        return (id, None, 'Админ', 'admin', None, None, None)

    def get_active_session_people_page(self, **kwargs):
        self.calls.append(kwargs)
        return {
            'people': [],
            'summary': {'total_people': 0, 'total_sessions': 0,
                        'role_counts': {}, 'device_counts': {}, 'departments': []},
            'matched_people': 0,
            'matched_sessions': 0,
            'has_more': False,
        }


def _status(result):
    return result[1] if isinstance(result, tuple) else 200


class ListRouteFilterValidationTests(unittest.TestCase):
    """Ручка не пускает в SQL то, чего нет в белом списке."""

    def _call(self, args):
        fake_db = _RouteDB()
        route = _route('list_admin_sessions', {
            'db': fake_db,
            'g': SimpleNamespace(user_id=1),
            'request': SimpleNamespace(args=args),
            'jsonify': lambda payload: payload,
            'logging': logging,
            '_is_admin_role': lambda role: role in ('admin', 'super_admin'),
            '_serialize_session_person': lambda item: item,
        })
        return route(), fake_db

    def test_known_filters_reach_the_query(self):
        result, fake_db = self._call({'role': 'sv', 'device': 'mobile',
                                      'sort': 'sessions_count', 'dir': 'asc'})
        self.assertEqual(_status(result), 200)
        self.assertEqual(fake_db.calls[0]['role'], 'sv')
        self.assertEqual(fake_db.calls[0]['device'], 'mobile')
        self.assertEqual(fake_db.calls[0]['sort_key'], 'sessions_count')
        self.assertEqual(fake_db.calls[0]['sort_dir'], 'asc')

    def test_all_means_no_filter(self):
        _, fake_db = self._call({'role': 'all', 'device': 'all'})
        self.assertIsNone(fake_db.calls[0]['role'])
        self.assertIsNone(fake_db.calls[0]['device'])

    def test_department_reaches_the_query_as_a_number(self):
        """Отдел — единственный фильтр без белого списка: отделы заводят в портале."""
        result, fake_db = self._call({'department': '367'})
        self.assertEqual(_status(result), 200)
        self.assertEqual(fake_db.calls[0]['department'], 367)

    def test_department_none_means_people_without_one(self):
        _, fake_db = self._call({'department': 'none'})
        self.assertEqual(fake_db.calls[0]['department'], 'none')

    def test_department_all_means_no_filter(self):
        for value in ('all', ''):
            _, fake_db = self._call({'department': value})
            self.assertIsNone(fake_db.calls[0]['department'], value)

    def test_department_that_is_not_a_number_is_rejected(self):
        for value in ('1 OR TRUE', 'szov', '-5', '3.5'):
            result, fake_db = self._call({'department': value})
            self.assertEqual(_status(result), 400, value)
            self.assertEqual(fake_db.calls, [], value)

    def test_unknown_role_is_rejected(self):
        result, fake_db = self._call({'role': 'trainer'})
        self.assertEqual(_status(result), 400)
        self.assertEqual(fake_db.calls, [])

    def test_unknown_sort_key_is_rejected(self):
        result, fake_db = self._call({'sort': 'refresh_token_hash'})
        self.assertEqual(_status(result), 400)
        self.assertEqual(fake_db.calls, [])

    def test_unknown_direction_is_rejected(self):
        self.assertEqual(_status(self._call({'dir': 'наверх'})[0]), 400)

    def test_pagination_limits_are_kept(self):
        self.assertEqual(_status(self._call({'limit': '9000'})[0]), 400)
        self.assertEqual(_status(self._call({'offset': '-1'})[0]), 400)

    def test_section_is_closed_for_non_admins(self):
        fake_db = _RouteDB()
        fake_db.get_user = lambda id: (id, None, 'Оператор', 'operator', None, None, None)
        route = _route('list_admin_sessions', {
            'db': fake_db,
            'g': SimpleNamespace(user_id=7),
            'request': SimpleNamespace(args={}),
            'jsonify': lambda payload: payload,
            'logging': logging,
            '_is_admin_role': lambda role: role in ('admin', 'super_admin'),
            '_serialize_session_person': lambda item: item,
        })
        self.assertEqual(_status(route()), 403)
        self.assertEqual(fake_db.calls, [])


class _RevokeDB(_RouteDB):
    def __init__(self, live_ids=None, current=None):
        super().__init__()
        self.live_ids = list(live_ids or [])
        self.current = current
        self.asked_for = None
        self.revoked = None

    def list_active_session_ids_for_users(self, user_ids):
        self.asked_for = list(user_ids)
        return list(self.live_ids)

    def revoke_user_sessions_bulk(self, session_ids):
        self.revoked = list(session_ids)
        return len(session_ids)


def _revoke_route(name, fake_db, body, current_session=None):
    namespace = {
        'db': fake_db,
        'g': SimpleNamespace(user_id=1),
        'request': SimpleNamespace(method='POST', get_json=lambda silent=False: body, args={}),
        'jsonify': lambda payload: payload,
        'logging': logging,
        '_is_admin_role': lambda role: role in ('admin', 'super_admin'),
        '_current_session_id_from_access_token': lambda: current_session,
        '_clear_auth_cookies': lambda response: None,
        '_build_cors_preflight_response': lambda: ({}, 200),
        'ADMIN_SESSION_BULK_USERS_LIMIT': 200,
    }
    module = source_cache.parse(BOT_PATH.read_text(encoding='utf-8-sig'))
    nodes = []
    for target in (name, '_admin_sessions_guard', '_revoke_sessions_of_users'):
        node = copy.deepcopy(next(n for n in module.body
                                  if isinstance(n, ast.FunctionDef) and n.name == target))
        node.decorator_list = []
        nodes.append(node)
    scope = dict(namespace)
    exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])),
                 str(BOT_PATH), 'exec'), scope)
    return scope[name]


class BulkRevokeRouteTests(unittest.TestCase):
    """Прервать сессии пачки людей — один запрос, а не N."""

    def test_all_sessions_of_all_users_go_in_one_update(self):
        fake_db = _RevokeDB(live_ids=['s1', 's2', 's3'])
        route = _revoke_route('revoke_admin_session_users_bulk', fake_db, {'user_ids': [4, 5]})
        result = route()
        self.assertEqual(_status(result), 200)
        self.assertEqual(fake_db.asked_for, [4, 5])
        self.assertEqual(fake_db.revoked, ['s1', 's2', 's3'])
        self.assertEqual(result[0]['revoked_count'], 3)
        self.assertEqual(result[0]['users_count'], 2)

    def test_own_session_in_the_batch_does_not_cut_the_batch_short(self):
        """Админ, отметивший себя, теряет свою сессию ПОСЛЕ остальных.

        Раньше клиент шёл циклом и на своём разлогине выходил из приложения,
        оставив остальных выбранных с живыми сессиями и без единого сообщения.
        """
        fake_db = _RevokeDB(live_ids=['mine', 's2', 's3'], current='mine')
        route = _revoke_route('revoke_admin_session_users_bulk', fake_db,
                              {'user_ids': [1, 4, 5]}, current_session='mine')
        result = route()
        self.assertEqual(fake_db.revoked, ['mine', 's2', 's3'], 'прерваны все, одним заходом')
        self.assertTrue(result[0]['current_session_revoked'])

    def test_nothing_to_revoke_is_success_not_error(self):
        fake_db = _RevokeDB(live_ids=[])
        route = _revoke_route('revoke_admin_session_users_bulk', fake_db, {'user_ids': [4]})
        result = route()
        self.assertEqual(_status(result), 200)
        self.assertEqual(result[0]['revoked_count'], 0)
        self.assertIsNone(fake_db.revoked, 'пустой UPDATE не отправляем')

    def test_empty_and_oversized_payload_are_rejected(self):
        for body in ({}, {'user_ids': []}, {'user_ids': 'все'}):
            fake_db = _RevokeDB(live_ids=['s1'])
            route = _revoke_route('revoke_admin_session_users_bulk', fake_db, body)
            self.assertEqual(_status(route()), 400, body)
            self.assertIsNone(fake_db.revoked)
        fake_db = _RevokeDB(live_ids=['s1'])
        route = _revoke_route('revoke_admin_session_users_bulk', fake_db,
                              {'user_ids': list(range(201))})
        self.assertEqual(_status(route()), 400)
        self.assertIsNone(fake_db.revoked)

    def test_single_user_route_shares_the_same_path(self):
        fake_db = _RevokeDB(live_ids=['s1', 's2'])
        route = _revoke_route('revoke_admin_session_user', fake_db, {})
        result = route(user_id=4)
        self.assertEqual(_status(result), 200)
        self.assertEqual(fake_db.asked_for, [4])
        self.assertEqual(result[0]['revoked_count'], 2)

    def test_bulk_revoke_is_closed_for_non_admins(self):
        fake_db = _RevokeDB(live_ids=['s1'])
        fake_db.get_user = lambda id: (id, None, 'Оператор', 'operator', None, None, None)
        route = _revoke_route('revoke_admin_session_users_bulk', fake_db, {'user_ids': [4]})
        self.assertEqual(_status(route()), 403)
        self.assertIsNone(fake_db.revoked)


class SensitiveAccessAuditTests(unittest.TestCase):
    """Кто выдал доступ — теперь записывается, а не только уходит в Telegram."""

    @staticmethod
    def _api(recorded, updated=True):
        import contextlib

        class _Cursor:
            def execute(self, sql, params=None):
                recorded.append((' '.join(sql.split()), params))

            def fetchone(self):
                return ('sid',) if updated else None

        class _Api(SessionsApi):
            def _get_cursor(self):
                @contextlib.contextmanager
                def ctx():
                    yield _Cursor()
                return ctx()

        return _Api()

    def test_grant_writes_the_actor_and_the_journal(self):
        recorded = []
        ok = self._api(recorded).set_session_sensitive_access(
            'sid', 7, True, actor_id=3, actor_role='sv',
            ip_address='10.0.0.3', user_agent='Chrome')

        self.assertTrue(ok)
        update_sql, update_params = recorded[0]
        self.assertIn('sensitive_data_unlocked_by', update_sql)
        self.assertIn(3, update_params)
        insert_sql, insert_params = recorded[1]
        self.assertIn('INSERT INTO session_access_events', insert_sql)
        self.assertEqual(insert_params, ('sid', 7, 'granted', 3, 'sv', '10.0.0.3', 'Chrome'))

    def test_nothing_is_journalled_when_the_session_did_not_change(self):
        """Запись в журнале обязана означать, что доступ реально переключился."""
        recorded = []
        self.assertFalse(
            self._api(recorded, updated=False).set_session_sensitive_access('sid', 7, True, actor_id=3))
        self.assertEqual(len(recorded), 1)
        self.assertNotIn('session_access_events', recorded[0][0])

    def test_revoke_clears_the_granter(self):
        recorded = []
        self._api(recorded).set_session_sensitive_access(
            'sid', 7, False, actor_id=7, actor_role='operator')
        self.assertEqual(recorded[1][1][2], 'revoked')
        self.assertIn('ELSE NULL', recorded[0][0])


# ─────────────────────────────────────────────────────────────────────────────
# Выдача доступа из карточки, без сканирования QR
# ─────────────────────────────────────────────────────────────────────────────
#
# QR показывает сам оператор со своего экрана, и когда показать его нечем
# (разряженный телефон, удалёнка), доступ упирался в устройство, а не в решение.
# Кнопка у сессии снимает это, но ровно тем же путём: та же запись, тот же
# журнал, то же уведомление. Здесь сторожится главное — что вход через раздел
# «Сессии» НЕ шире периметра выдачи по QR: гвард раздела пускает по уровню роли
# и на возглавляемые отделы не смотрит вовсе.

# users: id, telegram_id, name, role, direction, hire_date, supervisor_id, login
def _user(uid, role, name='Кто-то', supervisor_id=None):
    return (uid, None, name, role, None, None, supervisor_id, f'u{uid}')


LIVE_SESSION = {
    'session_id': '3dbab764-1234-4b3c-9aaa-0011223344ff',
    'user_id': 448,
    'revoked_at': None,
    'expires_at': datetime(2099, 1, 1),
    'sensitive_data_unlocked': False,
}


class _GrantDB(_RouteDB):
    """База для выдачи доступа: люди, одна сессия и запись о переключении."""

    def __init__(self, session=None, users=None, headed=None, departments=None, updated=True):
        super().__init__()
        self.session = dict(session) if session is not None else dict(LIVE_SESSION)
        self.users = dict(users or {})
        self.headed = dict(headed or {})
        self.departments = dict(departments or {})
        self.updated = updated
        self.granted = None

    def get_user(self, id):  # noqa: A002 — сигнатура монолита
        return self.users.get(int(id))

    def get_user_session(self, session_id, user_id=None):
        if not self.session or self.session['session_id'] != session_id:
            return None
        if user_id is not None and self.session['user_id'] != user_id:
            return None
        return dict(self.session)

    def get_headed_departments_for_user(self, user_id):
        return [{'id': dept} for dept in self.headed.get(int(user_id), [])]

    def get_user_department_id(self, user_id):
        return self.departments.get(int(user_id))

    def set_session_sensitive_access(self, **kwargs):
        self.granted = kwargs
        return self.updated


_GRANT_HELPERS = (
    'grant_admin_session_sensitive_access',
    '_admin_sessions_guard',
    '_sensitive_access_grant_capability',
    '_sensitive_access_approval_error',
    '_normalize_user_role',
    '_phone_qr_grant_keep_hours',
)


def _grant_route(fake_db, actor_id=1, method='POST', profile='remote_cc'):
    """Ручку и периметр берём НАСТОЯЩИЕ: подменяется только всё внешнее.

    Возвращает (route, notifications) — уведомления складываются списком вместо
    похода в Telegram, поток тоже подставной: настоящий ушёл бы в сеть.
    """
    notifications = []

    class _FakeThreading:
        @staticmethod
        def Thread(target=None, args=(), kwargs=None, daemon=None):
            class _Started:
                @staticmethod
                def start():
                    notifications.append((args, dict(kwargs or {})))
            return _Started

    namespace = {
        'db': fake_db,
        'g': SimpleNamespace(user_id=actor_id),
        'request': SimpleNamespace(method=method,
                                   headers={'User-Agent': 'Chrome'},
                                   get_json=lambda silent=False: {},
                                   args={}),
        'jsonify': lambda payload: payload,
        'logging': logging,
        'uuid': uuid,
        'datetime': datetime,
        'threading': _FakeThreading,
        '_is_admin_role': lambda role: role in ('admin', 'super_admin'),
        # Список гейтованных ролей берём НАСТОЯЩИЙ, из wiki.access: подставь мы
        # сюда свой, тест перестал бы замечать расхождение — а сторожить надо
        # именно его.
        'SENSITIVE_QR_GATED_ROLES': QR_GATED_ROLES,
        '_client_ip': lambda: '10.0.0.9',
        '_build_cors_preflight_response': lambda: ({}, 200),
        '_notify_sensitive_access_approved': lambda *a, **kw: None,
        # Профиль обзвона отдела сотрудника (dial_list): 'tez' — телефону Тез КЦ QR на 72 часа.
        '_phone_qr_profile_of': lambda user_id: profile,
    }
    module = source_cache.parse(BOT_PATH.read_text(encoding='utf-8-sig'))
    nodes = []
    for target in _GRANT_HELPERS:
        node = copy.deepcopy(next(n for n in module.body
                                  if isinstance(n, ast.FunctionDef) and n.name == target))
        node.decorator_list = []
        nodes.append(node)
    scope = dict(namespace)
    exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])),
                 str(BOT_PATH), 'exec'), scope)
    return scope['grant_admin_session_sensitive_access'], notifications


class GrantAccessRouteTests(unittest.TestCase):
    SESSION_ID = LIVE_SESSION['session_id']

    def _db(self, **kwargs):
        users = kwargs.pop('users', None) or {
            1: _user(1, 'super_admin', 'Супер админ'),
            448: _user(448, 'operator', 'Дуанаева Айша', supervisor_id=77),
        }
        return _GrantDB(users=users, **kwargs)

    def test_tez_phone_session_is_opened_for_72_hours(self):
        """Кнопка — та же выдача, что скан: телефону Тез КЦ (компьютер известен) QR на 72 часа на
        этом компьютере (phone_qr/keep.py); браузеру того же оператора — до конца сессии."""
        phone = dict(LIVE_SESSION, icore_device_id='{6F1C2B9A-0D3E-4C55-9A21-7B3E5D2F8C10}')
        fake_db = self._db(session=phone)
        route, _notifications = _grant_route(fake_db, profile='tez')
        self.assertEqual(_status(route(session_id=self.SESSION_ID)), 200)
        self.assertEqual(fake_db.granted['keep_hours'], 72)
        browser = self._db()
        route, _notifications = _grant_route(browser, profile='tez')
        self.assertEqual(_status(route(session_id=self.SESSION_ID)), 200)
        self.assertIsNone(browser.granted['keep_hours'])

    def test_grant_writes_the_actor_and_wakes_the_notification(self):
        fake_db = self._db()
        route, notifications = _grant_route(fake_db)
        result = route(session_id=self.SESSION_ID)

        self.assertEqual(_status(result), 200)
        self.assertTrue(result[0]['changed'])
        self.assertEqual(fake_db.granted['session_id'], self.SESSION_ID)
        self.assertEqual(fake_db.granted['user_id'], 448)
        self.assertTrue(fake_db.granted['unlocked'])
        self.assertEqual(fake_db.granted['actor_id'], 1, 'выдал тот, кто нажал')
        self.assertEqual(fake_db.granted['actor_role'], 'super_admin')
        self.assertEqual(fake_db.granted['ip_address'], '10.0.0.9')
        self.assertIsNone(fake_db.granted['keep_hours'], 'браузеру и остальным отделам — до конца сессии')
        # Будит отправку всегда; кому слать (включившим тумблер «Уведомления о
        # доступе»), решает она сама — tests/test_session_access_notify.py.
        self.assertEqual(len(notifications), 1, 'выдача обязана будить уведомление')

    def test_notification_says_the_grant_was_manual(self):
        """Ручную выдачу отличаем от QR: оператор её не инициировал."""
        route, notifications = _grant_route(self._db())
        route(session_id=self.SESSION_ID)
        self.assertEqual(notifications[0][1].get('source'), 'manual')

    def test_section_guard_still_closes_the_route(self):
        fake_db = self._db(users={
            7: _user(7, 'operator', 'Оператор'),
            448: _user(448, 'operator', 'Дуанаева Айша'),
        })
        route, notifications = _grant_route(fake_db, actor_id=7)
        self.assertEqual(_status(route(session_id=self.SESSION_ID)), 403)
        self.assertIsNone(fake_db.granted)
        self.assertEqual(notifications, [])

    def test_department_head_cannot_reach_another_department(self):
        """Главное, ради чего тест и написан.

        Гвард раздела смотрит только на уровень роли, поэтому глава Бухгалтерии
        с базовой ролью admin открывает карточку любого сотрудника портала. Право
        на выдачу считает периметр — тот же, что у подтверждения по QR.
        """
        fake_db = self._db(
            users={
                2: _user(2, 'admin', 'Глава Бухгалтерии'),
                448: _user(448, 'operator', 'Оператор СЗоВ', supervisor_id=77),
            },
            headed={2: [5]},
            departments={2: 5, 448: 9},
        )
        route, notifications = _grant_route(fake_db, actor_id=2)
        result = route(session_id=self.SESSION_ID)
        self.assertEqual(_status(result), 403)
        self.assertIn('своего отдела', result[0]['error'])
        self.assertIsNone(fake_db.granted)
        self.assertEqual(notifications, [])

    def test_department_head_opens_his_own_people(self):
        fake_db = self._db(
            users={
                2: _user(2, 'admin', 'Глава СЗоВ'),
                448: _user(448, 'operator', 'Оператор СЗоВ', supervisor_id=77),
            },
            headed={2: [9]},
            departments={2: 9, 448: 9},
        )
        route, _ = _grant_route(fake_db, actor_id=2)
        self.assertEqual(_status(route(session_id=self.SESSION_ID)), 200)
        self.assertEqual(fake_db.granted['user_id'], 448)

    def test_everyone_the_gate_asks_can_be_opened(self):
        """Открываем ровно тем, у кого гейт СПРАШИВАЕТ подтверждение.

        Список один на весь портал (wiki.access.QR_GATED_ROLES) — оператор и
        бэк-офис. Своей копии у выдачи быть не должно: пока здесь стоял литерал
        'operator', кнопки не было у HR и Бухгалтерии, для которых вики —
        единственный чувствительный раздел.
        """
        for role in sorted(QR_GATED_ROLES):
            fake_db = self._db(users={
                1: _user(1, 'super_admin'),
                448: _user(448, role, role, supervisor_id=77),
            })
            route, notifications = _grant_route(fake_db)
            result = route(session_id=self.SESSION_ID)
            self.assertEqual(_status(result), 200, role)
            self.assertEqual(fake_db.granted['user_id'], 448, role)
            self.assertEqual(len(notifications), 1, role)

    def test_people_the_gate_never_asks_are_refused(self):
        """Супервайзеру, тренеру и админу разделы открыты и без QR.

        Решение владельца 26.08.2026: «зачем супервайзерам и админам этот
        доступ — у них и так есть без кюара». Флаг для них не читает НИ ОДИН
        гейт (все сперва спрашивают роль), поэтому запись «открыт доступ» была
        бы неправдой о смене прав, которой не было.
        """
        for role in ('sv', 'trainer', 'admin', 'super_admin', 'trainee'):
            fake_db = self._db(users={
                1: _user(1, 'super_admin'),
                448: _user(448, role, role),
            })
            route, notifications = _grant_route(fake_db)
            result = route(session_id=self.SESSION_ID)
            self.assertEqual(_status(result), 400, role)
            self.assertIn('не требуется', result[0]['error'], role)
            self.assertIsNone(fake_db.granted, role)
            self.assertEqual(notifications, [], role)

    def test_nobody_opens_access_to_himself(self):
        """Себе — нельзя, и проверка идёт ПЕРВОЙ, до всех остальных причин.

        В интерфейсе ветка недостижима (у админа гейт подтверждения не
        спрашивает, и кнопки на своей карточке нет), но ручка принимает id
        снаружи, а «сам себе открыл, сам и посмотрел» не должно существовать
        как путь вообще.
        """
        fake_db = self._db(
            session=dict(LIVE_SESSION, user_id=1),
            users={1: _user(1, 'admin', 'Сам себе')},
        )
        route, notifications = _grant_route(fake_db, actor_id=1)
        result = route(session_id=self.SESSION_ID)
        self.assertEqual(_status(result), 403)
        self.assertIn('самому себе', result[0]['error'])
        self.assertIsNone(fake_db.granted)
        self.assertEqual(notifications, [])

    def test_perimeter_holds_for_back_office_too(self):
        """Гейт расширили на бэк-офис — периметр распространился и на них."""
        fake_db = self._db(
            users={
                2: _user(2, 'admin', 'Глава СЗоВ'),
                # Бухгалтерия, а не кадры: подтверждение у кадровиков снято
                # 22.09.2026, и роль hr_manager в периметр больше не входит.
                448: _user(448, 'accounting_manager', 'Бухгалтер чужого отдела'),
            },
            headed={2: [5]},
            departments={2: 5, 448: 9},
        )
        route, notifications = _grant_route(fake_db, actor_id=2)
        result = route(session_id=self.SESSION_ID)
        self.assertEqual(_status(result), 403)
        self.assertIn('своего отдела', result[0]['error'])
        self.assertIsNone(fake_db.granted)
        self.assertEqual(notifications, [])

    def test_operator_heading_a_department_is_still_opened(self):
        """Оператору-главе отдела кнопка нужна ровно так же, как остальным.

        Вики, «Обращения» и «Посылки» его действительно не держат — назначение
        главой заменяет роль. Но «Мои оценки» держат наравне со всеми (телефоны
        маскируются, записи и переписки закрыты), его собственный экран просит
        QR, и подтверждение по QR ему открывают без вопросов. Вычти мы главу из
        правила — кнопки не было бы ровно у того, кому доступ и так выдают.
        """
        fake_db = self._db(headed={448: [5]}, departments={448: 9})
        route, _ = _grant_route(fake_db)
        self.assertEqual(_status(route(session_id=self.SESSION_ID)), 200)
        self.assertEqual(fake_db.granted['user_id'], 448)

    def test_revoked_and_expired_sessions_are_not_opened(self):
        """Открыть протухшую сессию значит соврать: читающий гейт всё равно откажет."""
        for patch in ({'revoked_at': datetime(2026, 8, 1)},
                      {'expires_at': datetime(2000, 1, 1)}):
            session = dict(LIVE_SESSION)
            session.update(patch)
            fake_db = self._db(session=session)
            route, notifications = _grant_route(fake_db)
            self.assertEqual(_status(route(session_id=self.SESSION_ID)), 410, patch)
            self.assertIsNone(fake_db.granted, patch)
            self.assertEqual(notifications, [], patch)

    def test_already_open_access_is_not_journalled_twice(self):
        """Журнал читают как историю решений, а не нажатий."""
        session = dict(LIVE_SESSION, sensitive_data_unlocked=True)
        fake_db = self._db(session=session)
        route, notifications = _grant_route(fake_db)
        result = route(session_id=self.SESSION_ID)
        self.assertEqual(_status(result), 200)
        self.assertFalse(result[0]['changed'])
        self.assertIsNone(fake_db.granted)
        self.assertEqual(notifications, [])

    def test_lost_race_with_revocation_is_not_reported_as_success(self):
        fake_db = self._db(updated=False)
        route, notifications = _grant_route(fake_db)
        self.assertEqual(_status(route(session_id=self.SESSION_ID)), 409)
        self.assertEqual(notifications, [], 'уведомлять не о чем — доступ не открылся')

    def test_garbage_session_id_is_a_refusal_not_a_crash(self):
        """session_id — колонка UUID: мусор роняет драйвер и даёт 500 вместо отказа."""
        fake_db = self._db()
        route, _ = _grant_route(fake_db)
        for bad in ('', 'abc', "1' OR '1'='1", None):
            self.assertEqual(_status(route(session_id=bad)), 400, bad)
        self.assertIsNone(fake_db.granted)

    def test_unknown_session_is_404(self):
        fake_db = self._db()
        route, _ = _grant_route(fake_db)
        self.assertEqual(
            _status(route(session_id='00000000-0000-4000-8000-000000000000')), 404)
        self.assertIsNone(fake_db.granted)

    def test_preflight_does_not_need_a_session(self):
        fake_db = self._db()
        route, _ = _grant_route(fake_db, method='OPTIONS')
        self.assertEqual(_status(route(session_id='что угодно')), 200)
        self.assertIsNone(fake_db.granted)


class GrantAccessCardFlagsTests(unittest.TestCase):
    """Право на кнопку считает сервер: на клиенте его не из чего посчитать."""

    def test_card_carries_the_single_flag(self):
        """Флаг ОДИН: внутри него и «гейт его спрашивает», и «мой периметр».

        Два флага клиенту пришлось бы соединять руками, и любая забытая
        половина вернула бы кнопку туда, откуда её убрали.
        """
        source = BOT_PATH.read_text(encoding='utf-8-sig')
        card = source[source.index('def get_admin_session_user('):]
        card = card[:card.index('def _revoke_sessions_of_users')]
        self.assertIn('"can_grant_sensitive_access"', card)
        self.assertNotIn('"sensitive_access_required"', card)
        self.assertIn('_sensitive_access_grant_capability(', card)

    def test_list_route_stays_free_of_them(self):
        """В списке кнопки нет, а флаги стоили бы запроса на КАЖДУЮ строку."""
        source = BOT_PATH.read_text(encoding='utf-8-sig')
        listing = source[source.index('def list_admin_sessions('):
                         source.index('def get_admin_session_user(')]
        self.assertNotIn('_sensitive_access_grant_capability', listing)


class GrantAccessGatedRolesTests(unittest.TestCase):
    """У выдачи НЕТ своего списка гейтованных ролей.

    Копия здесь была бы четвёртой (после вики и трёх ручек
    /api/sensitive-access/*) и разошлась бы молча: подтверждение сказало бы
    «этому сотруднику разделы открыты и так», а вики всё равно отказала бы.
    Ровно это и случилось, когда гейт расширили на бэк-офис.
    """

    @staticmethod
    def _code_without_docstring(source, module, name):
        """Тело функции БЕЗ докстринга.

        Целиком брать нельзя: докстринг сам упоминает SENSITIVE_QR_GATED_ROLES,
        и «список берётся общий» проходило бы за счёт объяснения, даже когда в
        коде рядом лежит своя копия. Ровно так этот страж и был пробит.
        """
        node = next(n for n in module.body
                    if isinstance(n, ast.FunctionDef) and n.name == name)
        return '\n'.join(ast.get_source_segment(source, stmt) for stmt in node.body[1:])

    def test_capability_reads_the_shared_list(self):
        source = BOT_PATH.read_text(encoding='utf-8-sig')
        module = source_cache.parse(source)
        capability = self._code_without_docstring(
            source, module, '_sensitive_access_grant_capability')
        route = self._code_without_docstring(
            source, module, 'grant_admin_session_sensitive_access')

        self.assertIn('SENSITIVE_QR_GATED_ROLES', capability,
                      'список ролей обязан приходить из wiki.access')
        for body, name in ((capability, 'capability'), (route, 'route')):
            self.assertNotIn("== 'operator'", body, name)
            self.assertNotIn("!= 'operator'", body, name)
            # Своя копия множества — то же расхождение другими словами.
            for role in sorted(QR_GATED_ROLES):
                self.assertNotIn(f"'{role}'", body, f'{name}: литерал роли {role}')

    def test_the_guard_would_catch_a_local_copy(self):
        """Страж проверяется на настоящей подделке, а не на честном коде.

        Иначе «зелено» ничего не значит: предыдущая версия этого теста
        пропускала локальную копию списка, потому что читала функцию вместе с
        докстрингом.
        """
        fake = ("def _sensitive_access_grant_capability():\n"
                "    \"\"\"Список берётся из SENSITIVE_QR_GATED_ROLES.\"\"\"\n"
                "    required = role in frozenset({'operator', 'hr_manager'})\n"
                "    return required, None\n")
        module = source_cache.parse(fake)
        body = self._code_without_docstring(
            fake, module, '_sensitive_access_grant_capability')
        self.assertNotIn('SENSITIVE_QR_GATED_ROLES', body,
                         'докстринг снова засчитывается за код')
        self.assertIn("'operator'", body)


class GrantAccessButtonTests(unittest.TestCase):
    """Интерфейсные решения кнопки. Их ломают молча, поэтому сторожим текстом."""

    @classmethod
    def setUpClass(cls):
        cls.modal = (ROOT / 'src' / 'components' / 'sessions' / 'SessionUserModal.jsx').read_text(
            encoding='utf-8')
        cls.app = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')

    def test_button_is_gated_by_the_server_flag_and_by_the_state(self):
        self.assertIn('canGrantAccess && !accessOpen', self.modal,
                      'кнопка обязана исчезать там, где доступ уже открыт')
        self.assertIn('detail?.user?.can_grant_sensitive_access', self.modal,
                      'право берётся с сервера, а не выводится из роли на клиенте')

    def test_client_does_not_reason_about_roles(self):
        """Условия видимости соединяет сервер, клиент их не пересобирает.

        Ни ролей, ни второго флага на клиенте быть не должно: расширение гейта
        на бэк-офис уже один раз сделало здешнюю копию неверной.
        """
        card = self.modal[self.modal.index('const canGrantAccess'):]
        card = card[:card.index(';')]
        self.assertIn('can_grant_sensitive_access', card)
        self.assertNotIn('sensitive_access_required', card)
        self.assertNotIn('sensitive_access_required', self.app,
                         'клиент снова начал разбирать условия сам')

    def test_the_button_exists_once(self):
        self.assertEqual(self.modal.count("'Открыть доступ'"), 1)

    def test_closing_access_is_deliberately_absent(self):
        """Закрыть доступ у админа сегодня нечем — и это решение, а не пропуск.

        Доступ гаснет вместе с сессией, а «Прервать» стоит тут же. Появится
        кнопка «Закрыть доступ» — правится и этот тест, и ручка.
        """
        self.assertNotIn('Закрыть доступ', self.modal)

    def test_client_calls_exactly_the_route_the_server_serves(self):
        self.assertIn('/sensitive-access`', self.app)
        self.assertIn("/api/admin/sessions/${encodeURIComponent(session.session_id)}/sensitive-access",
                      self.app)
        self.assertIn("@app.route('/api/admin/sessions/<session_id>/sensitive-access'",
                      BOT_PATH.read_text(encoding='utf-8-sig'))

    def test_grant_asks_before_it_opens(self):
        """Сессий в карточке бывает десяток — промах мышью открыл бы не ту."""
        handler = self.app[self.app.index('const handleGrantAdminSessionAccess'):]
        handler = handler[:handler.index('}, [user?.id, refreshAdminSessions]);')]
        self.assertIn('window.confirm', handler)

    def test_showtoast_is_not_a_dependency(self):
        """Нестабильный showToast в зависимостях перезапускает загрузку данных."""
        handler = self.app[self.app.index('const handleGrantAdminSessionAccess'):]
        handler = handler[:handler.index('}, [user?.id, refreshAdminSessions]);')]
        self.assertNotIn('showToast]', handler)


class DepartmentPickerTests(unittest.TestCase):
    """Пикер отдела на компьютере. Интерфейсные решения ломают молча."""

    @classmethod
    def setUpClass(cls):
        cls.app = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')
        start = cls.app.index('const SessionsPanel = ({')
        cls.panel = cls.app[start:cls.app.index('// ─── OPERATOR SKELETON COMPONENTS', start)]

    def test_picker_is_the_shared_ios_select(self):
        """Своего выпадающего списка в разделе быть не должно: эталон формы —
        CustomSelect с variant="ios", системный <select> рисует ОС."""
        picker = self.panel[self.panel.index('ariaLabel="Отдел"') - 900:]
        picker = picker[:picker.index('ariaLabel="Отдел"') + 40]
        self.assertIn('<CustomSelect', picker)
        self.assertIn('variant="ios"', picker)
        self.assertNotIn('<select', self.panel)

    def test_the_filter_reaches_the_server(self):
        """Фильтр серверный, как роль и устройство: клиент не режет страницу."""
        self.assertIn("params.set('department', String(nextView.department))", self.app)
        self.assertIn('department=department_filter', BOT_PATH.read_text(encoding='utf-8-sig'))

    def test_client_does_not_keep_its_own_list_of_departments(self):
        """Список отделов — только из сводки ответа. Свой набор включал бы
        отделы, где сейчас нет ни одной живой сессии."""
        self.assertIn('adminSessionsSummary?.departments', self.panel)
        self.assertNotIn('AI_QA_OP_DEPARTMENT_ID', self.panel)
        self.assertNotIn('departmentOptions.filter', self.panel)

    def test_choosing_a_department_drops_the_selection(self):
        """Иначе панель обещает прервать сессии тех, кого на экране уже нет."""
        handler = self.panel[self.panel.index('const setDepartmentFilter'):]
        handler = handler[:handler.index('}, [onApplyAdminSessionsView]);')]
        self.assertIn('setSelected(new Map())', handler)

    def test_reset_clears_the_department_too(self):
        reset = self.panel[self.panel.index('const resetFilters'):]
        reset = reset[:reset.index('}, [onApplyAdminSessionsView]);')]
        self.assertIn('department: SESSION_DEPARTMENT_ALL', reset)
        self.assertIn('departmentFilter !== SESSION_DEPARTMENT_ALL', self.panel,
                      'без этого «Сбросить фильтры» не появится при выбранном отделе')

    def test_picker_survives_its_own_narrowing(self):
        """Выбрали отдел — в выборке остался один: пикер обязан остаться на
        экране, иначе снять фильтр нечем."""
        rule = self.panel[self.panel.index('const canPickDepartment'):]
        rule = rule[:rule.index(';')]
        self.assertIn('departmentOptions.length > 2', rule)
        self.assertIn("departmentFilter !== SESSION_DEPARTMENT_ALL", rule)


if __name__ == '__main__':
    unittest.main()
