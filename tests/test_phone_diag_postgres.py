# -*- coding: utf-8 -*-
"""Журнал iCORE Phone на сервере (phone_diag/) — на настоящем Postgres.

SQL пакета живой: схема со случайным именем, в ней — своя таблица пакета и минимальные users/departments
(список телефонов берёт из них ФИО и отдел), в конце схема удаляется. Полный путь — через настоящие ручки
(Flask test client): телефон присылает два куска, суперадмин скачивает день. Люди и номера выдуманы.

    PHONE_DIAG_TEST_PORT=5432 python -m pytest tests/test_phone_diag_postgres.py
"""
import base64
import contextlib
import os
import uuid
from datetime import datetime

import pytest
from flask import Flask

from phone_diag import crypto, logtext, routes, schema, store

PORT = os.environ.get('PHONE_DIAG_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (PHONE_DIAG_TEST_PORT)')


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setenv('JWT_SECRET', 'test-jwt-secret')
    monkeypatch.delenv(crypto.ENV_KEY, raising=False)

DDL = '''
    CREATE TABLE departments (id INTEGER PRIMARY KEY, name TEXT);
    CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, login TEXT, sip_number TEXT, status TEXT,
                        department_id INTEGER);
    INSERT INTO departments VALUES (367, 'Отдел продаж');
    INSERT INTO users VALUES (412, 'Тестова Анна', 'testova', '6766', 'working', 367),
                             (413, 'Прежняя Учётка', 'old6766', '6766', 'fired', 367),
                             (500, 'Другой Оператор', 'other', '6150', 'working', 367);
'''

DAY1 = (
    "2026-11-29 12:34:32.235 [stat] профиль статусов: прежний набор (без группы)\r\n"
    "2026-11-29 12:42:37.100 [pjsip] 12:42:37.100   pjsua_core.c  .RX 1073 bytes Request msg INVITE/cseq=1:\r\n"
    'From: "QueueTest+77000000001" <sip:+77000000001@10.0.0.1>;tag=a\r\n'
    "--end msg--\r\n"
    "2026-11-29 12:42:37.137 [call] ОТКАЗ входящему 486 Busy: Do Not Disturb (DND=1 denyIncoming=button) от +77000000001\r\n"
)
DAY2 = "2026-12-01 09:19:38.049 [stat] применяем «Активный»: DND=0\r\n"


@contextlib.contextmanager
def _cursor(schema_name):
    import psycopg2
    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres', connect_timeout=3)
    cur = conn.cursor()
    try:
        cur.execute("SET statement_timeout TO '10s'")
        cur.execute('SET search_path TO ' + schema_name)
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


class PgDb:
    def __init__(self, schema_name):
        self.schema_name = schema_name

    def _get_cursor(self):
        return _cursor(self.schema_name)


@pytest.fixture
def db():
    name = 'phone_diag_' + uuid.uuid4().hex[:10]
    with _cursor('public') as cur:
        cur.execute('CREATE SCHEMA ' + name)
    try:
        with _cursor(name) as cur:
            cur.execute(DDL)
            assert schema.apply(cur) is True
        yield PgDb(name)
    finally:
        with _cursor('public') as cur:
            cur.execute('DROP SCHEMA %s CASCADE' % name)


def _insert(cur, user_id=412, machine='RM87', file_id='F1', offset=0, text=DAY1, version='3.22.72'):
    raw = text.encode('utf-8')
    first, last = logtext.line_span(raw)
    sealed = crypto.seal(logtext.gzip_bytes(raw), crypto.aad(user_id, machine, file_id, offset))
    return store.insert_chunk(cur, user_id=user_id, machine=machine, win_user='a.testova', version=version,
                              file_name='icore-diag.log', file_id=file_id, file_offset=offset,
                              raw_bytes=len(raw), first_at=first, last_at=last, body_sealed=sealed)


