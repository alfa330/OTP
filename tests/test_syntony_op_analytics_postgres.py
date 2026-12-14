# -*- coding: utf-8 -*-
"""«Аналитика» в «Чатах Syntony» (IC-3) на настоящем Postgres: запрос событий (ключ чата, только чаты
с ответом сотрудника и до его последнего ответа, «unsent», ИИ, передачи, тестовые номера, номера не
ОП, границы суток Алматы), операторы ОП для сопоставления и часы «Учёта часов».

SYNTONY_CHATS_TEST_PORT — порт локального кластера (пароль — PGPASSWORD). Своя схема со случайным
именем, в конце удаляется. Люди и номера выдуманы.

    SYNTONY_CHATS_TEST_PORT=55433 PGPASSWORD=… python -m pytest tests/test_syntony_op_analytics_postgres.py
"""

import contextlib
import json
import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from syntony_chats import op_analytics as A, schema  # noqa: E402

PORT = os.environ.get('SYNTONY_CHATS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (SYNTONY_CHATS_TEST_PORT)')

ALMATY = ZoneInfo('Asia/Almaty')
OP = 'cd824063-38ca-481f-8c54-99b4455d8840'       # номер ОП (verifiers.VERIFIER_CHANNEL_IDS)
OTHER = 'b40df588-75cc-4562-be29-b1e73580fd49'    # номер СЗоВ — не ОП
TEST_PHONE = '77019999999'


class _Db:
    def __init__(self, name):
        self.name = name

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT),
                                user=os.environ.get('SYNTONY_CHATS_TEST_USER', 'postgres'),
                                dbname=os.environ.get('SYNTONY_CHATS_TEST_DB', 'postgres'),
                                connect_timeout=3)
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


@pytest.fixture()
def db():
    name = 'syntony_op_analytics_' + uuid.uuid4().hex[:10]
    admin = _Db('public')
    with admin._get_cursor() as cur:
        cur.execute('CREATE SCHEMA ' + name)
    handle = _Db(name)
    with handle._get_cursor() as cur:
        schema.init_syntony_chats_schema(cur)
        cur.execute('CREATE TABLE directions (id INTEGER PRIMARY KEY, name TEXT, department_id INTEGER)')
        cur.execute("""CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, role TEXT, status TEXT,
                                           direction_id INTEGER)""")
        cur.execute('CREATE TABLE daily_hours (operator_id INTEGER, day DATE, work_time FLOAT NOT NULL DEFAULT 0)')
    try:
        yield handle
    finally:
        with admin._get_cursor() as cur:
            cur.execute('DROP SCHEMA %s CASCADE' % name)


def _conversation(cur, cid, channel, contact, created, *, phone='77070000001', handoff=None):
    cur.execute("""
        INSERT INTO syntony_chat_conversations (id, channel_id, contact_id, contact_phone, created_at, handoff)
        VALUES (%s, %s, %s, %s, %s, %s)
    """, (cid, channel, contact, phone, created,
          json.dumps({'requestedAt': handoff.astimezone(timezone.utc).isoformat()}) if handoff else None))


def _message(cur, mid, cid, direction, sender, created, author=None, deleted=None):
    cur.execute("""
        INSERT INTO syntony_chat_messages (id, conversation_id, direction, sender_type, author_name,
                                           delete_scope, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
    """, (mid, cid, direction, sender, author, deleted, created))


def _local(hh, mm=0, day=25):
    return datetime(2026, 11, day, tzinfo=ALMATY) + timedelta(hours=hh, minutes=mm)


def _is_test(expr):
    return "(%s = '%s')" % (expr, TEST_PHONE)


