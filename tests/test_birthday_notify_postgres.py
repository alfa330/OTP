# -*- coding: utf-8 -*-
"""Отбивка о днях рождения (IC-2) на настоящем Postgres (BIRTHDAY_NOTIFY_TEST_PORT): кого находит запрос, журнал
отправок, предупреждение об отказе Telegram и ручки /api/birthday_notify.

Правила без базы — tests/test_birthday_notify.py. Только 127.0.0.1, своя схема со случайным именем, в конце она
удаляется. Люди выдуманы.

    BIRTHDAY_NOTIFY_TEST_PORT=55432 python -m pytest tests/test_birthday_notify_postgres.py
"""

import contextlib
import os
import uuid
from datetime import date
from functools import wraps
from types import SimpleNamespace

import pytest
from flask import Flask, jsonify, request

from birthday_notify import queries, routes, rules, schema, service

PORT = os.environ.get('BIRTHDAY_NOTIFY_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (BIRTHDAY_NOTIFY_TEST_PORT)')

TODAY = date(2026, 12, 14)
FRONT, SALES = 909, 367
REGIONS, OSNOVA, ARCHIVED = 37, 5, 6
SUPER, HEAD, SV_BIRTHDAY, NO_TG, FIRED_SUB, SALES_SV = 183, 532, 540, 600, 601, 610
ARMAN, TRAINEE, FIRED, TOMORROW, LEFT, NOT_YET, NO_DATE, OSNOVA_OP, ARCHIVED_OP, LEAP = range(700, 710)

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, code text UNIQUE, name text NOT NULL);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text NOT NULL,
                        status text NOT NULL DEFAULT 'working', department_id integer, telegram_id bigint UNIQUE,
                        birth_date date, city varchar(255));
    CREATE TABLE groups (id integer PRIMARY KEY, name text NOT NULL, department_id integer,
                         status text NOT NULL DEFAULT 'active');
    CREATE TABLE group_operator_memberships (id serial PRIMARY KEY, group_id integer NOT NULL, operator_id integer NOT NULL,
                                             start_date date NOT NULL, end_date date);
    CREATE TABLE group_supervisor_memberships (id serial PRIMARY KEY, group_id integer NOT NULL,
                                               supervisor_id integer NOT NULL, start_date date NOT NULL, end_date date);
    INSERT INTO departments (id, code, name) VALUES (909, 'front_office', 'Фронт офисы'), (367, 'op', 'Отдел продаж');
    INSERT INTO users (id, name, role, status, department_id, telegram_id, birth_date, city) VALUES
        (183, 'Суперова Сара', 'super_admin', 'working', NULL, 1183, '1990-05-01', NULL),
        (532, 'Главный Глеб', 'admin', 'working', 909, 1532, '1988-03-03', NULL),
        (540, 'Именинный Иван', 'sv', 'working', 909, 1540, '1991-12-14', 'Астана'),
        (600, 'Безтелеграмов Борис', 'admin', 'working', 909, NULL, NULL, NULL),
        (601, 'Уволенный Ульян', 'admin', 'fired', 909, 1601, NULL, NULL),
        (610, 'Продажный Пётр', 'sv', 'working', 367, 1610, NULL, NULL),
        (700, 'Аманов Арман', 'operator', 'working', 909, NULL, '1995-12-14', 'Алматы'),
        (701, 'Стажёров Степан', 'trainee', 'working', 909, NULL, '2001-12-14', 'Алматы'),
        (702, 'Ушедший Устин', 'operator', 'fired', 909, NULL, '1990-12-14', NULL),
        (703, 'Завтрашний Захар', 'operator', 'working', 909, NULL, '1992-12-15', NULL),
        (704, 'Перешедший Павел', 'operator', 'working', 909, NULL, '1993-12-14', NULL),
        (705, 'Новенький Нил', 'operator', 'working', 909, NULL, '1994-12-14', NULL),
        (706, 'Бездатный Богдан', 'operator', 'working', 909, NULL, NULL, NULL),
        (707, 'Основной Олжас', 'operator', 'annual_leave', 367, NULL, '1996-12-14', '  '),
        (708, 'Архивный Аркадий', 'operator', 'working', 909, NULL, '1997-12-14', NULL),
        (709, 'Високосный Виктор', 'operator', 'working', 909, NULL, '2000-02-29', 'Тараз');
    INSERT INTO groups (id, name, department_id, status) VALUES
        (37, 'Группа Регионы', 909, 'active'), (5, 'Основа', 367, 'active'), (6, 'Старая группа', 909, 'archived'),
        (8, 'Без отдела', NULL, 'active');
    INSERT INTO group_operator_memberships (group_id, operator_id, start_date, end_date) VALUES
        (37, 700, '2026-01-01', NULL),
        (37, 701, '2026-12-01', NULL),
        (37, 702, '2026-01-01', NULL),
        (37, 703, '2026-01-01', NULL),
        (37, 704, '2026-01-01', '2026-12-13'),
        (37, 705, '2026-12-15', NULL),
        (37, 706, '2026-01-01', NULL),
        (37, 709, '2026-01-01', NULL),
        (5, 707, '2026-01-01', NULL),
        (6, 708, '2026-01-01', NULL);
    INSERT INTO group_supervisor_memberships (group_id, supervisor_id, start_date, end_date) VALUES
        (37, 540, '2026-01-01', NULL);
