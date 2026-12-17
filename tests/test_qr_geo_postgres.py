# -*- coding: utf-8 -*-
"""Зоны доступа по месту настоящим SQL: QR_GEO_TEST_PORT — порт локального Postgres.

Что здесь проверяется исполнением, а не чтением текста:
- правило «самое точное побеждает» (сотрудник → группа → отдел) и «Без проверки места»;
- что правило для одного человека (замок QR) и для всех сразу (счётчики экрана) дают одно и то же;
- свежесть точки, сдвиг зоны после точки, подтверждение выхода и закрытие QR в одной транзакции;
- ручки экрана «Зоны»: правка, исключения, журнал, ошибки у полей.

Ни боевых учёток, ни импорта приложения: только 127.0.0.1, своя схема со случайным именем, в конце
она удаляется. Запуск:

    QR_GEO_TEST_PORT=55481 python -m pytest tests/test_qr_geo_postgres.py

Люди выдуманы.
"""
import contextlib
import os
import uuid

import pytest

PORT = os.environ.get('QR_GEO_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (QR_GEO_TEST_PORT)')

psycopg2 = pytest.importorskip('psycopg2')

from qr_geo import gate, geometry, queries, schema  # noqa: E402

SZOV, TEZ, CLOSED = 1, 2, 3
ALMATY_LINE, ATYRAU_LINE, ARCHIVED, REMOTE = 100, 101, 102, 103
OFFICE, ATYRAU_ONLY, REMOTE_ONE, TRAINEE, TWO_GROUPS, SV, CLOSED_DEPT, LEFT_GROUP, NAMED, FIRED = (
    10, 11, 12, 14, 16, 17, 18, 19, 13, 15)
ADMIN = 1
ROLES = queries.DEFAULT_QR_ROLES

# Центры зон: офис в Алматы, офис в Атырау и ещё один в Алматы (поимённая зона).
ABAYA = (43.238949, 76.889709)
ATYRAU = (47.094495, 51.923771)
SATPAEVA = (43.234100, 76.909400)

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, code text, name text NOT NULL,
                              head_user_id integer, is_active boolean NOT NULL DEFAULT TRUE);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text NOT NULL,
                        status text NOT NULL DEFAULT 'working', department_id integer);
    CREATE TABLE groups (id integer PRIMARY KEY, name text NOT NULL, department_id integer,
                         status text NOT NULL DEFAULT 'active');
    CREATE TABLE group_operator_memberships (group_id integer NOT NULL, operator_id integer NOT NULL,
                                             start_date date NOT NULL, end_date date);
    CREATE TABLE group_supervisor_memberships (group_id integer NOT NULL, supervisor_id integer NOT NULL,
                                               start_date date NOT NULL, end_date date);
    CREATE TABLE user_sessions (
        session_id uuid PRIMARY KEY, user_id integer NOT NULL REFERENCES users(id),
        user_agent text, revoked_at timestamp, expires_at timestamp NOT NULL,
        sensitive_data_unlocked boolean NOT NULL DEFAULT FALSE,
        sensitive_data_unlocked_at timestamp, sensitive_data_unlocked_by integer,
        sensitive_data_unlocked_until timestamp, icore_device_id text);
    CREATE TABLE session_access_events (
        id serial PRIMARY KEY, session_id uuid NOT NULL REFERENCES user_sessions(session_id) ON DELETE CASCADE,
        user_id integer NOT NULL, action varchar(16) NOT NULL CHECK (action IN ('granted', 'revoked')),
        actor_id integer, actor_role varchar(32), ip_address varchar(64), user_agent text,
        created_at timestamp NOT NULL DEFAULT now());
    INSERT INTO departments (id, code, name, is_active) VALUES
        (1, 'SZOV', 'СЗоВ', TRUE), (2, 'tez', 'Тез КЦ', TRUE), (3, 'old', 'Закрытый отдел', FALSE);
    INSERT INTO users (id, name, role, status, department_id) VALUES
        (1, 'Админов Аскар', 'super_admin', 'working', NULL),
        (10, 'Офисова Алия', 'operator', 'working', 1),
        (11, 'Атырауов Арман', 'operator', 'working', 1),
        (12, 'Удалёнов Ерлан', 'operator', 'working', 1),
        (13, 'Поимённов Нурлан', 'operator', 'working', 1),
        (14, 'Стажёрова Тамара', 'trainee', 'working', 2),
        (15, 'Уволенов Фарид', 'operator', 'fired', 1),
        (16, 'Двухгруппов Данияр', 'operator', 'working', 1),
        (17, 'Старшова Сауле', 'sv', 'working', 1),
        (18, 'Закрытов Зейн', 'operator', 'working', 3),
        (19, 'Ушедшев Улан', 'operator', 'working', 1);
    INSERT INTO groups (id, name, department_id, status) VALUES
        (100, 'Линия Алматы', 1, 'active'), (101, 'Линия Атырау', 1, 'active'),
        (102, 'Старая линия', 1, 'archived'), (103, 'Удалённые', 1, 'active');
    INSERT INTO group_operator_memberships (group_id, operator_id, start_date, end_date) VALUES
        (100, 10, CURRENT_DATE - 30, NULL),
        (101, 11, CURRENT_DATE - 30, NULL),
        (100, 12, CURRENT_DATE - 30, NULL),
        (101, 16, CURRENT_DATE - 30, NULL),
        (103, 16, CURRENT_DATE - 30, NULL),
        (101, 19, CURRENT_DATE - 30, CURRENT_DATE - 1),
        (100, 15, CURRENT_DATE - 30, NULL);
    INSERT INTO group_supervisor_memberships (group_id, supervisor_id, start_date, end_date) VALUES
        (100, 17, CURRENT_DATE - 30, NULL);
