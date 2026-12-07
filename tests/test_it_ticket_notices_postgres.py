# -*- coding: utf-8 -*-
"""Необязательная проверка настоящим SQL: IT_TICKET_TEST_PORT — порт локального Postgres.

Уведомления по заявкам в IT (IC-4, ТЗ §9; владелец 03.12.2026: «Уведомления тоже надо сделать»),
it_tickets/notices.py на живом курсоре:
  • новая заявка — исполнителям доски ITH (не исполнителю самой задачи, не заявителю, не
    уволенным), у Disaster/High и руководителю IT, с Telegram; у Medium/Low — колокол;
    погасает у всех, когда заявку взяли;
  • 75 % срока — исполнителю, просрочка — исполнителю и руководителю IT, по разу на срок;
    просрочку «Решить» исполнитель видит в колоколе «Задач» — ему только Telegram;
  • пауза сдвигает срок — прежнее предупреждение гаснет, новое — к новому сроку;
  • обновления по Disaster — заявителю и главе его отдела каждые 30 мин, в колоколе последнее;
  • «ждём пользователя» — запрос информации задачи + Telegram, ответ снимает паузу;
  • смена уровня из блока SLA — срочность задачи, сроки, история и уведомление с комментарием;
  • очередь Telegram: погасшее и без чата — dropped, 403 — dropped, сбой — retry и конец пачки.
Таблицы — теми же CREATE TABLE, что в db/schema.py. Только 127.0.0.1, своя схема, в конце удаляется.

    IT_TICKET_TEST_PORT=55437 python -m pytest tests/test_it_ticket_notices_postgres.py
"""
import ast
import contextlib
import json
import logging
import os
import re
import textwrap
import uuid
from datetime import datetime, timedelta

import pytest

import task_projects
from it_tickets import notices, sla
from it_tickets import workflow as w
from tests import source_cache

PORT = os.environ.get('IT_TICKET_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (IT_TICKET_TEST_PORT)')

SCHEMA_SOURCE = (source_cache.ROOT / 'db' / 'schema.py').read_text(encoding='utf-8-sig')
DATABASE_SOURCE = source_cache.database_flat_path().read_text(encoding='utf-8-sig')

ENGINEER, REQUESTER, IT_HEAD, OUTSIDER, BOARD_EXECUTOR, SALES_HEAD, FIRED_EXECUTOR = 1, 2, 3, 4, 5, 6, 7
ITH = 10
TASK = 100

