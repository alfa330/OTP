# -*- coding: utf-8 -*-
"""Раздел «Шаттл» на настоящем Postgres (SHUTTLE_TEST_PORT): новые и обработанные,
«Выгрузить» (в том числе два нажатия одновременно), журнал и откат, ручки /api/shuttle.

Правила без базы — tests/test_shuttle.py. Только 127.0.0.1, своя схема со случайным
именем, в конце она удаляется. Водители и сотрудники выдуманы.

    SHUTTLE_TEST_PORT=5432 python -m pytest tests/test_shuttle_postgres.py
"""

import contextlib
import json
import os
import threading
import uuid
from functools import wraps
from io import BytesIO

import pytest
from flask import Flask, jsonify
from openpyxl import load_workbook

from shuttle import queries, routes, schema

PORT = os.environ.get('SHUTTLE_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (SHUTTLE_TEST_PORT)')

SUPER, SV, HEAD, OPERATOR, SV_OP = 1, 2, 3, 4, 5
SHUTTLE = queries.SCENARIO_KEY

# Ровно то, что нужно разделу от «Обращений» и пользователей: внешние ключи и
# столбцы, которые он читает.
BASE_DDL = '''
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL);
    CREATE TABLE crm_tickets (
        id serial PRIMARY KEY,
        scenario_key varchar(64),
        answers jsonb NOT NULL DEFAULT '{}'::jsonb,
        client_name varchar(255),
        client_phone varchar(64),
        status varchar(16) NOT NULL DEFAULT 'open',
        created_by_name varchar(255),
        created_at timestamp NOT NULL
    );
    INSERT INTO users (id, name) VALUES
        (1, 'Суперова Сара'), (2, 'Супервайзерова Света'), (3, 'Главная Галина'),
        (4, 'Операторов Олег'), (5, 'Продажный Пётр');
'''

CTX = {
    SUPER: {'user_id': SUPER, 'name': 'Суперова Сара', 'role': 'super_admin'},
    SV: {'user_id': SV, 'name': 'Супервайзерова Света', 'role': 'sv', 'department_code': 'szov'},
    HEAD: {'user_id': HEAD, 'name': 'Главная Галина', 'role': 'admin', 'department_code': 'szov',
           'headed_department_ids': [10], 'headed_department_codes': ['szov']},
    OPERATOR: {'user_id': OPERATOR, 'name': 'Операторов Олег', 'role': 'operator', 'department_code': 'szov'},
    SV_OP: {'user_id': SV_OP, 'name': 'Продажный Пётр', 'role': 'sv', 'department_code': 'op'},
}


class _Db:
    def __init__(self, name):
        self.name = name

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT),
                                user=os.environ.get('SHUTTLE_TEST_USER', 'postgres'),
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

    def fetch(self, sql, params=None):
        with self._get_cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


@pytest.fixture
def db():
    import psycopg2
    name = 'shuttle_' + uuid.uuid4().hex[:12]
    admin = psycopg2.connect(host='127.0.0.1', port=int(PORT),
                             user=os.environ.get('SHUTTLE_TEST_USER', 'postgres'), dbname='postgres')
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + name)
    database = _Db(name)
    try:
        with database._get_cursor() as cur:
            cur.execute(BASE_DDL)
            schema.init_shuttle_schema(cur)
            # Повторный запуск ничего не меняет и не падает.
            schema.init_shuttle_schema(cur)
        yield database
    finally:
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA %s CASCADE' % name)
        admin.close()


def _ticket(db, name, *, at, scenario=SHUTTLE, status='open', driver_id='0253F79A86D14B7AB9AC1D5D3017BE47'):
    answers = {'driver_id': driver_id, 'driver_name': name, 'driver_licence': '0012345',
               'driver_car': 'Hyundai Staria · 123ABC02', 'driver_park': 'Tez Taxi',
               'contact_number': '+7 701 123 45 67'}
    with db._get_cursor() as cur:
        cur.execute(
            'INSERT INTO crm_tickets (scenario_key, answers, client_name, status, created_by_name, created_at) '
            'VALUES (%s, %s, %s, %s, %s, %s) RETURNING id',
            (scenario, json.dumps(answers), name, status, 'Операторов Олег', at))
        return cur.fetchone()[0]


