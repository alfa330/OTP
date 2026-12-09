# -*- coding: utf-8 -*-
"""«Статусы ОП в iCORE Phone» для партнёров — настоящим SQL, от события до подписанной доставки.

PHONE_STATUSES_TEST_PORT — порт локального Postgres (своя схема со случайным именем, в конце
удаляется; ни боевых учёток, ни импорта приложения). Запуск:

    PGPASSWORD=verify PHONE_STATUSES_TEST_PORT=55433 python -m pytest tests/test_phone_statuses_postgres.py

Что сторожится:
* прошлый статус человека — только события телефона: без фаз звонка, без рабочего места «Чатов ОП»
  в браузере (wzws-), без выгрузок (без client_event_id) и действий; при равном времени — по id;
* событие уходит одной строкой очереди на подписку, только сотруднику ОП и только при смене статуса;
  отозванному ключу, ключу без области и выключенной подписке — нет;
* «нет связи с телефоном» и «связь восстановлена» обхода пульса — со своей причиной;
* доставка: тело — конверт partner_keys с data события, подпись HMAC сходится, строка — done;
* список текущих: работающие сотрудники ОП с событием телефона за неделю, по ФИО;
* ручки на живой схеме: подписка и список.

Люди выдуманы.
"""
import contextlib
import hashlib
import hmac
import json
import os
import uuid
from datetime import datetime, timedelta

import pytest

from partner_keys import keys as partner_keys
from partner_keys import schema as partner_schema
from partner_keys import webhooks as partner_webhooks
from phone_statuses import queries, routes, rules
from phone_statuses import service as service_mod

PORT = os.environ.get('PHONE_STATUSES_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (PHONE_STATUSES_TEST_PORT)')

OP, SZOV = 10, 20
DANA, ERLAN, FIRED, SAULE, ALIYA = 42, 43, 44, 51, 45
KEY = 'otpk_FAKE-phone-statuses-pg-key-0123456789-abcdef'
SECRET = 'receiver-secret-0123456789abcdef'
URL = 'https://receiver.example/icore/statuses'
DAY = datetime(2026, 12, 9)

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, name text NOT NULL, code text);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, email text, role text,
                        status text NOT NULL DEFAULT 'working', department_id integer);
    CREATE TABLE operator_status_events (
        id BIGSERIAL PRIMARY KEY,
        operator_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        event_at TIMESTAMP NOT NULL,
        event_date DATE NOT NULL,
        status_key VARCHAR(128) NOT NULL,
        state_note VARCHAR(255) NULL,
        event_kind VARCHAR(16) NOT NULL DEFAULT 'status' CHECK (event_kind IN ('status', 'action')),
        imported_by INTEGER NULL,
        is_authoritative BOOLEAN NOT NULL DEFAULT FALSE,
        client_event_id VARCHAR(64) NULL
    );
    CREATE INDEX idx_operator_status_events_operator_time ON operator_status_events(operator_id, event_at);
    INSERT INTO departments (id, name, code) VALUES (10, 'Отдел продаж', 'op'), (20, 'СЗоВ', 'szov');
    INSERT INTO users (id, name, email, role, status, department_id) VALUES
        (42, 'Исходова Дана', 'Dana@Example.kz', 'operator', 'working', 10),
        (43, 'Автодозвонов Ерлан', 'erlan@example.kz', 'operator', 'working', 10),
        (44, 'Ушедший Олжас', 'olzhas@example.kz', 'operator', 'fired', 10),
        (45, 'Браузерова Алия', 'aliya@example.kz', 'operator', 'working', 10),
        (51, 'Заботина Сауле', 'saule@example.kz', 'operator', 'working', 20);
