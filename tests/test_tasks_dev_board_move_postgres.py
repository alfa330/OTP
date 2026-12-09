# -*- coding: utf-8 -*-
"""Разовый перенос задач разработчиков на доску IC (владелец 01.12.2026) — на настоящем Postgres.

Задачи, где в составе исполнителей есть кто-то из разработчиков, встают на доску IC
с номерами по дате создания, следом за уже стоящими там: без доски и с досок отделов,
любого статуса, кроме заявок IT Helpdesk и заведённых после «данного момента».
Прежний ключ задачи с доски отдела по-прежнему открывает её (task_key_aliases).

Database._move_tasks_to_board_tx вытащен AST'ом из склейки database.py и db/*.py (как
в соседних тестах), курсор — живой, своя схема со случайным именем, в конце удаляется.

    TASK_PROJECTS_TEST_PORT=55433 PGPASSWORD=verify python -m pytest tests/test_tasks_dev_board_move_postgres.py
"""
import ast
import contextlib
import os
import pathlib
import textwrap
import uuid

import pytest

import task_projects
from tests import source_cache

PORT = os.environ.get('TASK_PROJECTS_TEST_PORT')
needs_postgres = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (TASK_PROJECTS_TEST_PORT)')

DATABASE_SOURCE = source_cache.database_flat_path().read_text(encoding='utf-8-sig')
SCHEMA_SOURCE = (pathlib.Path(__file__).resolve().parents[1] / 'db' / 'schema.py').read_text(encoding='utf-8')
DEV_A, DEV_B, OTHER = 2, 448, 77
IC, ITH, SZOV, HR = 6, 4, 7, 1
PEOPLE = (DEV_A, DEV_B)
LAST = 120

BASE_DDL = '''
    CREATE TABLE task_projects (
        id INTEGER PRIMARY KEY,
        code VARCHAR(10) NOT NULL UNIQUE,
        next_number INTEGER NOT NULL DEFAULT 1 CHECK (next_number >= 1)
    , board_type text NOT NULL DEFAULT 'project', owner_user_id integer);
    CREATE TABLE tasks (
        id INTEGER PRIMARY KEY,
        status TEXT NOT NULL DEFAULT 'assigned',
        created_at TIMESTAMP NOT NULL,
        updated_at TIMESTAMP NOT NULL DEFAULT '2026-11-01 10:00',
        project_id INTEGER REFERENCES task_projects(id) ON DELETE SET NULL,
        project_number INTEGER,
        section_id INTEGER
    );
    CREATE UNIQUE INDEX uq_tasks_project_number ON tasks(project_id, project_number)
        WHERE project_id IS NOT NULL;
    CREATE TABLE task_assignees (task_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
                                 PRIMARY KEY (task_id, user_id));
    CREATE TABLE task_key_aliases (
        code VARCHAR(10) NOT NULL, number INTEGER NOT NULL,
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        project_id INTEGER REFERENCES task_projects(id) ON DELETE SET NULL,
        created_at TIMESTAMP NOT NULL DEFAULT now(),
        PRIMARY KEY (code, number)
    );
    -- На IC уже стоят IC-1, IC-2; следующий номер — 3. У СЗоВ — SZOV-16 и SZOV-17.
    INSERT INTO task_projects (id, code, next_number) VALUES
        (6, 'IC', 3), (4, 'ITH', 9), (7, 'SZOV', 18), (1, 'HR', 7);
    INSERT INTO tasks (id, status, created_at, project_id, project_number, section_id) VALUES
        -- уже на IC — не трогаем
        (100, 'in_progress', '2026-11-27 09:00', 6, 1, NULL),
        (101, 'assigned',    '2026-11-28 09:00', 6, 2, NULL),
        -- без доски: открытая, принятая и сданная (номер 12 заведён раньше номера 10)
        (10,  'assigned',    '2026-03-02 09:00', NULL, NULL, NULL),
        (11,  'accepted',    '2026-04-01 09:00', NULL, NULL, NULL),
        (12,  'completed',   '2026-02-01 09:00', NULL, NULL, NULL),
        -- с доски отдела, с разделом той доски
        (20,  'in_progress', '2026-10-01 09:00', 7, 16, 55),
        (21,  'accepted',    '2026-10-02 09:00', 1, 5, NULL),
        -- заявка IT Helpdesk — остаётся
        (30,  'assigned',    '2026-11-20 09:00', 4, 8, NULL),
        -- чужая задача без доски — не наша
        (40,  'assigned',    '2026-05-01 09:00', NULL, NULL, NULL),
        -- соисполнитель не из разработчиков — задача всё равно наша
        (41,  'assigned',    '2026-05-02 09:00', 7, 17, NULL),
        -- заведена после «данного момента»
        (121, 'assigned',    '2026-12-01 20:00', NULL, NULL, NULL);
    INSERT INTO task_assignees (task_id, user_id) VALUES
        (100, 2), (101, 448), (10, 2), (11, 448), (12, 2), (12, 448), (20, 2), (21, 448),
        (30, 2), (40, 77), (41, 77), (41, 448), (121, 2);
'''