'''


class _Db:
    def __init__(self, name):
        self.name = name

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT),
                                user=os.environ.get('BIRTHDAY_NOTIFY_TEST_USER', 'postgres'),
                                dbname='postgres', connect_timeout=3)
        with conn.cursor() as cur:
            cur.execute('SET search_path TO ' + self.name)
            cur.execute("SET statement_timeout TO '20s'")
        conn.commit()
        return conn

    @contextlib.contextmanager
    def _get_cursor(self):
        conn = self.connect()
        cur = conn.cursor()
        try:
            yield cur
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
            conn.close()

    def execute(self, sql, params=None):
        with self._get_cursor() as cur:
            cur.execute(sql, params)

    def fetch(self, sql, params=None):
        with self._get_cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


@pytest.fixture
def db():
    import psycopg2
    name = 'bn_' + uuid.uuid4().hex[:12]
    admin = psycopg2.connect(host='127.0.0.1', port=int(PORT),
                             user=os.environ.get('BIRTHDAY_NOTIFY_TEST_USER', 'postgres'), dbname='postgres')
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + name)
    database = _Db(name)
    try:
        database.execute(BASE_DDL)
        with database._get_cursor() as cur:
            schema.init_birthday_notify_schema(cur)
            # Повторный запуск ничего не меняет и не падает.
            schema.init_birthday_notify_schema(cur)
        service._cleaned_on['day'] = None
        yield database
    finally:
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA %s CASCADE' % name)
        admin.close()


def _subscribe(db, user_id, *group_ids):
    with db._get_cursor() as cur:
        for group_id in group_ids:
            queries.set_group(cur, user_id, group_id, True)


def _pending(db, day=TODAY):
    with db._get_cursor() as cur:
        return queries.pending(cur, day, rules.birthday_dates(day))


SCOPES = {SUPER: (True, None), HEAD: (False, FRONT), SV_BIRTHDAY: (False, FRONT), NO_TG: (False, FRONT),
          FIRED_SUB: (False, FRONT), SALES_SV: (False, SALES)}


def _scope_of(user_id, role):
    return SCOPES[user_id]


# ── Кого находит запрос ─────────────────────────────────────────────────────────────────────────────────────


def test_only_todays_birthdays_of_group_members_on_that_day(db):
    _subscribe(db, HEAD, REGIONS)
    rows = _pending(db)
    # Стажёр, уволенный, завтрашний, вышедший из группы вчера, вступающий завтра и без даты — не попадают;
    # СВ группы — попадает: он тоже её сотрудник.
    assert [(row['employee_id'], row['employee_name'], row['city']) for row in rows] == [
        (ARMAN, 'Аманов Арман', 'Алматы'), (SV_BIRTHDAY, 'Именинный Иван', 'Астана')]
    assert {row['user_id'] for row in rows} == {HEAD}
    assert rows[0]['chat_id'] == 1532 and rows[0]['group_department_id'] == FRONT and rows[0]['groups_total'] == 1


def test_subscriber_without_telegram_fired_or_birthday_person_himself(db):
    _subscribe(db, NO_TG, REGIONS)
    _subscribe(db, FIRED_SUB, REGIONS)
    _subscribe(db, SV_BIRTHDAY, REGIONS)
    rows = _pending(db)
    # Без Telegram и уволенному — ничего; именинник-СВ получает коллегу, но не себя.
    assert [(row['user_id'], row['employee_id']) for row in rows] == [(SV_BIRTHDAY, ARMAN)]


def test_archived_group_is_silent_and_not_counted_on_leave_is_still_an_employee(db):
    _subscribe(db, SUPER, REGIONS, OSNOVA, ARCHIVED)
    rows = _pending(db)
    assert sorted(row['employee_id'] for row in rows) == sorted([ARMAN, SV_BIRTHDAY, OSNOVA_OP])
    assert {row['groups_total'] for row in rows} == {2}
    osnova = next(row for row in rows if row['employee_id'] == OSNOVA_OP)
    # Пробелы вместо города — города нет.
    assert osnova['city'] is None


def test_february_29_birthday_comes_on_the_28th_in_a_common_year(db):
    _subscribe(db, HEAD, REGIONS)
    assert [row['employee_id'] for row in _pending(db, date(2027, 2, 28))] == [LEAP]
    assert _pending(db, date(2027, 3, 1)) == []


# ── Рассылка: журнал, повторы, отказ Telegram ───────────────────────────────────────────────────────────────


def _send_recorder(answers=None):
    sent = []

    def send(chat_id, text):
        sent.append((chat_id, text))
        code, description = (answers or {}).get(chat_id, (200, None))
        return SimpleNamespace(status_code=code, json=lambda: {'ok': code == 200, 'description': description})
    return sent, send


def test_round_sends_once_per_day_and_respects_the_scope(db):
    _subscribe(db, HEAD, REGIONS, OSNOVA)       # чужая группа «Основа» у главы — по правилу отдела не видна
    _subscribe(db, SUPER, REGIONS, OSNOVA)
    sent, send = _send_recorder()
    stats = service.send_due(db, TODAY, _scope_of, send)
    assert stats == {'sent': 2, 'dropped': 0, 'retry': 0}
    by_chat = dict(sent)
    assert set(by_chat) == {1183, 1532}
    assert by_chat[1532] == ('🎂 <b>Сегодня день рождения</b>\n'
                             'Аманов Арман — Группа Регионы, Алматы\nИменинный Иван — Группа Регионы, Астана')
    assert 'Основной Олжас — Основа' in by_chat[1183]
    assert 'Основной Олжас' not in by_chat[1532]
    # Второй заход того же дня — тишина.
    sent_again, send_again = _send_recorder()
    assert service.send_due(db, TODAY, _scope_of, send_again) == {'sent': 0, 'dropped': 0, 'retry': 0}
    assert sent_again == []
    marks = db.fetch('SELECT user_id, employee_id, state FROM birthday_notify_sent ORDER BY 1, 2')
    assert marks == [(SUPER, SV_BIRTHDAY, 'sent'), (SUPER, ARMAN, 'sent'), (SUPER, OSNOVA_OP, 'sent'),
                     (HEAD, SV_BIRTHDAY, 'sent'), (HEAD, ARMAN, 'sent')]


def test_group_enabled_later_in_the_day_brings_only_the_new_birthday(db):
    _subscribe(db, SUPER, REGIONS)
    service.send_due(db, TODAY, _scope_of, _send_recorder()[1])
    _subscribe(db, SUPER, OSNOVA)
    sent, send = _send_recorder()
    service.send_due(db, TODAY, _scope_of, send)
    assert len(sent) == 1
    assert sent[0][1] == '🎂 <b>Сегодня день рождения</b>\nОсновной Олжас — Основа'


def test_refused_telegram_is_not_retried_and_shows_on_the_screen_until_relinked(db):
    _subscribe(db, HEAD, REGIONS)
    sent, send = _send_recorder({1532: (400, 'Bad Request: chat not found')})
    assert service.send_due(db, TODAY, _scope_of, send)['dropped'] == 1
    assert service.send_due(db, TODAY, _scope_of, send)['dropped'] == 0
    assert len(sent) == 1
    shown = service.settings(db, HEAD, 'admin', _scope_of)
    assert shown['telegram_linked'] is True and shown['telegram_error'] == 'Bad Request: chat not found'
    # Привязал Telegram заново — старый отказ уже не про него.
    db.execute('UPDATE users SET telegram_id = 2532 WHERE id = %s', (HEAD,))
    assert service.settings(db, HEAD, 'admin', _scope_of)['telegram_error'] is None
    db.execute('UPDATE users SET telegram_id = NULL WHERE id = %s', (HEAD,))
    assert service.settings(db, HEAD, 'admin', _scope_of)['telegram_linked'] is False


def test_later_successful_letter_clears_the_refusal(db):
    _subscribe(db, HEAD, REGIONS)
    service.send_due(db, TODAY, _scope_of, _send_recorder({1532: (403, 'Forbidden: bot was blocked by the user')})[1])
    assert service.settings(db, HEAD, 'admin', _scope_of)['telegram_error']
    # Назавтра день рождения у Захара — письмо прошло, предупреждение ушло само.
    service.send_due(db, date(2026, 12, 15), _scope_of, _send_recorder()[1])
    assert service.settings(db, HEAD, 'admin', _scope_of)['telegram_error'] is None


def test_old_log_rows_are_cleaned(db):
    db.execute("INSERT INTO birthday_notify_sent (user_id, employee_id, day, chat_id, state) VALUES "
               "(532, 700, '2026-10-01', 1532, 'sent'), (532, 700, '2026-12-01', 1532, 'sent')")
    service.send_due(db, TODAY, _scope_of, _send_recorder()[1])
    assert db.fetch('SELECT day FROM birthday_notify_sent ORDER BY day') == [(date(2026, 12, 1),)]


# ── Настройки и ручки ───────────────────────────────────────────────────────────────────────────────────────


def _client(db):
    app = Flask(__name__)

    def require_api_key(handler):
        @wraps(handler)
        def wrapper(*args, **kwargs):
            return handler(*args, **kwargs)
        return wrapper

    def resolve_requester():
        raw = request.headers.get('X-User-Id')
        if not raw:
            return None, None, ('Unauthorized', 401)
        rows = db.fetch('SELECT id, name, NULL, role FROM users WHERE id = %s', (int(raw),))
        return int(raw), rows[0], None

    app.register_blueprint(routes.build_birthday_notify_blueprint(
        db=db, require_api_key=require_api_key, build_cors_preflight_response=lambda: (jsonify({}), 200),
        resolve_requester=resolve_requester, scope_of=_scope_of, bot_username=lambda: 'icore_test_bot'))
    return app.test_client()


def test_head_sees_and_chooses_only_groups_of_his_department(db):
    client = _client(db)
    shown = client.get('/api/birthday_notify', headers={'X-User-Id': str(HEAD)})
    assert shown.status_code == 200
    body = shown.get_json()
    assert [group['id'] for group in body['groups']] == [REGIONS]
    assert body['groups'][0]['department_name'] == 'Фронт офисы'
    assert body['chosen'] == [] and body['telegram_linked'] is True and body['bot_username'] == 'icore_test_bot'

    refused = client.put('/api/birthday_notify', json={'group_id': OSNOVA, 'enabled': True}, headers={'X-User-Id': str(HEAD)})
    assert refused.status_code == 403 and refused.get_json()['code'] == 'BIRTHDAY_NOTIFY_GROUP_FORBIDDEN'
    archived = client.put('/api/birthday_notify', json={'group_id': ARCHIVED, 'enabled': True}, headers={'X-User-Id': str(HEAD)})
    assert archived.status_code == 403

    chosen = client.put('/api/birthday_notify', json={'group_id': REGIONS, 'enabled': True}, headers={'X-User-Id': str(HEAD)})
    assert chosen.status_code == 200 and chosen.get_json()['chosen'] == [REGIONS]
    again = client.put('/api/birthday_notify', json={'group_id': REGIONS, 'enabled': True}, headers={'X-User-Id': str(HEAD)})
    assert again.get_json()['chosen'] == [REGIONS]
    off = client.put('/api/birthday_notify', json={'group_id': REGIONS, 'enabled': False}, headers={'X-User-Id': str(HEAD)})
    assert off.get_json()['chosen'] == []

    bad = client.put('/api/birthday_notify', json={'group_id': REGIONS}, headers={'X-User-Id': str(HEAD)})
    assert bad.status_code == 400
    assert client.get('/api/birthday_notify').status_code == 401


def test_global_admin_sees_every_active_group_by_department(db):
    body = _client(db).get('/api/birthday_notify', headers={'X-User-Id': str(SUPER)}).get_json()
    assert [(group['id'], group['department_name']) for group in body['groups']] == [
        (OSNOVA, 'Отдел продаж'), (REGIONS, 'Фронт офисы'), (8, None)]


def test_each_person_sets_only_himself(db):
    client = _client(db)
    client.put('/api/birthday_notify', json={'group_id': REGIONS, 'enabled': True}, headers={'X-User-Id': str(SUPER)})
    assert client.get('/api/birthday_notify', headers={'X-User-Id': str(HEAD)}).get_json()['chosen'] == []
    assert db.fetch('SELECT user_id, group_id FROM birthday_notify_groups') == [(SUPER, REGIONS)]
