# -*- coding: utf-8 -*-
"""Линия СЗоВ на станции — настоящим SQL: от суток моста до строк «Биллинга» и часов.

SZOV_STATION_TEST_PORT — порт локального Postgres (своя схема со случайным именем, в конце удаляется;
ни боевых учёток, ни сети). Запуск:

    SZOV_STATION_TEST_PORT=55571 python -m pytest tests/test_szov_station_postgres.py

Что сторожится:
* таблица СЗоВ заводится копией `cdr_touches` — со всеми её колонками, ключом и индексами;
* сутки и живое приращение моста делятся по отделам, запрос ОП звонков СЗоВ не видит;
* «Биллинг» считает теми же правилами, что по Oktell: короткий сброс — потерянный, брошенный на
  приветствии — нет, разговор — звонок целиком, SL — принят не позже порога;
* парк и линия — по очереди, а у сброса на приветствии без очереди — по номеру;
* тестовые номера не входят ни в одну цифру (в этих запросах `%` экранирован дважды: они с параметрами);
* «Операторы»: звонки по номеру станции, состояния — из iCORE Phone, логин Oktell номером не считается;
* первый рабочий день линии — не день пробных звонков.

Люди и номера выдуманы (учебный блок 7xx555xxxx), линии — из cdr/zones.py.
"""
import os
import uuid
from datetime import date, datetime, timedelta

import pytest

PORT = os.environ.get('SZOV_STATION_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (SZOV_STATION_TEST_PORT)')

DAY = date(2026, 12, 18)
TEST_PHONE = '7015550099'
ANNA, BOLAT, OKTELL_ONLY, SELLER, FORMER = 11, 12, 13, 21, 14

BASE_DDL = '''
    CREATE TABLE test_phone_numbers (phone_key TEXT PRIMARY KEY);
    CREATE TABLE departments (id integer PRIMARY KEY, name text, code text);
    CREATE TABLE users (id integer PRIMARY KEY, name text, role text, status text, department_id integer, sip_number text);
    CREATE TABLE operator_status_events (
        id BIGSERIAL PRIMARY KEY, operator_id INTEGER NOT NULL, event_at TIMESTAMP NOT NULL, event_date DATE NOT NULL,
        status_key VARCHAR(128) NOT NULL, state_note VARCHAR(255), event_kind VARCHAR(16) NOT NULL DEFAULT 'status',
        imported_by INTEGER, is_authoritative BOOLEAN NOT NULL DEFAULT FALSE, client_event_id VARCHAR(64));
    INSERT INTO departments VALUES (1, 'СЗоВ', 'szov'), (367, 'Отдел продаж', 'op');
    INSERT INTO users VALUES
        (11, 'Линейная Анна', 'operator', 'working', 1, '1001'),
        (12, 'Линейный Болат', 'operator', 'working', 1, '1002'),
        (13, 'Октеллов Данияр', 'operator', 'working', 1, '6650'),
        (14, 'Ушедшая Вера', 'operator', 'fired', 1, '1001'),
        (21, 'Продавцов Ержан', 'operator', 'working', 367, '6650');
'''


@pytest.fixture()
def cursor():
    import psycopg2
    from cdr import schema

    name = 'szov_st_%s' % uuid.uuid4().hex[:10]
    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres', connect_timeout=5)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("SET client_encoding TO 'UTF8'")
    cur.execute('CREATE SCHEMA %s' % name)
    cur.execute('SET search_path TO %s' % name)
    cur.execute(BASE_DDL)
    cur.execute('INSERT INTO test_phone_numbers VALUES (%s)', (TEST_PHONE,))
    schema.init_cdr_schema(cur)
    try:
        yield cur
    finally:
        cur.execute('DROP SCHEMA %s CASCADE' % name)
        conn.close()


@pytest.fixture(autouse=True)
def _schema_path(monkeypatch):
    """Готовность таблицы раздел спрашивает в схеме public, а тест живёт в своей."""
    from szov_station import rows
    monkeypatch.setattr(rows, 'ready', lambda cursor: True)


_seq = iter(range(1, 100000))


