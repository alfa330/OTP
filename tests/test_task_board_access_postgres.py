# -*- coding: utf-8 -*-
"""Необязательная проверка настоящим SQL: TASK_PROJECTS_TEST_PORT — порт локального Postgres.

Доступ к доскам «Задач» (владелец 01.12.2026):
  * «руководителям каждого отдела выдавать доступы своим сотрудникам, либо
    сотрудникам других отделов» — руководитель доски (глава её отдела) ведёт её
    состав, но не настройки; на доску ставят только тех, кому открыт раздел;
  * «сотруднику отправлять запрос… стать участником доски, запрос попадает
    руководителю данной доски и уже подтверждается» — заявки, их решение,
    колокол обеих сторон и триггер, который его будит;
  * «вернуть добавление наблюдателей» — наблюдатель не из состава доски видит
    задачу и сверяется с разделом, а не с доской.
Настоящие методы Database (вытащены AST'ом, как в соседних тестах) и источники
колокола на живом курсоре поверх маленьких таблиц. Только 127.0.0.1, своя схема
со случайным именем, в конце она удаляется.

    TASK_PROJECTS_TEST_PORT=55433 PGPASSWORD=... python -m pytest tests/test_task_board_access_postgres.py

Люди выдуманы.
"""
import ast
import contextlib
import json
import os
import re
import select
import textwrap
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from typing import List, Optional

import pytest

import task_projects
from notifications import sources
from tests import source_cache

PORT = os.environ.get('TASK_PROJECTS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (TASK_PROJECTS_TEST_PORT)')

DATABASE_SOURCE = source_cache.database_flat_path().read_text(encoding='utf-8-sig')