def test_events_window(db):
    with db._get_cursor() as cur:
        # Один водитель — два диалога на номере ОП: один чат; передача во втором.
        _conversation(cur, 'cv1', OP, 'driver-1', _local(9))
        _conversation(cur, 'cv2', OP, 'driver-1', _local(9, 40), handoff=_local(9, 41))
        _conversation(cur, 'cv3', OP, '', _local(10))                          # без собеседника
        _conversation(cur, 'cv4', OTHER, 'driver-2', _local(10))               # номер не ОП
        _conversation(cur, 'cv5', OP, 'driver-3', _local(10), phone=TEST_PHONE)
        _conversation(cur, 'cv6', OP, 'driver-4', _local(11))                  # вёл только ИИ
        _message(cur, 'm1', 'cv1', 'inbound', 'contact', _local(9))
        _message(cur, 'm2', 'cv1', 'outbound', 'human', _local(9, 2), 'Сейтова Дана')
        _message(cur, 'm3', 'cv2', 'inbound', 'contact', _local(9, 40))
        _message(cur, 'm4', 'cv2', 'outbound', 'ai', _local(9, 41))
        _message(cur, 'm5', 'cv2', 'outbound', 'human', _local(9, 45), 'Сейтова Дана')
        _message(cur, 'm6', 'cv2', 'inbound', 'contact', _local(9, 50))       # после последнего ответа
        _message(cur, 'm7', 'cv2', 'outbound', 'human', _local(9, 46), 'Сейтова Дана', deleted='unsent')
        _message(cur, 'm8', 'cv2', 'outbound', 'system', _local(9, 44))       # служебная строка
        _message(cur, 'm9', 'cv3', 'inbound', 'contact', _local(10))
        _message(cur, 'm10', 'cv3', 'outbound', 'human', _local(10, 1), 'Ким Алия')
        _message(cur, 'm11', 'cv4', 'inbound', 'contact', _local(10))
        _message(cur, 'm12', 'cv4', 'outbound', 'human', _local(10, 1), 'Ким Алия')
        _message(cur, 'm13', 'cv5', 'inbound', 'contact', _local(10))
        _message(cur, 'm14', 'cv5', 'outbound', 'human', _local(10, 1), 'Ким Алия')
        _message(cur, 'm15', 'cv6', 'inbound', 'contact', _local(11))
        _message(cur, 'm16', 'cv6', 'outbound', 'ai', _local(11, 1))
        _message(cur, 'm17', 'cv1', 'inbound', 'contact', _local(-1))         # 23:00 накануне
    with db._get_cursor() as cur:
        events = A.load_events(cur, start=_local(0), end=_local(24), channels={OP}, is_test_sql=_is_test)
    by_id = {event.id: event for event in events}
    # Номер не ОП, тестовый, чат без ответа сотрудника, хвост после ответа, unsent, служебное — нет.
    assert sorted(by_id) == ['handoff-cv2', 'm1', 'm10', 'm2', 'm3', 'm4', 'm5', 'm9']
    assert by_id['m1'].chat == by_id['m3'].chat == (OP, 'driver-1')
    assert by_id['m9'].chat == (OP, 'cv3')
    assert [by_id[key].kind for key in ('m1', 'm2', 'm4')] == [A.CLIENT, A.HUMAN, A.AI]
    assert by_id['handoff-cv2'].kind == A.HANDOFF
    assert by_id['handoff-cv2'].at == _local(9, 41)
    assert by_id['handoff-cv2'].conversation == 'cv2'
    assert by_id['m2'].author == 'Сейтова Дана'

    rows = A.compute(events, {'Сейтова Дана': 11, 'Ким Алия': 13}.get)
    dana = rows[('u', 11)]
    # Чат один (первый ответ — 2 минуты от первой реплики), сообщения — три ушедших ответа минус unsent.
    assert (dana.messages, len(dana.dialogs), dana.responses) == (2, 1, [120.0])
    assert rows[('u', 13)].responses == [60.0]


def test_day_bounds_are_almaty(db):
    with db._get_cursor() as cur:
        _conversation(cur, 'cv1', OP, 'driver-1', _local(23, 50, day=24))
        _message(cur, 'm1', 'cv1', 'inbound', 'contact', _local(23, 50, day=24))
        _message(cur, 'm2', 'cv1', 'outbound', 'human', _local(23, 55, day=24), 'Ким Алия')
        _message(cur, 'm3', 'cv1', 'inbound', 'contact', _local(0, 5))
        _message(cur, 'm4', 'cv1', 'outbound', 'human', _local(0, 6), 'Ким Алия')
    first, last, start, end, _clamped = A.period(date(2026, 11, 25), date(2026, 11, 25), today=date(2026, 12, 2),
                                                 earliest=_local(0, day=1))
    with db._get_cursor() as cur:
        events = A.load_events(cur, start=start, end=end, channels={OP})
    assert sorted(event.id for event in events) == ['m3', 'm4']