def call(kind, *, at='10:00:00', queue='3101', ext='1001', phone='7015550001', line='7470951111', wait=5, talk=60,
         whole=None, day=DAY, queued=True):
    """Касание, каким его присылает мост."""
    from cdr import touches as t
    types = {'in': (t.TYPE_IN, 'принят'), 'lost': (t.TYPE_IN_MISSED, 'потерян'),
             'greet': (t.TYPE_IN_BEFORE_QUEUE, t.RESULT_BEFORE_QUEUE), 'out': (t.TYPE_OUT, 'отвечен')}
    call_type, result = types[kind]
    started = '%s %s' % (day.isoformat(), at)
    talking = talk if kind in ('in', 'out') else 0
    total = whole if whole is not None else (20 + (wait or 0) + talking)
    return {'linkedid': '17%05d.1' % next(_seq), 'phone': phone, 'started_at': started,
            'answered_at': started if talking else None, 'ext': ext if kind in ('in', 'out') else '',
            'call_type': call_type, 'result': result, 'talk_seconds': talking, 'dial_seconds': total,
            'queue': '' if kind in ('greet', 'out') else queue, 'recording_url': None, 'legs': 2,
            'queued_at': started if queued and kind in ('in', 'lost') else None,
            'wait_seconds': wait if queued and kind in ('in', 'lost') else None,
            'talk_measured_seconds': talking if kind == 'in' else None, 'hangup_side': '', 'ring_ms': None,
            'line_number': line}


def store(cursor, calls, day=DAY):
    from cdr import queries
    return queries.store_day(cursor, day, calls)


def count(cursor, table):
    cursor.execute('SELECT COUNT(*) FROM ' + table)
    return cursor.fetchone()[0]


# ── хранение ──────────────────────────────────────────────────────────────────

def test_szov_table_is_a_full_copy(cursor):
    def columns(table):
        cursor.execute("SELECT column_name, data_type, is_nullable FROM information_schema.columns"
                       " WHERE table_schema = current_schema() AND table_name = %s ORDER BY 1", (table,))
        return cursor.fetchall()

    def indexes(table):
        cursor.execute('SELECT COUNT(*) FROM pg_indexes WHERE schemaname = current_schema() AND tablename = %s', (table,))
        return cursor.fetchone()[0]
    assert columns('cdr_touches_szov') == columns('cdr_touches')
    assert indexes('cdr_touches_szov') == indexes('cdr_touches') >= 5


def test_a_day_is_split_and_op_queries_do_not_see_szov(cursor):
    from cdr import queries
    stored = store(cursor, [call('in'), call('lost'), call('in', queue='3010', ext='6650', line='7005550100')])
    assert stored == {'op': 1, 'szov': 2}
    assert (count(cursor, 'cdr_touches'), count(cursor, 'cdr_touches_szov')) == (1, 2)
    assert [row['ext'] for row in queries.day_touches_compact(cursor, DAY)] == ['6650']
    assert len(queries.day_touches_compact(cursor, DAY, table='cdr_touches_szov')) == 2
    # Повторная присылка суток не удваивает и убирает исчезнувшее.
    store(cursor, [call('in')])
    assert (count(cursor, 'cdr_touches'), count(cursor, 'cdr_touches_szov')) == (0, 1)


def test_a_call_found_its_queue_later_and_changed_the_department(cursor):
    from cdr import queries
    first = call('in', queue='', ext='', line='7005550100', queued=False)
    queries.store_live(cursor, DAY, [first])
    assert (count(cursor, 'cdr_touches'), count(cursor, 'cdr_touches_szov')) == (1, 0)
    queries.store_live(cursor, DAY, [dict(first, queue='3101', ext='1001')])
    assert (count(cursor, 'cdr_touches'), count(cursor, 'cdr_touches_szov')) == (0, 1)
    removed = queries.delete_everywhere(cursor, DAY, [first])
    assert (removed, count(cursor, 'cdr_touches_szov')) == (1, 0)


# ── «Биллинг», отбивка, ресурсы ───────────────────────────────────────────────

def billing_day(cursor):
    """Amanat: принят в срок, принят поздно, короткий сброс, потерянный; Dongelek: принят; сброс на приветствии
    с очередью (Join Announcement) и без неё; тестовый номер и исходящий."""
    store(cursor, [
        call('in', at='10:05:00', wait=5, talk=100),                                    # целиком 125
        call('in', at='10:30:00', wait=40, talk=60),                                    # целиком 120, SL мимо
        call('lost', at='10:40:00', wait=2),                                            # короткий сброс — потерян
        call('lost', at='11:10:00', wait=90),
        call('in', at='11:20:00', queue='3102', line='7470939729', ext='1002', wait=10, talk=30),
        call('lost', at='11:30:00', queued=False, whole=15),                            # не дослушал приветствие
        call('greet', at='11:40:00', whole=9),
        call('in', at='10:06:00', phone=TEST_PHONE, talk=999),
        call('out', at='12:00:00', ext='1001', talk=45),
    ])


