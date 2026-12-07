# -*- coding: utf-8 -*-
"""Необязательная проверка настоящим SQL: IT_TICKET_TEST_PORT — порт локального Postgres.

SLA заявки в IT (IC-4, ТЗ §4, §7; владелец 03.12.2026: «SLA нужно сделать обязательно»):
  • it_tickets/sla.py на живом курсоре — «В работе» = реакция, «На проверке» = решено (и работа
    восстановлена), «Не решено» — «Решить полностью» заново, пауза «Ожидание» сдвигает
    невыполненные сроки на свою длину в минутах отсчёта уровня, смена уровня — сроки от создания;
  • срок решения — он же tasks.due_at (напоминание о дедлайне — заново);
  • Database.it_ticket_sla_action — кто вправе: исполнители задачи и доски ITH, руководитель IT,
    суперадмин; заявитель — нет.
Таблицы SLA — теми же CREATE TABLE, что в db/schema.py. Только 127.0.0.1, своя схема, в конце удаляется.

    IT_TICKET_TEST_PORT=55437 python -m pytest tests/test_it_ticket_sla_postgres.py
"""
import ast
import contextlib
import json
import logging
import os
import re
import textwrap
import uuid
from datetime import datetime

import pytest

import task_projects
from it_tickets import sla
from it_tickets import workflow as w
from tests import source_cache

PORT = os.environ.get('IT_TICKET_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (IT_TICKET_TEST_PORT)')

SCHEMA_SOURCE = (source_cache.ROOT / 'db' / 'schema.py').read_text(encoding='utf-8-sig')
DATABASE_SOURCE = source_cache.database_flat_path().read_text(encoding='utf-8-sig')

ENGINEER, REQUESTER, IT_HEAD, OUTSIDER, BOARD_EXECUTOR = 1, 2, 3, 4, 5
ITH = 10
TASK = 100

BASE_DDL = f'''
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL);
    CREATE TABLE tasks (id integer PRIMARY KEY, status text NOT NULL DEFAULT 'assigned', due_at timestamp,
                        reminder_sent_at timestamp);
    CREATE TABLE task_assignees (task_id integer NOT NULL, user_id integer NOT NULL);
    CREATE TABLE task_projects (id integer PRIMARY KEY, code text NOT NULL, is_archived boolean NOT NULL DEFAULT FALSE,
                                department_id integer,
                                board_type text NOT NULL DEFAULT 'project', owner_user_id integer);
    CREATE TABLE task_project_members (project_id integer NOT NULL, user_id integer NOT NULL,
                                       is_executor boolean NOT NULL DEFAULT FALSE);
    CREATE TABLE departments (id integer PRIMARY KEY, code text, is_active boolean NOT NULL DEFAULT TRUE,
                              head_user_id integer);
    INSERT INTO users VALUES ({ENGINEER}, 'Инженер'), ({REQUESTER}, 'Заявитель'), ({IT_HEAD}, 'Руководитель IT'),
                             ({OUTSIDER}, 'Чужой'), ({BOARD_EXECUTOR}, 'Исполнитель доски');
    INSERT INTO tasks (id, status, due_at, reminder_sent_at) VALUES ({TASK}, 'assigned', NULL, '2026-12-03 09:00');
    INSERT INTO task_assignees VALUES ({TASK}, {ENGINEER});
    INSERT INTO departments VALUES (20, 'tech', TRUE, {IT_HEAD});
    INSERT INTO task_projects VALUES ({ITH}, 'ITH', FALSE, 20);
    INSERT INTO task_project_members VALUES ({ITH}, {BOARD_EXECUTOR}, TRUE), ({ITH}, {REQUESTER}, FALSE);
'''


def _schema_statement(table):
    match = re.search(r'CREATE TABLE IF NOT EXISTS %s \(.*?\n\s*\);' % table, SCHEMA_SOURCE, re.S)
    assert match, f'в db/schema.py нет таблицы {table}'
    return match.group(0)


def _build_database():
    module = source_cache.parse(DATABASE_SOURCE)
    database_class = next(node for node in module.body if isinstance(node, ast.ClassDef) and node.name == 'Database')
    lines = DATABASE_SOURCE.splitlines(keepends=True)
    node = next(item for item in database_class.body
                if isinstance(item, ast.FunctionDef) and item.name == 'it_ticket_sla_action')
    body = textwrap.dedent(''.join(lines[node.lineno - 1:node.end_lineno]))
    namespace = {'json': json, 'logging': logging, 'task_projects': task_projects, 'contextlib': contextlib}
    exec('class FakeDatabase:\n    _cursor = None\n    def _get_cursor(self):\n'
         '        return contextlib.nullcontext(self._cursor)\n' + textwrap.indent(body, '    '), namespace)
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
    name = 'it_sla_test_' + uuid.uuid4().hex[:10]
    with _cursor('public') as base:
        base.execute('CREATE SCHEMA ' + name)
    try:
        with _cursor(name) as cursor:
            cursor.execute(BASE_DDL)
            for _ in range(2):  # второй старт пода — пустая операция
                cursor.execute(_schema_statement('it_ticket_sla'))
                cursor.execute(_schema_statement('it_ticket_sla_events'))
            DB._cursor = cursor
            yield cursor
    finally:
        DB._cursor = None
        with _cursor('public') as base:
            base.execute('DROP SCHEMA %s CASCADE' % name)