def _board(db):
    with db._get_cursor() as cur:
        return (queries.counters(cur), [i['id'] for i in queries.list_new(cur)],
                [i['id'] for i in queries.list_done(cur, limit=50)])


def _export(db, user=SV):
    with db._get_cursor() as cur:
        return queries.export_new(cur, user_id=user, user_name=CTX[user]['name'])


# ── Доска и выгрузка ──────────────────────────────────────────────────────────

def test_new_first_then_processed_and_export_moves_all_new(db):
    first = _ticket(db, 'Первый Пётр', at='2026-12-15 09:00')
    second = _ticket(db, 'Второй Василий', at='2026-12-15 10:00')
    _ticket(db, 'Чужая тематика', at='2026-12-15 10:30', scenario='parcel_location')
    cancelled = _ticket(db, 'Отменённый Олжас', at='2026-12-15 11:00', status='cancelled')

    counters, new, done = _board(db)
    # Отменённое оператором регистрировать не нужно; чужая тематика — не наша.
    assert counters == {'new': 2, 'done': 0}
    assert new == [second, first], 'свежие сверху'
    assert done == []

    export_id, _at = _export(db)
    counters, new, done = _board(db)
    assert counters == {'new': 0, 'done': 2}
    assert new == []
    assert done == [second, first]
    assert cancelled not in done

    # Новое после выгрузки — снова в «Новых», выгруженное остаётся обработанным.
    third = _ticket(db, 'Третий Тимур', at='2026-12-15 12:00')
    counters, new, done = _board(db)
    assert counters == {'new': 1, 'done': 2}
    assert new == [third]

    with db._get_cursor() as cur:
        items = queries.export_items(cur, export_id)
        exported = queries.get_export(cur, export_id)
    assert [i['id'] for i in items] == [first, second], 'в файле — по порядку поступления'
    assert exported['items_count'] == 2
    assert exported['created_by_name'] == 'Супервайзерова Света'
    assert items[0]['driver_id'] == '0253f79a86d14b7ab9ac1d5d3017be47', 'id — строчными, как во Флите'


def test_nothing_new_leaves_no_empty_export_in_journal(db):
    assert _export(db) is None
    _ticket(db, 'Один Олег', at='2026-12-15 09:00')
    assert _export(db) is not None
    assert _export(db) is None
    with db._get_cursor() as cur:
        assert len(queries.journal(cur, limit=10)) == 1


def test_two_supervisors_pressing_at_once_never_share_a_ticket(db):
    """Первый ещё не закоммитил — второй ждёт индекса и не получает уже забранного."""
    for hour in range(9, 14):
        _ticket(db, 'Водитель %d' % hour, at='2026-12-15 %02d:00' % hour)

    first_conn = db.connect()
    first = first_conn.cursor()
    made = queries.export_new(first, user_id=SV, user_name='Супервайзерова Света')
    assert made is not None

    result = {}

    def second():
        result['made'] = _export(db, user=HEAD)

    thread = threading.Thread(target=second)
    thread.start()
    thread.join(0.5)
    assert thread.is_alive(), 'второй ждёт первого на уникальном индексе'
    first_conn.commit()
    first_conn.close()
    thread.join(10)
    assert result['made'] is None, 'второму не осталось ничего'

    rows = db.fetch('SELECT ticket_id, COUNT(*) FROM shuttle_export_items WHERE active GROUP BY 1')
    assert len(rows) == 5 and all(count == 1 for _t, count in rows)
    assert db.fetch('SELECT COUNT(*) FROM shuttle_exports')[0][0] == 1


# ── Откат ─────────────────────────────────────────────────────────────────────