BASE_DDL = f'''
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, telegram_id bigint, department_id integer,
                        status text, role text);
    CREATE TABLE departments (id integer PRIMARY KEY, code text, is_active boolean NOT NULL DEFAULT TRUE,
                              head_user_id integer);
    CREATE TABLE task_projects (id integer PRIMARY KEY, code text NOT NULL, is_archived boolean NOT NULL DEFAULT FALSE,
                                department_id integer,
                                board_type text NOT NULL DEFAULT 'project', owner_user_id integer);
    CREATE TABLE task_project_members (project_id integer NOT NULL, user_id integer NOT NULL,
                                       is_executor boolean NOT NULL DEFAULT FALSE);
    CREATE TABLE tasks (id integer PRIMARY KEY, subject text, status text NOT NULL DEFAULT 'assigned',
                        assigned_to integer, created_by integer, requested_by_id integer, project_id integer,
                        project_number integer, info_request_id integer, info_request_at timestamp,
                        updated_at timestamp, due_at timestamp, reminder_sent_at timestamp,
                        priority text NOT NULL DEFAULT 'normal', it_level text);
    CREATE TABLE task_assignees (task_id integer NOT NULL, user_id integer NOT NULL);
    CREATE TABLE task_messages (id serial PRIMARY KEY, task_id integer NOT NULL, author_id integer, kind text,
                                body text, reply_to_id integer, created_at timestamp, resolved_at timestamp,
                                resolved_by integer);
    INSERT INTO users VALUES ({ENGINEER}, 'Инженеров Иван', 1001, 20, 'working', 'admin'),
                             ({REQUESTER}, 'Заявителева Анна', 1002, 30, 'working', 'operator'),
                             ({IT_HEAD}, 'Главный Пётр', 1003, 20, 'working', 'admin'),
                             ({OUTSIDER}, 'Чужой Олег', NULL, 30, 'working', 'admin'),
                             ({BOARD_EXECUTOR}, 'Дежурный Аскар', 1005, 20, 'working', 'admin'),
                             ({SALES_HEAD}, 'Продажная Мария', 1006, 30, 'working', 'admin'),
                             ({FIRED_EXECUTOR}, 'Ушедший Ким', 1007, 20, 'fired', 'admin');
    INSERT INTO departments VALUES (20, 'tech', TRUE, {IT_HEAD}), (30, 'op', TRUE, {SALES_HEAD});
    INSERT INTO task_projects VALUES ({ITH}, 'ITH', FALSE, 20);
    INSERT INTO task_project_members VALUES ({ITH}, {ENGINEER}, TRUE), ({ITH}, {BOARD_EXECUTOR}, TRUE),
                                            ({ITH}, {FIRED_EXECUTOR}, TRUE), ({ITH}, {REQUESTER}, FALSE);
    INSERT INTO tasks (id, subject, status, assigned_to, created_by, project_id, project_number)
         VALUES ({TASK}, 'Нет интернета во всём офисе', 'assigned', {ENGINEER}, {REQUESTER}, {ITH}, 42);
    INSERT INTO task_assignees VALUES ({TASK}, {ENGINEER});
'''


def _schema_statement(pattern):
    match = re.search(pattern, SCHEMA_SOURCE, re.S)
    assert match, f'в db/schema.py нет {pattern}'
    return match.group(0)


def _table(name):
    return _schema_statement(r'CREATE TABLE IF NOT EXISTS %s \(.*?\n\s*\);' % name)


SCHEMA = [
    _table('it_ticket_sla'),
    *re.findall(r'ALTER TABLE it_ticket_sla ADD COLUMN IF NOT EXISTS [^;]+;', SCHEMA_SOURCE),
    _table('it_ticket_sla_events'),
    _table('it_ticket_notices'),
    _schema_statement(r'CREATE UNIQUE INDEX IF NOT EXISTS ux_it_ticket_notices_dedupe.*?;'),
    _schema_statement(r'CREATE INDEX IF NOT EXISTS idx_it_ticket_notices_bell.*?;'),
    _schema_statement(r'CREATE INDEX IF NOT EXISTS idx_it_ticket_notices_telegram.*?;'),
]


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
    name = 'it_notice_test_' + uuid.uuid4().hex[:10]
    with _cursor('public') as base:
        base.execute('CREATE SCHEMA ' + name)
    try:
        with _cursor(name) as cursor:
            cursor.execute(BASE_DDL)
            for _ in range(2):  # второй старт пода — пустая операция
                for statement in SCHEMA:
                    cursor.execute(statement)
            DB._cursor = cursor
            yield cursor
    finally:
        DB._cursor = None
        with _cursor('public') as base:
            base.execute('DROP SCHEMA %s CASCADE' % name)


T0 = datetime(2026, 12, 3, 10, 0)


def _open(cursor, level, opened=T0):
    response, restore, resolution = w.deadlines(opened, level, 'other', {})
    row = sla.plan_row(level, opened, response, restore, resolution)
    sla.insert_tx(cursor, TASK, row)
    cursor.execute("UPDATE tasks SET it_level = %s, priority = %s WHERE id = %s",
                   (level, w.TASK_PRIORITY[level], TASK))
    return row


def _notices(cursor, kind=None):
    cursor.execute("""
        SELECT user_id, kind, stage, bell, telegram_state, body FROM it_ticket_notices
         WHERE (%s::text IS NULL OR kind = %s) ORDER BY id
    """, (kind, kind))
    return cursor.fetchall()