def test_billing_by_park(cursor):
    from szov_station import rows
    billing_day(cursor)
    out = {row['taxi_park']: row for row in rows.billing_rows(cursor, DAY, DAY, 0, 1439, 20)
           for _ in [0]}
    assert set(out) == {'Amanat', 'Dongelek'}
    parts = [row for row in rows.billing_rows(cursor, DAY, DAY, 0, 1439, 20) if row['taxi_park'] == 'Amanat']
    total = {name: sum(row[name] for row in parts) for name in
             ('arrived', 'served', 'served_sl', 'greet_drop', 'talk_seconds', 'wait_ok_seconds', 'wait_lost_seconds')}
    assert total == {'arrived': 4, 'served': 2, 'served_sl': 1, 'greet_drop': 2, 'talk_seconds': 125 + 120,
                     'wait_ok_seconds': 45, 'wait_lost_seconds': 92}
    assert out['Dongelek']['report_date'] == '2026-12-18'
    assert out['Dongelek']['line_number'] == ''


def test_billing_by_line_and_time_window(cursor):
    from szov_station import rows
    billing_day(cursor)
    lines = {row['line_number'] for row in rows.billing_rows(cursor, DAY, DAY, 0, 1439, 20, 'line')}
    assert lines == {'7470951111', '7470939729'}
    window = rows.billing_rows(cursor, DAY, DAY, 10 * 60, 10 * 60 + 59, 20)
    assert sum(row['arrived'] for row in window) == 3
    by_hour = rows.billing_rows(cursor, DAY, DAY, 0, 1439, 20, 'hour')
    assert sorted((row['report_hour'], row['arrived']) for row in by_hour if row['arrived']) == [(10, 3), (11, 1), (11, 1)]


def test_builders_of_the_portal_take_the_rows(cursor):
    """Строки идут в прежний построитель отчёта — вместе со строками Oktell."""
    import ast
    from tests import source_cache
    from szov_station import rows
    billing_day(cursor)
    ours = rows.hourly_rows(cursor, DAY, 20)
    assert [(row['hh'], row['arrived'], row['served'], row['lost'], row['greet_drop'], row['served_sl']) for row in ours] == [
        (10, 3, 2, 1, 0, 1), (11, 2, 1, 1, 2, 1)]
    fields = set(ours[0]) - {'hh'}
    tree = source_cache.tree(source_cache.monolith_flat_path())
    reader = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name == '_szov_broadcast_hourly_rows')
    wanted = {node.args[0].value for node in ast.walk(reader)
              if isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'get'
              and getattr(node.func.value, 'id', '') == 'item' and node.args}
    assert wanted - {'hh'} <= fields, 'отбивка читает поле, которого строки станции не дают'


def test_resource_rows_are_one_per_hour(cursor):
    from szov_station import rows
    billing_day(cursor)
    out = rows.resource_rows(cursor, DAY, DAY)
    assert [(row['report_date'], row['hour'], row['received_calls'], row['accepted_calls']) for row in out] == [
        ('2026-12-18', 10, 3, 2), ('2026-12-18', 11, 2, 1)]
    assert out[0]['talk_time_seconds'] == 245
    assert out[1]['greeting_abandoned'] == 2


def test_detail_page_and_export_agree(cursor):
    from szov_station import rows
    billing_day(cursor)
    total, moment = rows.detail_count(cursor, DAY, DAY, 0, 1439)
    everything = rows.detail_rows(cursor, DAY, DAY, 0, 1439)
    assert total == len(everything) == 7
    pages = [rows.detail_rows(cursor, DAY, DAY, 0, 1439, page, 3, moment) for page in (1, 2, 3)]
    assert [row for page in pages for row in page] == everything
    assert everything[0]['occurred_at'] > everything[-1]['occurred_at']
    assert {row['park'] for row in everything} == {'Amanat', 'Dongelek'}
    assert sum(row['ivr_drop'] for row in everything) == 2
    assert sum(row['queue_drop'] for row in everything) == 2
    assert [row['id'] for row in everything] == list(range(1, 8))
    # Звонок, пришедший после снимка, страниц не сдвигает.
    from cdr import queries
    queries.store_live(cursor, DAY, [call('in', at='18:00:00')])
    assert rows.detail_count(cursor, DAY, DAY, 0, 1439, moment)[0] == 7
    assert rows.detail_count(cursor, DAY, DAY, 0, 1439)[0] == 8