def test_open_body_of_the_first_dev_deploy_is_dropped_by_the_migration(db):
    # 01.12.2026 первая выкладка на dev создала таблицу с открытым body_gz; переход убирает и строки, и колонку.
    with db._get_cursor() as cur:
        cur.execute('DROP TABLE icore_phone_diag_chunks')
        cur.execute('''
            CREATE TABLE icore_phone_diag_chunks (
                id BIGSERIAL PRIMARY KEY, user_id INTEGER NOT NULL, machine TEXT NOT NULL DEFAULT '',
                win_user TEXT NOT NULL DEFAULT '', phone_version TEXT NOT NULL DEFAULT '',
                file_name TEXT NOT NULL DEFAULT '', file_id TEXT NOT NULL DEFAULT '',
                file_offset BIGINT NOT NULL DEFAULT 0, raw_bytes INTEGER NOT NULL, first_line_at TIMESTAMP,
                last_line_at TIMESTAMP, body_gz BYTEA NOT NULL, received_at TIMESTAMPTZ NOT NULL DEFAULT NOW())''')
        cur.execute("INSERT INTO icore_phone_diag_chunks (user_id, raw_bytes, body_gz) VALUES (412, 3, 'abc')")
        assert not schema.is_complete(cur)
        assert schema.apply(cur) is True
        assert schema.is_complete(cur)
        cur.execute('SELECT COUNT(*) FROM icore_phone_diag_chunks')
        assert cur.fetchone()[0] == 0, 'открытые строки первой выкладки удалены'
        cur.execute("SELECT attname FROM pg_attribute WHERE attrelid = 'icore_phone_diag_chunks'::regclass "
                    "AND attnum > 0 AND NOT attisdropped AND attname LIKE 'body%'")
        assert [r[0] for r in cur.fetchall()] == ['body_sealed']
        assert _insert(cur) is True


def test_schema_on_a_complete_database_runs_no_ddl(db):
    with db._get_cursor() as cur:
        assert schema.is_complete(cur)
        assert schema.apply(cur) is False


def test_same_piece_from_the_same_machine_is_one_row(db):
    with db._get_cursor() as cur:
        assert _insert(cur) is True
        assert _insert(cur) is False
        assert _insert(cur, offset=len(DAY1.encode('utf-8'))) is True
        assert _insert(cur, machine='RM90') is True, 'другая машина — другой файл'
        assert _insert(cur, file_id='') is True and _insert(cur, file_id='') is True, 'без file_id повтор не ищем'
        cur.execute('SELECT COUNT(*) FROM icore_phone_diag_chunks')
        assert cur.fetchone()[0] == 5
        assert store.received_bytes_since(cur, 412) == 5 * len(DAY1.encode('utf-8'))
        assert store.received_bytes_since(cur, 500) == 0


def test_old_pieces_are_pruned_by_received_time(db):
    with db._get_cursor() as cur:
        _insert(cur)
        _insert(cur, offset=1000)
        cur.execute("UPDATE icore_phone_diag_chunks SET received_at = NOW() - INTERVAL '8 days' WHERE file_offset = 0")
        assert store.prune(cur, 7) == 1
        cur.execute('SELECT file_offset FROM icore_phone_diag_chunks')
        assert [row[0] for row in cur.fetchall()] == [1000]


def test_phones_days_and_window(db):
    with db._get_cursor() as cur:
        _insert(cur, version='3.22.71')
        _insert(cur, offset=5000, text=DAY2, version='3.22.72')
        _insert(cur, user_id=500, machine='RM90', file_id='F9')
        phones = {p['user_id']: p for p in store.phones(cur, 7)}
        assert phones[412]['name'] == 'Тестова Анна' and phones[412]['department'] == 'Отдел продаж'
        assert (phones[412]['version'], phones[412]['machine'], phones[412]['sip_number']) == ('3.22.72', 'RM87', '6766')
        days = store.days(cur, 412)
        assert [d['date'] for d in days] == ['2026-12-01', '2026-11-29']
        assert days[1]['first_line_at'] == datetime(2026, 11, 29, 12, 34, 32, 235000)
        chunks = store.chunks_between(cur, 412, *logtext.day_window('2026-11-29'))
        assert [c['file_offset'] for c in chunks] == [0]
        assert store.chunks_between(cur, 412, *logtext.day_window('2026-11-30')) == []


def test_users_by_number_and_who_uploads(db):
    with db._get_cursor() as cur:
        assert {u['id'] for u in store.find_users(cur, sip='6766')} == {412, 413}
        assert [u['id'] for u in store.find_users(cur, login='TESTOVA')] == [412]
        assert [u['id'] for u in store.find_users(cur, user_id=500)] == [500]
        _insert(cur, user_id=413, machine='RM10', file_id='F10')
        assert set(store.last_upload_by_user(cur, [412, 413])) == {413}
        assert routes.resolve_user(cur, {'sip': '6766'})['id'] == 413


def _client(db, monkeypatch, who):
    schema._reset_for_tests()
    monkeypatch.setattr(routes, '_maybe_prune', lambda db_: None)
    for name in ('ICORE_PHONE_DIAG_UPLOAD', 'ICORE_PHONE_DIAG_DAILY_MB', 'ICORE_PHONE_DIAG_INTERVAL_SEC'):
        monkeypatch.delenv(name, raising=False)
    app = Flask(__name__)
    for bp in routes.build_phone_diag_blueprints(
            db=db, require_api_key=lambda f: f, preflight=lambda: ('', 204),
            resolve_requester=lambda: (who['id'], (who['id'], 'Имя', 'login', who['role']), None),
            is_super_admin=lambda requester_id, requester: requester[3] == 'super_admin'):
        app.register_blueprint(bp)
    return app.test_client()