def _bell(cursor, user_id, now):
    return notices.bell_rows_tx(cursor, user_id, now, 50)[1]


def test_new_disaster_reaches_board_and_it_head_with_telegram(cur):
    row = _open(cur, 'Disaster')
    created = notices.on_created_tx(cur, TASK, 'Disaster', creator_id=REQUESTER, assignee_ids=[ENGINEER],
                                    response_due=row['response_due'], now=T0)
    found = _notices(cur, 'new')
    # Исполнитель задачи узнаёт обычным «Новая задача», заявитель — автор, уволенный — не получает.
    assert sorted(item[0] for item in found) == [IT_HEAD, BOARD_EXECUTOR]
    assert len(created) == 2
    assert all(item[3] and item[4] == 'pending' for item in found), 'Disaster — колокол и Telegram'
    assert found[0][5] == 'Новая Disaster · взять до 10:10 · от Заявителева А.'
    assert notices.on_created_tx(cur, TASK, 'Disaster', creator_id=REQUESTER, now=T0) == [], 'событие — один раз'
    item = _bell(cur, BOARD_EXECUTOR, T0)[0]
    assert (item['task_id'], item['title'], item['warning']) == (TASK, 'ITH-42 · Нет интернета во всём офисе', True)
    # Заявку взяли — «новая» гаснет у всех (и в очереди Telegram).
    cur.execute("UPDATE tasks SET status = 'in_progress' WHERE id = %s", (TASK,))
    assert _bell(cur, BOARD_EXECUTOR, T0) == [] and _bell(cur, IT_HEAD, T0) == []
    assert not any(item['live'] for item in notices.telegram_batch_tx(cur, T0))


def test_new_medium_is_bell_only_and_skips_it_head(cur):
    _open(cur, 'Medium')
    notices.on_created_tx(cur, TASK, 'Medium', creator_id=REQUESTER, assignee_ids=[ENGINEER], now=T0)
    assert [(item[0], item[3], item[4]) for item in _notices(cur, 'new')] == [(BOARD_EXECUTOR, True, None)]


def test_warn_then_overdue_once_per_deadline(cur):
    _open(cur, 'High')  # реакция 10:15, восстановить 12:00, решить 18:00
    assert notices.watch_tx(cur, datetime(2026, 12, 3, 10, 5)) == 0
    notices.watch_tx(cur, datetime(2026, 12, 3, 10, 12))
    warn = _notices(cur, 'warn')
    assert [(item[0], item[2], item[3], item[4]) for item in warn] == [(ENGINEER, 'response', True, 'pending')]
    assert warn[0][5] == 'SLA: осталось 3 мин — Реакция до 10:15'
    notices.watch_tx(cur, datetime(2026, 12, 3, 10, 13))
    assert len(_notices(cur, 'warn')) == 1, 'повтор задания — без повтора уведомления'
    at = datetime(2026, 12, 3, 10, 16)
    notices.watch_tx(cur, at)
    overdue = _notices(cur, 'overdue')
    assert sorted((item[0], item[2], item[3]) for item in overdue) == [(ENGINEER, 'response', True),
                                                                      (IT_HEAD, 'response', True)]
    assert overdue[0][5] == 'SLA просрочен: Реакция — срок был 10:15'
    bodies = [item['body'] for item in _bell(cur, ENGINEER, at)]
    assert bodies == ['SLA просрочен: Реакция — срок был 10:15'], 'прошедшее предупреждение погасло'
    # Взяли в работу — просрочка реакции больше не висит.
    sla.on_status_tx(cur, TASK, 'in_progress', 'in_progress', ENGINEER, now=at)
    cur.execute("UPDATE tasks SET status = 'in_progress' WHERE id = %s", (TASK,))
    assert _bell(cur, ENGINEER, at) == [] and _bell(cur, IT_HEAD, at) == []


