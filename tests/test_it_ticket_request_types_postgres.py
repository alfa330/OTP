# -*- coding: utf-8 -*-
"""Необязательная проверка настоящим SQL: IT_TICKET_TEST_PORT — порт локального Postgres.

Категории заявок в IT (IC-4 заново, шаг 1; владелец 02.12.2026: «что бы эти категории мог
корректировать руководитель айти и суперадмины»). Настоящие методы Database (склейка
database.py и db/*.py из tests/source_cache) на живом курсоре:
  • справочник: без строки — категории ТЗ; сохранение по ревизии — второе окно не затирает;
  • «Кому направлять» — только действующий исполнитель доски ITH;
  • руководитель IT — глава отдела доски ITH (или отдела с кодом it);
  • ночной Disaster — старший смены, глава отдела, исполнитель доски ITH, суперадмин.
Таблица справочника — тем же CREATE TABLE, что в db/schema.py.
Только 127.0.0.1, своя схема со случайным именем, в конце удаляется.

    IT_TICKET_TEST_PORT=55437 python -m pytest tests/test_it_ticket_request_types_postgres.py

Люди выдуманы.
"""
import ast
import contextlib
import json
import logging
import os
import re
import textwrap
import uuid

import pytest

import task_projects
from tests import source_cache

PORT = os.environ.get('IT_TICKET_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (IT_TICKET_TEST_PORT)')

DATABASE_SOURCE = source_cache.database_flat_path().read_text(encoding='utf-8-sig')
SCHEMA_SOURCE = (source_cache.ROOT / 'db' / 'schema.py').read_text(encoding='utf-8-sig')

IT_HEAD, ENGINEER, FIRED_ENGINEER, BOARD_MEMBER, SV, OP_HEAD, STRANGER, OLD_EXECUTOR = 1, 2, 3, 4, 5, 6, 7, 8
IT_DEPT, OP_DEPT, OLD_DEPT = 20, 21, 22
ITH, BE, OLD_ITH = 10, 11, 12

BASE_DDL = f'''
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, status text, phone text);
    CREATE TABLE departments (id integer PRIMARY KEY, code text, is_active boolean NOT NULL DEFAULT TRUE,
                              head_user_id integer);
    CREATE TABLE task_projects (id integer PRIMARY KEY, code text NOT NULL, name text NOT NULL,
                                is_archived boolean NOT NULL DEFAULT FALSE, department_id integer,
                                board_type text NOT NULL DEFAULT 'project', owner_user_id integer);
    CREATE TABLE task_project_members (project_id integer NOT NULL, user_id integer NOT NULL,
                                       access_level text NOT NULL DEFAULT 'member',
                                       is_executor boolean NOT NULL DEFAULT FALSE,
                                       PRIMARY KEY (project_id, user_id));
    INSERT INTO users (id, name, status, phone) VALUES
        ({IT_HEAD}, 'Олег Сидоров', 'working', '+7 700 000-00-01'),
        ({ENGINEER}, 'Артём Ковалёв', NULL, ''),
        ({FIRED_ENGINEER}, 'Борис Уволенный', 'fired', NULL),
        ({BOARD_MEMBER}, 'Вера Участница', 'working', NULL),
        ({SV}, 'Дана Ким', 'working', '+7 700 000-00-04'),
        ({OP_HEAD}, 'Павел Громов', 'working', NULL),
        ({STRANGER}, 'Гость', 'working', NULL),
        ({OLD_EXECUTOR}, 'Анна Архивная', 'working', NULL);
    -- Код отдела IT на проде может быть любым: руководителя узнаём по отделу доски ITH.
    INSERT INTO departments (id, code, is_active, head_user_id) VALUES
        ({IT_DEPT}, 'tech', TRUE, {IT_HEAD}), ({OP_DEPT}, 'op', TRUE, {OP_HEAD}),
        ({OLD_DEPT}, 'it', FALSE, {STRANGER});
    -- Ключ доски с пробелами и строчными — сверка обязана его узнать; старая доска в архиве.
    INSERT INTO task_projects (id, code, name, is_archived, department_id) VALUES
        ({ITH}, ' ith ', 'IT Helpdesk', FALSE, {IT_DEPT}),
        ({BE}, 'BE', 'IT разработка — Backend', FALSE, {IT_DEPT}),
        ({OLD_ITH}, 'ITH', 'IT Helpdesk (старая)', TRUE, {OLD_DEPT});
    INSERT INTO task_project_members (project_id, user_id, is_executor) VALUES
        ({ITH}, {IT_HEAD}, TRUE), ({ITH}, {ENGINEER}, TRUE), ({ITH}, {FIRED_ENGINEER}, TRUE),
        ({ITH}, {BOARD_MEMBER}, FALSE), ({BE}, {STRANGER}, TRUE), ({OLD_ITH}, {OLD_EXECUTOR}, TRUE);
    -- Задачи — только то, что нужно уровню заявки (колонку it_level заводит миграция из schema.py).
    CREATE TABLE tasks (id integer PRIMARY KEY, priority text NOT NULL DEFAULT 'normal',
                        created_at timestamp NOT NULL DEFAULT now());
'''

