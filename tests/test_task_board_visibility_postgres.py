# -*- coding: utf-8 -*-
"""Необязательная проверка настоящим SQL: TASK_PROJECTS_TEST_PORT — порт локального Postgres.

«Задачи», 01.12.2026 — кто видит задачи досок (владелец):
  * «по умолчанию стоит общая доска (Все доски)» — и в ней человек видит не всё:
  * «если человек не является исполнителем доски, он не должен видеть задачи,
    которые его не касаются, в общей доске и в общих проектах, кроме суперадминов»;
  * «руководитель отдела должна видеть все задачи по своему проекту… а уже
    сотрудники ниже видят не все».
Здесь — смысл правила целиком на живом курсоре: охват списка, чтение карточки по
ссылке, право действовать, выбор доски сотрудника у админа и счётчики переключателя.
Настоящие методы Database (вытащены AST'ом, как в соседних *_postgres тестах), только
127.0.0.1, своя схема со случайным именем, в конце она удаляется.

    TASK_PROJECTS_TEST_PORT=55433 PGPASSWORD=... python -m pytest tests/test_task_board_visibility_postgres.py

Люди выдуманы.
"""
import ast
import contextlib
import os
import textwrap
import uuid
from collections import defaultdict
from typing import List, Optional

import pytest

import task_projects
from tests import source_cache

PORT = os.environ.get('TASK_PROJECTS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (TASK_PROJECTS_TEST_PORT)')

DATABASE_SOURCE = source_cache.database_flat_path().read_text(encoding='utf-8-sig')

SZOV_DEPT, HR_DEPT = 300, 100
SZOV, HR = 10, 20
# SUPER — суперадмин; SZOV_HEAD — админ, глава СЗоВ (в «Задачах» идёт под admin поимённо,
# TASKS_FULL_ACCESS_USER_IDS); ADMIN — админ без отдела, исполнитель доски HR; SZOV_EXEC / SZOV_PART — СВ СЗоВ,
# исполнитель и участник доски СЗоВ; HR_HEAD — глава HR (в «Задачах» под 'sv'), в
# составе доски HR его нет; HR_EXEC — кадровик, исполнитель HR; TRAINER — ни на одной доске.
SUPER, SZOV_HEAD, ADMIN, SZOV_EXEC, SZOV_PART, HR_HEAD, HR_EXEC, TRAINER = 1, 2, 3, 4, 5, 6, 7, 8