def test_unassigned_ticket_warns_the_whole_board(cur):
    _open(cur, 'High')
    cur.execute("UPDATE tasks SET assigned_to = NULL WHERE id = %s; DELETE FROM task_assignees", (TASK,))
    notices.watch_tx(cur, datetime(2026, 12, 3, 10, 12))
    assert sorted(item[0] for item in _notices(cur, 'warn')) == [ENGINEER, BOARD_EXECUTOR]


def test_solve_overdue_executor_gets_telegram_only(cur):
    _open(cur, 'High')
    sla.on_status_tx(cur, TASK, 'in_progress', 'in_progress', ENGINEER, now=datetime(2026, 12, 3, 10, 5))
    sla.restored_tx(cur, TASK, ENGINEER, now=datetime(2026, 12, 3, 11, 0))
    cur.execute("UPDATE tasks SET status = 'in_progress' WHERE id = %s", (TASK,))
    notices.watch_tx(cur, datetime(2026, 12, 3, 18, 1))
    overdue = {item[0]: item for item in _notices(cur, 'overdue')}
    # «Решить» — дедлайн задачи: исполнителю колокол «Задач» уже пишет «Просрочена».
    assert (overdue[ENGINEER][2], overdue[ENGINEER][3], overdue[ENGINEER][4]) == ('solve', False, 'pending')
    assert (overdue[IT_HEAD][3], overdue[IT_HEAD][4]) == (True, 'pending')


def test_pause_moves_the_deadline_and_the_warning(cur):
    _open(cur, 'High')
    notices.watch_tx(cur, datetime(2026, 12, 3, 10, 12))  # предупреждение к 10:15
    sla.pause_tx(cur, TASK, 'supplier', None, ENGINEER, now=datetime(2026, 12, 3, 10, 12))
    sla.resume_tx(cur, TASK, ENGINEER, now=datetime(2026, 12, 3, 10, 42))  # реакция → 10:45
    at = datetime(2026, 12, 3, 10, 43)
    assert _bell(cur, ENGINEER, at) == [], 'сдвинутый срок — прежнее предупреждение погасло'
    notices.watch_tx(cur, at)
    assert [item['body'] for item in _bell(cur, ENGINEER, at)] == ['SLA: осталось 2 мин — Реакция до 10:45']


def test_overdue_after_pause_is_not_doubled(cur):
    _open(cur, 'High')
    notices.watch_tx(cur, datetime(2026, 12, 3, 10, 16))  # реакция просрочена (срок 10:15)
    sla.pause_tx(cur, TASK, 'approval', None, ENGINEER, now=datetime(2026, 12, 3, 10, 16))
    sla.resume_tx(cur, TASK, ENGINEER, now=datetime(2026, 12, 3, 10, 46))  # срок → 10:45, снова просрочен
    at = datetime(2026, 12, 3, 10, 47)
    notices.watch_tx(cur, at)
    assert [item['body'] for item in _bell(cur, IT_HEAD, at)] == ['SLA просрочен: Реакция — срок был 10:45'],         'прежняя просрочка к сдвинутому сроку погасла — одна строка'


def test_co_assignee_does_not_get_new_ticket(cur):
    _open(cur, 'Disaster')
    cur.execute("INSERT INTO task_assignees VALUES (%s, %s)", (TASK, BOARD_EXECUTOR))
    notices.on_created_tx(cur, TASK, 'Disaster', creator_id=REQUESTER, assignee_ids=[ENGINEER, BOARD_EXECUTOR],
                          now=T0)
    assert [item[0] for item in _notices(cur, 'new')] == [IT_HEAD], 'соисполнитель узнаёт «Новой задачей»'