NAMES = ['get_it_ticket_request_settings', 'set_it_ticket_request_settings', '_it_helpdesk_executors_tx',
         'list_it_helpdesk_executors', 'get_user_phone', 'is_it_department_head', 'get_task_project_code',
         'it_ticket_night_disaster_allowed']


def _schema_table():
    """CREATE TABLE справочника ровно как в db/schema.py."""
    match = re.search(r'CREATE TABLE IF NOT EXISTS it_ticket_request_types \(.*?\n\s*\);', SCHEMA_SOURCE, re.S)
    assert match, 'в db/schema.py нет таблицы it_ticket_request_types'
    return match.group(0)


def _level_column():
    """Миграция колонки tasks.it_level ровно как в db/schema.py."""
    match = re.search(r'ALTER TABLE tasks ADD COLUMN IF NOT EXISTS it_level .*?;', SCHEMA_SOURCE, re.S)
    assert match, 'в db/schema.py нет колонки tasks.it_level'
    return match.group(0)


def _mixin_value(name):
    """Значение из исходника db/tasks.py: атрибут TasksMixin или строка, собранная в get_tasks_for_requester."""
    source = (source_cache.ROOT / 'db' / 'tasks.py').read_text(encoding='utf-8-sig')
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f'в db/tasks.py нет {name}')


def _build_database():
    module = source_cache.parse(DATABASE_SOURCE)
    database_class = next(node for node in module.body
                          if isinstance(node, ast.ClassDef) and node.name == 'Database')
    lines = DATABASE_SOURCE.splitlines(keepends=True)
    body = {}
    for node in database_class.body:
        if isinstance(node, ast.FunctionDef) and node.name in NAMES:
            first = min([node.lineno] + [item.lineno for item in node.decorator_list])
            body[node.name] = textwrap.dedent(''.join(lines[first - 1:node.end_lineno]))
    missing = set(NAMES) - set(body)
    assert not missing, f'в Database нет: {sorted(missing)}'
    namespace = {'json': json, 'logging': logging, 'task_projects': task_projects, 'contextlib': contextlib}
    cursor_helper = (
        '_cursor = None\n'
        'def _get_cursor(self):\n'
        '    return contextlib.nullcontext(self._cursor)\n'
    )
    exec('class FakeDatabase:\n'
         + textwrap.indent(cursor_helper, '    ')
         + ''.join(textwrap.indent(body[name], '    ') + '\n' for name in NAMES),
         namespace)
    return namespace['FakeDatabase']()


DB = _build_database()


@contextlib.contextmanager
def _cursor(schema):
    import psycopg2
    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres', connect_timeout=3)
    cur = conn.cursor()
    try:
        cur.execute("SET statement_timeout TO '10s'")
        cur.execute('SET search_path TO ' + schema)
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