def test_chat_days_for_ai_share(db):
    """«Кто отвечал клиентам» (IC-374): чат × сутки Алматы, ответы ИИ и людей, передача — в свои сутки."""
    with db._get_cursor() as cur:
        # Водитель 1: два диалога в одни сутки — один чат; передача во втором, на следующий день он пишет снова.
        _conversation(cur, 'cv1', OP, 'driver-1', _local(9))
        _conversation(cur, 'cv2', OP, 'driver-1', _local(9, 40), handoff=_local(9, 41))
        _conversation(cur, 'cv3', OP, 'driver-2', _local(10))                 # только ИИ
        _conversation(cur, 'cv4', OP, '', _local(11))                         # без собеседника, без ответа
        _conversation(cur, 'cv5', OTHER, 'driver-3', _local(10))              # номер не ОП
        _conversation(cur, 'cv6', OP, 'driver-4', _local(10), phone=TEST_PHONE)
        _conversation(cur, 'cv7', OP, 'driver-5', _local(12))                 # ответ с телефона, без имени
        _message(cur, 'm1', 'cv1', 'inbound', 'contact', _local(9))
        _message(cur, 'm2', 'cv1', 'outbound', 'ai', _local(9, 1))
        _message(cur, 'm3', 'cv2', 'inbound', 'contact', _local(9, 40))
        _message(cur, 'm4', 'cv2', 'outbound', 'ai', _local(9, 41))
        _message(cur, 'm5', 'cv2', 'outbound', 'human', _local(9, 45), 'Сейтова Дана')
        _message(cur, 'm6', 'cv2', 'outbound', 'human', _local(9, 46), 'Сейтова Дана', deleted='unsent')
        _message(cur, 'm7', 'cv2', 'outbound', 'system', _local(9, 47))
        _message(cur, 'm8', 'cv2', 'inbound', 'contact', _local(10, day=26))
        _message(cur, 'm9', 'cv2', 'outbound', 'ai', _local(10, 1, day=26))
        _message(cur, 'm10', 'cv3', 'inbound', 'contact', _local(10))
        _message(cur, 'm11', 'cv3', 'outbound', 'ai', _local(10, 1))
        _message(cur, 'm12', 'cv4', 'inbound', None, _local(11))
        _message(cur, 'm13', 'cv5', 'inbound', 'contact', _local(10))
        _message(cur, 'm14', 'cv6', 'inbound', 'contact', _local(10))
        _message(cur, 'm15', 'cv7', 'inbound', 'contact', _local(12))
        _message(cur, 'm16', 'cv7', 'outbound', 'human', _local(12, 3))
        _message(cur, 'm17', 'cv3', 'inbound', 'contact', _local(23, 55, day=24))  # накануне — вне окна
    with db._get_cursor() as cur:
        days = A.load_chat_days(cur, start=_local(0), end=_local(0, day=27), channels={OP}, is_test_sql=_is_test)
    got = {(row.chat[1], row.day.isoformat()): (row.client, row.ai, row.human, row.handoff) for row in days}
    assert got == {
        ('driver-1', '2026-11-25'): (2, 2, 1, True),     # unsent и служебная — не ответы
        ('driver-1', '2026-11-26'): (1, 1, 0, False),    # передача была вчера — в эти сутки её нет
        ('driver-2', '2026-11-25'): (1, 1, 0, False),
        ('cv4', '2026-11-25'): (1, 0, 0, False),
        ('driver-5', '2026-11-25'): (1, 0, 1, False),
    }
    share = A.ai_share(days)
    assert (share['chats'], share['aiOnly'], share['aiAndHuman'], share['humanOnly'], share['unanswered']) == \
        (5, 2, 1, 1, 1)
    with db._get_cursor() as cur:
        assert A.load_chat_days(cur, start=_local(0), end=_local(24), channels=set()) == []


def test_people_and_hours(db):
    with db._get_cursor() as cur:
        cur.execute("INSERT INTO directions VALUES (71, 'Верификатор', 367), (74, 'Поток', 367), (5, 'Чат', 1)")
        cur.execute("""INSERT INTO users VALUES
            (11, 'Сейтова Дана', 'operator', 'working', 71),
            (12, 'Ахметов Ерлан', 'trainee', 'fired', 74),
            (13, 'Ким Алия', 'sv', 'working', 71),
            (14, 'Чужой Чатник', 'operator', 'working', 5),
            (15, 'Без Направления', 'operator', 'working', NULL)""")
        cur.execute("""INSERT INTO daily_hours VALUES
            (11, '2026-11-24', 8), (11, '2026-11-25', 7.5), (11, '2026-11-26', 8),
            (12, '2026-11-25', 0), (14, '2026-11-25', 9)""")
    with db._get_cursor() as cur:
        people = A.load_people(cur, 367)
        hours = A.load_hours(cur, [11, 12, 99], date(2026, 11, 25), date(2026, 11, 26))
        nothing = A.load_hours(cur, [], date(2026, 11, 25), date(2026, 11, 26))
    # Операторы и стажёры с направлением ОП, уволенные тоже; СВ, чужой отдел и без направления — нет.
    assert sorted(people) == [11, 12]
    assert people[12] == {'name': 'Ахметов Ерлан', 'working': False, 'direction_id': 74, 'direction_name': 'Поток'}
    assert people[11]['working'] is True
    assert hours == {11: 15.5, 12: 0.0}
    assert nothing == {}