def test_disaster_updates_every_half_hour_latest_in_bell(cur):
    _open(cur, 'Disaster')
    sla.on_status_tx(cur, TASK, 'in_progress', 'in_progress', ENGINEER, now=datetime(2026, 12, 3, 10, 5))
    cur.execute("UPDATE tasks SET status = 'in_progress' WHERE id = %s", (TASK,))
    notices.watch_tx(cur, datetime(2026, 12, 3, 10, 29))
    assert _notices(cur, 'update') == []
    cur.execute("""
        INSERT INTO task_messages (task_id, author_id, kind, body, created_at)
        VALUES (%s, %s, 'note', 'Ждём провайдера, обещают к 11:00', '2026-12-03 10:20')
    """, (TASK,  ENGINEER))
    notices.watch_tx(cur, datetime(2026, 12, 3, 10, 31))
    first = _notices(cur, 'update')
    assert sorted(item[0] for item in first) == [REQUESTER, SALES_HEAD], 'заявителю и главе его отдела'
    assert first[0][5] == ('Обновление: в работе у Инженеров И. · восстановить работу до 11:00 — осталось 29 мин'
                           ' · IT: «Ждём провайдера, обещают к 11:00»')
    assert all(item[4] == 'pending' for item in first)
    notices.watch_tx(cur, datetime(2026, 12, 3, 10, 45))
    assert len(_notices(cur, 'update')) == 2, 'до следующего получаса — тишина'
    at = datetime(2026, 12, 3, 11, 1)
    notices.watch_tx(cur, at)
    assert len(_notices(cur, 'update')) == 4
    bell = _bell(cur, REQUESTER, at)
    assert len(bell) == 1 and 'восстановить работу: просрочено на 1 мин' in bell[0]['body'], 'в колоколе — последнее'
    assert 'IT:' not in bell[0]['body'], 'сообщение старше получаса не повторяется'
    # Решено — обновления кончаются.
    sla.on_status_tx(cur, TASK, 'completed', 'completed', ENGINEER, now=at)
    cur.execute("UPDATE tasks SET status = 'completed' WHERE id = %s", (TASK,))
    assert notices.watch_tx(cur, datetime(2026, 12, 3, 11, 40)) == 0
    assert _bell(cur, REQUESTER, at) == []


def test_waiting_for_user_asks_in_the_task_and_answer_resumes(cur):
    _open(cur, 'High')
    cur.execute("UPDATE tasks SET status = 'in_progress' WHERE id = %s", (TASK,))
    row = DB.it_ticket_sla_action(TASK, 'pause', ENGINEER, 'admin', reason='user',
                                  comment='Пришлите  фото   ошибки')
    assert row['pause_reason'] == 'user' and row['paused_at'] is not None
    cur.execute("SELECT id, author_id, kind, body FROM task_messages WHERE task_id = %s", (TASK,))
    message = cur.fetchone()
    assert message[1:] == (ENGINEER, 'request', 'Пришлите фото ошибки')
    cur.execute("SELECT info_request_id FROM tasks WHERE id = %s", (TASK,))
    assert cur.fetchone()[0] == message[0], 'вопрос — открытый запрос информации задачи'
    waiting = _notices(cur, 'waiting')
    assert [(item[0], item[3], item[4]) for item in waiting] == [(REQUESTER, False, 'pending')]
    assert waiting[0][5] == 'IT ждёт вашего ответа: Пришлите фото ошибки'
    assert [item['kind'] for item in notices.telegram_batch_tx(cur, row['paused_at']) if item['live']] == ['waiting']
    # Ответ заявителя (Database.create_task_message, kind answer) снимает паузу сам.
    assert sla.resume_on_answer_tx(cur, TASK, REQUESTER) is not None
    cur.execute("SELECT paused_at, pause_reason FROM it_ticket_sla WHERE task_id = %s", (TASK,))
    assert cur.fetchone() == (None, None)
    cur.execute("SELECT kind, reason FROM it_ticket_sla_events WHERE task_id = %s ORDER BY id", (TASK,))
    assert cur.fetchall() == [('pause', 'user'), ('resume', 'user')]
    assert not any(item['live'] for item in notices.telegram_batch_tx(cur, row['paused_at'])), 'ответил — не шлём'
    assert sla.resume_on_answer_tx(cur, TASK, REQUESTER) is None, 'второй ответ — пауза уже снята'


