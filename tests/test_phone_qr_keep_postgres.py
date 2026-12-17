# -*- coding: utf-8 -*-
"""QR телефона Тез КЦ держится 72 часа на компьютере — настоящим SQL (PHONE_QR_TEST_PORT — порт
локального Postgres).

Что здесь проверяется исполнением, а не чтением текста:
- выдача со сроком (keep_hours) пишет срок от момента выдачи, закрытие его стирает;
- замок (SENSITIVE_ACCESS_SQL из database.py), get_user_session и карточка «Сессий» считают QR с
  вышедшим сроком закрытым, а выдачу без срока — открытой, как раньше;
- перенос при входе идёт по ПОСЛЕДНЕЙ прошлой сессии этого компьютера: другой компьютер, другой
  человек, прерванная или закрытая сессия, вышедший срок и выдача без срока ничего не передают;
- перенос копирует выдавшего, момент и срок (72 часа — от скана, а не от входа) и пишет строку журнала.

Ни боевых учёток, ни импорта приложения: только 127.0.0.1, своя схема со случайным именем, в конце
она удаляется. Запуск:

    PHONE_QR_TEST_PORT=55893 python -m pytest tests/test_phone_qr_keep_postgres.py

Люди выдуманы.
"""
import ast
import contextlib
import os
import uuid
from pathlib import Path

import pytest

PORT = os.environ.get('PHONE_QR_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (PHONE_QR_TEST_PORT)')

psycopg2 = pytest.importorskip('psycopg2')