BASE_DDL = f'''
    CREATE TABLE departments (id integer PRIMARY KEY, code text NOT NULL, name text NOT NULL,
                              head_user_id integer, is_active boolean NOT NULL DEFAULT TRUE);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text NOT NULL,
                        department_id integer, supervisor_id integer, status text,
                        avatar_bucket text, avatar_blob_path text);
    CREATE TABLE tasks (id integer PRIMARY KEY, created_by integer, assigned_to integer NOT NULL,
                        requested_by_id integer, project_id integer, project_number integer,
                        section_id integer);
    CREATE TABLE task_assignees (task_id integer NOT NULL, user_id integer NOT NULL,
                                 position integer NOT NULL DEFAULT 0);
    CREATE TABLE task_projects (id integer PRIMARY KEY, code text NOT NULL, name text NOT NULL,
                                department_id integer, is_archived boolean NOT NULL DEFAULT FALSE);
    CREATE TABLE task_project_members (project_id integer NOT NULL, user_id integer NOT NULL,
                                       access_level text NOT NULL DEFAULT 'member', added_by integer,
                                       is_executor boolean NOT NULL DEFAULT FALSE,
                                       PRIMARY KEY (project_id, user_id));
    CREATE TABLE task_project_sections (id integer PRIMARY KEY, project_id integer NOT NULL,
                                        name text NOT NULL, position integer NOT NULL DEFAULT 0);
    CREATE TABLE task_watchers (task_id integer NOT NULL, user_id integer NOT NULL,
                                PRIMARY KEY (task_id, user_id));
    CREATE TABLE task_project_join_requests (id serial PRIMARY KEY, project_id integer NOT NULL,
                                             user_id integer NOT NULL, status text NOT NULL DEFAULT 'pending',
                                             created_at timestamp NOT NULL DEFAULT now(),
                                             decided_at timestamp, decided_by integer,
                                             requester_seen_at timestamp);
    INSERT INTO departments (id, code, name, head_user_id) VALUES
        ({SZOV_DEPT}, 'szov', 'СЗоВ', {SZOV_HEAD}), ({HR_DEPT}, 'hr', 'HR', {HR_HEAD});
    INSERT INTO users (id, name, role, department_id, status) VALUES
        ({SUPER}, 'А Суперадмин', 'super_admin', NULL, 'working'),
        ({SZOV_HEAD}, 'Б Глава СЗоВ', 'admin', {SZOV_DEPT}, 'working'),
        ({ADMIN}, 'В Админ', 'admin', NULL, 'working'),
        ({SZOV_EXEC}, 'Г Исполнитель СЗоВ', 'sv', {SZOV_DEPT}, 'working'),
        ({SZOV_PART}, 'Д Участник СЗоВ', 'sv', {SZOV_DEPT}, 'working'),
        ({HR_HEAD}, 'Е Глава HR', 'admin', {HR_DEPT}, 'working'),
        ({HR_EXEC}, 'Ж Кадровик', 'hr_manager', {HR_DEPT}, 'working'),
        ({TRAINER}, 'З Тренер', 'trainer', NULL, 'working');
    INSERT INTO task_projects (id, code, name, department_id) VALUES
        ({SZOV}, 'SZOV', 'СЗоВ', {SZOV_DEPT}), ({HR}, 'HR', 'HR отдел', {HR_DEPT});
    INSERT INTO task_project_members (project_id, user_id, access_level, is_executor) VALUES
        ({SZOV}, {SZOV_EXEC}, 'member', TRUE), ({SZOV}, {SZOV_PART}, 'member', FALSE),
        ({HR}, {HR_EXEC}, 'member', TRUE), ({HR}, {ADMIN}, 'member', TRUE);
    -- 601: СЗоВ, суперадмин поручил исполнителю; 602: СЗоВ, участник поставил исполнителю;
    -- 603: HR, кадровик себе; 604: без проекта, суперадмин тренеру;
    -- 605: СЗоВ, исполнитель себе, тренер — наблюдатель; 606: СЗоВ, суперадмин себе.
    INSERT INTO tasks (id, created_by, assigned_to, project_id, project_number) VALUES
        (601, {SUPER}, {SZOV_EXEC}, {SZOV}, 1), (602, {SZOV_PART}, {SZOV_EXEC}, {SZOV}, 2),
        (603, {HR_EXEC}, {HR_EXEC}, {HR}, 1), (604, {SUPER}, {TRAINER}, NULL, NULL),
        (605, {SZOV_EXEC}, {SZOV_EXEC}, {SZOV}, 3), (606, {SUPER}, {SUPER}, {SZOV}, 4);
    INSERT INTO task_assignees (task_id, user_id) VALUES
        (601, {SZOV_EXEC}), (602, {SZOV_EXEC}), (603, {HR_EXEC}), (604, {TRAINER}),
        (605, {SZOV_EXEC}), (606, {SUPER});
    INSERT INTO task_watchers (task_id, user_id) VALUES (605, {TRAINER});
'''

ALL_TASKS = [601, 602, 603, 604, 605, 606]

NAMES = [
    '_TASK_ASSIGNEE_EXISTS_SQL', '_TASK_COLLEAGUE_SV_SQL', '_TASK_PROJECT_MEMBER_SQL', '_TASK_WATCHER_SQL',
    '_normalize_task_department_filter', '_task_department_condition',
    '_normalize_task_project_filter', '_normalize_task_section_filter', '_task_scope_filters',
    '_task_observable_tx', '_task_assignee_tuples', '_task_visible_for_requester', '_task_actor_tx',
    '_task_projects_admin', '_task_dt_to_iso', 'get_task_projects', 'get_task_board_people',
]
MODULE_NAMES = {
    'normalize_role_value', 'role_has_min', 'ROLE_ALIASES', 'ROLE_HIERARCHY', '_UNSET',
    'BACK_OFFICE_EMPLOYEE_ROLES', 'TASK_EMPLOYEE_DEPARTMENT_CODES', 'TASK_EMPLOYEE_ROLES',
    'TASK_EMPLOYEE_USER_GRANTS', 'TASK_PERSONAL_SCOPE_ROLES', 'TASK_RECIPIENT_ROLES',
    '_TASK_RECIPIENT_ROLES_SQL', '_TASK_EMPLOYEE_SQL', '_TASK_SECTION_PEOPLE_SQL',
    'TASK_MANAGER_PRIVATE_DEPARTMENT_CODES', '_TASK_MANAGER_PRIVATE_SQL', '_TASK_PROJECT_LEAD_SQL',
}