def test_waiting_with_open_question_adds_nothing(cur):
    _open(cur, 'High')
    cur.execute("""
        INSERT INTO task_messages (task_id, author_id, kind, body, created_at) VALUES (%s, %s, 'request', 'старый', now());
        UPDATE tasks SET status = 'in_progress', info_request_id = currval('task_messages_id_seq') WHERE id = %s
    """, (TASK, ENGINEER, TASK))
    DB.it_ticket_sla_action(TASK, 'pause', ENGINEER, 'admin', reason='user', comment='ещё вопрос')
    cur.execute("SELECT count(*) FROM task_messages WHERE task_id = %s", (TASK,))
    assert cur.fetchone()[0] == 1 and _notices(cur, 'waiting') == []
    # Пауза по другой причине ответом не снимается.
    DB.it_ticket_sla_action(TASK, 'resume', ENGINEER, 'admin')
    DB.it_ticket_sla_action(TASK, 'pause', ENGINEER, 'admin', reason='supplier')
    assert sla.resume_on_answer_tx(cur, TASK, REQUESTER) is None


def test_relevel_from_sla_block_with_comment(cur):
    _open(cur, 'High')
    cur.execute("UPDATE tasks SET status = 'in_progress' WHERE id = %s", (TASK,))
    with pytest.raises(ValueError, match='почему'):
        DB.it_ticket_sla_action(TASK, 'relevel', ENGINEER, 'admin', level='Medium', comment=' ')
    with pytest.raises(ValueError, match='Выберите уровень'):
        DB.it_ticket_sla_action(TASK, 'relevel', ENGINEER, 'admin', level='Urgent', comment='x')
    with pytest.raises(ValueError, match='уже High'):
        DB.it_ticket_sla_action(TASK, 'relevel', ENGINEER, 'admin', level='High', comment='x')
    with pytest.raises(PermissionError):
        DB.it_ticket_sla_action(TASK, 'relevel', REQUESTER, 'operator', level='Medium', comment='x')
    row = DB.it_ticket_sla_action(TASK, 'relevel', ENGINEER, 'admin', level='Medium',
                                  comment='Работает   один оператор, остальные в сети')
    assert row['level'] == 'Medium' and row['restore_due'] is None
    cur.execute("SELECT it_level, priority FROM tasks WHERE id = %s", (TASK,))
    assert cur.fetchone() == ('Medium', 'normal'), 'срочность задачи — по уровню'
    cur.execute("SELECT level_from, level_note, level_changed_by FROM it_ticket_sla WHERE task_id = %s", (TASK,))
    assert cur.fetchone() == ('High', 'Работает один оператор, остальные в сети', ENGINEER)
    relevel = _notices(cur, 'relevel')
    assert [(item[0], item[3], item[4]) for item in relevel] == [(REQUESTER, True, None)], 'заявителю, колокол'
    assert relevel[0][5] == ('Уровень изменён: High → Medium · Инженеров И.'
                             ' — «Работает один оператор, остальные в сети»')
    cur.execute("UPDATE tasks SET status = 'completed' WHERE id = %s", (TASK,))
    with pytest.raises(ValueError, match='открытой'):
        DB.it_ticket_sla_action(TASK, 'relevel', ENGINEER, 'admin', level='Low', comment='x')


def test_relevel_by_the_requester_notifies_nobody(cur):
    _open(cur, 'High')
    assert notices.on_relevel_tx(cur, TASK, 'High', 'Medium', actor_id=REQUESTER, now=T0) == []
    assert notices.on_relevel_tx(cur, TASK, 'High', 'High', actor_id=ENGINEER, now=T0) == []


def test_bell_mark_seen(cur):
    _open(cur, 'Disaster')
    notices.on_created_tx(cur, TASK, 'Disaster', creator_id=REQUESTER, assignee_ids=[ENGINEER], now=T0)
    assert len(_bell(cur, BOARD_EXECUTOR, T0)) == 1
    notices.mark_seen_tx(cur, BOARD_EXECUTOR, T0)
    assert _bell(cur, BOARD_EXECUTOR, T0) == [] and len(_bell(cur, IT_HEAD, T0)) == 1


