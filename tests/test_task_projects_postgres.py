# -*- coding: utf-8 -*-
"""Необязательная проверка настоящим SQL: TASK_PROJECTS_TEST_PORT — порт локального Postgres.

Проекты-доски «Задач» (задача #401). В tests/test_task_projects.py SQL виден
только маркерами, а что он ЗНАЧИТ — кто видит задачу в списке, кто читает её
отчёты и файлы, что находит ссылка по ключу — исполняется здесь: настоящие
фрагменты и методы Database (вытащены AST'ом, как в соседних тестах) на живом
курсоре поверх маленьких таблиц задач. Без импорта приложения и без боевых
учёток: только 127.0.0.1, своя схема со случайным именем, в конце она удаляется.

    TASK_PROJECTS_TEST_PORT=55433 PGPASSWORD=... python -m pytest tests/test_task_projects_postgres.py

Люди выдуманы.
"""
import ast
import contextlib
import os
import textwrap
import uuid
from pathlib import Path
from typing import List, Optional

import pytest

import task_projects
from tests import source_cache

PORT = os.environ.get('TASK_PROJECTS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (TASK_PROJECTS_TEST_PORT)')

ROOT = Path(__file__).resolve().parents[1]
# Склейка database.py и миксинов db/*.py (tests/source_cache): класс Database разнесён 02.11.2026.
DATABASE_SOURCE = source_cache.database_flat_path().read_text(encoding='utf-8-sig')

# Люди: два СВ одного отдела, исполнитель доски HR, «доска» HR, посторонний тренер, админ;
# с 01.12.2026 ещё участник доски HR (не исполнитель), суперадмин и глава отдела доски HR.
SV_AUTHOR, SV_COLLEAGUE, HR_MEMBER, HR_BOARD, OUTSIDER, ADMIN = 1, 2, 3, 4, 5, 6
HR_PARTICIPANT, SUPER, HR_HEAD = 7, 8, 9
HR, ACC = 10, 20