from db.core import SESSION_QR_OPEN_SQL  # noqa: E402
from db.users import UsersMixin  # noqa: E402
from phone_qr import keep  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OPERATOR, OTHER, SV = 20, 21, 10
PC, OTHER_PC = '{6F1C2B9A-0D3E-4C55-9A21-7B3E5D2F8C10}', '{0A9B8C7D-1111-2222-3333-444455556666}'

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, name text NOT NULL);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text NOT NULL, login text,
                        supervisor_id integer, department_id integer, avatar_bucket text,
                        avatar_blob_path text, status text DEFAULT 'working', telegram_id bigint);
    CREATE TABLE user_sessions (
        session_id uuid PRIMARY KEY, user_id integer NOT NULL REFERENCES users(id),
        refresh_token_hash text NOT NULL DEFAULT '', previous_refresh_token_hash text,
        previous_refresh_valid_until timestamp, user_agent text, ip_address varchar(64),
        created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'),
        last_seen_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'),
        expires_at timestamp NOT NULL, revoked_at timestamp,
        sensitive_data_unlocked boolean NOT NULL DEFAULT FALSE, sensitive_data_unlocked_at timestamp,
        sensitive_data_unlocked_by integer REFERENCES users(id) ON DELETE SET NULL,
        icore_device_id text, sensitive_data_unlocked_until timestamp);
    CREATE TABLE session_access_events (
        id serial PRIMARY KEY, session_id uuid NOT NULL REFERENCES user_sessions(session_id) ON DELETE CASCADE,
        user_id integer NOT NULL, action varchar(16) NOT NULL CHECK (action IN ('granted', 'revoked')),
        actor_id integer, actor_role varchar(32), ip_address varchar(64), user_agent text,
        created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'));
    INSERT INTO departments (id, name) VALUES (2, 'Тез КЦ');
    INSERT INTO users (id, name, role, login, department_id) VALUES
        (10, 'Старшова Сауле', 'sv', 'sv10', 2),
        (20, 'Тезова Айгерим', 'operator', 'op20', 2),
        (21, 'Соседов Нурлан', 'operator', 'op21', 2);
'''


def _database_class_value(name):
    """Значение атрибута класса Database из database.py — без импорта (импорт поднимает пул к базе).

    SENSITIVE_ACCESS_SQL — f-строка с SESSION_QR_OPEN_SQL: исполняется настоящий текст замка."""
    module = ast.parse((ROOT / 'database.py').read_text(encoding='utf-8'))
    cls = next(n for n in module.body if isinstance(n, ast.ClassDef) and n.name == 'Database')
    node = next(n for n in cls.body
                if isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') == name)
    return eval(compile(ast.Expression(body=node.value), 'database.py', 'eval'),
                {'SESSION_QR_OPEN_SQL': SESSION_QR_OPEN_SQL})


class _Db(UsersMixin):
    """Мини-«база» поверх одного соединения: _get_cursor как у портала (коммит по выходу, откат по
    исключению) и настоящие методы сессий из db/users.py."""

    SENSITIVE_ACCESS_SQL = _database_class_value('SENSITIVE_ACCESS_SQL')
    _SESSION_COLUMNS = _database_class_value('_SESSION_COLUMNS')

    def __init__(self, conn):
        self.conn = conn

    @contextlib.contextmanager
    def _get_cursor(self):
        cursor = self.conn.cursor()
        try:
            yield cursor
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        finally:
            cursor.close()

    @classmethod
    def _active_session_device_sql(cls, alias=None):
        return "'desktop'"


@pytest.fixture()
def db():
    name = 'phoneqr_' + uuid.uuid4().hex[:10]
    admin = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres')
    admin.autocommit = True
    admin.cursor().execute(f'CREATE SCHEMA {name}')
    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres',
                            options=f'-c search_path={name}')
    try:
        with conn.cursor() as cursor:
            cursor.execute(BASE_DDL)
        conn.commit()
        yield _Db(conn)
    finally:
        conn.close()
        admin.cursor().execute(f'DROP SCHEMA {name} CASCADE')
        admin.close()


def _login(db, user_id=OPERATOR, device=PC, minutes_ago=0):
    """Вход телефона: новая сессия; minutes_ago — сдвинуть её начало в прошлое (порядок цепочки)."""
    sid = str(uuid.uuid4())
    with db._get_cursor() as cursor:
        cursor.execute("""
            INSERT INTO user_sessions (session_id, user_id, user_agent, expires_at, created_at)
            VALUES (%s, %s, 'iCORE Phone', (now() AT TIME ZONE 'UTC') + interval '30 days',
                    (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty') - make_interval(mins => %s))
        """, (sid, user_id, minutes_ago))
    if device:
        db.set_session_icore_device(sid, user_id, device)
    return sid


def _scan(db, sid, user_id=OPERATOR, hours=keep.KEEP_HOURS):
    assert db.set_session_sensitive_access(session_id=sid, user_id=user_id, unlocked=True, actor_id=SV,
                                           actor_role='sv', keep_hours=hours)


def _row(db, sid):
    with db._get_cursor() as cursor:
        cursor.execute("""
            SELECT sensitive_data_unlocked, sensitive_data_unlocked_at, sensitive_data_unlocked_by,
                   sensitive_data_unlocked_until, icore_device_id,
                   sensitive_data_unlocked_until - sensitive_data_unlocked_at
              FROM user_sessions WHERE session_id = %s
        """, (sid,))
        return cursor.fetchone()


def _age(db, sid, hours):
    """Сдвинуть выдачу в прошлое на hours часов (вместе со сроком)."""
    with db._get_cursor() as cursor:
        cursor.execute("""
            UPDATE user_sessions
               SET sensitive_data_unlocked_at = sensitive_data_unlocked_at - make_interval(hours => %s),
                   sensitive_data_unlocked_until = sensitive_data_unlocked_until - make_interval(hours => %s)
             WHERE session_id = %s
        """, (hours, hours, sid))


def _gate(db, sid, user_id=OPERATOR):
    return db.is_session_sensitive_access_unlocked(session_id=sid, user_id=user_id)


def _events(db, sid):
    with db._get_cursor() as cursor:
        cursor.execute("SELECT action, actor_id, actor_role FROM session_access_events "
                       "WHERE session_id = %s ORDER BY id", (sid,))
        return cursor.fetchall()


def _carry(db, new_sid, user_id=OPERATOR, device=PC):
    source = db.find_phone_qr_to_keep(new_sid, user_id, device)
    if not source:
        return None
    return db.keep_phone_qr(new_sid, user_id, source, keep.ACTOR_ROLE, ip_address='10.0.0.5',
                            user_agent='iCORE Phone')


# ── Срок выдачи ──────────────────────────────────────────────────────────────

def test_grant_with_keep_hours_lasts_72_hours_from_the_scan(db):
    sid = _login(db)
    _scan(db, sid)
    unlocked, at, by, until, device, span = _row(db, sid)
    assert unlocked and by == SV and device == PC
    assert span.total_seconds() == 72 * 3600, 'срок — ровно 72 часа от момента выдачи'
    assert _gate(db, sid)
    _age(db, sid, 71)
    assert _gate(db, sid), 'на 71-м часу телефон ещё открыт'
    _age(db, sid, 2)
    assert not _gate(db, sid), 'на 73-м часу замок закрывает телефон, хотя флаг сессии ещё стоит'
    assert _row(db, sid)[0] is True


def test_grant_without_keep_hours_lives_with_the_session(db):
    sid = _login(db, device=None)
    _scan(db, sid, hours=None)
    assert _row(db, sid)[3] is None
    with db._get_cursor() as cursor:
        cursor.execute("UPDATE user_sessions SET sensitive_data_unlocked_at = sensitive_data_unlocked_at "
                       "- interval '30 days' WHERE session_id = %s", (sid,))
    assert _gate(db, sid), 'браузер и остальные отделы — до конца сессии, как раньше'


def test_closing_erases_the_term_and_rescan_restarts_it(db):
    sid = _login(db)
    _scan(db, sid)
    _age(db, sid, 50)
    _scan(db, sid)
    assert _row(db, sid)[5].total_seconds() == 72 * 3600
    assert _row(db, sid)[3] > _row(db, sid)[1], 'новый скан — новые 72 часа от этого момента'
    assert db.set_session_sensitive_access(session_id=sid, user_id=OPERATOR, unlocked=False,
                                           actor_id=OPERATOR, actor_role='operator', keep_hours=72)
    unlocked, at, by, until, _device, _span = _row(db, sid)
    assert (unlocked, at, by, until) == (False, None, None, None)


def test_expired_term_reads_closed_in_session_and_sessions_card(db):
    sid = _login(db)
    _scan(db, sid)
    session = db.get_user_session(session_id=sid)
    assert session['sensitive_data_unlocked'] is True
    assert session['icore_device_id'] == PC and session['sensitive_data_unlocked_until'] is not None
    card = db.get_active_session_user_detail(OPERATOR)
    assert card['sessions'][0]['sensitive_data_unlocked'] is True
    assert card['sessions'][0]['sensitive_data_unlocked_until'] == session['sensitive_data_unlocked_until']
    _age(db, sid, 73)
    assert db.get_user_session(session_id=sid, user_id=OPERATOR)['sensitive_data_unlocked'] is False, \
        'иначе «Открыть доступ» в «Сессиях» ответил бы «уже открыт» закрытому телефону'
    assert db.get_active_session_user_detail(OPERATOR)['sessions'][0]['sensitive_data_unlocked'] is False


# ── Перенос при входе ────────────────────────────────────────────────────────

def test_relogin_on_the_same_computer_keeps_the_scan(db):
    first = _login(db, minutes_ago=60)
    _scan(db, first)
    _age(db, first, 5)
    second = _login(db)
    assert not _gate(db, second)
    kept = _carry(db, second)
    assert kept and kept['unlocked_by'] == SV
    assert _gate(db, second)
    a, b = _row(db, first), _row(db, second)
    assert b[:4] == a[:4], 'тот же выдавший, тот же момент скана и тот же срок — 72 часа от скана'
    assert _events(db, second) == [('granted', SV, keep.ACTOR_ROLE)]
    third = _login(db)
    assert _carry(db, third), 'цепочка: третий вход наследует от второго'
    assert _row(db, third)[3] == a[3]


def test_term_runs_out_for_the_whole_chain(db):
    first = _login(db, minutes_ago=60)
    _scan(db, first)
    second = _login(db)
    assert _carry(db, second)
    _age(db, first, 73)
    _age(db, second, 73)
    third = _login(db)
    assert _carry(db, third) is None, 'после 72 часов от скана вход снова просит QR'
    assert not _gate(db, third) and _events(db, third) == []


def test_other_computer_and_other_person_get_nothing(db):
    first = _login(db, minutes_ago=60)
    _scan(db, first)
    elsewhere = _login(db, device=OTHER_PC)
    assert _carry(db, elsewhere, device=OTHER_PC) is None
    neighbour = _login(db, user_id=OTHER)
    assert _carry(db, neighbour, user_id=OTHER) is None, 'QR — человека у компьютера, а не компьютера'
    assert not _gate(db, elsewhere) and not _gate(db, neighbour, user_id=OTHER)


def test_interrupted_latest_session_breaks_the_chain(db):
    """«Прервать» в «Сессиях» (и увольнение) обрывают цепочку, даже если раньше есть открытая сессия."""
    first = _login(db, minutes_ago=120)
    _scan(db, first)
    second = _login(db, minutes_ago=60)
    assert _carry(db, second)
    assert db.revoke_user_session(session_id=second)
    third = _login(db)
    assert _carry(db, third) is None
    assert not _gate(db, third)


def test_closed_latest_session_breaks_the_chain(db):
    first = _login(db, minutes_ago=120)
    _scan(db, first)
    second = _login(db, minutes_ago=60)
    assert _carry(db, second)
    db.set_session_sensitive_access(session_id=second, user_id=OPERATOR, unlocked=False,
                                    actor_id=OPERATOR, actor_role='operator')
    assert _carry(db, _login(db)) is None


def test_session_bound_grant_is_not_carried(db):
    """Выдача без срока (до выкладки, браузер, другой отдел) на новый вход не переходит."""
    first = _login(db, minutes_ago=60)
    _scan(db, first, hours=None)
    assert _carry(db, _login(db)) is None


def test_source_interrupted_between_find_and_keep_gives_nothing(db):
    first = _login(db, minutes_ago=60)
    _scan(db, first)
    second = _login(db)
    source = db.find_phone_qr_to_keep(second, OPERATOR, PC)
    assert source == first
    db.revoke_user_session(session_id=first)
    assert db.keep_phone_qr(second, OPERATOR, source, keep.ACTOR_ROLE) is None
    assert not _gate(db, second) and _events(db, second) == []


def test_device_is_written_once(db):
    sid = _login(db)
    assert db.set_session_icore_device(sid, OPERATOR, OTHER_PC) is False
    assert _row(db, sid)[4] == PC
    assert db.find_phone_qr_to_keep(sid, OPERATOR, OTHER_PC) is None
    assert _row(db, sid)[4] == PC, 'поиск при входе компьютер сессии не переписывает'


def test_keep_on_login_end_to_end_for_tez(db):
    """Вся дорожка входа (phone_qr.keep.keep_on_login) на настоящем SQL."""
    first = _login(db, minutes_ago=60)
    _scan(db, first)
    second = _login(db, device=None)
    kept = keep.keep_on_login(db, user_id=OPERATOR, session_id=second, device_id=PC,
                              profile_of=lambda _uid: 'tez', ip_address='10.0.0.5')
    assert kept and _gate(db, second)
    assert _row(db, second)[4] == PC


def test_keep_on_login_is_tez_only(db):
    first = _login(db, minutes_ago=60)
    _scan(db, first)
    second = _login(db, device=None)
    kept = keep.keep_on_login(db, user_id=OPERATOR, session_id=second, device_id=PC,
                              profile_of=lambda _uid: 'remote_cc')
    assert kept is None and not _gate(db, second), 'удалённый КЦ и СЗоВ — QR до конца сессии, как раньше'
    assert _row(db, second)[4] == PC, 'компьютер новой сессии записан и без переноса'
