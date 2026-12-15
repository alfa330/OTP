# -*- coding: utf-8 -*-
"""Ручка «ЭДО водителя» настоящим SQL: хранилище, общий кеш карточек, ключ с областью, вход целиком.

DRIVER_EDO_TEST_PORT — порт локального Postgres (своя схема со случайным именем, в конце удаляется; ни боевых
учёток, ни импорта приложения). Схемы — те же, что на проде: driver_edo, fleet_edm и partner_keys. Запуск:

    DRIVER_EDO_TEST_PORT=55437 python -m pytest tests/test_driver_edo_postgres.py

Sapar, CRM и кабинет Fleet — двойники; ИИН выдуманы.
"""

import contextlib
import json
import os
import threading
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from dial_list.activation_sources import SourceError
from driver_edo import rules, service, store
from driver_edo.schema import init_driver_edo_schema
from partner_keys import keys as partner_keys
from partner_keys import schema as partner_schema

PORT = os.environ.get('DRIVER_EDO_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (DRIVER_EDO_TEST_PORT)')

IIN = '301231500103'
ACCOUNT, PARK = 'a' * 32, 'b' * 32
URL = '/api/edo/external/driver'


class _Db:
    def __init__(self, schema):
        self.schema = schema

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres', connect_timeout=3)
        with conn.cursor() as cur:
            cur.execute('SET search_path TO ' + self.schema + ', public')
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


@pytest.fixture
def db(monkeypatch):
    from fleet_edm.schema import init_fleet_edm_schema
    monkeypatch.setattr(partner_schema, 'schema_is_ready', lambda cursor: True)
    schema = 't_driver_edo_' + uuid.uuid4().hex
    base = _Db(schema)
    admin = base.connect()
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + schema)
        cur.execute('SET search_path TO ' + schema + ', public')
        cur.execute("""CREATE TABLE departments (id integer PRIMARY KEY, name text, code text);
                       CREATE TABLE users (id integer PRIMARY KEY, name text);
                       INSERT INTO departments VALUES (1, 'СЗоВ', 'szov')""")
        partner_schema.init_partner_keys_schema(cur)
        for _start in range(2):                       # старт следующего пода ничего не ломает
            init_fleet_edm_schema(cur)
            init_driver_edo_schema(cur)
    admin.commit()
    try:
        yield base
    finally:
        admin.rollback()
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA ' + schema + ' CASCADE')
        admin.commit()
        admin.close()


def _q(db, sql, params=None):
    with db._get_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else cur.rowcount


def _doc(status, signed=None):
    return {'Status': status, 'DocSignDateByDriver': signed}


class _Crm:
    def __init__(self, accounts=((ACCOUNT, PARK),)):
        self.answer, self.calls = list(accounts), 0

    def accounts(self, iin):
        self.calls += 1
        return self.answer


class _Cabinet:
    def __init__(self, card=('Sapar', '2026-11-01')):
        self.answer, self.calls = card, 0

    def card(self, park_id, driver_id):
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _service(db, documents, *, crm=None, cabinet=None):
    return service.DriverEdo(db, documents=documents, crm=crm or _Crm(), cabinet=cabinet or _Cabinet())


def test_months_and_accounts_survive_and_old_months_are_dropped(db):
    moment = datetime(2026, 12, 15, 9, 30, 1, 234567, tzinfo=timezone.utc)
    months = [date(2026, month, 1) for month in range(3, 11)]
    with db._get_cursor() as cur:
        assert store.load(cur, IIN) == {'months': {}, 'accounts': None, 'accounts_checked_at': None}
        for month in months:
            store.save_months(cur, IIN, {month: {'status': 'signed', 'signed_at': '2026-11-10', 'checked_at': moment}})
        store.save_accounts(cur, IIN, [(ACCOUNT, PARK)])
        state = store.load(cur, IIN)
    assert sorted(state['months']) == months[-store.MONTHS_KEPT:]
    assert state['months'][date(2026, 10, 1)] == {'status': 'signed', 'signed_at': '2026-11-10', 'checked_at': moment}
    assert state['accounts'] == [(ACCOUNT, PARK)] and state['accounts_checked_at'] is not None
    # Новый ответ по месяцу заменяет прежний, остальные на месте; «водителя нет» — тоже ответ, не NULL.
    with db._get_cursor() as cur:
        store.save_months(cur, IIN, {date(2026, 10, 1): {'status': 'expired', 'signed_at': None, 'checked_at': moment}})
        store.save_accounts(cur, IIN, [])
        state = store.load(cur, IIN)
    assert (state['months'][date(2026, 10, 1)]['status'], len(state['months']), state['accounts']) == ('expired', 6, [])