STUBS = '''
def _get_cursor(self):
    return contextlib.nullcontext(self.cursor)
'''


def _build_database_class():
    module = source_cache.parse(DATABASE_SOURCE)
    namespace = {'Optional': Optional, 'List': List, 'task_projects': task_projects,
                 'defaultdict': defaultdict, 'contextlib': contextlib}
    for node in module.body:
        names = ([node.name] if isinstance(node, ast.FunctionDef)
                 else [t.id for t in getattr(node, 'targets', []) if isinstance(t, ast.Name)])
        if set(names) & MODULE_NAMES:
            exec(ast.get_source_segment(DATABASE_SOURCE, node), namespace)
    missing_module = MODULE_NAMES - set(namespace)
    assert not missing_module, f'в модуле нет: {sorted(missing_module)}'
    database_class = next(node for node in module.body
                          if isinstance(node, ast.ClassDef) and node.name == 'Database')
    lines = DATABASE_SOURCE.splitlines(keepends=True)
    body = {}
    for node in database_class.body:
        if isinstance(node, ast.FunctionDef) and node.name in NAMES:
            first = min([node.lineno] + [item.lineno for item in node.decorator_list])
            body[node.name] = textwrap.dedent(''.join(lines[first - 1:node.end_lineno]))
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in NAMES:
                    body[target.id] = textwrap.dedent(ast.get_source_segment(DATABASE_SOURCE, node))
    missing = set(NAMES) - set(body)
    assert not missing, f'в Database нет: {sorted(missing)}'
    exec('class FakeDatabase:\n' + ''.join(textwrap.indent(body[name], '    ') + '\n' for name in NAMES)
         + textwrap.indent(STUBS, '    '), namespace)
    return namespace['FakeDatabase']


FakeDatabase = _build_database_class()


def _connect(schema):
    import psycopg2
    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres', connect_timeout=3)
    cur = conn.cursor()
    cur.execute("SET statement_timeout TO '10s'")
    cur.execute('SET search_path TO ' + schema)
    return conn, cur


@pytest.fixture
def cur():
    name = 'task_board_visibility_' + uuid.uuid4().hex[:10]
    conn, base = _connect('public')
    base.execute('CREATE SCHEMA ' + name)
    conn.commit()
    conn.close()
    conn, cursor = _connect(name)
    try:
        cursor.execute(BASE_DDL)
        yield cursor
    finally:
        conn.rollback()
        conn.close()
        conn, base = _connect('public')
        base.execute('DROP SCHEMA %s CASCADE' % name)
        conn.commit()
        conn.close()


@pytest.fixture
def db(cur):
    database = FakeDatabase()
    database.cursor = cur
    return database


def _visible(db, cur, viewer, role, **filters):
    conditions, params, _person_board, _rest = db._task_scope_filters(viewer, role, **filters)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ''
    cur.execute(f'SELECT t.id FROM tasks t {where} ORDER BY t.id', tuple(params))
    return [row[0] for row in cur.fetchall()]


def _task(cur, task_id):
    cur.execute('SELECT created_by, requested_by_id FROM tasks WHERE id = %s', (task_id,))
    created_by, requested_by = cur.fetchone()
    cur.execute('SELECT user_id FROM task_assignees WHERE task_id = %s', (task_id,))
    return created_by, [row[0] for row in cur.fetchall()], requested_by


# Кто что видит в «Все доски» + «Все проекты» (охват без фильтров) — роль та, под
# которой человек идёт в раздел: глава HR — под 'sv', глава СЗоВ — под admin поимённо.
EXPECTED = {
    (SUPER, 'super_admin'): ALL_TASKS,
    (SZOV_HEAD, 'admin'): [601, 602, 605, 606],       # вся доска СЗоВ — она её руководитель
    (ADMIN, 'admin'): [603],                   # исполнитель HR; СЗоВ и 604 — не её
    (SZOV_EXEC, 'sv'): [601, 602, 605, 606],    # исполнитель СЗоВ — вся доска
    (SZOV_PART, 'sv'): [602],                   # участник — только своя
    (HR_HEAD, 'sv'): [603],                     # руководитель HR вне состава — вся доска HR
    (HR_EXEC, 'hr_manager'): [603],
    (TRAINER, 'trainer'): [604, 605],           # своя и та, где он наблюдатель
}


def test_general_board_shows_each_person_only_what_concerns_him(db, cur):
    for (viewer, role), expected in EXPECTED.items():
        assert _visible(db, cur, viewer, role) == expected, (viewer, role)