# Отделы: HR (глава — HR_HEAD), бухгалтерия (глава уволен), СЗоВ (неактивный),
# IT (без главы).
HR_DEPT, ACC_DEPT, SZOV_DEPT, IT_DEPT = 100, 200, 300, 400
# Доски: HR (отдел HR), ACC (глава уволен — без руководителя), OLD (архив, HR),
# FREE (без отдела), SZOV (неактивный отдел).
HR, ACC, OLD, FREE, SZOV = 10, 20, 30, 40, 50
(HR_HEAD, HR_MANAGER, SV, TRAINER, LINE_OPERATOR, ADMIN, SUPER, ACC_HEAD_FIRED,
 IT_OPERATOR, SZOV_HEAD, SV2) = 1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12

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
                                department_id integer, is_archived boolean NOT NULL DEFAULT FALSE,
                                updated_at timestamp);
    CREATE TABLE task_project_members (project_id integer NOT NULL, user_id integer NOT NULL,
                                       access_level text NOT NULL DEFAULT 'member', added_by integer,
                                       is_executor boolean NOT NULL DEFAULT FALSE,
                                       PRIMARY KEY (project_id, user_id));
    CREATE TABLE task_project_sections (id integer PRIMARY KEY, project_id integer NOT NULL,
                                        name text NOT NULL, position integer NOT NULL DEFAULT 0);
    CREATE TABLE task_watchers (task_id integer NOT NULL, user_id integer NOT NULL,
                                PRIMARY KEY (task_id, user_id));
    -- Как в db/schema.py: одна живая заявка человека на доску.
    CREATE TABLE task_project_join_requests (
        id serial PRIMARY KEY,
        project_id integer NOT NULL,
        user_id integer NOT NULL,
        status varchar(16) NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'approved', 'declined', 'cancelled')),
        created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'),
        decided_at timestamp,
        decided_by integer,
        requester_seen_at timestamp
    );
    CREATE UNIQUE INDEX uq_task_project_join_pending
        ON task_project_join_requests(project_id, user_id) WHERE status = 'pending';
    INSERT INTO departments (id, code, name, head_user_id, is_active) VALUES
        ({HR_DEPT}, 'hr', 'HR', {HR_HEAD}, TRUE),
        ({ACC_DEPT}, 'accounting', 'Бухгалтерия', {ACC_HEAD_FIRED}, TRUE),
        ({SZOV_DEPT}, 'szov', 'СЗоВ', {SZOV_HEAD}, FALSE),
        ({IT_DEPT}, 'it', 'IT', NULL, TRUE);
    INSERT INTO users (id, name, role, department_id, status) VALUES
        ({HR_HEAD}, 'А Глава HR', 'admin', {HR_DEPT}, 'working'),
        ({HR_MANAGER}, 'Б Кадровик', 'hr_manager', {HR_DEPT}, 'working'),
        ({SV}, 'В Супервайзер', 'sv', {SZOV_DEPT}, 'working'),
        ({TRAINER}, 'Г Тренер', 'trainer', {SZOV_DEPT}, 'working'),
        ({LINE_OPERATOR}, 'Д Оператор', 'operator', {SZOV_DEPT}, 'working'),
        ({ADMIN}, 'Е Админ', 'admin', NULL, 'working'),
        ({SUPER}, 'Ж Суперадмин', 'super_admin', NULL, 'working'),
        ({ACC_HEAD_FIRED}, 'З Бывший главбух', 'accounting_manager', {ACC_DEPT}, 'fired'),
        ({IT_OPERATOR}, 'И Специалист IT', 'operator', {IT_DEPT}, 'working'),
        ({SZOV_HEAD}, 'К Глава СЗоВ', 'sv', {SZOV_DEPT}, 'working'),
        ({SV2}, 'Л Супервайзер', 'sv', {SZOV_DEPT}, 'working');
    INSERT INTO task_projects (id, code, name, department_id, is_archived) VALUES
        ({HR}, 'HR', 'HR отдел', {HR_DEPT}, FALSE),
        ({ACC}, 'ACC', 'Бухгалтерия', {ACC_DEPT}, FALSE),
        ({OLD}, 'OLD', 'Старая доска', {HR_DEPT}, TRUE),
        ({FREE}, 'FREE', 'Без отдела', NULL, FALSE),
        ({SZOV}, 'SZOV', 'СЗоВ', {SZOV_DEPT}, FALSE);
    -- На доске HR кадровик — исполнитель; глава HR в составе не числится.
    INSERT INTO task_project_members (project_id, user_id, access_level, is_executor) VALUES
        ({HR}, {HR_MANAGER}, 'member', TRUE);
    -- 501: задача доски HR кадровику от админа; 502: задача без проекта СВ себе.
    INSERT INTO tasks (id, created_by, assigned_to, project_id, project_number) VALUES
        (501, {ADMIN}, {HR_MANAGER}, {HR}, 1), (502, {SV}, {SV}, NULL, NULL);
    INSERT INTO task_assignees (task_id, user_id) VALUES (501, {HR_MANAGER}), (502, {SV});