@pytest.fixture
def cur():
    name = 'it_request_types_test_' + uuid.uuid4().hex[:10]
    with _cursor('public') as base:
        base.execute('CREATE SCHEMA ' + name)
    try:
        with _cursor(name) as cursor:
            cursor.execute(BASE_DDL)
            cursor.execute(_schema_table())
            # Второй старт пода: CREATE TABLE IF NOT EXISTS на готовой таблице — пустая операция.
            cursor.execute(_schema_table())
            cursor.execute(_level_column())
            cursor.execute(_level_column())
            DB._cursor = cursor
            yield cursor
    finally:
        DB._cursor = None
        with _cursor('public') as base:
            base.execute('DROP SCHEMA %s CASCADE' % name)


def _types(*extra):
    return [{'id': 'hardware', 'name': 'Не работает оборудование', 'template': 'hardware'}, *extra]


def test_without_a_row_the_tz_categories(cur):
    settings, revision = DB.get_it_ticket_request_settings()
    assert revision == 0
    assert [t['id'] for t in settings['types']] == ['accounts', 'calls', 'routing', 'hardware', 'software', 'supply',
                                                     'other']


def test_revision_keeps_the_second_window_from_overwriting(cur):
    saved, revision = DB.set_it_ticket_request_settings({'types': _types()}, 0, IT_HEAD)
    assert revision == 1 and [t['name'] for t in saved['types']] == ['Не работает оборудование']
    with pytest.raises(ValueError, match='другом окне'):
        DB.set_it_ticket_request_settings({'types': _types({'name': 'Второе окно', 'template': 'other'})}, 0, SV)
    with pytest.raises(ValueError, match='другом окне'):
        DB.set_it_ticket_request_settings({'types': _types()}, 'ревизия', IT_HEAD)
    _saved, revision = DB.set_it_ticket_request_settings(
        {'types': _types({'name': 'Гарнитура', 'template': 'hardware'})}, 1, IT_HEAD)
    assert revision == 2
    # Окно, открытое на ревизии 1, после чужого сохранения (2) не затирает его.
    with pytest.raises(ValueError, match='другом окне'):
        DB.set_it_ticket_request_settings({'types': _types()}, 1, SV)
    settings, revision = DB.get_it_ticket_request_settings()
    assert revision == 2 and [t['name'] for t in settings['types']] == ['Не работает оборудование', 'Гарнитура']
    cur.execute('SELECT updated_by FROM it_ticket_request_types WHERE id = 1')
    assert cur.fetchone()[0] == IT_HEAD


def test_route_only_to_an_active_helpdesk_executor(cur):
    assert [p['id'] for p in DB.list_it_helpdesk_executors()] == [ENGINEER, IT_HEAD], \
        'уволенный, участник без отметки исполнителя, чужая и архивная доска — не в списке'
    saved, _revision = DB.set_it_ticket_request_settings(
        {'types': _types({'name': 'Гарнитура', 'template': 'hardware', 'executor_id': ENGINEER})}, 0, IT_HEAD)
    assert saved['types'][1]['executor_id'] == ENGINEER
    for person in (FIRED_ENGINEER, BOARD_MEMBER, STRANGER, OLD_EXECUTOR):
        with pytest.raises(ValueError, match='не из исполнителей'):
            DB.set_it_ticket_request_settings(
                {'types': _types({'name': 'Гарнитура', 'template': 'hardware', 'executor_id': person})}, 1, IT_HEAD)


def test_broken_row_reads_as_defaults(cur):
    cur.execute("""INSERT INTO it_ticket_request_types (id, data, revision) VALUES (1, '"строка"'::jsonb, 4)""")
    settings, revision = DB.get_it_ticket_request_settings()
    assert revision == 4 and len(settings['types']) == 7


def test_it_head_is_the_head_of_the_helpdesk_department(cur):
    assert DB.is_it_department_head(IT_HEAD) is True, 'отдел доски ITH, хоть его код и не it'
    assert DB.is_it_department_head(OP_HEAD) is False
    assert DB.is_it_department_head(STRANGER) is False, 'отдел it неактивен, его доска в архиве'
    cur.execute('UPDATE departments SET is_active = TRUE WHERE id = %s', (OLD_DEPT,))
    assert DB.is_it_department_head(STRANGER) is True, 'действующий отдел с кодом it — тоже IT'
    cur.execute("UPDATE task_projects SET department_id = NULL WHERE id = %s", (ITH,))
    assert DB.is_it_department_head(IT_HEAD) is False