CLASS_ATTRS = ['_TASK_KEY_MATCH_SQL']
METHODS = ['_move_tasks_to_board_tx']


def _build_database_class():
    module = source_cache.parse(DATABASE_SOURCE)
    database_class = next(node for node in module.body
                          if isinstance(node, ast.ClassDef) and node.name == 'Database')
    parts = {}
    for node in database_class.body:
        if isinstance(node, ast.FunctionDef) and node.name in METHODS:
            parts[node.name] = textwrap.dedent(ast.get_source_segment(DATABASE_SOURCE, node))
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in CLASS_ATTRS:
                    parts[target.id] = textwrap.dedent(ast.get_source_segment(DATABASE_SOURCE, node))
    missing = set(METHODS + CLASS_ATTRS) - set(parts)
    assert not missing, f'в Database нет: {sorted(missing)}'
    body = ''.join(textwrap.indent(parts[name], '    ') + '\n' for name in CLASS_ATTRS + METHODS)
    namespace = {'task_projects': task_projects}
    exec('class FakeDatabase:\n' + body, namespace)
    return namespace['FakeDatabase']


FakeDatabase = _build_database_class()


@contextlib.contextmanager
def _connection(schema):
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
def db():
    name = 'tasks_dev_board_' + uuid.uuid4().hex[:10]
    with _connection('public') as base:
        base.execute('CREATE SCHEMA ' + name)
    try:
        with _connection(name) as cursor:
            cursor.execute(BASE_DDL)
            database = FakeDatabase()
            database.cursor = cursor
            yield database
    finally:
        with _connection('public') as base:
            base.execute('DROP SCHEMA %s CASCADE' % name)


def _move(db, board='IC', keep=(task_projects.HELPDESK_PROJECT_CODE,)):
    return db._move_tasks_to_board_tx(db.cursor, board, PEOPLE, LAST, keep)


def _keys(db):
    db.cursor.execute("""
        SELECT t.id, p.code || '-' || t.project_number
          FROM tasks t LEFT JOIN task_projects p ON p.id = t.project_id
         ORDER BY t.id
    """)
    return dict(db.cursor.fetchall())


def _by_key(db, key):
    """Задачи по ключу — тем же условием, что у ссылки ?task=SZOV-16."""
    code, number = task_projects.parse_task_key(key)
    db.cursor.execute(f'SELECT t.id FROM tasks t WHERE {db._TASK_KEY_MATCH_SQL} ORDER BY t.id',
                      (code, number, code, number))
    return [row[0] for row in db.cursor.fetchall()]