class _Answer:
    def __init__(self, status_code):
        self.status_code = status_code


def _run_queue(cur, now, answers):
    sent = []

    def send(chat_id, text, markup):
        sent.append((chat_id, text, markup))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return _Answer(answer)

    stats = notices.send_pending(
        fetch=lambda limit: notices.telegram_batch_tx(cur, now, limit),
        mark=lambda notice_id, state: notices.telegram_mark_tx(cur, notice_id, state, now),
        send=send,
        link_for=lambda item: f"https://example.test/?view=tasks&task={item['key']}",
    )
    return stats, sent


def _states(cur):
    cur.execute("SELECT user_id, telegram_state, telegram_tries FROM it_ticket_notices ORDER BY id")
    return cur.fetchall()


def test_telegram_queue_sends_drops_and_retries(cur):
    _open(cur, 'Disaster')
    cur.execute("UPDATE users SET telegram_id = NULL WHERE id = %s", (IT_HEAD,))
    notices.on_created_tx(cur, TASK, 'Disaster', creator_id=REQUESTER, assignee_ids=[ENGINEER], now=T0)
    stats, sent = _run_queue(cur, T0, [200])
    # Руководитель IT без Telegram — dropped без отправки; исполнитель доски — отправлено.
    assert stats == {'sent': 1, 'dropped': 1, 'retry': 0}
    assert sent[0][0] == 1005 and sent[0][1].startswith('🔴 <b>ITH-42 · Нет интернета во всём офисе</b>\n')
    assert sent[0][2] == {'inline_keyboard': [[{'text': 'Открыть заявку',
                                                'url': 'https://example.test/?view=tasks&task=ITH-42'}]]}
    assert _states(cur) == [(IT_HEAD, 'dropped', 0), (BOARD_EXECUTOR, 'sent', 1)]
    assert _run_queue(cur, T0, [])[0] == {'sent': 0, 'dropped': 0, 'retry': 0}, 'отправленное не повторяется'


def test_telegram_queue_stops_on_network_errors_and_gives_up(cur):
    _open(cur, 'Disaster')
    notices.on_created_tx(cur, TASK, 'Disaster', creator_id=REQUESTER, assignee_ids=[ENGINEER], now=T0)
    for attempt in range(1, notices.TELEGRAM_TRIES + 1):
        stats, sent = _run_queue(cur, T0, [ConnectionError('Network is unreachable')])
        assert (stats['retry'], len(sent)) == (1, 1), 'сбой сети — конец пачки, второй не ждём'
        assert _states(cur)[0] == (IT_HEAD, 'failed' if attempt == notices.TELEGRAM_TRIES else 'pending', attempt)
    stats, _ = _run_queue(cur, T0, [403])
    assert stats == {'sent': 0, 'dropped': 1, 'retry': 0}, 'бот заблокирован — dropped'
    assert [item[1] for item in _states(cur)] == ['failed', 'dropped']


def test_telegram_queue_waits_on_429(cur):
    _open(cur, 'Disaster')
    notices.on_created_tx(cur, TASK, 'Disaster', creator_id=REQUESTER, assignee_ids=[ENGINEER], now=T0)
    stats, sent = _run_queue(cur, T0, [429])
    assert stats == {'sent': 0, 'dropped': 0, 'retry': 0} and len(sent) == 1
    assert [item[1:] for item in _states(cur)] == [('pending', 0), ('pending', 0)], 'Telegram просит подождать'


def test_old_pending_after_long_outage_is_dropped_not_sent(cur):
    _open(cur, 'High')
    notices.watch_tx(cur, datetime(2026, 12, 3, 10, 12))
    # Воркер лежал час: реакция давно просрочена — предупреждение «осталось 3 мин» не уходит.
    later = datetime(2026, 12, 3, 11, 12)
    stats, sent = _run_queue(cur, later, [])
    assert (stats['dropped'], sent) == (1, [])