def test_rollback_returns_tickets_to_new_and_journal_remembers(db):
    first = _ticket(db, 'Первый Пётр', at='2026-12-15 09:00')
    second = _ticket(db, 'Второй Василий', at='2026-12-15 10:00')
    export_id, _at = _export(db)

    with db._get_cursor() as cur:
        assert queries.rollback(cur, export_id, user_id=SUPER, user_name='Суперова Сара') == 2
    with db._get_cursor() as cur:
        assert queries.rollback(cur, export_id, user_id=SUPER, user_name='Суперова Сара') is None, \
            'второе нажатие ничего не делает'

    counters, new, done = _board(db)
    assert counters == {'new': 2, 'done': 0}
    assert new == [second, first]

    with db._get_cursor() as cur:
        entry = queries.journal(cur, limit=10)[0]
        # Файл откатанной выгрузки остаётся — каким его получил СВ.
        assert [i['id'] for i in queries.export_items(cur, export_id)] == [first, second]
    assert entry['rolled_back_by_name'] == 'Суперова Сара'
    assert entry['rolled_back_at'] is not None
    assert entry['items_count'] == 2

    # Вернувшиеся уходят в следующую выгрузку.
    again, _at = _export(db, user=HEAD)
    assert again != export_id
    counters, _new, done = _board(db)
    assert counters == {'new': 0, 'done': 2}
    with db._get_cursor() as cur:
        assert [i['id'] for i in queries.export_items(cur, again)] == [first, second]


def test_deleted_ticket_leaves_the_count_in_journal(db):
    ticket = _ticket(db, 'Удалённый Ульян', at='2026-12-15 09:00')
    export_id, _at = _export(db)
    with db._get_cursor() as cur:
        cur.execute('DELETE FROM crm_tickets WHERE id = %s', (ticket,))
    with db._get_cursor() as cur:
        assert queries.export_items(cur, export_id) == []
        assert queries.get_export(cur, export_id)['items_count'] == 1


# ── Ручки ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def client(db, monkeypatch):
    who = {'id': SV}
    monkeypatch.setattr(queries, 'load_access_context', lambda cur, user_id: dict(CTX[user_id]))

    def require_api_key(handler):
        @wraps(handler)
        def wrapper(*args, **kwargs):
            return handler(*args, **kwargs)
        return wrapper

    patched = []

    def text_warning(stream, sqref, sheet_path='xl/worksheets/sheet1.xml'):
        patched.append(sqref)
        return stream

    app = Flask(__name__)
    app.register_blueprint(routes.build_shuttle_blueprint(
        db=db, require_api_key=require_api_key,
        build_cors_preflight_response=lambda: (jsonify({}), 200),
        resolve_requester=lambda: (who['id'], None, None),
        excel_text_warning=text_warning,
    ))
    test_client = app.test_client()
    test_client.who = who
    test_client.patched = patched
    return test_client


def test_who_opens_the_section(client):
    for user, status in ((SV, 200), (HEAD, 200), (SUPER, 200), (OPERATOR, 403), (SV_OP, 403)):
        client.who['id'] = user
        assert client.get('/api/shuttle/board').status_code == status, user


def test_export_gives_the_file_to_whoever_pressed(client, db):
    _ticket(db, 'Первый Пётр', at='2026-12-15 09:00')
    _ticket(db, 'Второй Василий', at='2026-12-15 10:00')

    board = client.get('/api/shuttle/board').get_json()
    assert board['counters'] == {'new': 2, 'done': 0}
    assert board['capabilities'] == {'export': True, 'journal': False, 'rollback': False}
    assert board['new'][0]['created_at'] == '2026-12-15T10:00:00'

    response = client.post('/api/shuttle/exports')
    assert response.status_code == 200
    assert 'Content-Disposition' in response.headers['Access-Control-Expose-Headers']
    assert response.headers['X-Shuttle-Export-Count'] == '2'
    assert 'attachment' in response.headers['Content-Disposition']
    assert client.patched == ['D2:D3 E2:E3 H2:H3']

    sheet = load_workbook(BytesIO(response.data)).active
    rows = list(sheet.iter_rows(values_only=True))
    assert rows[0] == ('№ обращения', 'Дата обращения', 'ФИО водителя', 'driver_id', 'Номер ВУ',
                       'Машина', 'Таксопарк', 'Телефон водителя', 'Завёл обращение')
    assert [row[2] for row in rows[1:]] == ['Первый Пётр', 'Второй Василий']
    assert rows[1][4] == '0012345', 'ВУ текстом — ведущие нули на месте'
    assert sheet.cell(row=2, column=2).number_format == 'dd.mm.yyyy hh:mm'

    board = client.get('/api/shuttle/board').get_json()
    assert board['counters'] == {'new': 0, 'done': 2}
    assert board['done'][0]['exported_by_name'] == 'Супервайзерова Света'

    second = client.post('/api/shuttle/exports')
    assert second.status_code == 409
    assert second.get_json()['code'] == 'SHUTTLE_NOTHING_NEW'