def test_project_filter_does_not_widen_the_scope(db, cur):
    """«…и в общих проектах»: выбранная доска сужает охват, но не расширяет его."""
    assert _visible(db, cur, SZOV_PART, 'sv', project_id=str(SZOV)) == [602]
    assert _visible(db, cur, ADMIN, 'admin', project_id=str(SZOV)) == []
    assert _visible(db, cur, SZOV_HEAD, 'admin', project_id=str(HR)) == []
    assert _visible(db, cur, SZOV_HEAD, 'admin', project_id='none') == []
    assert _visible(db, cur, SUPER, 'super_admin', project_id='none') == [604]


def test_card_by_link_follows_the_list(db, cur):
    """Чего нет в списке, то не читается по ссылке (отчёты, уточнения, файлы) — и наоборот."""
    for (viewer, role), expected in EXPECTED.items():
        for task_id in ALL_TASKS:
            created_by, assignees, requested_by = _task(cur, task_id)
            readable = (db._task_visible_for_requester(role, viewer, created_by, assignees, requested_by)
                        or db._task_observable_tx(cur, role, viewer, task_id, created_by))
            assert readable is (task_id in expected), (viewer, role, task_id)


def test_admin_acts_in_what_he_sees_others_only_look(db, cur):
    def acts(viewer, role, task_id):
        created_by, assignees, requested_by = _task(cur, task_id)
        return db._task_actor_tx(cur, role, viewer, task_id, created_by, assignees, requested_by)

    # Глава СЗоВ принимает и возвращает задачи своей доски, как с 01.10.2026, — но не чужой.
    assert acts(SZOV_HEAD, 'admin', 601) is True
    assert acts(SZOV_HEAD, 'admin', 603) is False
    assert acts(ADMIN, 'admin', 603) is True
    assert acts(ADMIN, 'admin', 601) is False
    # Исполнитель и руководитель доски, наблюдатель — чужую задачу только смотрят.
    assert acts(SZOV_EXEC, 'sv', 606) is False
    assert acts(HR_HEAD, 'sv', 603) is False
    assert acts(TRAINER, 'trainer', 605) is False
    # Участник задачи и суперадмин — как раньше.
    assert acts(SZOV_EXEC, 'sv', 601) is True
    assert acts(SZOV_PART, 'sv', 602) is True
    assert all(acts(SUPER, 'super_admin', task_id) for task_id in ALL_TASKS)


def test_admin_picks_only_people_whose_tasks_he_sees(db, cur):
    """Выбор доски сотрудника у админа — только те, чьи задачи ему видны."""
    def people(viewer, role):
        return [person['id'] for person in db.get_task_board_people(viewer, role)]

    assert people(SUPER, 'super_admin') == [SUPER, SZOV_EXEC, SZOV_PART, HR_EXEC, TRAINER]
    # Глава СЗоВ: доска СЗоВ — суперадмин (601, 606), исполнитель и участник СЗоВ.
    assert people(SZOV_HEAD, 'admin') == [SUPER, SZOV_EXEC, SZOV_PART]
    assert people(ADMIN, 'admin') == [HR_EXEC]
    # Счётчик — видимые задачи человека, а не все его задачи.
    counts = {person['id']: person['task_count'] for person in db.get_task_board_people(SZOV_HEAD, 'admin')}
    assert counts == {SUPER: 2, SZOV_EXEC: 3, SZOV_PART: 1}


def test_switcher_counts_and_lead_board(db, cur):
    def boards(viewer, role):
        payload = db.get_task_projects(viewer, role)
        return {project['code']: (project['access'], project['task_count'], project['can_create'])
                for project in payload['projects']}

    # Руководитель доски вне состава: доска в списке, все её задачи видны, ставить — нет.
    assert boards(HR_HEAD, 'sv') == {'HR': ('lead', 1, False)}
    assert boards(SZOV_PART, 'sv') == {'SZOV': ('member', 1, True)}
    assert boards(SZOV_EXEC, 'sv') == {'SZOV': ('member', 4, True)}
    # Админ настраивает все доски, а задач на них видит своё.
    assert boards(SZOV_HEAD, 'admin') == {'SZOV': ('admin', 4, True), 'HR': ('admin', 0, True)}
    assert boards(ADMIN, 'admin') == {'SZOV': ('admin', 0, True), 'HR': ('admin', 1, True)}
    assert db.get_task_projects(SUPER, 'super_admin')['unassigned_count'] == 1
    assert db.get_task_projects(SZOV_HEAD, 'admin')['unassigned_count'] == 0