def _post(client, part, offset):
    return client.post('/api/operator/phone_diag', json={
        'data': base64.b64encode(part).decode('ascii'), 'file': 'icore-diag.log', 'file_id': 'F1',
        'offset': offset, 'machine': 'RM87', 'win_user': 'a.testova', 'version': '3.22.72'}).get_json()


def test_over_midnight_and_a_longer_repeat_on_real_sql(db, monkeypatch):
    who = {'id': 412, 'role': 'operator'}
    client = _client(db, monkeypatch, who)
    raw = (DAY1 + DAY2).encode('utf-8')
    assert _post(client, raw, 0)['stored'] is True
    longer = raw + '2026-12-01 09:20:00.000 [call] ещё строка\r\n'.encode('utf-8')
    assert _post(client, longer, 0)['stored'] is True
    assert _post(client, longer, 0)['duplicate'] is True
    with db._get_cursor() as cur:
        cur.execute('SELECT file_offset, raw_bytes, first_line_at::date FROM icore_phone_diag_chunks ORDER BY file_offset')
        rows = [(r[0], r[1], r[2].isoformat()) for r in cur.fetchall()]
        day1 = len(DAY1.encode('utf-8'))
        assert rows == [(0, day1, '2026-11-29'), (day1, len(raw) - day1, '2026-12-01'),
                        (len(raw), len(longer) - len(raw), '2026-12-01')]
        assert store.piece_length(cur, 'RM87', 'F1', day1) == len(raw) - day1
        assert store.previous_line_at(cur, 'RM87', 'F1', len(raw)) == datetime(2026, 12, 1, 9, 19, 38, 49000)
    who['role'] = 'super_admin'
    days = {d['date']: d for d in client.get('/api/admin/phone-diag/days?sip=6766').get_json()['days']}
    assert days['2026-11-29']['last_line_at'] == '2026-11-29T12:42:37.137000', 'день кончается своей строкой'
    assert days['2026-12-01']['first_line_at'] == '2026-12-01T09:19:38.049000'


def test_phone_upload_to_super_admin_download_end_to_end(db, monkeypatch):
    who = {'id': 412, 'role': 'operator'}
    client = _client(db, monkeypatch, who)

    raw = logtext.UTF8_BOM + DAY1.encode('utf-8')
    # Граница куска — внутри строки телефона нельзя (телефон режет по концу строки), но внутри дампа — можно.
    cut = raw.index(b'From: ')
    head, tail = raw[:cut], raw[cut:]
    for offset, part in ((0, head), (len(head), tail)):
        response = client.post('/api/operator/phone_diag', json={
            'data': base64.b64encode(part).decode('ascii'), 'file': 'icore-diag.log', 'file_id': 'F1',
            'offset': offset, 'machine': 'RM87', 'win_user': 'a.testova', 'version': '3.22.72'})
        assert response.status_code == 200 and response.get_json()['stored'] is True

    who['role'] = 'super_admin'
    days = client.get('/api/admin/phone-diag/days?sip=6766').get_json()
    assert days['user']['id'] == 412 and days['days'][0]['date'] == '2026-11-29'
    full = client.get('/api/admin/phone-diag/log?sip=6766&date=2026-11-29')
    assert full.status_code == 200
    text = full.get_data().decode('utf-8-sig')
    assert text.splitlines()[0] == '==== машина RM87 · a.testova · iCORE Phone 3.22.72 ===='
    assert text.split('\n', 1)[1] == DAY1, 'два куска склеились в исходный журнал без BOM и без пропусков'
    phone = client.get('/api/admin/phone-diag/log?sip=6766&date=2026-11-29&view=phone').get_data().decode('utf-8-sig')
    assert 'QueueTest' not in phone and 'ОТКАЗ входящему' in phone and 'прежний набор' in phone
    listing = client.get('/api/admin/phone-diag/phones?q=анна').get_json()
    assert [item['user_id'] for item in listing['items']] == [412]
    assert listing['retention_days'] == 7
    with db._get_cursor() as cur:
        # В базе — только шифротекст: ни строк журнала, ни номеров открытым текстом.
        cur.execute("SELECT string_agg(encode(body_sealed, 'escape'), '') FROM icore_phone_diag_chunks")
        stored_text = cur.fetchone()[0]
        assert 'QueueTest' not in stored_text and '77000000001' not in stored_text
        cur.execute('SELECT admin_id, user_id, view, lines FROM icore_phone_diag_access ORDER BY id')
        assert [(r[0], r[1], r[2]) for r in cur.fetchall()] == [(412, 412, 'all'), (412, 412, 'phone')]