'''


class _Db:
    def __init__(self, schema):
        self.schema = schema

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres',
                                connect_timeout=3)
        with conn.cursor() as cur:
            cur.execute('SET search_path TO ' + self.schema)
            cur.execute("SET statement_timeout TO '10s'")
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

    def event(self, operator_id, at, key, *, note=None, client='guid', kind='status'):
        """Событие как его кладёт append_operator_status_event. client='guid' — GUID телефона."""
        client_id = str(uuid.uuid4()) if client == 'guid' else client
        with self._get_cursor() as cur:
            cur.execute(
                'INSERT INTO operator_status_events (operator_id, event_at, event_date, status_key, state_note, '
                'event_kind, client_event_id) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id',
                (operator_id, at, at.date(), key, note, kind, client_id))
            return int(cur.fetchone()[0])

    def outbox(self):
        with self._get_cursor() as cur:
            cur.execute('SELECT event, payload, state FROM partner_webhook_outbox ORDER BY id')
            return [(event, payload if isinstance(payload, dict) else json.loads(payload), state)
                    for event, payload, state in cur.fetchall()]


@pytest.fixture
def db(monkeypatch):
    # Проверка ключа смотрит таблицы в public (partner_keys.schema), а тест — в своей схеме.
    monkeypatch.setattr(partner_schema, 'schema_is_ready', lambda cursor: True)
    schema = 't_phone_statuses_' + uuid.uuid4().hex
    base = _Db(schema)
    admin = base.connect()
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + schema)
        cur.execute('SET search_path TO ' + schema)
        cur.execute(BASE_DDL)
        partner_schema.init_partner_keys_schema(cur)
        cur.execute(
            "INSERT INTO partner_keys (name, key_hash, key_mark, scopes) VALUES (%s, %s, %s, %s) RETURNING id",
            ('Syntony', partner_keys.digest(KEY), partner_keys.mark(KEY), ['knowledge', 'op_phone_statuses']))
        base.key_id = int(cur.fetchone()[0])
    try:
        yield base
    finally:
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA ' + schema + ' CASCADE')
        admin.close()


def _subscribe(db, events=()):
    with db._get_cursor() as cur:
        return partner_webhooks.upsert_subscription(cur, db.key_id, 'op_phone_statuses', url=URL, secret=SECRET,
                                                    events=list(events))


def _service(db):
    groups = {DANA: {'status_group': 'yar'}, ERLAN: {'status_group': 'potok'}}
    return service_mod.PhoneStatusesService(
        db, groups=lambda ids, day: {i: groups[i] for i in ids if i in groups}, subscribers_ttl=0,
        now=lambda: DAY.replace(hour=16))


def _tail(svc, db, operator_id, at, key, note=None, client='guid'):
    event_id = db.event(operator_id, at, key, note=note, client=client)
    return svc.on_status_event(operator_id, key, note, at, {'duplicate': False, 'event_id': event_id})


def test_previous_status_is_the_phone_one(db):
    db.event(DANA, DAY.replace(hour=10), 'исход')
    db.event(DANA, DAY.replace(hour=10, minute=1), 'соединение')
    db.event(DANA, DAY.replace(hour=10, minute=2), 'занят')
    db.event(DANA, DAY.replace(hour=10, minute=3), 'перерыв', client='wzws-browser-1')
    db.event(DANA, DAY.replace(hour=10, minute=4), 'transfer chat', kind='action')
    db.event(DANA, DAY.replace(hour=10, minute=5), 'тренинг', client=None)
    db.event(DANA, DAY.replace(hour=11), 'перерыв')                    # позже события — не прошлое
    at = DAY.replace(hour=10, minute=6)
    event_id = db.event(DANA, at, 'исход')
    with db._get_cursor() as cur:
        person = queries.subject(cur, DANA, at, event_id)
    assert (person['id'], person['name'], person['email']) == (DANA, 'Исходова Дана', 'Dana@Example.kz')
    assert person['previous']['status_key'] == 'исход'
    assert person['previous']['event_at'] == DAY.replace(hour=10)
    with db._get_cursor() as cur:
        assert queries.status_since(cur, DANA, person['previous']) == DAY.replace(hour=10)
    # Равное время: прошлое — событие с меньшим id, само событие — нет.
    tie = db.event(DANA, at, 'тренинг')
    with db._get_cursor() as cur:
        assert queries.subject(cur, DANA, at, tie)['previous']['status_key'] == 'исход'
        assert queries.subject(cur, DANA, at, tie + 1)['previous']['status_key'] == 'тренинг'
        assert queries.subject(cur, SAULE, at, event_id) is None            # не ОП
        assert queries.subject(cur, 999, at, event_id) is None
        assert queries.subject(cur, ERLAN, at, event_id)['previous'] is None


def test_events_reach_the_queue_only_on_a_change(db):
    svc = _service(db)
    _subscribe(db)
    assert _tail(svc, db, DANA, DAY.replace(hour=9), 'исход') == 1          # начало смены
    assert _tail(svc, db, DANA, DAY.replace(hour=9, minute=5), 'соединение') == 0
    assert _tail(svc, db, DANA, DAY.replace(hour=9, minute=6), 'занят') == 0
    assert _tail(svc, db, DANA, DAY.replace(hour=9, minute=8), 'исход') == 0   # после звонка — не смена
    assert _tail(svc, db, DANA, DAY.replace(hour=10), 'перерыв') == 1
    assert _tail(svc, db, DANA, DAY.replace(hour=10, minute=15), 'исход') == 1
    assert _tail(svc, db, DANA, DAY.replace(hour=11), 'офлайн', note='авто') == 1
    assert _tail(svc, db, SAULE, DAY.replace(hour=11), 'перерыв') == 0       # СЗоВ — не ОП
    assert _tail(svc, db, ALIYA, DAY.replace(hour=11), 'перерыв', client='wzws-x') == 1  # хвост решает вызывающий
    rows = db.outbox()
    assert [(event, payload['status'], state) for event, payload, state in rows] == [
        ('status.changed', 'outbound', 'ready'), ('status.changed', 'break', 'ready'),
        ('status.changed', 'outbound', 'ready'), ('status.changed', 'idle', 'ready'),
        ('status.changed', 'break', 'ready')]
    first, pause, back, kick = rows[0][1], rows[1][1], rows[2][1], rows[3][1]
    assert first['previous'] is None
    # В «Исходе» с 09:00, а не с повтора после звонка в 09:08.
    assert pause['previous'] == {'status': 'outbound', 'status_label': 'Исход',
                                 'at': '2026-12-09T09:00:00.000+05:00'}
    assert first['operator'] == {'id': DANA, 'name': 'Исходова Дана', 'email': 'dana@example.kz',
                                 'group': 'yar', 'group_label': 'ЯР'}
    assert back['previous'] == {'status': 'break', 'status_label': 'Перерыв', 'at': '2026-12-09T10:00:00.000+05:00'}
    assert (back['at'], back['state'], back['reason']) == ('2026-12-09T10:15:00.000+05:00', 'working', None)
    assert (kick['status_label'], kick['state'], kick['reason']) == ('Офлайн', 'off', 'idle_timeout')


def test_liveness_close_and_restore_carry_their_reason(db):
    svc = _service(db)
    _subscribe(db)
    _tail(svc, db, ERLAN, DAY.replace(hour=9), 'автодозвон')
    assert _tail(svc, db, ERLAN, DAY.replace(hour=9, minute=40), 'выключен', note='нет связи с телефоном',
                 client='liveness-off-20261209093000') == 1
    assert _tail(svc, db, ERLAN, DAY.replace(hour=9, minute=40, second=1), 'автодозвон', note='связь восстановлена',
                 client='liveness-on-20261209094000') == 1
    statuses = [(p['status'], p['reason'], p['operator']['group']) for _e, p, _s in db.outbox()]
    assert statuses == [('autodial', None, 'potok'), ('offline', 'no_connection', 'potok'),
                        ('autodial', 'connection_restored', 'potok')]


def test_no_live_subscription_no_queue(db):
    svc = _service(db)
    assert _tail(svc, db, DANA, DAY.replace(hour=9), 'исход') == 0          # подписки нет
    sub = _subscribe(db, events=['status.changed'])
    with db._get_cursor() as cur:
        cur.execute('UPDATE partner_webhooks SET enabled = FALSE WHERE id = %s', (sub['id'],))
    assert _tail(svc, db, DANA, DAY.replace(hour=10), 'перерыв') == 0
    with db._get_cursor() as cur:
        cur.execute('UPDATE partner_webhooks SET enabled = TRUE WHERE id = %s', (sub['id'],))
        cur.execute("UPDATE partner_keys SET scopes = ARRAY['knowledge'] WHERE id = %s", (db.key_id,))
    assert _tail(svc, db, DANA, DAY.replace(hour=11), 'тренинг') == 0
    with db._get_cursor() as cur:
        cur.execute("UPDATE partner_keys SET scopes = ARRAY['op_phone_statuses'], revoked_at = now() "
                    "WHERE id = %s", (db.key_id,))
    assert _tail(svc, db, DANA, DAY.replace(hour=12), 'перерыв') == 0
    assert db.outbox() == []


class _Response:
    def __init__(self, status_code):
        self.status_code = status_code
        self.headers = {}

    def close(self):
        pass


def test_delivery_is_signed_and_done(db):
    svc = _service(db)
    _subscribe(db)
    _tail(svc, db, DANA, DAY.replace(hour=9), 'исход')
    sent = []

    def transport(url, data=None, headers=None, **kwargs):
        sent.append((url, data, headers))
        return _Response(200)

    assert partner_webhooks.process_once(db, transport=transport) is True
    url, body, headers = sent[0]
    assert url == URL
    assert headers['X-Partner-Event'] == 'status.changed'
    expected = 'sha256=' + hmac.new(SECRET.encode(), (headers['X-Partner-Timestamp'] + '.').encode() + body,
                                    hashlib.sha256).hexdigest()
    assert hmac.compare_digest(headers['X-Partner-Signature'], expected)
    envelope = json.loads(body.decode('utf-8'))
    assert (envelope['event'], envelope['id']) == ('status.changed', headers['Idempotency-Key'])
    assert (envelope['data']['status'], envelope['data']['operator']['id']) == ('outbound', DANA)
    assert 'Исходова Дана' in body.decode('utf-8')                         # кириллица без \\u
    assert [state for _e, _p, state in db.outbox()] == ['done']


def test_sql_reads_words_like_python(db):
    words = ['готов', 'исход', 'перезвон', 'автодозвон', 'перерыв', 'тех причина', 'tech.break', 'тех_причина',
             'технический перерыв', 'status-tech-break', 'тренинг', 'офлайн', 'выключен', 'онлайн', 'вход',
             'закрытие чатов', 'busy']
    with db._get_cursor() as cur:
        assert queries.codes_of(cur, words) == {word: rules.code_of(word) for word in words}


def test_status_since_is_when_it_began(db):
    # «Исход» с 09:00, повторы после звонков в 09:08 и 09:30; перерыв с 10:00 — повторов нет.
    for at, key in ((9, 'исход'), ((9, 5), 'соединение'), ((9, 6), 'занят'), ((9, 8), 'исход'),
                    ((9, 30), 'исход'), (10, 'перерыв')):
        hour, minute = at if isinstance(at, tuple) else (at, 0)
        db.event(DANA, DAY.replace(hour=hour, minute=minute), key)
    at = DAY.replace(hour=10)
    with db._get_cursor() as cur:
        cur.execute("SELECT id FROM operator_status_events WHERE operator_id = %s AND event_at = %s", (DANA, at))
        pause = cur.fetchone()[0]
        previous = queries.subject(cur, DANA, at, pause)['previous']
        since = queries.status_since(cur, DANA, previous)
    assert (previous['event_at'], since) == (DAY.replace(hour=9, minute=30), DAY.replace(hour=9))
    # Вчерашний «Исход» до «выключен» в начало сегодняшнего не считается.
    db.event(ERLAN, DAY - timedelta(hours=20), 'исход')
    db.event(ERLAN, DAY - timedelta(hours=19), 'выключен')
    db.event(ERLAN, DAY.replace(hour=9), 'исход')
    db.event(ERLAN, DAY.replace(hour=9, minute=40), 'исход')
    since = {row['id']: row['since'] for row in _rows(db, DAY - timedelta(days=7))}
    assert since == {DANA: DAY.replace(hour=10), ERLAN: DAY.replace(hour=9)}
    # Причина — у события, которым вошли в статус: связь вернулась в 11:00, повтор после звонка — без неё.
    db.event(ERLAN, DAY.replace(hour=10, minute=50), 'выключен', note='нет связи с телефоном', client='liveness-off-1')
    db.event(ERLAN, DAY.replace(hour=11), 'исход', note='связь восстановлена', client='liveness-on-1')
    db.event(ERLAN, DAY.replace(hour=11, minute=20), 'исход')
    erlan = {row['id']: row for row in _rows(db, DAY - timedelta(days=7))}[ERLAN]
    assert (erlan['start_key'], erlan['start_note'], erlan['since'], erlan['event_at']) == (
        'исход', 'связь восстановлена', DAY.replace(hour=11), DAY.replace(hour=11, minute=20))


def _rows(db, since):
    with db._get_cursor() as cur:
        return queries.current(cur, since)


def test_current_statuses(db):
    svc = _service(db)
    db.event(DANA, DAY.replace(hour=9), 'исход')
    db.event(DANA, DAY.replace(hour=10), 'перерыв')
    db.event(DANA, DAY.replace(hour=10, minute=5), 'соединение')          # фаза — не статус
    db.event(ERLAN, DAY - timedelta(days=1), 'выключен')
    db.event(ERLAN, DAY - timedelta(days=9), 'автодозвон')
    db.event(FIRED, DAY.replace(hour=9), 'исход')                         # уволен — нет в списке
    db.event(ALIYA, DAY.replace(hour=9), 'готов', client='wzws-1')        # только браузер — нет в списке
    db.event(SAULE, DAY.replace(hour=9), 'готов')                         # СЗоВ — нет в списке
    payload = svc.current()
    assert payload['generated_at'] == '2026-12-09T16:00:00.000+05:00'
    assert [(item['operator']['name'], item['status'], item['at']) for item in payload['operators']] == [
        ('Автодозвонов Ерлан', 'offline', '2026-12-08T00:00:00.000+05:00'),
        ('Исходова Дана', 'break', '2026-12-09T10:00:00.000+05:00')]
    # Неделю молчавшего телефона в списке нет.
    with db._get_cursor() as cur:
        assert [row['id'] for row in queries.current(cur, DAY - timedelta(hours=12))] == [DANA]


def test_routes_on_the_live_schema(db):
    from flask import Flask
    svc = _service(db)
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(routes.build_phone_statuses_blueprint(db=db, service=svc, environ={}))
    http = app.test_client()
    headers = {partner_keys.HEADER: KEY}
    db.event(DANA, DAY.replace(hour=10), 'перерыв')
    listing = http.get('/api/phone-statuses', headers=headers).get_json()
    assert [item['status'] for item in listing['operators']] == ['break']
    saved = http.put('/api/phone-statuses/webhook', headers=headers, json={'url': URL, 'secret': SECRET})
    assert saved.status_code == 200 and 'secret' not in saved.get_json()
    assert http.post('/api/phone-statuses/webhook/test', headers=headers).get_json() == {'status': 'queued',
                                                                                          'event': 'ping'}
    assert [event for event, _p, _s in db.outbox()] == ['ping']
    assert http.get('/api/phone-statuses/webhook', headers=headers).get_json()['subscription']['deliveries'] == {
        'ready': 1, 'done': 0, 'failed': 0}
    assert _tail(svc, db, DANA, DAY.replace(hour=10, minute=30), 'исход') == 1
    with db._get_cursor() as cur:
        cur.execute('SELECT count(*) FROM partner_key_calls WHERE scope = %s', ('op_phone_statuses',))
        assert cur.fetchone()[0] == 3                              # список, подписка и проверка — в журнале
    assert http.delete('/api/phone-statuses/webhook', headers=headers).get_json() == {'status': 'deleted'}
    assert rules.EVENTS == ('status.changed',)