'''


class _Db:
    """Мини-«база» поверх одного соединения: _get_cursor как у портала (коммит по выходу, откат по
    исключению) и настоящий set_session_sensitive_access из db/users.py."""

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


def _make_db(conn):
    from db.users import UsersMixin

    class Db(_Db, UsersMixin):
        pass

    return Db(conn)


@pytest.fixture(autouse=True)
def everyone_in_pilot(monkeypatch):
    """Правила зон проверяются на всех: пилот (gate.PILOT_USER_IDS) — отдельным тестом ниже."""
    monkeypatch.setattr(gate, 'PILOT_USER_IDS', None)


@pytest.fixture()
def env():
    name = 'qrgeo_' + uuid.uuid4().hex[:10]
    admin = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres')
    admin.autocommit = True
    admin.cursor().execute(f'CREATE SCHEMA {name}')
    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres',
                            options=f'-c search_path={name}')
    try:
        with conn.cursor() as cursor:
            cursor.execute(BASE_DDL)
            schema.init_qr_geo_schema(cursor)
        conn.commit()
        schema.forget_readiness()
        yield _make_db(conn)
    finally:
        conn.close()
        admin.cursor().execute(f'DROP SCHEMA {name} CASCADE')
        admin.close()
        schema.forget_readiness()


def _zone(db, name, city, center, radius=150):
    with db._get_cursor() as cursor:
        return queries.insert_zone(cursor, {'name': name, 'city': city, 'lat': center[0], 'lng': center[1],
                                            'radius_m': radius}, ADMIN)


def _rule(db, zone_id, kind, ident):
    with db._get_cursor() as cursor:
        cursor.execute("INSERT INTO qr_geo_rules (zone_id, subject_type, subject_id) VALUES (%s, %s, %s)",
                       (zone_id, kind, ident))


def _session(db, user_id, unlocked=True):
    sid = str(uuid.uuid4())
    with db._get_cursor() as cursor:
        cursor.execute("""
            INSERT INTO user_sessions (session_id, user_id, user_agent, expires_at, sensitive_data_unlocked)
            VALUES (%s, %s, %s, (now() AT TIME ZONE 'UTC') + interval '1 day', %s)
        """, (sid, user_id, 'Mozilla/5.0 (Linux; Android 14; K) Chrome/131.0 Mobile Safari/537.36', unlocked))
    return sid


@pytest.fixture()
def world(env):
    db = env
    zones = {
        'abaya': _zone(db, 'Офис на Абая', 'Алматы', ABAYA),
        'atyrau': _zone(db, 'Офис Атырау', 'Атырау', ATYRAU, 200),
        'satpaeva': _zone(db, 'Офис на Сатпаева', 'Алматы', SATPAEVA),
    }
    _rule(db, zones['abaya'], 'department', SZOV)
    _rule(db, zones['atyrau'], 'group', ATYRAU_LINE)
    _rule(db, None, 'user', REMOTE_ONE)
    _rule(db, zones['satpaeva'], 'user', NAMED)
    _rule(db, None, 'group', REMOTE)
    _rule(db, zones['abaya'], 'department', CLOSED)
    return db, zones


def _person(db, user_id):
    with db._get_cursor() as cursor:
        return [zone['id'] for zone in queries.person_zones(cursor, user_id)]


# ── Правило «самое точное побеждает» ────────────────────────────────────────

def test_the_most_specific_rule_wins(world):
    db, zones = world
    assert _person(db, OFFICE) == [zones['abaya']]            # отдел
    assert _person(db, ATYRAU_ONLY) == [zones['atyrau']]      # группа сильнее отдела
    assert _person(db, REMOTE_ONE) == []                      # «Без проверки места» поимённо
    assert _person(db, NAMED) == [zones['satpaeva']]          # сотрудник сильнее отдела
    assert _person(db, TRAINEE) == []                         # правил нет вовсе
    assert _person(db, CLOSED_DEPT) == []                     # закрытому отделу правило ничего не делает
    assert _person(db, LEFT_GROUP) == [zones['abaya']]        # из группы ушёл вчера — снова по отделу


def test_zone_beats_free_on_the_same_level(world):
    """Две группы: одна в зоне, другая «без проверки» — проверяем (замок безопаснее закрыть)."""
    db, zones = world
    assert _person(db, TWO_GROUPS) == [zones['atyrau']]


def test_one_person_and_everyone_agree(world):
    db, _zones = world
    with db._get_cursor() as cursor:
        everyone = queries.effective_map(cursor, ROLES)
    for user_id in (OFFICE, ATYRAU_ONLY, REMOTE_ONE, NAMED, TRAINEE, TWO_GROUPS, CLOSED_DEPT, LEFT_GROUP):
        mine = _person(db, user_id)
        theirs = [zone for zone in everyone.get(user_id, []) if zone is not None]
        assert sorted(mine) == sorted(theirs), user_id
    assert everyone[REMOTE_ONE] == [None]
    assert FIRED not in everyone and SV not in everyone


def test_person_rule_beats_own_group_rule(world):
    """Атырауов в группе «Линия Атырау» (зона «Атырау»), но поимённо — в «Сатпаева»: побеждает поимённое."""
    db, zones = world
    _rule(db, zones['satpaeva'], 'user', ATYRAU_ONLY)
    assert _person(db, ATYRAU_ONLY) == [zones['satpaeva']]
    with db._get_cursor() as cursor:
        assert queries.effective_map(cursor, ROLES)[ATYRAU_ONLY] == [zones['satpaeva']]


def test_two_zones_on_one_level_both_count(world):
    db, zones = world
    _rule(db, zones['satpaeva'], 'department', SZOV)
    assert sorted(_person(db, OFFICE)) == sorted([zones['abaya'], zones['satpaeva']])


# ── Замок: свежесть, сдвиг зоны, чужая зона ─────────────────────────────────

def _fix(db, sid, user_id, verdict, zone_id):
    with db._get_cursor() as cursor:
        return queries.save_fix(cursor, session_id=sid, user_id=user_id, lat=ABAYA[0], lng=ABAYA[1],
                                accuracy_m=20, verdict=verdict, zone_id=zone_id, edge_m=0, confirm_seconds=30)


def _gate(db, user_id, sid):
    with db._get_cursor() as cursor:
        return queries.gate(cursor, user_id, sid, geometry.FRESH_SECONDS)


def test_gate_needs_a_fresh_point_inside_own_zone(world):
    db, zones = world
    sid = _session(db, OFFICE)
    assert _gate(db, OFFICE, sid) == (True, False)
    _fix(db, sid, OFFICE, 'inside', zones['abaya'])
    assert _gate(db, OFFICE, sid) == (True, True)
    assert gate.session_geo_ok(db, OFFICE, sid) is True

    with db._get_cursor() as cursor:
        # Зону правили давно — отказ ниже даёт ТОЛЬКО свежесть точки, а не «зону сдвинули после неё».
        cursor.execute("UPDATE qr_geo_zones SET updated_at = now() - interval '1 hour'")
        cursor.execute("UPDATE qr_geo_session_state SET checked_at = now() - interval '170 seconds'")
    assert _gate(db, OFFICE, sid) == (True, True)
    with db._get_cursor() as cursor:
        cursor.execute("UPDATE qr_geo_session_state SET checked_at = now() - interval '200 seconds'")
    assert _gate(db, OFFICE, sid) == (True, False)

    _fix(db, sid, OFFICE, 'inside', zones['abaya'])
    with db._get_cursor() as cursor:  # зону сдвинули после точки
        cursor.execute("UPDATE qr_geo_zones SET updated_at = now() + interval '1 second' WHERE id = %s",
                       (zones['abaya'],))
    assert _gate(db, OFFICE, sid) == (True, False)

    _fix(db, sid, OFFICE, 'inside', zones['atyrau'])  # «в зоне», но не в своей
    assert _gate(db, OFFICE, sid) == (True, False)


def test_icore_phone_session_is_not_checked(world):
    """Владелец 10.12.2026: «по айкорфону такое наложение делать не нужно, только по сайту». Телефон входит
    своим HTTP-клиентом («iCORE Phone»), и место у его сессии не проверяется вовсе — ни замком, ни точками."""
    db, zones = world
    phone = _session(db, OFFICE)
    site = _session(db, OFFICE)
    with db._get_cursor() as cursor:
        cursor.execute("UPDATE user_sessions SET user_agent = 'iCORE Phone' WHERE session_id = %s", (phone,))
    assert _gate(db, OFFICE, phone) == (False, False)
    assert gate.session_geo_ok(db, OFFICE, phone) is True
    with db._get_cursor() as cursor:
        assert gate.status_on(cursor, OFFICE, phone, True) == {'required': False}
    far = _far_from_abaya()
    for _ in range(2):
        body, _ = gate.process_fix(db, user_id=OFFICE, user_name='Офисова Алия', session_id=phone,
                                   payload={'lat': far[0], 'lng': far[1], 'accuracy': 25})
        assert body['closed_now'] is False and body['qr_granted'] is True and body['granted'] is True
    with db._get_cursor() as cursor:
        cursor.execute("SELECT count(*) FROM qr_geo_session_state WHERE session_id = %s", (phone,))
        assert cursor.fetchone() == (0,)
    # Сайт того же человека — по-прежнему с проверкой места.
    assert _gate(db, OFFICE, site) == (True, False)
    assert gate.session_geo_ok(db, OFFICE, site) is False


def test_pilot_checks_only_listed_accounts(world, monkeypatch):
    """Владелец 10.12.2026: место на сайте пока проверяется только у тестовой учётки; остальным в той же зоне —
    один QR, как до зон: замок пускает, статус «место не нужно», точки не пишутся, на экране подтверждения зон нет."""
    db, zones = world
    monkeypatch.setattr(gate, 'PILOT_USER_IDS', frozenset({ATYRAU_ONLY}))
    office = _session(db, OFFICE)
    tested = _session(db, ATYRAU_ONLY)
    assert gate.session_geo_ok(db, OFFICE, office) is True
    with db._get_cursor() as cursor:
        assert gate.status_on(cursor, OFFICE, office, True) == {'required': False}
    body, _ = gate.process_fix(db, user_id=OFFICE, user_name='Офисова Алия', session_id=office,
                               payload={'lat': ATYRAU[0], 'lng': ATYRAU[1], 'accuracy': 25})
    assert body['granted'] is True and body['geo'] == {'required': False}
    assert gate.zone_names(db, OFFICE) == []
    # Учётка из пилота — с проверкой места.
    assert gate.session_geo_ok(db, ATYRAU_ONLY, tested) is False
    assert gate.zone_names(db, ATYRAU_ONLY) == ['Офис Атырау']


def test_pilot_covers_trainee_accounts(world, monkeypatch):
    """Владелец 10.12.2026: «так же данное гео включить для стажерских аккаунтов» — стажёр в зоне проверяется по месту,
    оператор той же зоны — нет (только QR), пока пилот не закончен."""
    db, zones = world
    monkeypatch.setattr(gate, 'PILOT_USER_IDS', frozenset())
    monkeypatch.setattr(gate, 'PILOT_ROLES', frozenset({'trainee'}))
    gate._ROLE_CACHE.clear()
    _rule(db, zones['abaya'], 'department', TEZ)
    trainee = _session(db, TRAINEE)
    operator = _session(db, OFFICE)
    assert gate.session_geo_ok(db, TRAINEE, trainee) is False
    with db._get_cursor() as cursor:
        assert gate.status_on(cursor, TRAINEE, trainee, True)['required'] is True
        assert gate.status_on(cursor, OFFICE, operator, True) == {'required': False}
    assert gate.session_geo_ok(db, OFFICE, operator) is True
    assert gate.zone_names(db, TRAINEE) == ['Офис на Абая']
    # Роль оператора уже в памяти — следующий запрос к замку не идёт в базу вовсе.
    assert gate._known_outside_pilot(OFFICE) is True
    assert gate._known_outside_pilot(TRAINEE) is False


def test_people_without_zones_pass(world):
    db, _zones = world
    sid = _session(db, TRAINEE)
    assert _gate(db, TRAINEE, sid) == (False, False)
    assert gate.session_geo_ok(db, TRAINEE, sid) is True
    # Кривой номер сессии — не повод ронять транзакцию вызывающего.
    assert gate.session_geo_ok(db, OFFICE, 'не-uuid') is True


def test_gate_on_callers_cursor_survives_a_broken_check(world):
    """Сбой проверки места на курсоре вызывающего не обрывает его транзакцию (SAVEPOINT)."""
    db, _zones = world
    sid = _session(db, OFFICE)
    with db._get_cursor() as cursor:
        cursor.execute("ALTER TABLE qr_geo_session_state RENAME TO qr_geo_session_state_gone")
        assert gate.session_geo_ok(db, OFFICE, sid, cursor=cursor) is True
        cursor.execute("SELECT 1")
        assert cursor.fetchone() == (1,)
        cursor.execute("ALTER TABLE qr_geo_session_state_gone RENAME TO qr_geo_session_state")


def test_leaving_is_confirmed_after_a_while(world):
    db, zones = world
    sid = _session(db, OFFICE)
    assert _fix(db, sid, OFFICE, 'outside', zones['abaya']) is False
    with db._get_cursor() as cursor:
        cursor.execute("UPDATE qr_geo_session_state SET outside_since = now() - interval '31 seconds'")
    # «Не ясно» отсчёт не сбрасывает: вне зоны он уже 31 с (закрывает при этом только точка «вне
    # зоны» — gate.process_fix), и следующая точка вне зоны закрывает.
    assert _fix(db, sid, OFFICE, 'uncertain', zones['abaya']) is True
    assert _fix(db, sid, OFFICE, 'outside', zones['abaya']) is True
    assert _fix(db, sid, OFFICE, 'inside', zones['abaya']) is False      # вернулся — отсчёт с нуля
    assert _fix(db, sid, OFFICE, 'outside', zones['abaya']) is False


# ── Точка от телефона целиком: вердикт, закрытие, журналы ───────────────────

def _far_from_abaya(km=5):
    return ABAYA[0] + km / 111.0, ABAYA[1]


def test_process_fix_closes_qr_only_after_confirmed_exit(world):
    db, zones = world
    sid = _session(db, OFFICE)

    body, status = gate.process_fix(db, user_id=OFFICE, user_name='Офисова Алия', session_id=sid,
                                    payload={'lat': ABAYA[0], 'lng': ABAYA[1], 'accuracy': 25,
                                             'device': {'model': 'SM-A546E', 'platform': 'Android',
                                                        'platformVersion': '14.0.0', 'mobile': True}})
    assert status == 200 and body['granted'] is True and body['geo']['ok'] is True

    far = _far_from_abaya()
    body, _ = gate.process_fix(db, user_id=OFFICE, user_name='Офисова Алия', session_id=sid,
                               payload={'lat': far[0], 'lng': far[1], 'accuracy': 25})
    assert body['granted'] is False and body['qr_granted'] is True and body['closed_now'] is False
    assert body['geo']['state']['verdict'] == 'outside'

    with db._get_cursor() as cursor:
        cursor.execute("UPDATE qr_geo_session_state SET outside_since = now() - interval '31 seconds'")
    body, _ = gate.process_fix(db, user_id=OFFICE, user_name='Офисова Алия', session_id=sid,
                               payload={'lat': far[0], 'lng': far[1], 'accuracy': 25},
                               client_ip='10.0.0.5', user_agent='Chrome')
    assert body['closed_now'] is True and body['qr_granted'] is False and body['granted'] is False
    assert body['geo']['closed']['zone_name'] == 'Офис на Абая'

    with db._get_cursor() as cursor:
        cursor.execute("SELECT sensitive_data_unlocked FROM user_sessions WHERE session_id = %s", (sid,))
        assert cursor.fetchone() == (False,)
        cursor.execute("SELECT action, actor_id, actor_role FROM session_access_events WHERE session_id = %s", (sid,))
        assert cursor.fetchall() == [('revoked', None, 'geo_zone')]
        cursor.execute("SELECT kind, user_name, zone_name FROM qr_geo_events")
        assert cursor.fetchall() == [('left_zone', 'Офисова Алия', 'Офис на Абая')]
        cursor.execute("SELECT model FROM qr_geo_session_device WHERE session_id = %s", (sid,))
        assert cursor.fetchone() == ('SM-A546E',)

    # Закрытой сессии точку не пишем: следить за тем, у кого ничего не открыто, незачем.
    with db._get_cursor() as cursor:
        cursor.execute("SELECT checked_at FROM qr_geo_session_state WHERE session_id = %s", (sid,))
        before = cursor.fetchone()
    gate.process_fix(db, user_id=OFFICE, user_name='Офисова Алия', session_id=sid,
                     payload={'lat': ABAYA[0], 'lng': ABAYA[1], 'accuracy': 25})
    with db._get_cursor() as cursor:
        cursor.execute("SELECT checked_at FROM qr_geo_session_state WHERE session_id = %s", (sid,))
        assert cursor.fetchone() == before

    # Новый QR — новая проверка: прошлое закрытие забыто.
    gate.reset_session(db, sid)
    with db._get_cursor() as cursor:
        cursor.execute("SELECT count(*) FROM qr_geo_session_state WHERE session_id = %s", (sid,))
        assert cursor.fetchone() == (0,)


def test_poor_accuracy_never_closes(world):
    """Место по IP (точность в километры) не подтверждает ни «в зоне», ни «вне зоны»."""
    db, _zones = world
    sid = _session(db, OFFICE)
    far = _far_from_abaya(300)
    for _ in range(2):
        body, _ = gate.process_fix(db, user_id=OFFICE, user_name='Офисова Алия', session_id=sid,
                                   payload={'lat': far[0], 'lng': far[1], 'accuracy': 25000})
        assert body['geo']['state']['verdict'] == 'uncertain'
        with db._get_cursor() as cursor:
            cursor.execute("UPDATE qr_geo_session_state SET checked_at = checked_at - interval '40 seconds'")
    assert body['closed_now'] is False and body['qr_granted'] is True and body['granted'] is False


def test_sessions_card_shows_place_and_access(world):
    """Владелец 10.12.2026: «в сессиях… видеть где он и открыт ли доступ» — у каждой сессии: последняя точка с
    вердиктом, пускает ли место, закрытие при выходе; у iCORE Phone — «не проверяется»."""
    db, zones = world
    site = _session(db, OFFICE)
    phone = _session(db, OFFICE)
    with db._get_cursor() as cursor:
        cursor.execute("UPDATE user_sessions SET user_agent = 'iCORE Phone' WHERE session_id = %s", (phone,))
    states = gate.session_geo_states(db, OFFICE, [{'session_id': site}, {'session_id': phone}])
    assert states[site]['checked'] is True and states[site]['ok'] is False and states[site]['point'] is None
    assert [zone['name'] for zone in states[site]['zones']] == ['Офис на Абая']
    assert states[phone]['checked'] is False

    gate.process_fix(db, user_id=OFFICE, user_name='Офисова Алия', session_id=site,
                     payload={'lat': ABAYA[0], 'lng': ABAYA[1], 'accuracy': 25})
    state = gate.session_geo_states(db, OFFICE, [{'session_id': site}])[site]
    assert state['ok'] is True
    assert (state['point']['verdict'], state['point']['zone_name'], state['point']['fresh']) == ('inside', 'Офис на Абая', True)
    assert abs(state['point']['lat'] - ABAYA[0]) < 1e-9 and state['point']['accuracy_m'] == 25

    far = _far_from_abaya()
    gate.process_fix(db, user_id=OFFICE, user_name='Офисова Алия', session_id=site,
                     payload={'lat': far[0], 'lng': far[1], 'accuracy': 25})
    with db._get_cursor() as cursor:
        cursor.execute("UPDATE qr_geo_session_state SET outside_since = now() - interval '31 seconds'")
    gate.process_fix(db, user_id=OFFICE, user_name='Офисова Алия', session_id=site,
                     payload={'lat': far[0], 'lng': far[1], 'accuracy': 25})
    state = gate.session_geo_states(db, OFFICE, [{'session_id': site}])[site]
    assert state['point']['verdict'] == 'outside' and state['point']['edge_m'] > 4000
    assert state['closed']['zone_name'] == 'Офис на Абая'
    # Людей без зон и вне пилота блок не касается вовсе.
    assert gate.session_geo_states(db, TRAINEE, [{'session_id': _session(db, TRAINEE)}]) == {}


def test_device_label_and_zone_names_for_the_approver(world):
    db, _zones = world
    sid = _session(db, OFFICE)
    gate.save_device(db, sid, {'model': 'SM-A546E', 'platform': 'Android', 'platformVersion': '14.0.0',
                               'mobile': True})
    assert gate.device_label(db, sid) == 'Samsung SM-A546E · Android 14 · Chrome'
    assert gate.zone_names(db, OFFICE) == ['Офис на Абая']
    assert gate.zone_names(db, TRAINEE) == []
    # «Сессии»: подпись с моделью — только у сессий, чей браузер её сообщил; остальные — по User-Agent.
    silent = _session(db, OFFICE)
    ua = 'Mozilla/5.0 (Linux; Android 10; K) Chrome/131.0 Mobile Safari/537.36'
    assert gate.device_labels(db, [{'session_id': sid, 'user_agent': ua},
                                   {'session_id': silent, 'user_agent': ua}]) == {
        sid: 'Samsung SM-A546E · Android 14 · Chrome'}


# ── Ручки экрана «Зоны» ─────────────────────────────────────────────────────

@pytest.fixture()
def client(world):
    flask = pytest.importorskip('flask')
    from qr_geo.routes import build_qr_geo_blueprint

    db, zones = world
    who = {'id': ADMIN, 'row': (ADMIN, None, 'Админов Аскар', 'super_admin')}
    app = flask.Flask(__name__)
    app.register_blueprint(build_qr_geo_blueprint(
        db=db,
        require_api_key=lambda handler: handler,
        build_cors_preflight_response=lambda: ('', 204),
        resolve_requester=lambda: (who['id'], who['row'], None),
        current_session_id=lambda: who.get('sid'),
        can_manage=lambda role, user_id: role == 'super_admin',
        qr_roles=ROLES,
        client_ip=lambda: '127.0.0.1',
        resolve_map_link=lambda url: {'lat': 43.25, 'lon': 76.95} if '2gis' in url else {'error': 'Нужна ссылка на 2ГИС'},
    ))
    return app.test_client(), db, zones, who


def test_board_names_the_pilot(client, monkeypatch):
    http, _db, _zones, _who = client
    monkeypatch.setattr(gate, 'PILOT_USER_IDS', frozenset({OFFICE}))
    board = http.get('/api/qr-geo/zones').get_json()
    assert board['pilot'] == [{'id': OFFICE, 'name': 'Офисова Алия'}]
    assert board['pilot_roles'] == sorted(gate.PILOT_ROLES)


def test_board_counts_people_by_the_rule(client):
    http, _db, zones, _who = client
    board = http.get('/api/qr-geo/zones').get_json()
    assert board['pilot'] is None and board['pilot_roles'] == []
    by_id = {zone['id']: zone for zone in board['zones']}
    assert by_id[zones['abaya']]['people'] == 2        # Офисова и Ушедшев; закрытый отдел не в счёт
    assert by_id[zones['atyrau']]['people'] == 2       # Атырауов и Двухгруппов
    assert by_id[zones['satpaeva']]['people'] == 1
    assert board['free']['people'] == 1                # Удалёнов
    # У адресата — сколько его людей проверяются именно здесь: остальных забрали более точные правила.
    abaya = {(m['type'], m['id']): m for m in by_id[zones['abaya']]['members']}
    assert (abaya[('department', SZOV)]['people'], abaya[('department', SZOV)]['here']) == (6, 2)
    assert (abaya[('department', CLOSED)]['here'], abaya[('department', CLOSED)]['active']) == (0, False)
    users = {row['id']: row for row in board['catalog']['user']}
    assert SV not in users and FIRED not in users      # без QR и уволенных в выборе нет
    assert users[REMOTE_ONE]['free'] is True and users[REMOTE_ONE]['effective'] == [None]
    assert users[NAMED]['zones'] == [zones['satpaeva']]
    groups = {row['id']: row for row in board['catalog']['group']}
    assert ARCHIVED not in groups and groups[ATYRAU_LINE]['zones'] == [zones['atyrau']]


def test_only_super_admin_manages(client):
    http, _db, _zones, who = client
    for row in ((OFFICE, None, 'Офисова Алия', 'operator'), (SV, None, 'Старшова Сауле', 'admin')):
        who['id'], who['row'] = row[0], row
        response = http.get('/api/qr-geo/zones')
        assert response.status_code == 403 and response.get_json()['code'] == 'QR_GEO_FORBIDDEN', row[3]
        assert http.put('/api/qr-geo/free', json={'members': []}).status_code == 403


def test_create_zone_validates_fields(client):
    http, _db, _zones, _who = client
    response = http.post('/api/qr-geo/zones', json={'name': ' ', 'city': '', 'lat': 0, 'lng': 0, 'radius_m': 10})
    body = response.get_json()
    assert response.status_code == 400
    assert set(body['fields']) == {'name', 'city', 'center', 'radius_m'}
    response = http.post('/api/qr-geo/zones', json={'name': 'Офис на абая', 'city': 'Алматы', 'lat': ABAYA[0],
                                                    'lng': ABAYA[1], 'radius_m': 150})
    assert response.status_code == 400 and 'name' in response.get_json()['fields']


def test_create_and_edit_zone_with_members_and_journal(client):
    http, db, zones, _who = client
    response = http.post('/api/qr-geo/zones', json={
        'name': 'Офис на Достык', 'city': 'Алматы', 'lat': 43.2330, 'lng': 76.9560, 'radius_m': 120,
        'members': [{'type': 'user', 'id': REMOTE_ONE}, {'type': 'group', 'id': ALMATY_LINE}],
    })
    board = response.get_json()
    assert response.status_code == 200
    created = next(zone for zone in board['zones'] if zone['id'] == board['saved_id'])
    assert {(m['type'], m['id']) for m in created['members']} == {('user', REMOTE_ONE), ('group', ALMATY_LINE)}
    # Удалёнова добавили в зону — из «Без проверки места» он ушёл сам.
    assert board['moved_from_free'] == ['Удалёнов Ерлан']
    assert board['free']['members'] == [m for m in board['free']['members'] if m['id'] != REMOTE_ONE]
    assert _person(db, REMOTE_ONE) == [board['saved_id']]
    assert _person(db, OFFICE) == [board['saved_id']]   # группа «Линия Алматы» сильнее отдела

    response = http.put(f"/api/qr-geo/zones/{board['saved_id']}", json={
        'name': 'Офис на Достык', 'city': 'Алматы', 'lat': 43.2330, 'lng': 76.9560, 'radius_m': 200,
        'members': [{'type': 'group', 'id': ALMATY_LINE}],
    })
    assert response.status_code == 200
    events = http.get('/api/qr-geo/journal').get_json()['events']
    assert [event['kind'] for event in events][:2] == ['zone_updated', 'zone_created']
    assert events[0]['details']['changes'] == ['радиус: 120 → 200 м']
    assert events[0]['details']['removed'] == ['Удалёнов Ерлан']

    response = http.delete(f"/api/qr-geo/zones/{board['saved_id']}")
    assert response.status_code == 200
    assert _person(db, OFFICE) == [zones['abaya']]


def test_free_list_takes_people_out_of_zones(client):
    http, db, zones, _who = client
    response = http.put('/api/qr-geo/free', json={'members': [
        {'type': 'user', 'id': REMOTE_ONE}, {'type': 'group', 'id': REMOTE}, {'type': 'user', 'id': NAMED}]})
    board = response.get_json()
    assert response.status_code == 200
    assert board['moved_from_zones'] == ['Поимённов Нурлан — из «Офис на Сатпаева»']
    assert _person(db, NAMED) == []
    satpaeva = next(zone for zone in board['zones'] if zone['id'] == zones['satpaeva'])
    assert satpaeva['members'] == [] and satpaeva['people'] == 0


def test_gone_subjects_are_not_added(client):
    http, _db, _zones, _who = client
    response = http.put('/api/qr-geo/free', json={'members': [{'type': 'user', 'id': FIRED}]})
    assert response.status_code == 400 and 'members' in response.get_json()['fields']
    response = http.put('/api/qr-geo/free', json={'members': [{'type': 'group', 'id': ARCHIVED}]})
    assert response.status_code == 400


def test_resolve_map_link(client):
    http, _db, _zones, _who = client
    assert http.post('/api/qr-geo/resolve-map', json={'url': 'https://go.2gis.com/x'}).get_json() == {
        'lat': 43.25, 'lng': 76.95}
    assert http.post('/api/qr-geo/resolve-map', json={'url': 'https://example.com'}).status_code == 400


def test_fix_route_for_operator(client):
    http, db, zones, who = client
    sid = _session(db, OFFICE)
    who['id'], who['row'], who['sid'] = OFFICE, (OFFICE, None, 'Офисова Алия', 'operator'), sid
    body = http.post('/api/qr-geo/fix', json={'lat': ABAYA[0], 'lng': ABAYA[1], 'accuracy': 30}).get_json()
    assert body['granted'] is True and body['geo']['zones'][0]['name'] == 'Офис на Абая'
    assert http.post('/api/qr-geo/fix', json={'lat': 'x'}).status_code == 400