def test_the_question_fills_the_shared_card_cache_and_remembers_the_previous_provider(db):
    last = rules.closed_months(datetime.now(timezone.utc))[0]

    def documents(iin, month):
        return [_doc('НаПодписанииУВодителя')] if month == last else []

    _q(db, """INSERT INTO fleet_edm_card_providers (contractor_id, park_id, provider_name, checked_at)
              VALUES (%s, %s, 'ЦНТ', now() - interval '20 days')""", (ACCOUNT, PARK))
    crm, cabinet = _Crm(), _Cabinet(('Sapar', last.isoformat()))
    edo = _service(db, documents, crm=crm, cabinet=cabinet)
    answer = edo.look(IIN, refresh=True)
    assert (answer['status'], answer['refresh']) == ('ok', 'done')
    assert answer['driver']['sapar_since'] == last.isoformat()
    assert answer['driver']['previous_provider'] == 'ЦНТ'
    assert [(act['provider'], act['status']) for act in answer['acts']] == [
        ('sapar', 'waiting_driver'), ('previous', None), ('previous', None)]
    assert _q(db, 'SELECT provider_name, provider_changed_at, previous_provider_name FROM fleet_edm_card_providers') == [
        ('Sapar', last, 'ЦНТ')]
    # Второй вопрос: Sapar спрашиваем снова, а CRM и кабинет — нет: ответ свежий.
    again = edo.look(IIN, refresh=True)
    assert (crm.calls, cabinet.calls) == (1, 1)
    assert again['driver'] == answer['driver']


def test_the_last_known_statuses_outlive_the_process(db):
    _service(db, lambda iin, month: [_doc('Подписано', '2026-12-05T04:00:00')]).look(IIN, refresh=True)

    def silent(iin, month):
        raise SourceError('Sapar не ответил')

    answer = _service(db, silent, cabinet=_Cabinet(SourceError('429'))).look(IIN, refresh=True)
    assert (answer['status'], answer['refresh'], answer['driver']['on_sapar']) == ('ok', 'failed', True)
    assert {act['status'] for act in answer['acts']} == {'signed'}
    assert {act['signed_at'] for act in answer['acts']} == {'2026-12-05'}
    assert _service(db, silent).look(IIN, refresh=False)['refresh'] == 'skipped'


def test_a_late_card_is_there_for_the_next_question(db):
    gate = threading.Event()

    class Slow(_Cabinet):
        def card(self, park_id, driver_id):
            gate.wait(10)
            return super().card(park_id, driver_id)

    edo = service.DriverEdo(db, documents=lambda iin, month: [], crm=_Crm(), cabinet=Slow(), budget=0.8)
    first = edo.look(IIN, refresh=True)
    assert (first['status'], first['driver']['on_sapar']) == ('ok', None)
    gate.set()
    edo._pools[1].shutdown(wait=True)
    assert _service(db, lambda iin, month: []).look(IIN, refresh=True)['driver']['sapar_since'] == '2026-11-01'


def test_forgotten_drivers_are_cleaned_up(db):
    edo = _service(db, lambda iin, month: [])
    edo.look(IIN, refresh=True)
    _q(db, "UPDATE driver_edo_states SET updated_at = now() - interval '119 days'")
    with db._get_cursor() as cur:
        assert store.cleanup(cur) == 0
    # Вопрос без обновления продлевает жизнь строки: о водителе снова спросили.
    edo.look(IIN, refresh=False)
    assert _q(db, "SELECT updated_at > now() - interval '1 minute' FROM driver_edo_states") == [(True,)]
    _q(db, "UPDATE driver_edo_states SET updated_at = now() - interval '121 days'")
    with db._get_cursor() as cur:
        assert store.cleanup(cur) == 1


def test_the_door_obeys_the_switch_of_the_key(db):
    flask = pytest.importorskip('flask')
    from driver_edo import routes
    from partner_keys import queries as partner_queries
    secret = partner_keys.generate()
    with db._get_cursor() as cur:
        key_id = partner_queries.create_key(cur, name='Syntony', key_hash=partner_keys.digest(secret),
                                            key_mark=partner_keys.mark(secret), scopes=['knowledge'], otp_role='operator',
                                            department_id=1, created_by=None)
    edo = _service(db, lambda iin, month: [_doc('Подписано', '2026-12-05T04:00:00')])
    app = flask.Flask(__name__)
    app.register_blueprint(routes.build_driver_edo_blueprint(db=db, look=edo.look, environ={}))
    client = app.test_client()

    def ask():
        return client.post(URL, json={'iin': IIN, 'refresh': True}, headers={partner_keys.HEADER: secret})

    def switch(*scopes):
        with db._get_cursor() as cur:
            partner_queries.set_scopes(cur, key_id, list(scopes))

    assert (ask().status_code, ask().get_json()['code']) == (403, 'EDO_API_FORBIDDEN')
    switch('knowledge', 'driver_edo')
    response = ask()
    assert (response.status_code, response.get_json()['acts'][0]['status']) == (200, 'signed')
    switch('knowledge')
    assert ask().status_code == 403
    calls = _q(db, 'SELECT scope, endpoint, outcome, http_status, summary, details FROM partner_key_calls')
    assert len(calls) == 1
    assert calls[0][:4] == ('driver_edo', URL, 'ok', 200)
    assert IIN not in json.dumps(calls, ensure_ascii=False)
    assert calls[0][5]['refresh'] == 'done'
    assert timedelta(0) <= datetime.now(timezone.utc) - datetime.fromisoformat(
        response.get_json()['refreshed_at']) < timedelta(minutes=5)