def _open(cursor, level, opened):
    response, restore, resolution = w.deadlines(opened, level, 'other', {})
    sla.insert_tx(cursor, TASK, sla.plan_row(level, opened, response, restore, resolution))


def _row(cursor):
    cursor.execute(f"SELECT {', '.join(sla.COLUMNS)} FROM it_ticket_sla WHERE task_id = %s", (TASK,))
    return dict(zip(sla.COLUMNS, cursor.fetchone()))


def _events(cursor):
    cursor.execute('SELECT kind, reason FROM it_ticket_sla_events WHERE task_id = %s ORDER BY id', (TASK,))
    return cursor.fetchall()


def _due(cursor):
    cursor.execute('SELECT due_at, reminder_sent_at FROM tasks WHERE id = %s', (TASK,))
    return cursor.fetchone()


def test_high_lifecycle_taken_solved_returned(cur):
    _open(cur, 'High', datetime(2026, 12, 3, 10, 0))
    row = _row(cur)
    assert (row['response_due'], row['restore_due'], row['solve_due']) == (
        datetime(2026, 12, 3, 10, 15), datetime(2026, 12, 3, 12, 0), datetime(2026, 12, 3, 18, 0))
    sla.on_status_tx(cur, TASK, 'in_progress', 'in_progress', ENGINEER, now=datetime(2026, 12, 3, 10, 5))
    sla.on_status_tx(cur, TASK, 'completed', 'completed', ENGINEER, now=datetime(2026, 12, 3, 13, 0))
    row = _row(cur)
    assert row['taken_at'] == datetime(2026, 12, 3, 10, 5)
    assert row['resolved_at'] == row['restored_at'] == datetime(2026, 12, 3, 13, 0), 'решили — значит, и восстановили'
    assert _due(cur) == (datetime(2026, 12, 3, 18, 0), None), 'срок решения — дедлайн задачи, напоминание заново'
    # «Не решено»: «Решить полностью» — заново от возврата, восстановление в силе.
    sla.on_status_tx(cur, TASK, 'returned', 'returned', REQUESTER, now=datetime(2026, 12, 3, 15, 0))
    row = _row(cur)
    assert row['resolved_at'] is None and row['restored_at'] == datetime(2026, 12, 3, 13, 0)
    assert row['solve_due'] == datetime(2026, 12, 3, 23, 0)
    assert _due(cur)[0] == datetime(2026, 12, 3, 23, 0)
    # Взяли снова — реакция прежняя.
    sla.on_status_tx(cur, TASK, 'in_progress', 'in_progress', ENGINEER, now=datetime(2026, 12, 3, 15, 10))
    assert _row(cur)['taken_at'] == datetime(2026, 12, 3, 10, 5)
    assert _events(cur) == [('returned', None)]


def test_pause_shifts_open_deadlines_in_work_hours(cur):
    _open(cur, 'Medium', datetime(2026, 12, 3, 19, 0))
    sla.on_status_tx(cur, TASK, 'in_progress', 'in_progress', ENGINEER, now=datetime(2026, 12, 3, 19, 10))
    before = _row(cur)
    assert before['solve_due'] == datetime(2026, 12, 4, 19, 0)
    sla.pause_tx(cur, TASK, 'supplier', '  ждём лицензию  ', ENGINEER, now=datetime(2026, 12, 3, 20, 0))
    paused = _row(cur)
    assert (paused['pause_reason'], paused['pause_comment']) == ('supplier', 'ждём лицензию')
    states = {s['key']: s['state'] for s in sla.stage_states(paused, datetime(2026, 12, 4, 9, 30))}
    assert states == {'response': 'done', 'solve': 'paused'}
    with pytest.raises(ValueError, match='уже на паузе'):
        sla.pause_tx(cur, TASK, 'user', None, ENGINEER, now=datetime(2026, 12, 3, 20, 5))
    # Пауза 20:00 → 10:00 следующего дня = 60 + 60 рабочих минут (ночь не считается).
    sla.resume_tx(cur, TASK, ENGINEER, now=datetime(2026, 12, 4, 10, 0))
    after = _row(cur)
    assert after['paused_minutes'] == 120 and after['paused_at'] is None and after['pause_reason'] is None
    # 19:00 + 120 рабочих минут = конец смены 21:00 того же дня.
    assert after['solve_due'] == w.add_minutes(before['solve_due'], 120, 'Medium') == datetime(2026, 12, 4, 21, 0)
    assert after['response_due'] == before['response_due'], 'выполненный срок не сдвигается'
    assert [kind for kind, _ in _events(cur)] == ['pause', 'resume']
    with pytest.raises(ValueError, match='не на паузе'):
        sla.resume_tx(cur, TASK, ENGINEER)