BASE_DDL = '''
    -- departments и supervisor_id читает правило «задачи руководителя» в пути исполнителя
    -- доски (маркетинг, tests/test_task_manager_private_postgres.py); здесь маркетинга
    -- нет — правило молчит. Отдел HR (200) нужен руководителю доски HR — его главе.
    CREATE TABLE departments (id integer PRIMARY KEY, code text NOT NULL, head_user_id integer,
                              is_active boolean NOT NULL DEFAULT TRUE);
    CREATE TABLE users (id integer PRIMARY KEY, role text NOT NULL, department_id integer,
                        supervisor_id integer, status text);
    CREATE TABLE tasks (id integer PRIMARY KEY, created_by integer, assigned_to integer NOT NULL,
                        requested_by_id integer, project_id integer, project_number integer,
                        section_id integer);
    CREATE TABLE task_assignees (task_id integer NOT NULL, user_id integer NOT NULL);
    CREATE TABLE task_projects (id integer PRIMARY KEY, code text NOT NULL, department_id integer,
                                board_type text NOT NULL DEFAULT 'project', owner_user_id integer);
    CREATE TABLE task_project_members (project_id integer NOT NULL, user_id integer NOT NULL,
                                       access_level text NOT NULL, added_by integer,
                                       is_executor boolean NOT NULL DEFAULT FALSE,
                                       PRIMARY KEY (project_id, user_id));
    CREATE TABLE task_watchers (task_id integer NOT NULL, user_id integer NOT NULL, PRIMARY KEY (task_id, user_id));
    -- Заявки на участие (01.12.2026): правка состава закрывает ждущие заявки тех, кого поставили.
    CREATE TABLE task_project_join_requests (id serial PRIMARY KEY, project_id integer NOT NULL,
                                             user_id integer NOT NULL, status text NOT NULL DEFAULT 'pending',
                                             decided_at timestamp, decided_by integer);
    CREATE TABLE task_key_aliases (code text NOT NULL, number integer NOT NULL, task_id integer NOT NULL,
                                   PRIMARY KEY (code, number));
    INSERT INTO users (id, role, department_id) VALUES
        (1, 'sv', 100), (2, 'sv', 100), (3, 'hr_manager', 200), (4, 'hr_manager', 200),
        (5, 'trainer', 300), (6, 'admin', 300), (7, 'hr_manager', 200), (8, 'super_admin', NULL),
        (9, 'sv', 200);
    INSERT INTO departments (id, code, head_user_id) VALUES (200, 'hr', 9);
    INSERT INTO task_projects (id, code, department_id) VALUES (10, 'HR', 200), (20, 'ACC', NULL);
    -- 3 — исполнитель HR (видит всю доску), 7 — участник HR (только свои), 4 — «только свои».
    INSERT INTO task_project_members (project_id, user_id, access_level, is_executor) VALUES
        (10, 3, 'member', TRUE), (10, 7, 'member', FALSE), (10, 4, 'board', FALSE),
        (20, 4, 'board', FALSE);
    -- 101: задача проекта HR от СВ — конфиденциальная, коллега-СВ её не видит;
    -- 102: старая задача того же СВ без проекта — коллега видит (#298);
    -- 103: задача HR, где «доска» — наблюдатель; 104: задача ACC, где наблюдатель —
    --      посторонний тренер, которого на доске ACC нет (с 01.12.2026 он её видит:
    --      наблюдение открывает задачу само); 105: задача HR, поставленная «доске».
    INSERT INTO tasks (id, created_by, assigned_to, requested_by_id, project_id, project_number) VALUES
        (101, 1, 3, NULL, 10, 1), (102, 1, 6, NULL, NULL, NULL), (103, 6, 3, NULL, 10, 2),
        (104, 6, 6, NULL, 20, 7), (105, 6, 4, NULL, 10, 3);
    INSERT INTO task_assignees (task_id, user_id) VALUES (101, 3), (102, 6), (103, 3), (104, 6), (105, 4);
    INSERT INTO task_watchers (task_id, user_id) VALUES (103, 4), (104, 5);
    -- Перенесённая задача: была HR-9, теперь ACC-7 (104).
    INSERT INTO task_key_aliases (code, number, task_id) VALUES ('HR', 9, 104);
    -- Раздел доски HR «Подбор» (id 1): в нём задачи 101 и 105.
    UPDATE tasks SET section_id = 1 WHERE id IN (101, 105);
'''

NAMES = [
    '_TASK_ASSIGNEE_EXISTS_SQL', '_TASK_COLLEAGUE_SV_SQL', '_TASK_PROJECT_MEMBER_SQL', '_TASK_WATCHER_SQL',
    '_TASK_KEY_MATCH_SQL', '_normalize_task_department_filter', '_task_department_condition',
    '_normalize_task_project_filter', '_normalize_task_section_filter', '_task_scope_filters',
    '_task_observable_tx', '_replace_task_project_members_tx',
]