def test_journal_and_rollback_are_for_super_admins_only(client, db):
    _ticket(db, 'Первый Пётр', at='2026-12-15 09:00')
    client.post('/api/shuttle/exports')
    export_id = int(db.fetch('SELECT id FROM shuttle_exports')[0][0])

    for user in (SV, HEAD):
        client.who['id'] = user
        assert client.get('/api/shuttle/exports').status_code == 403
        assert client.get('/api/shuttle/exports/%d/file' % export_id).status_code == 403
        assert client.post('/api/shuttle/exports/%d/rollback' % export_id).status_code == 403

    client.who['id'] = SUPER
    journal = client.get('/api/shuttle/exports').get_json()
    assert [entry['id'] for entry in journal['items']] == [export_id]
    assert journal['items'][0]['rolled_back_at'] is None
    assert client.get('/api/shuttle/exports/%d/file' % export_id).status_code == 200

    rolled = client.post('/api/shuttle/exports/%d/rollback' % export_id)
    assert rolled.status_code == 200
    assert rolled.get_json()['returned'] == 1
    assert rolled.get_json()['export']['rolled_back_by_name'] == 'Суперова Сара'
    again = client.post('/api/shuttle/exports/%d/rollback' % export_id)
    assert again.status_code == 409
    assert client.post('/api/shuttle/exports/999/rollback').status_code == 404

    board = client.get('/api/shuttle/board').get_json()
    assert board['counters'] == {'new': 1, 'done': 0}
    assert board['capabilities'] == {'export': True, 'journal': True, 'rollback': True}


# ── Поиск ─────────────────────────────────────────────────────────────────────

def test_search_finds_by_name_id_and_phone_digits(db):
    ivanov = _ticket(db, 'Иванов Иван', at='2026-12-15 09:00', driver_id='0253f79a86d14b7ab9ac1d5d3017be47')
    petrov = _ticket(db, 'Петров Пётр', at='2026-12-15 10:00', driver_id='ffeeddccbbaa99887766554433221100')
    _export(db)
    sidorov = _ticket(db, 'Сидоров Сидор', at='2026-12-15 11:00', driver_id='1f2e3d4c5b6a79881726354453627181')

    def found(q):
        with db._get_cursor() as cur:
            return (queries.counters(cur, q), [i['id'] for i in queries.list_new(cur, q=q)],
                    [i['id'] for i in queries.list_done(cur, limit=50, q=q)])

    assert found('сидор') == ({'new': 1, 'done': 0}, [sidorov], [])
    # driver_id из Флита вставляют как есть — регистр не важен.
    assert found('FFEEDDCC')[2] == [petrov]
    # Телефон диктуют с восьмёркой и пробелами, записан он «+7 701 123 45 67».
    counters, new, done = found('8 701 123 45 67')
    assert counters == {'new': 1, 'done': 2} and set(done) == {ivanov, petrov}
    # Начало номера с восьмёркой — тоже: «8 701 12» = «+7 701 12…».
    assert found('8 701 12')[0] == {'new': 1, 'done': 2}
    assert found('701 123')[0] == {'new': 1, 'done': 2}
    # Знаки LIKE в запросе — просто знаки, а не «любая строка».
    assert found('%')[0] == {'new': 0, 'done': 0}
    assert found('   ')[0] == {'new': 1, 'done': 2}


def test_board_keeps_total_counters_while_searching(client, db):
    _ticket(db, 'Иванов Иван', at='2026-12-15 09:00')
    _ticket(db, 'Петров Пётр', at='2026-12-15 10:00')
    data = client.get('/api/shuttle/board?q=петров').get_json()
    assert data['counters'] == {'new': 2, 'done': 0}, 'по ним кнопка «Выгрузить»'
    assert data['matched'] == {'new': 1, 'done': 0}
    assert [i['driver_name'] for i in data['new']] == ['Петров Пётр']
    assert client.get('/api/shuttle/board').get_json()['matched'] is None