def test_completing_while_paused_closes_the_pause(cur):
    _open(cur, 'Low', datetime(2026, 12, 3, 10, 0))
    sla.pause_tx(cur, TASK, 'user', None, ENGINEER, now=datetime(2026, 12, 3, 11, 0))
    sla.on_status_tx(cur, TASK, 'completed', 'completed', ENGINEER, now=datetime(2026, 12, 3, 12, 0))
    row = _row(cur)
    assert row['paused_at'] is None and row['paused_minutes'] == 60
    assert row['taken_at'] == row['resolved_at'] == datetime(2026, 12, 3, 12, 0)
    assert row['restored_at'] is None, 'у Low срока восстановления нет'
    with pytest.raises(ValueError, match='уже решена'):
        sla.pause_tx(cur, TASK, 'user', None, ENGINEER)


def test_restore_only_for_high_and_disaster(cur):
    _open(cur, 'Medium', datetime(2026, 12, 3, 10, 0))
    with pytest.raises(ValueError, match='High и Disaster'):
        sla.restored_tx(cur, TASK, ENGINEER)
    cur.execute('DELETE FROM it_ticket_sla')
    _open(cur, 'Disaster', datetime(2026, 12, 3, 10, 0))
    sla.restored_tx(cur, TASK, ENGINEER, now=datetime(2026, 12, 3, 10, 40))
    states = {s['key']: s['state'] for s in sla.stage_states(_row(cur), datetime(2026, 12, 3, 10, 41))}
    assert states == {'response': 'overdue', 'restore': 'done', 'solve': 'running'}
    with pytest.raises(ValueError, match='уже восстановлена'):
        sla.restored_tx(cur, TASK, ENGINEER)


def test_relevel_recounts_open_deadlines_from_opening(cur):
    _open(cur, 'Medium', datetime(2026, 12, 3, 10, 0))
    sla.on_status_tx(cur, TASK, 'in_progress', 'in_progress', ENGINEER, now=datetime(2026, 12, 3, 10, 30))
    sla.relevel_tx(cur, TASK, 'High', ENGINEER)
    row = _row(cur)
    assert row['level'] == 'High'
    assert row['response_due'] == datetime(2026, 12, 3, 11, 0), 'реакция уже выполнена — срок прежний'
    assert (row['restore_due'], row['solve_due']) == (datetime(2026, 12, 3, 12, 0), datetime(2026, 12, 3, 18, 0))
    sla.relevel_tx(cur, TASK, 'Low', ENGINEER)
    row = _row(cur)
    assert row['restore_due'] is None and row['solve_due'] == w.add_minutes(datetime(2026, 12, 3, 10, 0), 2160, 'Low')
    assert _due(cur)[0] == row['solve_due']
    assert sla.relevel_tx(cur, TASK, 'Low', ENGINEER)['level'] == 'Low', 'тот же уровень — без изменений'
    assert [kind for kind, _ in _events(cur)] == ['relevel', 'relevel']


def test_task_without_sla_is_left_alone(cur):
    assert sla.on_status_tx(cur, TASK, 'completed', 'completed', ENGINEER) is None
    assert _due(cur)[0] is None


def test_sla_actions_only_for_it(cur):
    _open(cur, 'High', datetime(2026, 12, 3, 10, 0))
    cur.execute("UPDATE tasks SET status = 'in_progress' WHERE id = %s", (TASK,))
    for person, role in ((REQUESTER, 'operator'), (OUTSIDER, 'admin')):
        with pytest.raises(PermissionError):
            DB.it_ticket_sla_action(TASK, 'pause', person, role, reason='user')
    assert DB.it_ticket_sla_action(TASK, 'pause', ENGINEER, 'operator', reason='approval')['pause_reason'] == 'approval'
    assert DB.it_ticket_sla_action(TASK, 'resume', BOARD_EXECUTOR, 'operator')['paused_at'] is None
    assert DB.it_ticket_sla_action(TASK, 'restored', IT_HEAD, 'admin')['restored_at'] is not None
    # «Ждём пользователя» — только с вопросом заявителю (ТЗ §9); сам путь вопроса — в
    # tests/test_it_ticket_notices_postgres.py, здесь у задачи нет полей заявителя.
    with pytest.raises(ValueError, match='от заявителя'):
        DB.it_ticket_sla_action(TASK, 'pause', OUTSIDER, 'super_admin', reason='user', comment='  ')
    assert DB.it_ticket_sla_action(TASK, 'pause', OUTSIDER, 'super_admin', reason='supplier')['paused_at'] is not None
    with pytest.raises(ValueError, match='причину'):
        DB.it_ticket_sla_action(TASK, 'pause', ENGINEER, 'operator', reason='weather')
    with pytest.raises(ValueError, match='Неизвестное'):
        DB.it_ticket_sla_action(TASK, 'snooze', ENGINEER, 'operator')
    cur.execute("UPDATE tasks SET status = 'completed' WHERE id = %s", (TASK,))
    with pytest.raises(ValueError, match='открытую'):
        DB.it_ticket_sla_action(TASK, 'pause', ENGINEER, 'operator', reason='user')
    with pytest.raises(LookupError):
        DB.it_ticket_sla_action(999, 'pause', ENGINEER, 'operator', reason='user')