'''

NAMES = [
    '_TASK_ASSIGNEE_EXISTS_SQL', '_TASK_COLLEAGUE_SV_SQL', '_TASK_PROJECT_MEMBER_SQL', '_TASK_WATCHER_SQL',
    '_normalize_task_department_filter', '_task_department_condition',
    '_normalize_task_project_filter', '_normalize_task_section_filter', '_task_scope_filters',
    '_task_observable_tx', '_task_projects_admin', '_task_dt_to_iso', 'get_task_projects',
    '_task_section_people_ids_tx', '_require_task_watchers_tx', '_replace_task_project_members_tx',
    'update_task_project', 'request_task_project_join', 'cancel_task_project_join',
    'decide_task_project_join',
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

def _normalize_task_project_department_tx(self, cursor, department_id):
    return int(department_id) if department_id else None

def _replace_task_project_sections_tx(self, cursor, project_id, sections):
    return []

def _rename_task_project_code_tx(self, cursor, project_id, old_code, new_code):
    return None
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
def schema():
    name = 'task_board_access_' + uuid.uuid4().hex[:10]
    conn, cur = _connect('public')
    cur.execute('CREATE SCHEMA ' + name)
    conn.commit()
    conn.close()
    try:
        yield name
    finally:
        conn, cur = _connect('public')
        cur.execute('DROP SCHEMA %s CASCADE' % name)
        conn.commit()
        conn.close()


@pytest.fixture
def cur(schema):
    conn, cursor = _connect(schema)
    try:
        cursor.execute(BASE_DDL)
        yield cursor
        conn.commit()
    finally:
        conn.rollback()
        conn.close()


@pytest.fixture
def db(cur):
    database = FakeDatabase()
    database.cursor = cur
    return database


def _lead(cur, project_id):
    cur.execute(f'SELECT {task_projects.PROJECT_LEAD_SQL} FROM task_projects p WHERE p.id = %s', (project_id,))
    return cur.fetchone()[0]


def _members(cur, project_id):
    cur.execute('SELECT user_id, access_level, is_executor, added_by FROM task_project_members'
                ' WHERE project_id = %s ORDER BY user_id', (project_id,))
    return [tuple(row) for row in cur.fetchall()]


def _request(cur, request_id):
    cur.execute('SELECT status, decided_by, requester_seen_at IS NOT NULL FROM task_project_join_requests'
                ' WHERE id = %s', (request_id,))
    return tuple(cur.fetchone())


# ── Руководитель доски ────────────────────────────────────────────────────────

def test_board_lead_is_the_head_of_an_active_department_who_still_works(cur):
    assert _lead(cur, HR) == HR_HEAD
    assert _lead(cur, OLD) == HR_HEAD          # архив руководителя не меняет
    assert _lead(cur, ACC) is None             # глава уволен — руководителя нет
    assert _lead(cur, SZOV) is None            # отдел неактивен
    assert _lead(cur, FREE) is None            # доска без отдела


# ── Глава отдела ведёт состав своей доски ────────────────────────────────────

def test_head_edits_only_the_roster_of_own_board(db, cur):
    # Глава-админ идёт в раздел под 'sv': права ему даёт руководство доской, а не роль.
    db.update_task_project(HR, HR_HEAD, 'sv', members=[
        {'user_id': HR_MANAGER, 'access_level': 'member', 'is_executor': True},
        # Сотрудник другого отдела — «либо сотрудникам других отделов».
        {'user_id': SV, 'access_level': 'member', 'is_executor': False},
        {'user_id': IT_OPERATOR, 'access_level': 'board', 'is_executor': True},
    ])
    assert _members(cur, HR) == [(HR_MANAGER, 'member', True, None), (SV, 'member', False, HR_HEAD),
                                 (IT_OPERATOR, 'board', True, HR_HEAD)]
    # Настройки доски — только админу, даже вместе с составом.
    for field in ({'name': 'Новое имя'}, {'code': 'HRX'}, {'department_id': IT_DEPT},
                  {'is_archived': True}, {'sections': []}):
        with pytest.raises(PermissionError, match='PROJECT_SETTINGS_ADMIN_ONLY'):
            db.update_task_project(HR, HR_HEAD, 'sv', members=[], **field)
    # Чужая доска и доска без руководителя — не его: состав — «меняет руководитель
    # доски», настройки — по-прежнему «только администраторы».
    for project_id in (ACC, FREE):
        with pytest.raises(PermissionError, match='PROJECT_MEMBERS_FORBIDDEN'):
            db.update_task_project(project_id, HR_HEAD, 'sv', members=[])
        with pytest.raises(PermissionError, match='PROJECT_MANAGE_FORBIDDEN'):
            db.update_task_project(project_id, HR_HEAD, 'sv', name='Чужая')
    # Рядовой и СВ чужого отдела состав не меняют вовсе.
    with pytest.raises(PermissionError, match='PROJECT_MEMBERS_FORBIDDEN'):
        db.update_task_project(HR, SV, 'sv', members=[])
    # Админ раздела — как прежде, всё.
    db.update_task_project(FREE, ADMIN, 'admin', name='Свободная', members=[{'user_id': TRAINER}])
    cur.execute('SELECT name FROM task_projects WHERE id = %s', (FREE,))
    assert cur.fetchone()[0] == 'Свободная'
    with pytest.raises(ValueError, match='PROJECT_NOT_FOUND'):
        db.update_task_project(999, ADMIN, 'admin', members=[])


def test_roster_takes_only_people_with_the_tasks_section(db, cur):
    # Оператор линии раздела «Задачи» не имеет — доска его не откроет (решение владельца).
    with pytest.raises(ValueError, match='MEMBER_NO_TASKS_ACCESS'):
        db.update_task_project(HR, HR_HEAD, 'sv', members=[
            {'user_id': HR_MANAGER}, {'user_id': LINE_OPERATOR},
        ])
    # Уволенный — тоже нет.
    with pytest.raises(ValueError, match='MEMBER_NO_TASKS_ACCESS'):
        db.update_task_project(HR, ADMIN, 'admin', members=[{'user_id': ACC_HEAD_FIRED}])
    # Кто уже на доске без раздела (поставили раньше), правку не запирает.
    cur.execute('INSERT INTO task_project_members (project_id, user_id) VALUES (%s, %s)', (HR, LINE_OPERATOR))
    db.update_task_project(HR, HR_HEAD, 'sv', members=[{'user_id': HR_MANAGER}, {'user_id': LINE_OPERATOR},
                                                       {'user_id': TRAINER}])
    assert [row[0] for row in _members(cur, HR)] == [HR_MANAGER, TRAINER, LINE_OPERATOR]


# ── Заявки на участие ────────────────────────────────────────────────────────

def test_join_request_is_one_live_request_per_board(db, cur):
    first = db.request_task_project_join(HR, SV, 'sv')
    assert first['created'] is True and first['status'] == 'pending'
    again = db.request_task_project_join(HR, SV, 'sv')
    assert again == {**first, 'created': False}
    cur.execute('SELECT count(*) FROM task_project_join_requests WHERE user_id = %s', (SV,))
    assert cur.fetchone()[0] == 1
    # Кто уже в составе, кому заявка не нужна, куда просить нельзя.
    with pytest.raises(ValueError, match='JOIN_ALREADY_MEMBER'):
        db.request_task_project_join(HR, HR_MANAGER, 'hr_manager')
    with pytest.raises(ValueError, match='JOIN_NOT_NEEDED'):
        db.request_task_project_join(HR, ADMIN, 'admin')
    with pytest.raises(ValueError, match='JOIN_LEAD_SELF'):
        db.request_task_project_join(HR, HR_HEAD, 'sv')
    with pytest.raises(ValueError, match='PROJECT_ARCHIVED'):
        db.request_task_project_join(OLD, SV, 'sv')
    with pytest.raises(ValueError, match='PROJECT_NOT_FOUND'):
        db.request_task_project_join(999, SV, 'sv')


def test_requester_can_withdraw_and_ask_again(db, cur):
    first = db.request_task_project_join(HR, SV, 'sv')
    assert db.cancel_task_project_join(HR, SV) == {'id': first['id'], 'status': 'cancelled'}
    with pytest.raises(ValueError, match='JOIN_REQUEST_NOT_FOUND'):
        db.cancel_task_project_join(HR, SV)
    second = db.request_task_project_join(HR, SV, 'sv')
    assert second['created'] is True and second['id'] != first['id']


def test_lead_approves_and_the_person_becomes_a_participant(db, cur):
    request = db.request_task_project_join(HR, SV, 'sv')
    # СВ чужого отдела и рядовой — не решают; глава — решает.
    with pytest.raises(PermissionError, match='JOIN_REQUEST_FORBIDDEN'):
        db.decide_task_project_join(request['id'], SV2, 'sv', 'approve')
    with pytest.raises(ValueError, match='INVALID_JOIN_DECISION'):
        db.decide_task_project_join(request['id'], HR_HEAD, 'sv', 'maybe')
    result = db.decide_task_project_join(request['id'], HR_HEAD, 'sv', 'approve')
    assert result == {'id': request['id'], 'status': 'approved', 'project_id': HR, 'user_id': SV}
    # Участник (не исполнитель); кто пустил — записано.
    assert (SV, 'member', False, HR_HEAD) in _members(cur, HR)
    assert _request(cur, request['id']) == ('approved', HR_HEAD, False)
    # Второе решение по той же заявке не проходит.
    with pytest.raises(ValueError, match='JOIN_REQUEST_DECIDED'):
        db.decide_task_project_join(request['id'], HR_HEAD, 'sv', 'decline')

    def visible(viewer, role):
        conditions, params, _board, _rest = db._task_scope_filters(viewer, role)
        cur.execute(f"SELECT t.id FROM tasks t WHERE {' AND '.join(conditions)} ORDER BY t.id", tuple(params))
        return [row[0] for row in cur.fetchall()]

    # С 01.12.2026 участник видит на доске только свои задачи: чужая 501 ему не видна
    # (владелец: «если человек не является исполнителем доски, он не должен видеть
    # задачи, которые его не касаются»). Сделали исполнителем — видит всю доску.
    assert visible(SV, 'sv') == [502]
    cur.execute('UPDATE task_project_members SET is_executor = TRUE WHERE project_id = %s AND user_id = %s',
                (HR, SV))
    assert visible(SV, 'sv') == [501, 502]
    # Руководитель доски HR — глава HR — видит её задачи, хотя в составе его нет.
    assert visible(HR_HEAD, 'sv') == [501]


def test_decline_leaves_the_roster_and_admins_decide_boards_without_a_lead(db, cur):
    declined = db.request_task_project_join(HR, TRAINER, 'trainer')
    db.decide_task_project_join(declined['id'], HR_HEAD, 'sv', 'decline')
    assert TRAINER not in [row[0] for row in _members(cur, HR)]
    assert _request(cur, declined['id']) == ('declined', HR_HEAD, False)
    # Глава уволен — руководителя у доски ACC нет: заявку решает админ раздела,
    # а глава HR — нет.
    orphan = db.request_task_project_join(ACC, SV, 'sv')
    with pytest.raises(PermissionError, match='JOIN_REQUEST_FORBIDDEN'):
        db.decide_task_project_join(orphan['id'], HR_HEAD, 'sv', 'approve')
    db.decide_task_project_join(orphan['id'], SUPER, 'super_admin', 'approve')
    assert (SV, 'member', False, SUPER) in _members(cur, ACC)
    # Админ решает и заявку на доску с руководителем.
    other = db.request_task_project_join(HR, SV2, 'sv')
    db.decide_task_project_join(other['id'], ADMIN, 'admin', 'approve')
    assert SV2 in [row[0] for row in _members(cur, HR)]
    with pytest.raises(ValueError, match='JOIN_REQUEST_NOT_FOUND'):
        db.decide_task_project_join(999, ADMIN, 'admin', 'approve')


def test_approval_rechecks_the_section_and_the_archive(db, cur):
    request = db.request_task_project_join(HR, TRAINER, 'trainer')
    # Пока заявка ждала, тренера перевели в операторы линии — раздела у него нет.
    cur.execute("UPDATE users SET role = 'operator' WHERE id = %s", (TRAINER,))
    with pytest.raises(ValueError, match='MEMBER_NO_TASKS_ACCESS'):
        db.decide_task_project_join(request['id'], HR_HEAD, 'sv', 'approve')
    db.decide_task_project_join(request['id'], HR_HEAD, 'sv', 'decline')
    # Доску увели в архив, пока заявка ждала: принять нельзя, отклонить — можно.
    late = db.request_task_project_join(HR, SV, 'sv')
    cur.execute('UPDATE task_projects SET is_archived = TRUE WHERE id = %s', (HR,))
    with pytest.raises(ValueError, match='PROJECT_ARCHIVED'):
        db.decide_task_project_join(late['id'], HR_HEAD, 'sv', 'approve')
    db.decide_task_project_join(late['id'], HR_HEAD, 'sv', 'decline')


def test_adding_by_hand_closes_the_pending_request(db, cur):
    request = db.request_task_project_join(HR, SV, 'sv')
    db.update_task_project(HR, HR_HEAD, 'sv', members=[{'user_id': HR_MANAGER}, {'user_id': SV}])
    assert _request(cur, request['id']) == ('approved', HR_HEAD, False)


# ── Что видит окно «Доски» ───────────────────────────────────────────────────

def test_projects_payload_for_lead_member_and_admin(db, cur):
    db.request_task_project_join(HR, SV, 'sv')
    db.request_task_project_join(ACC, SV, 'sv')
    cur.execute("UPDATE task_project_join_requests SET status = 'declined' WHERE project_id = %s", (ACC,))

    # Глава HR не в составе HR: доска у него с уровнем 'lead' — ведёт состав, задачи
    # туда не ставит; видит ждущую заявку СВ. Доски, где его нет, — «попросить доступ».
    lead = db.get_task_projects(HR_HEAD, 'sv')
    boards = {project['code']: project for project in lead['projects']}
    assert set(boards) == {'HR', 'OLD'}
    assert boards['HR']['access'] == 'lead' and boards['HR']['can_create'] is False
    assert boards['HR']['can_manage_members'] is True
    assert [(item['user']['id'], item['user']['name']) for item in boards['HR']['pending_requests']] == [
        (SV, 'В Супервайзер')]
    assert boards['HR']['lead'] == {'id': HR_HEAD, 'name': 'А Глава HR'}
    assert lead['can_manage'] is False and lead['can_manage_members'] is True
    assert {board['code'] for board in lead['joinable']} == {'ACC', 'FREE', 'SZOV'}

    # СВ: доски, куда можно попросить доступ, с судьбой своих заявок и руководителем.
    member = db.get_task_projects(SV, 'sv')
    assert member['projects'] == [] and member['can_manage_members'] is False
    joinable = {board['code']: board for board in member['joinable']}
    assert set(joinable) == {'ACC', 'FREE', 'HR', 'SZOV'}   # архивной OLD нет
    assert joinable['HR']['request']['status'] == 'pending'
    assert joinable['ACC']['request']['status'] == 'declined'
    assert joinable['FREE']['request'] is None
    assert joinable['HR']['lead'] == {'id': HR_HEAD, 'name': 'А Глава HR'}
    assert joinable['ACC']['lead'] is None      # уволенный глава руководителем не считается
    # Кадровик в составе HR: доска своя, заявок он не решает и их не видит.
    staff = db.get_task_projects(HR_MANAGER, 'hr_manager')
    hr_board = next(project for project in staff['projects'] if project['code'] == 'HR')
    assert hr_board['access'] == 'member' and hr_board['can_manage_members'] is False
    assert hr_board['pending_requests'] == []

    # Админ: все доски, все заявки, «попросить доступ» ему не нужен.
    admin = db.get_task_projects(ADMIN, 'admin')
    assert admin['joinable'] == []
    assert {project['code']: len(project['pending_requests']) for project in admin['projects']} == {
        'HR': 1, 'ACC': 0, 'OLD': 0, 'FREE': 0, 'SZOV': 0}
    # Люди раздела — одним списком у всех: оператора линии и уволенного там нет.
    expected = sorted([HR_HEAD, HR_MANAGER, SV, TRAINER, ADMIN, SUPER, IT_OPERATOR, SZOV_HEAD, SV2])
    for payload in (lead, member, staff, admin):
        assert sorted(person['id'] for person in payload['candidates']) == expected


# ── Наблюдатели ──────────────────────────────────────────────────────────────

def test_watcher_from_outside_the_board_sees_only_that_task(db, cur):
    # Тренер не на доске HR: позвали наблюдателем — видит 501 и читает её, не больше.
    db._require_task_watchers_tx(cur, [TRAINER, SV, IT_OPERATOR, HR_HEAD])
    cur.execute('INSERT INTO task_watchers (task_id, user_id) VALUES (501, %s)', (TRAINER,))
    conditions, params, _board, _rest = db._task_scope_filters(TRAINER, 'trainer')
    cur.execute(f"SELECT t.id FROM tasks t WHERE {' AND '.join(conditions)} ORDER BY t.id", tuple(params))
    assert [row[0] for row in cur.fetchall()] == [501]
    assert db._task_observable_tx(cur, 'trainer', TRAINER, 501, ADMIN) is True
    assert db._task_observable_tx(cur, 'trainer', TRAINER, 502, SV) is False


def test_watchers_must_have_the_tasks_section(db, cur):
    for person in (LINE_OPERATOR, ACC_HEAD_FIRED, 999):
        with pytest.raises(ValueError, match='WATCHER_NO_TASKS_ACCESS'):
            db._require_task_watchers_tx(cur, [SV, person])
    db._require_task_watchers_tx(cur, [])


# ── Колокол ──────────────────────────────────────────────────────────────────

def _viewer(user_id, role):
    return {'user_id': user_id, 'role': role}


def test_bell_requests_go_to_the_lead_or_to_super_admins(db, cur):
    hr_request = db.request_task_project_join(HR, SV, 'sv')
    db.request_task_project_join(FREE, SV, 'sv')
    db.request_task_project_join(SZOV, TRAINER, 'trainer')
    count, items = sources.task_board_requests(cur, _viewer(HR_HEAD, 'admin'), 10)
    assert count == 1
    assert items == [{
        'source': 'task_board_requests', 'id': hr_request['id'], 'title': 'В Супервайзер',
        'body': 'Просит доступ к доске HR', 'at': items[0]['at'], 'view': 'tasks',
        'target': 'boards:requests', 'tone': 'default',
    }]
    # Доски без руководителя (FREE — без отдела, SZOV — отдел неактивен) — суперадминам.
    count, items = sources.task_board_requests(cur, _viewer(SUPER, 'super_admin'), 10)
    assert count == 2 and {item['body'] for item in items} == {
        'Просит доступ к доске FREE', 'Просит доступ к доске SZOV'}
    # Админ раздела их решать может, но колокол его не зовёт.
    assert sources.task_board_requests(cur, _viewer(ADMIN, 'admin'), 10) == (0, [])
    # Кнопка «прочитано» ждущие заявки не гасит.
    assert sources.mark_seen(cur, HR_HEAD, 'task_board_requests') is False
    # Решили — у руководителя гаснет.
    db.decide_task_project_join(hr_request['id'], HR_HEAD, 'sv', 'decline')
    assert sources.task_board_requests(cur, _viewer(HR_HEAD, 'admin'), 10) == (0, [])


def test_bell_decision_reaches_the_requester_until_seen(db, cur):
    approved = db.request_task_project_join(HR, SV, 'sv')
    declined = db.request_task_project_join(FREE, SV, 'sv')
    db.request_task_project_join(SZOV, SV, 'sv')   # ждёт — заявителю не сообщаем
    # «Прочитано» до решения ждущих заявок не трогает — иначе решение потом не дошло бы.
    assert sources.mark_seen(cur, SV, 'task_board_access') is True
    cur.execute('SELECT count(*) FROM task_project_join_requests WHERE requester_seen_at IS NOT NULL')
    assert cur.fetchone()[0] == 0
    db.decide_task_project_join(approved['id'], HR_HEAD, 'sv', 'approve')
    db.decide_task_project_join(declined['id'], SUPER, 'super_admin', 'decline')
    count, items = sources.task_board_access(cur, _viewer(SV, 'sv'), 10)
    assert count == 2
    by_id = {item['id']: item for item in items}
    assert by_id[approved['id']]['body'] == 'Доступ открыт'
    assert by_id[approved['id']]['title'] == 'HR · HR отдел'
    assert by_id[approved['id']]['target'] == f'project:{HR}'
    assert by_id[declined['id']]['body'] == 'Заявку отклонили'
    assert by_id[declined['id']]['target'] == 'boards:join'
    # Старое решение (больше месяца) не всплывает.
    cur.execute('UPDATE task_project_join_requests SET decided_at = %s WHERE id = %s',
                (datetime.now() - timedelta(days=task_projects.JOIN_DECISION_NOTICE_DAYS + 1), declined['id']))
    assert sources.task_board_access(cur, _viewer(SV, 'sv'), 10)[0] == 1
    # Погасил кнопкой — пропало; заявки других людей не тронуты.
    assert sources.mark_seen(cur, SV, 'task_board_access') is True
    assert sources.task_board_access(cur, _viewer(SV, 'sv'), 10) == (0, [])
    assert _request(cur, approved['id'])[2] is True


# ── Триггер колокола ─────────────────────────────────────────────────────────

def _bell_function_sql():
    match = re.search(r'CREATE OR REPLACE FUNCTION bell_notify_change\(\).*?\$\$;', DATABASE_SOURCE, re.S)
    assert match, 'в схеме нет функции bell_notify_change'
    return match.group(0)


def _trigger_sql():
    # Триггеры в схеме — те же, что ставит тест: подача и смена статуса или «увидел».
    start = DATABASE_SOURCE.index("('trg_bell_task_join_requests_insert'")
    block = DATABASE_SOURCE[start:start + 900]
    assert "'task_project_join_requests', 'AFTER INSERT'" in block
    assert "'AFTER UPDATE OF status, requester_seen_at'" in block
    assert 'OR OLD.requester_seen_at IS DISTINCT FROM NEW.requester_seen_at' in block
    return [
        'CREATE TRIGGER trg_insert AFTER INSERT ON task_project_join_requests'
        ' FOR EACH ROW EXECUTE FUNCTION bell_notify_change()',
        'CREATE TRIGGER trg_update AFTER UPDATE OF status, requester_seen_at ON task_project_join_requests'
        ' FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status'
        ' OR OLD.requester_seen_at IS DISTINCT FROM NEW.requester_seen_at)'
        ' EXECUTE FUNCTION bell_notify_change()',
    ]


def test_trigger_wakes_the_same_people_the_bell_shows(schema):
    """PL/pgSQL повторяет task_projects.PROJECT_LEAD_SQL — сверяем на живых NOTIFY."""
    import psycopg2
    conn, cur = _connect(schema)
    listener, listen_cur = _connect(schema)
    try:
        cur.execute(BASE_DDL)
        cur.execute(_bell_function_sql())
        for statement in _trigger_sql():
            cur.execute(statement)
        conn.commit()
        listener.commit()   # SET-ы подключения открыли транзакцию — закрываем до autocommit
        listener.set_session(autocommit=True)
        listen_cur.execute('LISTEN bell_events')

        ours = {HR_HEAD, HR_MANAGER, SV, TRAINER, LINE_OPERATOR, ADMIN, SUPER,
                ACC_HEAD_FIRED, IT_OPERATOR, SZOV_HEAD, SV2}

        def woken(statement, params=(), wait=2.0):
            cur.execute(statement, params)
            conn.commit()
            # NOTIFY доезжает до слушателя не мгновенно: ждём его до wait секунд.
            # Канал общий у базы: соседние тесты тоже шлют в bell_events — свои
            # строки узнаём по выдуманным id этой схемы. Тычок у строки один, со
            # всеми адресатами, поэтому дождались своего — дальше не ждём.
            got = set()
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline and not got:
                if select.select([listener], [], [], 0.1)[0]:
                    listener.poll()
                while listener.notifies:
                    payload = json.loads(listener.notifies.pop(0).payload)
                    got.update(set(payload.get('u') or []) & ours)
            return got

        # Подача на доску HR — глава HR и сам заявитель.
        assert woken('INSERT INTO task_project_join_requests (project_id, user_id) VALUES (%s, %s)',
                     (HR, SV)) == {HR_HEAD, SV}
        # Доска без руководителя (глава уволен) — суперадмин, а не уволенный глава.
        assert woken('INSERT INTO task_project_join_requests (project_id, user_id) VALUES (%s, %s)',
                     (ACC, TRAINER)) == {SUPER, TRAINER}
        # Решение и «увидел» — тем же людям; правка без смены статуса молчит.
        assert woken("UPDATE task_project_join_requests SET status = 'approved' WHERE project_id = %s",
                     (HR,)) == {HR_HEAD, SV}
        assert woken('UPDATE task_project_join_requests SET requester_seen_at = now() WHERE project_id = %s',
                     (HR,)) == {HR_HEAD, SV}
        assert woken('UPDATE task_project_join_requests SET decided_by = 1 WHERE project_id = %s', (HR,)) == set()
    finally:
        listener.close()
        conn.rollback()
        conn.close()
        del psycopg2