# ── звонки на оценку ──────────────────────────────────────────────────────────

def test_calls_for_review_come_from_the_table_of_the_department(cursor):
    """Номер 1001 — оператор СЗоВ: его звонков в касаниях ОП нет, а выборка ОП чужих не видит."""
    from cdr import queries, touches
    mine, short, foreign = (call('in', talk=90), call('in', at='11:00:00', talk=8),
                            call('in', queue='3010', ext='6650', line='7005550100', talk=90))
    tester, silent = call('in', phone=TEST_PHONE, talk=90), call('in', at='12:00:00', talk=90)
    for item in (mine, short, foreign, tester):
        item['recording_url'] = 'http://192.168.0.1/q-3101-%s-20261218-100000-%s.wav' % (item['phone'], item['linkedid'])
    store(cursor, [mine, short, foreign, tester, silent])
    kinds = [touches.TYPE_IN, touches.TYPE_OUT]

    def person(ext, **kw):
        return [row['linkedid'] for row in queries.sample_operator_calls(cursor, ext, DAY, DAY, kinds, 30, 0, **kw)]

    def day(exts, **kw):
        return [row['linkedid'] for row in queries.sample_day_calls(cursor, exts, DAY, kinds, 30, 0, **kw)]
    assert person('1001', zone='szov') == day(['1001'], zone='szov') == [mine['linkedid']]
    assert person('1001') == day(['1001']) == []
    assert person('6650') == day(['6650']) == [foreign['linkedid']]
    assert person('1001', zone='szov', phone_suffix=mine['phone'][-7:]) == [mine['linkedid']]
    row = queries.sample_operator_calls(cursor, '1001', DAY, DAY, kinds, 30, 0, zone='szov')[0]
    assert touches.recording_belongs_to(row['recording_url'], '1001', row['phone'], row['linkedid'])


# ── «Операторы» и часы ────────────────────────────────────────────────────────

def phone_event(cursor, operator_id, at, key):
    moment = datetime.fromisoformat('%s %s' % (DAY.isoformat(), at))
    cursor.execute('INSERT INTO operator_status_events (operator_id, event_at, event_date, status_key, client_event_id)'
                   ' VALUES (%s, %s, %s, %s, %s)', (operator_id, moment, moment.date(), key, str(uuid.uuid4())))


def test_oktell_login_is_not_a_station_number(cursor):
    """До переноса в карточке лежал логин Oktell 6650 — на станции это номер продавца."""
    from szov_station import rows
    assert set(rows.people(cursor)) == {ANNA, BOLAT, FORMER}
    assert rows._by_ext(rows.people(cursor))['1001'] == ANNA, 'номер уволенного — у того, кому его отдали'


def test_operator_rows_take_calls_and_phone_states(cursor):
    from szov_station import rows
    billing_day(cursor)
    for at, key in (('10:00:00', 'готов'), ('10:05:20', 'занят'), ('10:07:00', 'готов'), ('10:20:00', 'перерыв'),
                    ('10:29:00', 'готов'), ('13:00:00', 'выключен')):
        phone_event(cursor, ANNA, at, key)
    calls, states = rows.operator_rows(cursor, DAY, DAY, 0, 1439, datetime(2026, 12, 19, 12, 0))
    by_name = {row['operator_name']: row for row in calls}
    assert set(by_name) == {'Линейная Анна', 'Линейный Болат'}
    anna = by_name['Линейная Анна']
    assert (anna['served_in'], anna['served_out']) == (2, 1)
    assert (anna['call_in_seconds'], anna['call_out_seconds']) == (160, 45)
    assert anna['handle_in_seconds'] == 245
    assert [row['operator_name'] for row in states] == ['Линейная Анна']
    assert states[0]['pause_seconds'] == 540
    assert states[0]['wait_seconds'] > 0


def test_hours_count_calls_of_the_line(cursor):
    from szov_station import rows
    billing_day(cursor)
    assert rows.call_counts(cursor, DAY, DAY) == {(ANNA, '2026-12-18'): 3, (BOLAT, '2026-12-18'): 1}
    assert rows.covered_days(cursor, DAY - timedelta(days=3), DAY) == [DAY]