def test_night_disaster_from_the_shift_lead_or_it(cur):
    assert DB.it_ticket_night_disaster_allowed(SV, 'sv') is True
    assert DB.it_ticket_night_disaster_allowed(STRANGER, 'super_admin') is True
    assert DB.it_ticket_night_disaster_allowed(OP_HEAD, 'admin') is True, 'руководитель линии — глава отдела'
    assert DB.it_ticket_night_disaster_allowed(ENGINEER, 'operator') is True, 'дежурный IT сам, по звонку'
    assert DB.it_ticket_night_disaster_allowed(BOARD_MEMBER, 'operator') is False
    assert DB.it_ticket_night_disaster_allowed(OLD_EXECUTOR, 'operator') is False, 'архивная доска не в счёт'


def test_level_column_takes_only_tz_levels(cur):
    import psycopg2
    cur.execute("INSERT INTO tasks (id, it_level) VALUES (1, 'Disaster'), (2, NULL)")
    cur.execute('SAVEPOINT bad_level')
    with pytest.raises(psycopg2.errors.CheckViolation):
        cur.execute("INSERT INTO tasks (id, it_level) VALUES (3, 'Critical')")
    cur.execute('ROLLBACK TO SAVEPOINT bad_level')


def test_priority_edit_moves_the_level(cur):
    # Как edit_task: уровень пересчитывается только у заявки (it_level не NULL) и только
    # при смене срочности — SQL из TASK_IT_LEVEL_FOR_PRIORITY_SQL по новой срочности.
    mapping = _mixin_value('TASK_IT_LEVEL_FOR_PRIORITY_SQL')
    cases = [  # (уровень до, новая срочность, уровень после)
        ('Low', 'critical', 'Disaster'), ('Medium', 'urgent', 'High'), ('Disaster', 'urgent', 'High'),
        ('High', 'normal', 'Medium'), ('Disaster', 'normal', 'Medium'), ('Low', 'normal', 'Low'),
        ('Medium', 'normal', 'Medium'), (None, 'critical', None),
    ]
    for index, (before, priority, after) in enumerate(cases, 1):
        cur.execute('INSERT INTO tasks (id, it_level) VALUES (%s, %s)', (index, before))
        cur.execute('UPDATE tasks SET priority = %s, it_level = CASE WHEN it_level IS NULL THEN NULL ELSE {} END '
                    'WHERE id = %s RETURNING it_level'.format(mapping[priority]), (priority, index))
        assert cur.fetchone()[0] == after, (before, priority)


def test_importance_order_puts_levels_first_disaster_to_low(cur):
    importance_sql = _mixin_value('importance_sql')
    cur.execute("""
        INSERT INTO tasks (id, priority, it_level, created_at) VALUES
            (1, 'normal', 'Low', '2026-12-03 10:00'), (2, 'urgent', 'High', '2026-12-03 09:00'),
            (3, 'critical', 'Disaster', '2026-12-03 08:00'), (4, 'normal', 'Medium', '2026-12-03 09:30'),
            (5, 'urgent', NULL, '2026-12-03 12:00'), (6, 'normal', NULL, '2026-12-03 13:00'),
            (7, 'critical', NULL, '2026-12-03 07:00')
    """)
    cur.execute(f'SELECT id FROM tasks t ORDER BY {importance_sql}t.created_at DESC, t.id DESC')
    assert [row[0] for row in cur.fetchall()] == [3, 7, 5, 2, 6, 4, 1]


def test_phone_and_project_code(cur):
    assert DB.get_user_phone(SV) == '+7 700 000-00-04'
    assert DB.get_user_phone(FIRED_ENGINEER) == ''
    assert DB.get_user_phone(999) == ''
    assert DB.get_task_project_code(ITH) == ' ith '
    assert DB.get_task_project_code('не число') is None
    assert DB.get_task_project_code(999) is None