@needs_postgres
def test_tasks_of_the_developers_get_ic_numbers_in_creation_order(db):
    moved = _move(db)
    # Порядок — дата создания: №12 заведён раньше №10, хотя номер у него больше.
    assert moved == [
        (12, None, 'IC-3'),
        (10, None, 'IC-4'),
        (11, None, 'IC-5'),
        (41, 'SZOV-17', 'IC-6'),
        (20, 'SZOV-16', 'IC-7'),
        (21, 'HR-5', 'IC-8'),
    ]
    keys = _keys(db)
    assert keys[100] == 'IC-1' and keys[101] == 'IC-2'      # уже стоявшие — как были
    assert keys[30] == 'ITH-8'                              # заявка IT Helpdesk осталась
    assert keys[40] is None                                 # чужая задача не тронута
    assert keys[121] is None                                # заведена после «данного момента»
    db.cursor.execute("SELECT next_number FROM task_projects WHERE code = 'IC'")
    assert db.cursor.fetchone()[0] == 9
    # Номера других досок не сдвигаются: перенос их не тратит и не возвращает.
    db.cursor.execute("SELECT code, next_number FROM task_projects WHERE code <> 'IC' ORDER BY code")
    assert db.cursor.fetchall() == [('HR', 7), ('ITH', 9), ('SZOV', 18)]


@needs_postgres
def test_old_board_keys_keep_opening_the_moved_tasks(db):
    _move(db)
    assert _by_key(db, 'SZOV-16') == [20]
    assert _by_key(db, 'IC-7') == [20]
    assert _by_key(db, 'hr-5') == [21]
    db.cursor.execute('SELECT code, number, task_id, project_id FROM task_key_aliases ORDER BY code, number')
    assert db.cursor.fetchall() == [('HR', 5, 21, HR), ('SZOV', 16, 20, SZOV), ('SZOV', 17, 41, SZOV)]


@needs_postgres
def test_section_of_the_old_board_is_dropped_and_edit_time_is_kept(db):
    _move(db)
    db.cursor.execute('SELECT section_id, updated_at::text, status FROM tasks WHERE id = 20')
    assert db.cursor.fetchone() == (None, '2026-11-01 10:00:00', 'in_progress')
    db.cursor.execute("SELECT count(*) FROM tasks WHERE updated_at <> '2026-11-01 10:00'")
    assert db.cursor.fetchone()[0] == 0


@needs_postgres
def test_second_run_changes_nothing(db):
    first = _keys(db), _move(db), _keys(db)
    assert _move(db) == []
    assert _keys(db) == first[2]
    db.cursor.execute("SELECT next_number FROM task_projects WHERE code = 'IC'")
    assert db.cursor.fetchone()[0] == 9


@needs_postgres
def test_without_the_board_nothing_moves(db):
    before = _keys(db)
    assert _move(db, board='NOPE') == []
    assert _keys(db) == before


LATE = (541, 542, 543, 544)


def _late_move(db):
    return db._move_tasks_to_board_tx(db.cursor, 'IC', PEOPLE, max(LATE),
                                      (task_projects.HELPDESK_PROJECT_CODE,), only_task_ids=LATE)