def _build_database():
    module = source_cache.parse(DATABASE_SOURCE)
    namespace = {'Optional': Optional, 'List': List, 'task_projects': task_projects}
    wanted = {'normalize_role_value', 'role_has_min', 'ROLE_ALIASES', 'ROLE_HIERARCHY', '_UNSET',
              'BACK_OFFICE_EMPLOYEE_ROLES', 'TASK_EMPLOYEE_ROLES', 'TASK_PERSONAL_SCOPE_ROLES',
              'TASK_MANAGER_PRIVATE_DEPARTMENT_CODES', '_TASK_MANAGER_PRIVATE_SQL', '_TASK_PROJECT_LEAD_SQL',
              '_TASK_PERSONAL_LEAD_SQL', '_TASK_SUBORDINATE_SQL'}
    for node in module.body:
        names = ([node.name] if isinstance(node, ast.FunctionDef)
                 else [t.id for t in getattr(node, 'targets', []) if isinstance(t, ast.Name)])
        if set(names) & wanted:
            exec(ast.get_source_segment(DATABASE_SOURCE, node), namespace)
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
    exec('class FakeDatabase:\n' + ''.join(textwrap.indent(body[name], '    ') + '\n' for name in NAMES),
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
    name = 'task_projects_test_' + uuid.uuid4().hex[:10]
    with _cursor('public') as base:
        base.execute('CREATE SCHEMA ' + name)
    try:
        with _cursor(name) as cursor:
            cursor.execute(BASE_DDL)
            yield cursor
    finally:
        with _cursor('public') as base:
            base.execute('DROP SCHEMA %s CASCADE' % name)


def _visible(cur, viewer, role, **filters):
    conditions, params, _person_board, _rest = DB._task_scope_filters(viewer, role, **filters)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ''
    cur.execute(f'SELECT t.id FROM tasks t {where} ORDER BY t.id', tuple(params))
    return [row[0] for row in cur.fetchall()]


def test_member_sees_the_whole_board_and_board_level_only_own_and_watched(cur):
    # Исполнитель видит всю доску HR, в том числе чужие задачи (105 поставлена «доске»).
    assert _visible(cur, HR_MEMBER, 'hr_manager') == [101, 103, 105]
    assert _visible(cur, HR_BOARD, 'hr_manager') == [103, 105]
    # 01.12.2026: наблюдатель видит задачу и без доступа к доске — 104 на доске ACC.
    assert _visible(cur, OUTSIDER, 'trainer') == [104]


def test_only_executors_lead_and_super_admin_see_what_is_not_theirs(cur):
    """Владелец 01.12.2026: «если человек не является исполнителем доски, он не должен
    видеть задачи, которые его не касаются, в общей доске и в общих проектах, кроме
    суперадминов»; «руководитель отдела должна видеть все задачи по своему проекту»."""
    # Участник доски HR с уровнем member — чужих задач доски не видит вовсе.
    assert _visible(cur, HR_PARTICIPANT, 'hr_manager') == []
    # Глава отдела HR — руководитель доски HR, в её составе его нет: вся доска.
    assert _visible(cur, HR_HEAD, 'sv') == [101, 103, 105]
    # Админ раздела — только то, что его касается (101 — чужая задача доски HR).
    assert _visible(cur, ADMIN, 'admin') == [102, 103, 104, 105]
    # Всё — только у суперадмина.
    assert _visible(cur, SUPER, 'super_admin') == [101, 102, 103, 104, 105]
    # Стал исполнителем — видит всю доску; отдел у доски сняли — глава её больше не ведёт.
    cur.execute('UPDATE task_project_members SET is_executor = TRUE WHERE user_id = %s', (HR_PARTICIPANT,))
    assert _visible(cur, HR_PARTICIPANT, 'hr_manager') == [101, 103, 105]
    cur.execute('UPDATE task_projects SET department_id = NULL WHERE id = %s', (HR,))
    # Доску без отдела глава больше не ведёт, но задачи своих сотрудников (исполнители 3 и 4 —
    # отдел HR) видит и так: руководитель видит задачи своих людей на любой доске, только
    # для просмотра (IC-8, владелец 14.12.2026).
    assert _visible(cur, HR_HEAD, 'sv') == [101, 103, 105]
    # Ушли люди из отдела — и их задачи главе больше не видны.
    cur.execute('UPDATE users SET department_id = 300 WHERE id IN (3, 4)')
    assert _visible(cur, HR_HEAD, 'sv') == []


def test_colleague_sv_path_stays_outside_projects(cur):
    """#298 — для задач без проекта; задачу проекта коллега-СВ не видит (#401)."""
    assert _visible(cur, SV_COLLEAGUE, 'sv') == [102]
    assert _visible(cur, SV_AUTHOR, 'sv') == [101, 102]


def test_project_filter_narrows_the_base_scope(cur):
    assert _visible(cur, SUPER, 'super_admin', project_id=str(HR)) == [101, 103, 105]
    assert _visible(cur, SUPER, 'super_admin', project_id='none') == [102]
    assert _visible(cur, HR_MEMBER, 'hr_manager', project_id=str(ACC)) == []
    # «Общий проект» не расширяет охват: админ на доске HR видит только свои задачи.
    assert _visible(cur, ADMIN, 'admin', project_id=str(HR)) == [103, 105]


def test_section_filter_narrows_the_board(cur):
    """Разделы доски: фильтр по разделу и «Без раздела» — тем же базовым охватом."""
    assert _visible(cur, SUPER, 'super_admin', project_id=str(HR), section_id='1') == [101, 105]
    assert _visible(cur, SUPER, 'super_admin', project_id=str(HR), section_id='none') == [103]
    # Раздел не расширяет видимость: «доска» видит в разделе только своё.
    assert _visible(cur, HR_BOARD, 'hr_manager', section_id='1') == [105]


def test_read_path_matches_the_list(cur):
    """Что видно в списке, то и читается (отчёты, уточнения, файлы, фото), — и наоборот."""
    cases = [
        (HR_MEMBER, 'hr_manager', 101, True),
        (HR_BOARD, 'hr_manager', 103, True),
        (HR_BOARD, 'hr_manager', 101, False),
        (OUTSIDER, 'trainer', 104, True),    # наблюдатель не из доски (01.12.2026)
        (OUTSIDER, 'trainer', 101, False),   # и только свою задачу
        (SV_COLLEAGUE, 'sv', 102, True),     # коллега-СВ, задача без проекта
        (SV_COLLEAGUE, 'sv', 101, False),    # коллега-СВ, задача проекта
        (HR_PARTICIPANT, 'hr_manager', 101, False),  # участник доски (01.12.2026)
        (HR_HEAD, 'sv', 101, True),          # руководитель доски вне её состава
        (ADMIN, 'admin', 101, False),        # админ раздела не на доске
    ]
    for viewer, role, task_id, expected in cases:
        cur.execute('SELECT created_by FROM tasks WHERE id = %s', (task_id,))
        created_by = cur.fetchone()[0]
        assert DB._task_observable_tx(cur, role, viewer, task_id, created_by) is expected, (viewer, task_id)


def test_board_removal_keeps_the_watched_task(cur):
    """01.12.2026: наблюдение от доски не зависит — сняли с доски, а наблюдаемая
    задача видна (только её; остальные задачи доски — уже нет)."""
    cur.execute('INSERT INTO tasks (id, created_by, assigned_to, project_id, project_number) VALUES (106, 6, 3, 10, 4)')
    cur.execute('DELETE FROM task_project_members WHERE project_id = %s AND user_id = %s', (HR, HR_MEMBER))
    cur.execute('INSERT INTO task_watchers (task_id, user_id) VALUES (106, %s)', (HR_MEMBER,))
    # 101 и 103 — его как исполнителя; 106 — наблюдает; 105 — чужая, доска больше не открывает.
    assert _visible(cur, HR_MEMBER, 'hr_manager') == [101, 103, 106]
    assert DB._task_observable_tx(cur, 'hr_manager', HR_MEMBER, 106, 6) is True
    assert DB._task_observable_tx(cur, 'hr_manager', HR_MEMBER, 105, 6) is False


def test_board_removal_keeps_watches(cur):
    """01.12.2026: правка состава наблюдателей не трогает — их позвал постановщик,
    и задачу им открывает само наблюдение, а не доска."""
    cur.execute('INSERT INTO task_watchers (task_id, user_id) VALUES (101, 5)')
    DB._replace_task_project_members_tx(cur, HR, [{'user_id': HR_MEMBER, 'access_level': 'member'}], ADMIN)
    cur.execute('SELECT task_id, user_id FROM task_watchers ORDER BY task_id, user_id')
    assert cur.fetchall() == [(101, 5), (103, 4), (104, 5)]
    cur.execute('SELECT user_id, access_level FROM task_project_members WHERE project_id = %s', (HR,))
    assert cur.fetchall() == [(HR_MEMBER, 'member')]


def test_key_finds_current_and_previous_keys(cur):
    def by_key(code, number):
        cur.execute('SELECT t.id FROM tasks t WHERE ' + DB._TASK_KEY_MATCH_SQL + ' ORDER BY t.id',
                    (code, number, code, number))
        return [row[0] for row in cur.fetchall()]

    assert by_key('HR', 2) == [103]
    assert by_key('ACC', 7) == [104]
    assert by_key('HR', 9) == [104]   # прежний ключ перенесённой задачи
    assert by_key('HR', 7) == []      # номер чужого проекта — не наш