@needs_postgres
def test_late_move_takes_only_the_listed_tasks_that_are_still_ours(db):
    """09.12.2026: четыре задачи разработчикам «Без проекта» от постановщика без доски.
    Переносятся только перечисленные номера — и только пока задача у разработчиков и не на IC."""
    db.cursor.execute("""
        -- Постановщик уже успел перенести №543 сам: он IC-3, следующий номер IC — 4.
        UPDATE task_projects SET next_number = 4 WHERE code = 'IC';
        INSERT INTO tasks (id, status, created_at, project_id, project_number, section_id) VALUES
            (542, 'assigned',    '2026-12-08 16:31', NULL, NULL, NULL),
            (541, 'in_progress', '2026-12-08 16:26', NULL, NULL, NULL),
            (543, 'assigned',    '2026-12-08 16:46', 6, 3, NULL),
            (544, 'assigned',    '2026-12-08 17:01', NULL, NULL, NULL),
            (545, 'assigned',    '2026-12-08 18:25', NULL, NULL, NULL);
        INSERT INTO task_assignees (task_id, user_id) VALUES
            (541, 2), (541, 448), (542, 2), (542, 448), (543, 2), (543, 448),
            -- №544 за это время отдали другому — уже не наша
            (544, 77),
            -- №545 наша и без доски, но её в списке нет
            (545, 448);
    """)
    before = _keys(db)
    moved = _late_move(db)
    # Порядок — дата создания: №541 заведена раньше №542.
    assert moved == [(541, None, 'IC-4'), (542, None, 'IC-5')]
    keys = _keys(db)
    assert keys[543] == 'IC-3'                        # уже на IC — как был
    assert keys[544] is None and keys[545] is None    # не наша и не из списка
    # Задачи переноса 01.12, которые подходят под прежнее правило, этот перенос не берёт.
    assert {task_id: keys[task_id] for task_id in (10, 11, 12, 20, 21, 41)} == \
        {task_id: before[task_id] for task_id in (10, 11, 12, 20, 21, 41)}
    db.cursor.execute("SELECT next_number FROM task_projects WHERE code = 'IC'")
    assert db.cursor.fetchone()[0] == 6
    db.cursor.execute("SELECT status, updated_at::text FROM tasks WHERE id = 541")
    assert db.cursor.fetchone() == ('in_progress', '2026-11-01 10:00:00')
    # Второй старт ничего не меняет.
    assert _late_move(db) == []
    assert _keys(db) == keys


def test_late_move_settings_are_the_owners_decisions():
    assert task_projects.DEV_BOARD_LATE_MOVE_TASK_IDS == (541, 542, 543, 544)
    assert task_projects.DEV_BOARD_LATE_MOVE_JOB_KEY != task_projects.DEV_BOARD_MOVE_JOB_KEY
    assert SCHEMA_SOURCE.count(task_projects.DEV_BOARD_LATE_MOVE_JOB_KEY) == 0
    assert SCHEMA_SOURCE.count('task_projects.DEV_BOARD_LATE_MOVE_JOB_KEY') == 1
    call = SCHEMA_SOURCE.index('only_task_ids=task_projects.DEV_BOARD_LATE_MOVE_TASK_IDS')
    assert SCHEMA_SOURCE.rfind('SAVEPOINT sp_tasks_dev_board_late_move', 0, call) != -1
    assert SCHEMA_SOURCE.find('ROLLBACK TO SAVEPOINT sp_tasks_dev_board_late_move', call) != -1
    # Второй перенос идёт после первого: на чистой базе номера первого — раньше.
    assert SCHEMA_SOURCE.index('sp_tasks_dev_board_move') < SCHEMA_SOURCE.index('sp_tasks_dev_board_late_move')


def test_job_settings_are_the_owners_decisions():
    assert task_projects.DEV_BOARD_CODE == 'IC'
    assert task_projects.DEV_BOARD_MOVE_PEOPLE_IDS == (2, 448)
    assert task_projects.DEV_BOARD_MOVE_KEEP_CODES == (task_projects.HELPDESK_PROJECT_CODE,)
    assert task_projects.DEV_BOARD_MOVE_LAST_TASK_ID == 506
    # Перенос идёт при старте один раз, под своим SAVEPOINT — сбой не роняет миграцию.
    assert SCHEMA_SOURCE.count(task_projects.DEV_BOARD_MOVE_JOB_KEY) == 0
    assert SCHEMA_SOURCE.count('task_projects.DEV_BOARD_MOVE_JOB_KEY') == 1
    call = SCHEMA_SOURCE.index('self._move_tasks_to_board_tx(')
    assert SCHEMA_SOURCE.rfind('SAVEPOINT sp_tasks_dev_board_move', 0, call) != -1
    assert SCHEMA_SOURCE.find('ROLLBACK TO SAVEPOINT sp_tasks_dev_board_move', call) != -1
