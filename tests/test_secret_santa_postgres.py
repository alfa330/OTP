# -*- coding: utf-8 -*-
"""«Тайный Санта» на настоящем SQL: SANTA_TEST_PORT — порт локального Postgres.

Здесь исполняется то, что tests/test_secret_santa.py подменяет: выборки
queries.py, ограничения таблиц, замок отдела и триггеры колокола. Главное —
гонка: двое жмут «Вытянуть имя» в одну секунду, и у одного коллеги не должно
оказаться двух Сант, а у жеребьёвки — ошибки уникальности.

Ни боевых учёток, ни импорта приложения: только 127.0.0.1, своя схема со
случайным именем, в конце она удаляется. Запуск (пароль — через PGPASSWORD):

    SANTA_TEST_PORT=55433 PGPASSWORD=verify python -m pytest tests/test_secret_santa_postgres.py

Люди выдуманы.
"""
import contextlib
import json
import os
import random
import select
import threading
import time
import uuid
from datetime import date, datetime

import pytest

from secret_santa import access, notify, queries, rules, schema, service

PORT = os.environ.get('SANTA_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (SANTA_TEST_PORT)')

SEASON = 2026
TODAY = date(2026, 12, 2)
DRAW_DAY = date(2026, 12, 15)
DAYS = {'wish_deadline': date(2026, 12, 10), 'draw_from': DRAW_DAY, 'gift_day': date(2026, 12, 25)}
SIGNATURE = '[[[100,150],[300,160],[500,140]]]'

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, code text, name text NOT NULL,
                              head_user_id integer, is_active boolean NOT NULL DEFAULT TRUE);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text NOT NULL,
                        status text NOT NULL DEFAULT 'working', department_id integer REFERENCES departments(id),
                        supervisor_id integer, gender varchar(20),
                        avatar_bucket text, avatar_blob_path text, telegram_id bigint);
    INSERT INTO departments (id, code, name, head_user_id) VALUES
        (5, 'szov', 'СЗоВ', 4), (6, 'op', 'Отдел продаж', NULL), (7, 'old', 'Закрытый', NULL);
    UPDATE departments SET is_active = FALSE WHERE id = 7;
    -- Состав игры (07.12.2026): руководитель, СВ отдела и их операторы; стажёры не играют (08.12.2026).
    -- В СЗоВ руководитель 4 — он же СВ, остальные — его группа.
    INSERT INTO users (id, name, role, status, department_id, supervisor_id, telegram_id) VALUES
        (1, 'Арманова Айгерим', 'operator', 'working', 5, 4, 9001),
        (2, 'Бекова Дана', 'operator', 'working', 5, 4, 9002),
        (3, 'Ветров Илья', 'operator', 'working', 5, 4, NULL),
        (4, 'Глава Отдела', 'sv', 'working', 5, NULL, 9004),
        (5, 'Не Вступивший', 'operator', 'working', 5, 4, 9005),
        (6, 'Уволенный Сотрудник', 'operator', 'fired', 5, 4, 9006),
        (7, 'Отпуск Безсодержания', 'operator', 'bs', 5, 4, NULL),
        (8, 'Продажник Один', 'operator', 'working', 6, 12, NULL),
        (9, 'Супер Админ', 'super_admin', 'working', NULL, NULL, NULL),
        (10, 'Закрытый Отдел', 'operator', 'working', 7, NULL, NULL),
        (12, 'СВ Продаж', 'sv', 'working', 6, NULL, NULL);
'''


class _Db:
    """Тот же контракт, что Database._get_cursor: коммит по выходу, откат по исключению."""

    def __init__(self, name):
        self.name = name

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres',
                                connect_timeout=3)
        with conn.cursor() as cur:
            cur.execute('SET search_path TO ' + self.name)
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


@pytest.fixture
def db():
    name = 't_secret_santa_' + uuid.uuid4().hex
    base = _Db(name)
    admin = base.connect()
    try:
        with admin.cursor() as cur:
            cur.execute('CREATE SCHEMA ' + name)
            cur.execute('SET search_path TO ' + name)
            cur.execute(BASE_DDL)
            schema.init_secret_santa_schema(cur)
            schema.init_secret_santa_schema(cur)              # повторный старт — без ошибок
            cur.execute('INSERT INTO secret_santa_departments (season, department_id) VALUES (%s, 5), (%s, 7)',
                        (SEASON, SEASON))
        admin.commit()
    except Exception:
        admin.rollback()
        admin.close()
        raise
    try:
        yield base
    finally:
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA ' + name + ' CASCADE')
        admin.commit()
        admin.close()


def _ctx(db, user_id):
    with db._get_cursor() as cur:
        return queries.load_context(cur, user_id, SEASON)


def _schedule(db, department_id=5, actor=4, **days):
    with db._get_cursor() as cur:
        queries.save_schedule(cur, SEASON, department_id, {**DAYS, **days}, actor)


def _join(db, *uids):
    for uid in uids:
        with db._get_cursor() as cur:
            service.join(cur, _ctx(db, uid), season=SEASON, today=TODAY, wish='Пожелание %d' % uid,
                         signature_json=SIGNATURE)


def _draw(db, uid, seed=0, replace=False):
    with db._get_cursor() as cur:
        return service.draw(cur, _ctx(db, uid), season=SEASON, today=DRAW_DAY, replace=replace,
                            rng=random.Random(seed))


def test_schema_ready_and_context(db):
    with db._get_cursor() as cur:
        assert schema.schema_is_ready(cur)
    me = _ctx(db, 1)
    assert me['department_enabled'] is True and me['status'] == 'working'
    head = _ctx(db, 4)
    assert head['headed_department_ids'] == [5] and head['headed_enabled_ids'] == [5]
    assert _ctx(db, 8)['department_enabled'] is False
    assert _ctx(db, 9)['department_id'] is None and _ctx(db, 9)['department_enabled'] is False
    # Отдел выключен в «Отделах» — не играет, даже если остался в настройках игры.
    assert _ctx(db, 10)['department_enabled'] is False
    assert _ctx(db, 404) is None


def test_join_is_one_transaction_and_wish_is_final(db):
    _schedule(db)
    _join(db, 1)
    with db._get_cursor() as cur:
        assert queries.get_agreement(cur, SEASON, 1)['signature'] == json.loads(SIGNATURE)
        assert queries.get_wish(cur, SEASON, 1)['text'] == 'Пожелание 1'
        assert queries.insert_wish(cur, SEASON, 1, 'Другое') is False             # не перезаписывает
        assert queries.insert_agreement(cur, SEASON, 1, 5, '[[[0,0],[200,0]]]') is False
        assert queries.get_wish(cur, SEASON, 1)['text'] == 'Пожелание 1'
    # Ошибка посреди вступления (пустое пожелание) не оставляет полусоглашения.
    with pytest.raises(service.SantaError):
        with db._get_cursor() as cur:
            service.join(cur, _ctx(db, 2), season=SEASON, today=TODAY, wish='   ', signature_json=SIGNATURE)
    with db._get_cursor() as cur:
        assert queries.get_agreement(cur, SEASON, 2) is None


def test_members_are_joined_or_not(db):
    _schedule(db)
    _join(db, 1, 2)
    with db._get_cursor() as cur:
        cur.execute("INSERT INTO secret_santa_wishes (season, user_id, wish) VALUES (%s, 3, 'без подписи')",
                    (SEASON,))
        members = queries.load_members(cur, SEASON, 5)
    assert sorted(members) == [1, 2, 3, 4, 5]                 # уволенного и «Б/С» нет
    assert [uid for uid in sorted(members) if members[uid]['joined']] == [1, 2]
    assert members[1]['key'] == rules.person_key('Арманова Айгерим')


def test_whole_department_draws_a_cycle(db):
    _schedule(db)
    order = [3, 1, 4, 2]
    _join(db, *order)
    for seed, uid in enumerate(order):
        assert _draw(db, uid, seed)['drawn']
    with db._get_cursor() as cur:
        pairs = queries.load_pairs(cur, SEASON, 5)
        overview = {row['id']: row for row in queries.settings_overview(cur, SEASON)}
        screen = service.screen(cur, _ctx(db, 1), season=SEASON, today=DRAW_DAY,
                                now=queries.now_almaty())
    assert sorted(g for g, _r in pairs) == [1, 2, 3, 4]
    assert sorted(r for _g, r in pairs) == [1, 2, 3, 4]      # 5 не вступил — его имя не выпало
    assert all(g != r for g, r in pairs)
    row = overview[5]
    assert (row['enabled'], row['people'], row['joined'], row['drawn']) == (True, 5, 4, 4)
    assert row['schedule']['draw_from'] == DRAW_DAY and row['head_name'] == 'Глава Отдела'
    assert overview[6]['enabled'] is False and overview[6]['schedule'] is None and 7 not in overview
    receiver = screen['pair']['receiver']
    assert screen['pair']['state'] == 'active' and receiver['wish'] == 'Пожелание %d' % receiver['id']
    with db._get_cursor() as cur:
        only = queries.settings_overview(cur, SEASON, [5])
    assert [r['id'] for r in only] == [5]


def test_constraints_hold_without_the_code(db):
    import psycopg2
    with db._get_cursor() as cur:
        queries.insert_pair(cur, SEASON, 5, 1, 2)
    for args in ((SEASON, 5, 3, 2), (SEASON, 5, 1, 3), (SEASON, 5, 3, 3)):   # второй Санта / второй подарок / сам себе
        with pytest.raises(psycopg2.IntegrityError):
            with db._get_cursor() as cur:
                queries.insert_pair(cur, *args)
    with pytest.raises(psycopg2.IntegrityError):
        with db._get_cursor() as cur:
            queries.insert_wish(cur, SEASON, 1, 'я' * (rules.WISH_MAX_LENGTH + 1))
    with pytest.raises(psycopg2.IntegrityError):
        with db._get_cursor() as cur:
            queries.insert_agreement(cur, SEASON, 1, 5, 'x' * 60001)
    with pytest.raises(psycopg2.IntegrityError):                              # порядок дат держит CHECK
        _schedule(db, draw_from=date(2026, 12, 9))                            # жеребьёвка раньше писем
    # Тот же день база пускает (с 08.12.2026 — жеребьёвка в последний день приёма писем
    # с точным временем); что без времени нельзя, держит rules.validate_schedule.


def test_schedule_and_announcement_marks(db):
    _schedule(db)
    _join(db, 1, 2, 3)
    with db._get_cursor() as cur:
        assert queries.get_schedule(cur, SEASON, 5)['set_by_name'] == 'Глава Отдела'
        assert queries.claim_draw_announcements(cur, SEASON, date(2026, 12, 14)) == []
        claimed = queries.claim_draw_announcements(cur, SEASON, DRAW_DAY)
        assert [c['department_id'] for c in claimed] == [5]
        recipients = queries.draw_announcement_recipients(cur, SEASON, [5])
    assert [(r['user_id'], r['telegram_id']) for r in recipients] == [(1, 9001), (2, 9002)]   # у 3 нет бота
    with db._get_cursor() as cur:
        assert queries.claim_draw_announcements(cur, SEASON, DRAW_DAY) == []              # одно на отдел
    _schedule(db, gift_day=date(2026, 12, 27))                                            # день подарков — не сброс
    with db._get_cursor() as cur:
        assert queries.claim_draw_announcements(cur, SEASON, DRAW_DAY) == []
    _schedule(db, draw_from=date(2026, 12, 16))                                           # перенос жеребьёвки — сброс
    with db._get_cursor() as cur:
        assert [c['department_id'] for c in queries.claim_draw_announcements(cur, SEASON, date(2026, 12, 16))] == [5]


def test_announce_draws_sends_once(db):
    _schedule(db)
    _join(db, 1, 2)
    sent = []
    from datetime import datetime
    assert notify.announce_draws(db, lambda chat, text: sent.append(chat), now=datetime(2026, 12, 15, 10, 30)) == (1, 2)
    assert sorted(sent) == [9001, 9002]
    assert notify.announce_draws(db, lambda chat, text: sent.append(chat), now=datetime(2026, 12, 15, 11, 0)) == (0, 0)


def test_reminder_state_and_bell_moment(db):
    from datetime import datetime
    _schedule(db)
    _join(db, 1, 2)

    def next_moment(cur, user_id, now):
        cur.execute('SELECT MIN(moment) FROM (%s) AS m(moment)' % queries.next_draw_day_sql(),
                    {'user_id': user_id, 'now': now, 'santa_season': SEASON})
        return cur.fetchone()[0]

    with db._get_cursor() as cur:
        state = queries.draw_reminder_state(cur, SEASON, 1)
        assert (state['draw_from'], state['drawn'], state['department_name']) == (DRAW_DAY, False, 'СЗоВ')
        assert queries.draw_reminder_state(cur, SEASON, 3) is None                # не вступил
        assert service.bell_reminder(cur, 1, today=DRAW_DAY)['draw_from'] == DRAW_DAY
        assert service.bell_reminder(cur, 1, today=date(2026, 12, 14)) is None
        assert next_moment(cur, 1, datetime(2026, 12, 14, 23, 0)) == datetime(2026, 12, 15, 0, 0)
        assert next_moment(cur, 1, datetime(2026, 12, 15, 0, 1)) is None
        assert next_moment(cur, 3, datetime(2026, 12, 14, 23, 0)) is None         # не вступил
    _draw(db, 1)
    with db._get_cursor() as cur:
        assert queries.draw_reminder_state(cur, SEASON, 1)['drawn'] is True
        assert service.bell_reminder(cur, 1, today=DRAW_DAY) is None


def test_bell_triggers_wake_the_right_people(db):
    _schedule(db)
    _join(db, 1, 2)
    listener = db.connect()
    listener.autocommit = True
    try:
        with listener.cursor() as cur:
            cur.execute('LISTEN bell_events')

        def payloads():
            out = []
            while select.select([listener], [], [], 2) != ([], [], []):
                listener.poll()
                while listener.notifies:
                    out.append(json.loads(listener.notifies.pop(0).payload))
                if out:
                    break
            return out

        _draw(db, 1)
        got = payloads()
        assert got and got[0]['u'] == [1]                                        # колокол дарящего
        _schedule(db, gift_day=date(2026, 12, 26))
        got = payloads()
        assert got and sorted(got[0]['u']) == [1, 2, 3, 4, 5, 6, 7]              # все сотрудники отдела
    finally:
        listener.close()


def test_department_toggle(db):
    with db._get_cursor() as cur:
        queries.set_department_enabled(cur, SEASON, 6, True, 9)
        queries.set_department_enabled(cur, SEASON, 6, True, 9)   # повтор — без ошибки
        assert queries.department_enabled(cur, SEASON, 6)
    assert _ctx(db, 8)['department_enabled'] is True
    with db._get_cursor() as cur:
        queries.set_department_enabled(cur, SEASON, 6, False, 9)
        assert not queries.department_enabled(cur, SEASON, 6)
    assert _ctx(db, 8)['department_enabled'] is False


def test_simultaneous_draws_never_share_a_receiver(db):
    """Двое тянут в одну секунду: замок отдела ставит их в очередь."""
    _schedule(db)
    _join(db, 1, 2, 3, 4)
    for round_ in range(12):
        with db._get_cursor() as cur:
            cur.execute('DELETE FROM secret_santa_pairs')
        barrier = threading.Barrier(4)
        errors = []

        def press(uid, seed):
            try:
                me = _ctx(db, uid)
                barrier.wait(timeout=5)
                with db._get_cursor() as cur:
                    service.draw(cur, me, season=SEASON, today=DRAW_DAY, rng=random.Random(seed))
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))

        threads = [threading.Thread(target=press, args=(uid, round_ * 10 + uid)) for uid in (1, 2, 3, 4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        assert not errors, errors
        with db._get_cursor() as cur:
            pairs = queries.load_pairs(cur, SEASON, 5)
        assert sorted(r for _g, r in pairs) == [1, 2, 3, 4], (round_, pairs)


def test_cleanup_in_old_department_keeps_fresh_pair_in_new(db):
    """Гонка из разбора 24.11: чистка пар старого отдела не трогает свежую пару
    переведённого человека в новом отделе (там свой замок)."""
    _schedule(db)
    _schedule(db, department_id=6)
    with db._get_cursor() as cur:
        cur.execute('INSERT INTO secret_santa_departments (season, department_id) VALUES (%s, 6)', (SEASON,))
        cur.execute("INSERT INTO users (id, name, role, status, department_id, supervisor_id) "
                    "VALUES (11, 'Продажник Два', 'operator', 'working', 6, 12)")
    _join(db, 1, 2, 11)
    with db._get_cursor() as cur:
        queries.insert_pair(cur, SEASON, 5, 1, 2)
        cur.execute('UPDATE users SET department_id = 6, supervisor_id = 12 WHERE id = 1')   # перевели в группу СВ продаж
    conn = db.connect()
    try:
        old = conn.cursor()
        queries.lock_department(old, 5)
        members = queries.load_members(old, SEASON, 5)
        pairs = queries.load_pairs(old, SEASON, 5)
        _draw(db, 1, seed=1)                                    # перевели — тянет в новом отделе
        queries.delete_pairs_of_givers(old, SEASON, 5, [g for g, _r in pairs if g not in members])
        conn.commit()
    finally:
        conn.close()
    with db._get_cursor() as cur:
        own = queries.own_pair(cur, SEASON, 1)
    assert own is not None and own['department_id'] == 6


def test_fired_giver_pair_is_cleaned_at_next_draw(db):
    _schedule(db)
    _join(db, 1, 2, 3)
    with db._get_cursor() as cur:
        queries.insert_pair(cur, SEASON, 5, 2, 1)
        cur.execute("UPDATE users SET status = 'fired' WHERE id = 2")
    _draw(db, 3)
    with db._get_cursor() as cur:
        assert queries.own_pair(cur, SEASON, 2) is None


def test_department_people_marks_on_real_sql(db):
    """Учёт сотрудников на настоящем SQL: кто в списке и какие у него отметки
    (глава своей группы видит и пары — test_game_leaders_see_pairs_on_real_sql)."""
    _schedule(db)
    _join(db, 1, 2, 3)
    with db._get_cursor() as cur:
        queries.insert_pair(cur, SEASON, 5, 1, 2)
        queries.insert_pair(cur, SEASON, 5, 2, 6)          # подопечный уволен — тянуть заново
        queries.insert_pair(cur, SEASON, 5, 7, 3)          # дарящий в «Б/С» — Санта не засчитан
    with db._get_cursor() as cur:
        data = service.department_people(cur, _ctx(db, 4), season=SEASON, department_id=5)
        people = {p['id']: p for p in data['people']}
        assert set(people) == {1, 2, 3, 4, 5}               # уволенный и «Б/С» не в списке
        assert [p['name'] for p in data['people']] == sorted(p['name'] for p in data['people'])
        assert people[1]['joined'] and people[1]['pair'] == 'active' and not people[1]['has_santa']
        assert people[2]['pair'] == 'gone' and people[2]['has_santa']
        assert people[3]['joined'] and people[3]['pair'] == 'none' and not people[3]['has_santa']
        assert not people[4]['joined'] and people[4]['joined_at'] is None
        assert data['counts'] == {'people': 5, 'joined': 3, 'drawn': 1, 'with_santa': 1}
        assert 'signature' not in repr(data)                # подпись — отдельной ручкой
        with pytest.raises(service.SantaError):
            service.department_people(cur, _ctx(db, 9), season=SEASON, department_id=7)   # отдел закрыт
        with pytest.raises(service.SantaError):
            service.department_people(cur, _ctx(db, 1), season=SEASON, department_id=5)   # рядовой


def test_game_leaders_see_pairs_on_real_sql(db):
    """Контроль игры (03.12.2026): супер-админу и главе группы — пожелание, кого
    вытянул и кто Санта; участнику учёт закрыт."""
    _schedule(db)
    _join(db, 1, 2, 3)
    with db._get_cursor() as cur:
        queries.insert_pair(cur, SEASON, 5, 1, 2)
        queries.insert_pair(cur, SEASON, 5, 2, 6)          # подопечный уволен
    with db._get_cursor() as cur:
        full = service.department_people(cur, _ctx(db, 9), season=SEASON, department_id=5)
        head = service.department_people(cur, _ctx(db, 4), season=SEASON, department_id=5)
        agreement = service.member_agreement(cur, _ctx(db, 9), season=SEASON, department_id=5, user_id=1)
        assert service.member_agreement(cur, _ctx(db, 4), season=SEASON, department_id=5, user_id=1)['name']
        for viewer in (1, 8):                                  # участник; сотрудник другого отдела
            with pytest.raises(service.SantaError) as error:
                service.member_agreement(cur, _ctx(db, viewer), season=SEASON, department_id=5, user_id=1)
            assert error.value.status == 403
    rows = {p['id']: p for p in full['people']}
    assert full['details'] and head['details']
    assert rows[1]['wish'] == 'Пожелание 1'
    assert rows[1]['receiver']['id'] == 2 and rows[1]['receiver']['in_game'] is True
    assert rows[2]['receiver']['id'] == 6 and rows[2]['receiver']['in_game'] is False
    assert rows[2]['santa']['id'] == 1 and rows[2]['santa']['in_game'] is True
    assert rows[3]['santa'] is None and rows[3]['receiver'] is None
    assert rows[4]['wish'] is None and rows[4]['accepted_at'] is None
    assert len(full['people']) == len(head['people'])         # джойны не плодят строки
    assert {p['id']: p for p in head['people']}[1]['receiver']['id'] == 2
    assert agreement['name'] and agreement['wish'] == 'Пожелание 1'
    assert isinstance(agreement['signature'], list) and agreement['signature']


def test_gift_limit_is_written_once(db):
    """Сумма подарка: обязательна при назначении, после записи не меняется —
    и сервисом, и самим запросом (COALESCE), и вне диапазона её не записать."""
    with db._get_cursor() as cur:
        service.set_schedule(cur, _ctx(db, 4), season=SEASON, today=TODAY, department_id=5,
                             raw={**{k: v.isoformat() for k, v in DAYS.items()}, 'gift_limit': '10 000'})
    with db._get_cursor() as cur:
        assert queries.get_schedule(cur, SEASON, 5)['gift_limit'] == 10000
    with pytest.raises(service.SantaError) as error:
        with db._get_cursor() as cur:
            service.set_schedule(cur, _ctx(db, 9), season=SEASON, today=TODAY, department_id=5,
                                 raw={**{k: v.isoformat() for k, v in DAYS.items()}, 'gift_limit': 20000})
    assert error.value.code == 'SANTA_LIMIT_LOCKED'
    with db._get_cursor() as cur:                             # мимо сервиса — запрос сам не перезапишет
        queries.save_schedule(cur, SEASON, 5, {**DAYS, 'gift_limit': 20000}, 4)
    with db._get_cursor() as cur:
        assert queries.get_schedule(cur, SEASON, 5)['gift_limit'] == 10000
        overview = {d['id']: d for d in queries.settings_overview(cur, SEASON)}
        assert overview[5]['schedule']['gift_limit'] == 10000
    import psycopg2
    with pytest.raises(psycopg2.errors.CheckViolation):
        with db._get_cursor() as cur:
            cur.execute('UPDATE secret_santa_schedules SET gift_limit = 50 WHERE department_id = 5')


def test_gift_limit_migration_on_old_table(db):
    """Живая база с таблицей сроков без суммы: старт добавляет колонку и
    ограничение, прежние сроки получают NULL и следующее сохранение просит сумму."""
    with db._get_cursor() as cur:
        cur.execute('ALTER TABLE secret_santa_schedules DROP CONSTRAINT secret_santa_schedules_gift_limit')
        cur.execute('ALTER TABLE secret_santa_schedules DROP COLUMN gift_limit')
        cur.execute("INSERT INTO secret_santa_schedules (season, department_id, wish_deadline, draw_from, gift_day) "
                    "VALUES (%s, 5, '2026-12-10', '2026-12-15', '2026-12-25')", (SEASON,))
        schema.init_secret_santa_schema(cur)
        schema.init_secret_santa_schema(cur)                   # повторный старт — без ошибок
        cur.execute("SELECT count(*) FROM pg_constraint WHERE conname = 'secret_santa_schedules_gift_limit'")
        assert cur.fetchone()[0] == 1
        assert queries.get_schedule(cur, SEASON, 5)['gift_limit'] is None
    with pytest.raises(service.SantaError) as error:
        with db._get_cursor() as cur:
            service.set_schedule(cur, _ctx(db, 4), season=SEASON, today=TODAY, department_id=5,
                                 raw={k: v.isoformat() for k, v in DAYS.items()})
    assert error.value.code == 'SANTA_LIMIT_REQUIRED'


def _preset(db, giver, receiver, today=TODAY, who=4):
    with db._get_cursor() as cur:
        service.set_preset(cur, _ctx(db, who), season=SEASON, today=today, department_id=5,
                           giver_id=giver, receiver_id=receiver)


def test_presets_on_real_sql(db):
    """Заданные пары (04.12.2026 — глава СЗоВ, с 08.12.2026 — руководитель любой группы):
    отделы в игре в контексте, порядок задания, ограничения таблицы, жеребьёвка отдаёт
    заданное, учёт главы показывает."""
    import psycopg2
    head = _ctx(db, 4)
    assert head['enabled_department_ids'] == [5] and access.can_preset(head, 5)   # 7 в игре, но закрыт
    assert not access.can_preset(_ctx(db, 9), 5)                  # супер-админ — нет
    with db._get_cursor() as cur:                              # владелец портала — да
        cur.execute("INSERT INTO users (id, name, role) VALUES (%s, 'Владелец Портала', 'super_admin')",
                    (access.LEAD_USER_IDS[0],))
    assert access.can_preset(_ctx(db, access.LEAD_USER_IDS[0]), 5)
    assert not access.can_preset(_ctx(db, access.LEAD_USER_IDS[0]), 6)            # ОП ещё не в игре
    with db._get_cursor() as cur:                              # ОП в игре, его глава — СВ продаж 12
        cur.execute('INSERT INTO secret_santa_departments (season, department_id) VALUES (%s, 6)', (SEASON,))
        cur.execute('UPDATE departments SET head_user_id = 12 WHERE id = 6')
    assert _ctx(db, 4)['enabled_department_ids'] == [5, 6]
    assert access.can_preset(_ctx(db, 12), 6) and not access.can_preset(_ctx(db, 12), 5)
    assert access.can_preset(_ctx(db, access.LEAD_USER_IDS[0]), 6) and not access.can_preset(_ctx(db, 4), 6)
    _schedule(db, gift_limit=10000)
    _join(db, 1, 2, 3, 4)
    _preset(db, 1, 2)
    _preset(db, 3, 4)
    _preset(db, 1, 3)                                          # поменял — стала поздней
    with db._get_cursor() as cur:
        assert queries.load_presets(cur, SEASON, 5) == [(3, 4), (1, 3)]
        assert queries.user_names(cur, [1, 6]) == {1: 'Арманова Айгерим', 6: 'Уволенный Сотрудник'}
    for args in ((SEASON, 5, 2, 4), (SEASON, 5, 2, 2)):        # одно имя двоим / сам себе — держит таблица
        with pytest.raises(psycopg2.IntegrityError):
            with db._get_cursor() as cur:
                queries.save_preset(cur, *args, 4)
    with pytest.raises(service.SantaError) as error:           # 4 → 1: Бекова Дана осталась бы без пары
        _preset(db, 4, 1)
    assert error.value.code == 'SANTA_PRESET_DEAD_END' and 'Бекова Дана останется без пары' in error.value.message
    _preset(db, 1, None)
    _preset(db, 1, 2)
    with db._get_cursor() as cur:
        assert queries.load_presets(cur, SEASON, 5) == [(3, 4), (1, 2)]
    _preset(db, 2, 3, today=DRAW_DAY)                          # жеребьёвка идёт: 2 ещё не тянул (08.12.2026)
    for seed, uid in enumerate((2, 4, 1, 3)):
        assert _draw(db, uid, seed)['drawn']
    with db._get_cursor() as cur:
        pairs = dict(queries.load_pairs(cur, SEASON, 5))
        view = service.department_people(cur, _ctx(db, 4), season=SEASON, department_id=5, today=DRAW_DAY)
        admin = service.department_people(cur, _ctx(db, 9), season=SEASON, department_id=5, today=DRAW_DAY)
    assert (pairs[1], pairs[3]) == (2, 4) and sorted(pairs.values()) == [1, 2, 3, 4]
    rows = {p['id']: p for p in view['people']}
    assert view['presets'] == {'mode': 'draw', 'count': 3}
    assert rows[1]['preset']['state'] == 'done' and rows[4]['preset_santa']['id'] == 3
    assert 'presets' not in admin and 'preset' not in json.dumps(admin, ensure_ascii=False)


def test_presets_table_appears_on_live_base(db):
    """Живая база до 04.12.2026 — без таблицы пар главы: раздел честно «не
    готов», пока старт её не создаст."""
    with db._get_cursor() as cur:
        cur.execute('DROP TABLE secret_santa_presets')
        cur.execute('DROP TABLE secret_santa_late_joins')          # её тогда тоже не было (07.12.2026)
        cur.execute('DROP TABLE secret_santa_exclusions, secret_santa_log')   # и их (08.12.2026)
        assert not schema.schema_is_ready(cur)
        schema.init_secret_santa_schema(cur)
        assert schema.schema_is_ready(cur)


def test_late_join_on_real_sql(db):
    """Вступление после срока (владелец 07.12.2026): супер-админ (9) открывает, человек
    вступает во время жеребьёвки и встаёт в неё; таблица держит одну строку на
    человека в сезоне; перевод в другой отдел разрешение не переносит."""
    _schedule(db)
    _join(db, 1, 2, 4)
    _draw(db, 1, seed=1)                                   # жеребьёвка идёт: один вытянул
    admin = _ctx(db, 9)
    with db._get_cursor() as cur:
        assert queries.get_late_join(cur, SEASON, 5) is None
        service.set_late_join(cur, admin, season=SEASON, today=DRAW_DAY, department_id=5, user_id=5, opened=True)
        service.set_late_join(cur, admin, season=SEASON, today=DRAW_DAY, department_id=5, user_id=5, opened=True)
        assert queries.get_late_join(cur, SEASON, 5)['department_id'] == 5
        assert queries.late_join_ids(cur, SEASON, 5) == {5}
        assert queries.late_join_ids(cur, SEASON, 6) == set()
        cur.execute('SELECT count(*), max(opened_by) FROM secret_santa_late_joins')
        assert cur.fetchone() == (1, 9)
        view = service.department_people(cur, admin, season=SEASON, department_id=5, today=DRAW_DAY)
    assert view['late_join'] == {'can_open': True}
    assert {p['id']: p['late_join'] for p in view['people']}[5] is True
    with db._get_cursor() as cur:
        screen = service.screen(cur, _ctx(db, 5), season=SEASON, today=DRAW_DAY,
                                now=datetime.combine(DRAW_DAY, datetime.min.time()).replace(hour=12))
        assert (screen['can_join'], screen['late_join']) == (True, 'open')
        service.join(cur, _ctx(db, 5), season=SEASON, today=DRAW_DAY, wish='Плед', signature_json=SIGNATURE)
    for uid, seed in ((5, 2), (2, 3), (4, 4)):
        assert _draw(db, uid, seed=seed) == {'drawn': True}
    with db._get_cursor() as cur:
        pairs = dict(queries.load_pairs(cur, SEASON, 5))
        assert sorted(pairs.values()) == [1, 2, 4, 5] and 5 in pairs
        # Закрыть уже вступившему нельзя; не вступившему — строка уходит.
        with pytest.raises(service.SantaError):
            service.set_late_join(cur, admin, season=SEASON, today=DRAW_DAY, department_id=5, user_id=5,
                                  opened=False)
    with db._get_cursor() as cur:
        assert queries.delete_late_join(cur, SEASON, 5) == 1
        assert queries.get_late_join(cur, SEASON, 5) is None


def test_late_join_table_appears_on_live_base(db):
    """Живая база до 07.12.2026 — без таблицы вступления после срока."""
    with db._get_cursor() as cur:
        cur.execute('DROP TABLE secret_santa_late_joins')
        cur.execute('DROP TABLE secret_santa_exclusions, secret_santa_log')   # их тогда тоже не было (08.12.2026)
        assert not schema.schema_is_ready(cur)
        schema.init_secret_santa_schema(cur)
        assert schema.schema_is_ready(cur)


def _edit_wish(db, who, user_id, wish):
    with db._get_cursor() as cur:
        service.edit_wish(cur, _ctx(db, who), season=SEASON, department_id=5, user_id=user_id, wish=wish)


def test_wish_edit_on_real_sql(db):
    """Пожелание меняют владелец портала и Руслан (07.12.2026), с 08.12.2026 — и
    руководитель группы: текст новый, когда человек вступил — прежнее, кто поменял —
    в учёте у всех, кто видит пожелания; Санта видит новое. Без пожелания и не из
    состава отдела — не трогаем; CHECK длины держит и правку."""
    import psycopg2
    owner = access.LEAD_USER_IDS[0]
    with db._get_cursor() as cur:
        cur.execute("INSERT INTO users (id, name, role) VALUES (%s, 'Владелец Портала', 'super_admin')", (owner,))
    _schedule(db)
    _join(db, 1, 2, 3)
    for uid in (1, 2, 3):
        assert _draw(db, uid, seed=uid)['drawn']
    with db._get_cursor() as cur:
        santa = next(g for g, r in queries.load_pairs(cur, SEASON, 5) if r == 3)
        before = {p['id']: p for p in queries.department_people(cur, SEASON, 5, details=True)}
        created = queries.get_wish(cur, SEASON, 3)['created_at']
        cur.execute("INSERT INTO secret_santa_wishes (season, user_id, wish) VALUES (%s, 3, 'Прошлогоднее')",
                    (SEASON - 1,))
    _edit_wish(db, owner, 3, ' Тёплый плед \r\n')
    _edit_wish(db, owner, 1, 'Пожелание 1')                    # тот же текст — не правка
    with db._get_cursor() as cur:
        assert queries.get_wish(cur, SEASON, 3) == {'text': 'Тёплый плед', 'created_at': created}
        assert queries.get_wish(cur, SEASON - 1, 3)['text'] == 'Прошлогоднее'     # прошлый сезон не задет
        cur.execute('SELECT user_id, updated_by, updated_at >= created_at FROM secret_santa_wishes '
                    'WHERE updated_by IS NOT NULL')
        assert cur.fetchall() == [(3, owner, True)]
        screen = service.screen(cur, _ctx(db, santa), season=SEASON, today=DRAW_DAY, now=queries.now_almaty())
        head = service.department_people(cur, _ctx(db, 4), season=SEASON, department_id=5, today=DRAW_DAY)
        mine = service.department_people(cur, _ctx(db, owner), season=SEASON, department_id=5, today=DRAW_DAY)
        assert queries.update_wish(cur, SEASON, 5, 'Плед', owner) is False      # строки нет — нечего менять
    assert screen['pair']['receiver']['wish'] == 'Тёплый плед'
    rows = {p['id']: p for p in head['people']}
    assert rows[3]['wish'] == 'Тёплый плед' and rows[3]['wish_edited']['by_name'] == 'Владелец Портала'
    assert rows[3]['wish_edited']['at'] and rows[3]['joined_at'] == before[3]['joined_at']
    assert rows[1]['wish_edited'] is None and rows[5]['wish_edited'] is None
    assert len(head['people']) == len(before)                   # джойн не плодит строки
    assert mine['wish_edit'] is True and head['wish_edit'] is True
    # У уволенного и у сотрудника другого отдела пожелания есть, но в учёте отдела 5 их нет.
    with db._get_cursor() as cur:
        cur.execute("INSERT INTO secret_santa_wishes (season, user_id, wish) VALUES (%s, 6, 'Плед'), (%s, 8, 'Плед')",
                    (SEASON, SEASON))
    for who, user_id, code in ((owner, 5, 'SANTA_WISH_NOT_FOUND'), (owner, 6, 'SANTA_WISH_NOT_MEMBER'),
                               (owner, 8, 'SANTA_WISH_NOT_MEMBER'), (owner, 9, 'SANTA_WISH_NOT_MEMBER'),
                               (12, 3, 'SANTA_WISH_EDIT_FORBIDDEN'), (9, 3, 'SANTA_WISH_EDIT_FORBIDDEN'),
                               # 2 здесь — участница, не Руслан: без учёта номер правки не даёт
                               (2, 3, 'SANTA_WISH_EDIT_FORBIDDEN'), (1, 3, 'SANTA_WISH_EDIT_FORBIDDEN')):
        with pytest.raises(service.SantaError) as error:
            _edit_wish(db, who, user_id, 'Другое')
        assert error.value.code == code, (who, user_id)
    with pytest.raises(psycopg2.errors.CheckViolation):
        with db._get_cursor() as cur:
            queries.update_wish(cur, SEASON, 3, 'я' * (rules.WISH_MAX_LENGTH + 1), owner)
    with db._get_cursor() as cur:
        cur.execute('SELECT user_id, wish FROM secret_santa_wishes WHERE season = %s AND user_id IN (3, 6, 8) '
                    'ORDER BY user_id', (SEASON,))
        assert cur.fetchall() == [(3, 'Тёплый плед'), (6, 'Плед'), (8, 'Плед')]


def test_wish_editor_column_appears_on_live_base(db):
    """Живая база до 07.12.2026 — пожелания без updated_by: старт добавляет колонку,
    прежние пожелания — такие, как их написали сами участники."""
    _schedule(db)
    _join(db, 1)
    with db._get_cursor() as cur:
        cur.execute('ALTER TABLE secret_santa_wishes DROP COLUMN updated_by')
        schema.init_secret_santa_schema(cur)
        schema.init_secret_santa_schema(cur)                   # повторный старт — без ошибок
        rows = {p['id']: p for p in queries.department_people(cur, SEASON, 5, details=True)}
    assert rows[1]['wish'] == 'Пожелание 1' and rows[1]['wish_edited'] is None



def _mark(db, who, user_id, brought=True, department_id=5):
    with db._get_cursor() as cur:
        return service.mark_gift(cur, _ctx(db, who), season=SEASON, department_id=department_id,
                                 user_id=user_id, brought=brought)


def test_gift_marks_on_real_sql(db):
    """«Принёс подарок» (07.12.2026, с 08.12.2026 — в любом отделе): ставят руководитель группы,
    владелец портала и Руслан — отметка на паре,
    повторная не сдвигает ни время, ни автора, снять можно; без пары и не из состава —
    отказ; видят руководитель и супер-админ; в выгрузке — только вступившие."""
    _schedule(db)
    _join(db, 1, 2, 3)
    for uid in (1, 2, 3):
        assert _draw(db, uid, seed=uid)['drawn']
    first = _mark(db, 4, 2)
    assert first['id'] == 2 and first['gift']['by_name'] == 'Глава Отдела' and first['gift']['at']
    assert _mark(db, 4, 2) == first                               # повторно — то же время и автор
    with db._get_cursor() as cur:
        assert queries.department_info(cur, 5)['code'] == 'szov'
        cur.execute('SELECT giver_id, gift_marked_by FROM secret_santa_pairs WHERE gift_marked_at IS NOT NULL')
        assert cur.fetchall() == [(2, 4)]
        head = service.department_people(cur, _ctx(db, 4), season=SEASON, department_id=5, today=DRAW_DAY)
        admin = service.department_people(cur, _ctx(db, 9), season=SEASON, department_id=5, today=DRAW_DAY)
        export = service.export_people(cur, _ctx(db, 9), season=SEASON, department_id=5)
    rows = {p['id']: p for p in head['people']}
    assert rows[2]['gift'] == first['gift'] and rows[1]['gift'] is None and rows[5]['gift'] is None
    assert (head['gifts'], head['export']) == ({'can_mark': True}, True)
    assert (admin['gifts'], admin['export']) == ({'can_mark': False}, True)
    # Все из учёта, вступили или нет (руководитель 4 и 5 — нет); уволенного и «Б/С» в учёте нет.
    assert [(p['id'], p['joined']) for p in export['people']] == [(1, True), (2, True), (3, True), (4, False), (5, False)]
    for who, user_id, code in ((4, 5, 'SANTA_GIFT_NO_PAIR'), (4, 6, 'SANTA_GIFT_NOT_MEMBER'),
                               (4, 8, 'SANTA_GIFT_NOT_MEMBER'), (9, 2, 'SANTA_GIFT_FORBIDDEN'),
                               (1, 2, 'SANTA_GIFT_FORBIDDEN')):
        with pytest.raises(service.SantaError) as error:
            _mark(db, who, user_id)
        assert error.value.code == code, (who, user_id)
    assert _mark(db, 4, 2, brought=False) == {'id': 2, 'gift': None}
    # «Галочку могут ставить, аур, я и руслан»: владелец портала отмечает, руководитель снимает.
    owner = access.LEAD_USER_IDS[0]
    with db._get_cursor() as cur:
        cur.execute("INSERT INTO users (id, name, role) VALUES (%s, 'Владелец Портала', 'super_admin')", (owner,))
    assert _mark(db, owner, 3)['gift']['by_name'] == 'Владелец Портала'
    assert _mark(db, 4, 3, brought=False) == {'id': 3, 'gift': None}
    with db._get_cursor() as cur:
        cur.execute('SELECT count(*) FROM secret_santa_pairs '
                    'WHERE gift_marked_at IS NOT NULL OR gift_marked_by IS NOT NULL')
        assert cur.fetchone()[0] == 0


def test_gift_mark_goes_with_the_pair(db):
    """Подопечный ушёл, человек вытянул другое имя — новая пара без отметки; пару
    в чужом отделе отметка не находит."""
    _schedule(db)
    _join(db, 1, 2, 3, 5)
    for uid in (1, 2, 3):
        assert _draw(db, uid, seed=uid)['drawn']
    _mark(db, 4, 1)
    with db._get_cursor() as cur:
        receiver = dict(queries.load_pairs(cur, SEASON, 5))[1]
        cur.execute("UPDATE users SET status = 'fired' WHERE id = %s", (receiver,))
    assert _draw(db, 1, seed=7, replace=True)['drawn']
    with db._get_cursor() as cur:
        assert dict(queries.load_pairs(cur, SEASON, 5))[1] != receiver
        cur.execute('SELECT count(*) FROM secret_santa_pairs WHERE gift_marked_at IS NOT NULL')
        assert cur.fetchone()[0] == 0
        assert queries.mark_gift(cur, SEASON, 6, 1, True, 4) is False
        assert queries.mark_gift(cur, SEASON - 1, 5, 1, True, 4) is False


def test_gift_columns_appear_on_live_base(db):
    """Живая база до 07.12.2026 — пары без отметок: старт добавляет колонки, пары
    целы, отметок нет."""
    _schedule(db)
    _join(db, 1, 2)
    for uid in (1, 2):
        assert _draw(db, uid, seed=uid)['drawn']
    with db._get_cursor() as cur:
        cur.execute('ALTER TABLE secret_santa_pairs DROP COLUMN gift_marked_at, DROP COLUMN gift_marked_by')
        schema.init_secret_santa_schema(cur)
        schema.init_secret_santa_schema(cur)                   # повторный старт — без ошибок
        rows = {p['id']: p for p in queries.department_people(cur, SEASON, 5, details=True)}
        assert len(queries.load_pairs(cur, SEASON, 5)) == 2
    assert rows[1]['receiver'] and rows[1]['gift'] is None and rows[2]['gift'] is None


ROSTER_DDL = '''
    INSERT INTO departments (id, code, name, head_user_id) VALUES (8, 'tez', 'Тез КЦ', 27);
    INSERT INTO users (id, name, role, status, department_id, supervisor_id, telegram_id) VALUES
        (20, 'Тренер Отдела', 'trainer', 'working', 5, NULL, 9020),
        (21, 'Админ Отдела', 'admin', 'working', 5, NULL, 9021),
        (22, 'Оператор Без СВ', 'operator', 'working', 5, NULL, 9022),
        (23, 'СВ В Отпуске Бс', 'sv', 'bs', 5, NULL, NULL),
        (24, 'Оператор Группы Бс', 'operator', 'working', 5, 23, 9024),
        (25, 'Оператор Из Продаж', 'operator', 'working', 6, 4, 9025),
        (26, 'Руководитель Со Стороны', 'admin', 'working', 6, NULL, 9026),
        (27, 'СВ Теза', 'sv', 'working', 8, NULL, NULL),
        (28, 'Стажёр Теза', 'trainee', 'working', 8, 27, NULL),
        (29, 'Супер Админ СЗоВ', 'super_admin', 'working', 5, NULL, NULL),
        (30, 'Тренер Теза', 'trainer', 'working', 8, NULL, NULL),
        (31, 'Оператор Теза Без СВ', 'operator', 'working', 8, NULL, NULL);
'''


def _roster_db(db):
    with db._get_cursor() as cur:
        cur.execute(ROSTER_DDL)
        cur.execute('INSERT INTO secret_santa_departments (season, department_id) VALUES (%s, 8)', (SEASON,))


def test_szov_plays_as_head_supervisors_and_their_team(db):
    """Владелец 07.12.2026: «в составе людей, так должны быть руководитель
    отдела, супервайзеры, и операторы данных супервайзеров» (стажёров с 08.12 нет) — «убери
    вот этих лишних из сзов». Тренер, админ и супер-админ СЗоВ, оператор без СВ —
    не в игре; группа СВ в «Б/С» играет без него; оператор СВ СЗоВ играет здесь,
    даже если в карточке другой отдел (тот не в игре)."""
    _roster_db(db)
    with db._get_cursor() as cur:
        szov = queries.load_members(cur, SEASON, 5)
    assert sorted(szov) == [1, 2, 3, 4, 5, 24, 25]
    for outsider in (20, 21, 22, 23, 29):
        me = _ctx(db, outsider)
        assert not access.plays(me) and me['in_roster'] is False, outsider
    assert _ctx(db, 20)['department_id'] == 5                     # вне игры — отдел из карточки
    assert not access.can_open_section(_ctx(db, 20)) and not access.can_open_section(_ctx(db, 21))
    assert access.can_open_section(_ctx(db, 29))                  # супер-админ ведёт игру, но не играет
    for player in (25, 24, 4, 3):
        me = _ctx(db, player)
        assert access.plays(me) and me['department_id'] == 5 and me['in_roster'], player
    with pytest.raises(service.SantaError) as error:
        _join(db, 20)
    assert (error.value.code, error.value.message) == ('SANTA_NOT_IN_GAME', 'Вы не в составе игры этого года')
    with db._get_cursor() as cur:                                  # глава СЗоВ из другого отдела — в игре СЗоВ
        cur.execute('UPDATE departments SET head_user_id = 26 WHERE id = 5')
    assert access.plays(_ctx(db, 26)) and _ctx(db, 26)['department_id'] == 5
    assert access.plays(_ctx(db, 4))                                # бывший глава — СВ отдела, играет
    _schedule(db)
    _join(db, 25, 26)
    with db._get_cursor() as cur:
        assert queries.get_agreement(cur, SEASON, 25)['department_id'] == 5
        overview = {row['id']: row for row in queries.settings_overview(cur, SEASON)}
        people = service.department_people(cur, _ctx(db, 9), season=SEASON, department_id=5)
        assert [r['user_id'] for r in queries.draw_announcement_recipients(cur, SEASON, [5])] == [25, 26]
        assert queries.draw_reminder_state(cur, SEASON, 26)['department_name'] == 'СЗоВ'
    assert sorted(p['id'] for p in people['people']) == [1, 2, 3, 4, 5, 24, 25, 26]
    assert (overview[5]['people'], overview[5]['composition']) == (8, True)


def test_other_departments_play_whole(db):
    """«оп и тез кц можешь не трогать»: отдел не из ROSTER_DEPARTMENT_CODES
    играет целиком — по карточке, любой должности; его глава из другого отдела
    играет там, где числится."""
    _roster_db(db)
    with db._get_cursor() as cur:
        tez = queries.load_members(cur, SEASON, 8)
        overview = {row['id']: row for row in queries.settings_overview(cur, SEASON)}
    assert sorted(tez) == [27, 30, 31]                             # тренер и оператор без СВ — тоже, стажёр 28 — нет
    assert (overview[8]['people'], overview[8]['composition']) == (3, False)
    assert (overview[6]['people'], overview[6]['composition']) == (3, False)   # 8, 12, 26; 25 — в СЗоВ
    with db._get_cursor() as cur:                                  # глава Теза из продаж — не в Тезе
        cur.execute('UPDATE departments SET head_user_id = 26 WHERE id = 8')
        assert 26 not in queries.load_members(cur, SEASON, 8)
    me = _ctx(db, 26)
    assert me['department_id'] == 6 and me['in_roster'] and not access.plays(me)   # продажи не в игре
    assert me['headed_enabled_ids'] == [8] and access.can_open_section(me)          # но сроки Теза ставит
    with db._get_cursor() as cur:                                  # в карточке СЗоВ, а СВ — из Теза: ни там, ни там
        cur.execute('UPDATE users SET supervisor_id = 27 WHERE id = 22')
    assert _ctx(db, 22)['in_roster'] is False


def test_trainees_do_not_play(db):
    """Владелец 08.12.2026: «Стажеры попали во все разделы куда только могут попасть операторы… Они сейчас даже
    в тайном санте есть». Стажёр не играет нигде: ни в отделе целиком (Тез, продажи), ни в составе СЗоВ, даже с СВ
    из состава; вступить не может, в учёте и счётчиках его нет. Вышел на линию (учётка стала операторской) — играет."""
    _roster_db(db)
    with db._get_cursor() as cur:
        cur.execute("INSERT INTO users (id, name, role, status, department_id, supervisor_id) VALUES "
                    "(40, 'Стажёр СЗоВ', 'trainee', 'working', 5, 4), (41, 'Стажёр Продаж', 'trainee', 'working', 6, NULL)")
        queries.set_department_enabled(cur, SEASON, 6, True, 9)
        members = {dept: queries.load_members(cur, SEASON, dept) for dept in (5, 6, 8)}
        overview = {row['id']: row for row in queries.settings_overview(cur, SEASON)}
    assert 40 not in members[5] and 41 not in members[6] and 28 not in members[8]
    assert overview[5]['people'] == len(members[5]) and overview[6]['people'] == len(members[6])
    for trainee in (40, 41, 28):
        me = _ctx(db, trainee)
        assert me['in_roster'] is False and not access.plays(me), trainee
    _schedule(db)
    with pytest.raises(service.SantaError) as error:
        _join(db, 40)
    assert error.value.code == 'SANTA_NOT_IN_GAME'
    with db._get_cursor() as cur:                                   # вышел на линию — в составе СЗоВ
        cur.execute("UPDATE users SET role = 'operator' WHERE id = 40")
        assert 40 in queries.load_members(cur, SEASON, 5)


def test_one_person_plays_in_one_department(db):
    """Отдел в игре важнее выключенного, при двух в игре — отдел из карточки;
    учёт и счётчики не считают человека дважды."""
    _roster_db(db)
    assert _ctx(db, 25)['department_id'] == 5                      # продажи не в игре — играет у своего СВ
    with db._get_cursor() as cur:
        queries.set_department_enabled(cur, SEASON, 6, True, 9)
    assert _ctx(db, 25)['department_id'] == 6                      # оба в игре — отдел из карточки
    with db._get_cursor() as cur:
        assert 25 not in queries.load_members(cur, SEASON, 5) and 25 in queries.load_members(cur, SEASON, 6)
        overview = {row['id']: row for row in queries.settings_overview(cur, SEASON)}
        cur.execute('UPDATE departments SET head_user_id = 8 WHERE id = 5')          # продажник — глава СЗоВ
    assert (overview[5]['people'], overview[6]['people']) == (6, 4)
    assert _ctx(db, 8)['department_id'] == 6 and _ctx(db, 8)['headed_enabled_ids'] == [5]
    with db._get_cursor() as cur:
        assert 8 not in queries.load_members(cur, SEASON, 5)
        queries.set_department_enabled(cur, SEASON, 6, False, 9)
    assert _ctx(db, 8)['department_id'] == 5                       # продажи выключили — играет в СЗоВ


def test_team_change_moves_the_player(db):
    """Оператора перевели в группу Теза — он играет там; его пара в СЗоВ у
    дарящего становится «подопечный ушёл». Стал тренером СЗоВ — не в игре."""
    _roster_db(db)
    _schedule(db)
    _join(db, 1, 2, 3)
    with db._get_cursor() as cur:
        queries.insert_pair(cur, SEASON, 5, 2, 1)
        cur.execute('UPDATE users SET supervisor_id = 27, department_id = 8 WHERE id = 1')
    assert _ctx(db, 1)['department_id'] == 8
    with db._get_cursor() as cur:
        screen = service.screen(cur, _ctx(db, 2), season=SEASON, today=DRAW_DAY, now=queries.now_almaty())
        people = {p['id']: p for p in service.department_people(cur, _ctx(db, 4), season=SEASON,
                                                                department_id=5)['people']}
    assert screen['pair']['state'] == 'gone'
    assert 1 not in people and people[2]['pair'] == 'gone'
    with db._get_cursor() as cur:
        cur.execute("UPDATE users SET supervisor_id = 4, department_id = 5, role = 'trainer' WHERE id = 1")
        assert 1 not in queries.load_members(cur, SEASON, 5)
        cur.execute("UPDATE users SET role = 'operator' WHERE id = 1")                 # обратно оператор — в игре
        assert 1 in queries.load_members(cur, SEASON, 5)


def test_draw_and_gift_time_on_real_sql(db):
    """Точное время (08.12.2026: «дату и точное время нужно задавать, могут менять
    суперадмины»): сроки хранят время, рассылка и будильник колокола ждут его, правка
    одного времени будит колокол отдела."""
    from datetime import datetime, time
    _schedule(db, draw_time=time(15, 0), gift_time=time(17, 30))
    _join(db, 1, 2)

    def next_moment(cur, user_id, now):
        cur.execute('SELECT MIN(moment) FROM (%s) AS m(moment)' % queries.next_draw_day_sql(),
                    {'user_id': user_id, 'now': now, 'santa_season': SEASON})
        return cur.fetchone()[0]

    with db._get_cursor() as cur:
        schedule = queries.get_schedule(cur, SEASON, 5)
        assert (schedule['draw_time'], schedule['gift_time']) == (time(15, 0), time(17, 30))
        overview = {d['id']: d for d in queries.settings_overview(cur, SEASON)}
        assert overview[5]['schedule']['draw_time'] == time(15, 0)
        assert queries.draw_reminder_state(cur, SEASON, 1)['gift_time'] == time(17, 30)
        assert next_moment(cur, 1, datetime(2026, 12, 15, 9, 0)) == datetime(2026, 12, 15, 15, 0)
        assert service.bell_reminder(cur, 1, today=DRAW_DAY, now=datetime(2026, 12, 15, 14, 59)) is None
        assert service.bell_reminder(cur, 1, today=DRAW_DAY, now=datetime(2026, 12, 15, 15, 0))['gift_time'] \
            == time(17, 30)
        assert queries.claim_draw_announcements(cur, SEASON, datetime(2026, 12, 15, 14, 59)) == []
        claimed = queries.claim_draw_announcements(cur, SEASON, datetime(2026, 12, 15, 15, 0))
        assert [(c['department_id'], c['gift_time']) for c in claimed] == [(5, time(17, 30))]
    listener = db.connect()
    listener.autocommit = True
    try:
        with listener.cursor() as cur:
            cur.execute('LISTEN bell_events')
        _schedule(db, draw_time=time(16, 0), gift_time=time(17, 30))           # поменяли только время
        got = []
        while not got and select.select([listener], [], [], 2) != ([], [], []):
            listener.poll()
            while listener.notifies:
                got.append(json.loads(listener.notifies.pop(0).payload))
        assert got and 1 in got[0]['u']
    finally:
        listener.close()
    with db._get_cursor() as cur:
        cur.execute('SELECT draw_notified_at FROM secret_santa_schedules WHERE season = %s AND department_id = 5',
                    (SEASON,))
        assert cur.fetchone()[0] is None                                          # новое время — сообщат заново


def test_time_columns_and_trigger_appear_on_live_base(db):
    """Живая база до 08.12.2026: сроки без времени и триггер без него. Старт добавляет
    колонки (прежние сроки — с начала дня) и один раз пересобирает триггер."""
    with db._get_cursor() as cur:
        _schedule(db)
        cur.execute('DROP TRIGGER trg_secret_santa_bell_schedules ON secret_santa_schedules')
        cur.execute('ALTER TABLE secret_santa_schedules DROP COLUMN draw_time, DROP COLUMN gift_time')
        cur.execute('CREATE TRIGGER trg_secret_santa_bell_schedules '
                    'AFTER INSERT OR UPDATE OF wish_deadline, draw_from, gift_day ON secret_santa_schedules '
                    'FOR EACH ROW EXECUTE FUNCTION secret_santa_bell_notify()')
        schema.init_secret_santa_schema(cur)
        schema.init_secret_santa_schema(cur)                                     # повторный старт — без ошибок
        schedule = queries.get_schedule(cur, SEASON, 5)
        assert (schedule['draw_time'], schedule['gift_time']) == (None, None)
        cur.execute("""
            SELECT array_agg(a.attname ORDER BY a.attname)
              FROM pg_trigger t JOIN pg_attribute a ON a.attrelid = t.tgrelid AND a.attnum = ANY (t.tgattr::int2[])
             WHERE t.tgname = 'trg_secret_santa_bell_schedules'
        """)
        assert cur.fetchone()[0] == ['draw_from', 'draw_time', 'gift_day', 'gift_time', 'no_draw', 'wish_deadline']
        cur.execute("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_secret_santa_bell_schedules'")
        assert cur.fetchone()[0] == 1


def test_same_day_draw_order_constraint_on_live_base(db):
    """Живая база до 08.12.2026: строгое «письма < жеребьёвка» в ограничении таблицы. Старт
    пересобирает его в «≤» — жеребьёвка в последний день приёма писем (с временем) пишется."""
    from datetime import time
    import psycopg2
    with db._get_cursor() as cur:
        cur.execute('ALTER TABLE secret_santa_schedules DROP CONSTRAINT secret_santa_schedules_order')
        cur.execute('ALTER TABLE secret_santa_schedules ADD CONSTRAINT secret_santa_schedules_order '
                    'CHECK (wish_deadline < draw_from AND draw_from <= gift_day)')
        schema.init_secret_santa_schema(cur)
        schema.init_secret_santa_schema(cur)                                     # повторный старт — без ошибок
        cur.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'secret_santa_schedules_order' "
                    "AND conrelid = 'secret_santa_schedules'::regclass")
        assert [row[0] for row in cur.fetchall()] == ['CHECK (((wish_deadline <= draw_from) AND (draw_from <= gift_day)))']
    _schedule(db, draw_from=DAYS['wish_deadline'], draw_time=time(16, 30))
    with db._get_cursor() as cur:
        schedule = queries.get_schedule(cur, SEASON, 5)
        assert (schedule['draw_from'], schedule['draw_time']) == (DAYS['wish_deadline'], time(16, 30))
    with pytest.raises(psycopg2.errors.CheckViolation):                          # раньше писем — держит база
        with db._get_cursor() as cur:
            queries.save_schedule(cur, SEASON, 5, {**DAYS, 'draw_from': date(2026, 12, 9)}, 4)


# ─────────────────────────────────────────────────────────────────────────────
# Убрать из игры и журнал изменений (владелец 08.12.2026)
# ─────────────────────────────────────────────────────────────────────────────

def _owner(db):
    owner = access.LEAD_USER_IDS[0]
    with db._get_cursor() as cur:
        cur.execute("INSERT INTO users (id, name, role) VALUES (%s, 'Владелец Портала', 'super_admin') "
                    "ON CONFLICT (id) DO NOTHING", (owner,))
    return owner


def _exclude(db, who, user_id, excluded=True, today=TODAY):
    with db._get_cursor() as cur:
        service.set_excluded(cur, _ctx(db, who), season=SEASON, today=today, department_id=5, user_id=user_id,
                             excluded=excluded)


def _log(db, who, **kwargs):
    with db._get_cursor() as cur:
        return service.change_log(cur, _ctx(db, who), season=SEASON, **kwargs)


def test_removed_person_leaves_the_roster_on_real_sql(db):
    """Убран из игры: его нет в составе ни одного отдела — контекст, учёт, счётчики,
    колокол и рассылка его не видят; в списке «Убраны» — в своём отделе, с тем, кто
    убрал; вернули — вступление на месте. Прошлый сезон этот не задевает."""
    owner = _owner(db)
    _schedule(db)
    _join(db, 1, 2, 3)
    _exclude(db, owner, 2)
    me = _ctx(db, 2)
    assert (me['in_roster'], me['department_enabled']) == (False, False)
    assert not access.can_open_section(me)
    with db._get_cursor() as cur:
        assert 2 not in queries.load_members(cur, SEASON, 5)
        assert not queries.in_department_roster(cur, SEASON, 2, 5)
        assert queries.removed_from_department(cur, SEASON, 2, 5)
        assert not queries.removed_from_department(cur, SEASON, 2, 6)
        assert not queries.removed_from_department(cur, SEASON, 1, 5)
        overview = {d['id']: d for d in queries.settings_overview(cur, SEASON)}
        assert (overview[5]['people'], overview[5]['joined']) == (4, 2)
        assert queries.draw_reminder_state(cur, SEASON, 2) is None
        assert 2 not in [r['user_id'] for r in queries.draw_announcement_recipients(cur, SEASON, [5])]
        view = service.department_people(cur, _ctx(db, owner), season=SEASON, department_id=5, today=TODAY)
        head = service.department_people(cur, _ctx(db, 4), season=SEASON, department_id=5, today=TODAY)
        admin = service.department_people(cur, _ctx(db, 9), season=SEASON, department_id=5, today=TODAY)
        cur.execute('SELECT season, user_id, department_id, excluded_by FROM secret_santa_exclusions')
        assert cur.fetchall() == [(SEASON, 2, 5, owner)]
    assert [p['id'] for p in view['people']] == [1, 3, 4, 5]
    assert [(p['id'], p['removed']['by_name']) for p in view['removed']] == [(2, 'Владелец Портала')]
    assert view['removed'][0]['removed']['at'] and view['exclude'] is True
    # Руководитель группы убирает и возвращает сам (08.12.2026), другой супер-админ — только видит.
    assert head['exclude'] is True and [p['id'] for p in head['removed']] == [2]
    assert 'exclude' not in admin and [p['id'] for p in admin['removed']] == [2]
    _exclude(db, owner, 2, excluded=False)
    assert _ctx(db, 2)['department_enabled'] is True
    with db._get_cursor() as cur:
        assert queries.load_members(cur, SEASON, 5)[2]['joined'] is True
        assert queries.removed_people(cur, SEASON, 5) == []
        queries.exclude_user(cur, SEASON - 1, 3, 5, owner)
    assert _ctx(db, 3)['department_enabled'] is True


def test_removed_in_the_middle_of_the_draw_on_real_sql(db):
    """Его вытянули — Санта тянет другое имя; он вытянул — его пару снимает следующая
    жеребьёвка, журнал пишет, чья и почему; вернуть, когда все уже вытянули, нельзя —
    отказ откатывает возврат."""
    owner = _owner(db)
    _schedule(db)
    _join(db, 1, 2, 3, 5)
    with db._get_cursor() as cur:
        queries.insert_pair(cur, SEASON, 5, 1, 2)
        queries.insert_pair(cur, SEASON, 5, 2, 3)
    _exclude(db, owner, 2, today=DRAW_DAY)
    with db._get_cursor() as cur:
        screen = service.screen(cur, _ctx(db, 1), season=SEASON, today=DRAW_DAY, now=queries.now_almaty())
    assert screen['pair']['state'] == 'gone'
    assert _draw(db, 1, seed=3, replace=True) == {'drawn': True}
    for uid, seed in ((3, 4), (5, 5)):
        assert _draw(db, uid, seed=seed) == {'drawn': True}
    with db._get_cursor() as cur:
        pairs = dict(queries.load_pairs(cur, SEASON, 5))
        assert sorted(pairs) == [1, 3, 5] and sorted(pairs.values()) == [1, 3, 5]
        cur.execute("SELECT action, actor_id, user_id, target_id, details FROM secret_santa_log "
                    "WHERE action IN ('exclude', 'pair_cleared') OR details ? 'replace' ORDER BY id")
        assert cur.fetchall() == [
            ('exclude', owner, 2, None, {'joined': True, 'receiver_id': 3, 'santa_id': 1}),
            ('pair_cleared', None, 2, 3, {'reason': 'left'}),
            ('draw', 1, 1, pairs[1], {'replace': True, 'before_id': 2}),
        ]
    with pytest.raises(service.SantaError) as error:
        _exclude(db, owner, 2, excluded=False, today=DRAW_DAY)
    assert error.value.code == 'SANTA_RESTORE_NO_PAIR'
    with db._get_cursor() as cur:
        assert queries.removed_from_department(cur, SEASON, 2, 5)
        cur.execute("SELECT count(*) FROM secret_santa_log WHERE action = 'restore'")
        assert cur.fetchone()[0] == 0


def test_bell_wakes_the_removed_and_the_returned(db):
    owner = _owner(db)
    _schedule(db)
    _join(db, 1, 2)
    listener = db.connect()
    listener.autocommit = True
    try:
        with listener.cursor() as cur:
            cur.execute('LISTEN bell_events')

        def woke(user_ids):
            # Канал общий для всей базы: соседний прогон тестов может прислать своё — ждём своё.
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if select.select([listener], [], [], 0.5) != ([], [], []):
                    listener.poll()
                    while listener.notifies:
                        if json.loads(listener.notifies.pop(0).payload)['u'] == user_ids:
                            return True
            return False

        _exclude(db, owner, 2, today=DRAW_DAY)
        assert woke([2])
        _exclude(db, owner, 2, excluded=False, today=DRAW_DAY)
        assert woke([2])
    finally:
        listener.close()


def test_change_log_on_real_sql(db):
    """Журнал на настоящем SQL: подробности — jsonb, имена — из users, фильтры и
    страницы; строки заданных пар — только там, где человек сам их задаёт (в отделе
    вне игры — никому); руководитель — своя группа; прошлый сезон не виден."""
    owner = _owner(db)
    _schedule(db)
    _join(db, 1, 2, 3)
    with db._get_cursor() as cur:
        service.edit_wish(cur, _ctx(db, owner), season=SEASON, department_id=5, user_id=2, wish='Плед «тёплый»')
        queries.log_event(cur, SEASON, 6, 'preset_set', actor_id=12, user_id=8, target_id=12)
        queries.log_event(cur, SEASON, 7, 'preset_set', actor_id=12, user_id=10, target_id=12)   # отдел закрыт
        queries.log_event(cur, SEASON - 1, 5, 'join', actor_id=1, user_id=1)
        service.set_department(cur, _ctx(db, owner), season=SEASON, department_id=6, enabled=True)
    page = _log(db, owner)
    assert [e['action'] for e in page['entries']] == ['department_on', 'preset_set', 'wish_edit', 'join', 'join', 'join']
    assert page['entries'][2]['details'] == {'before': 'Пожелание 2', 'after': 'Плед «тёплый»'}
    assert page['entries'][2]['at'] and page['entries'][2]['restored'] is False
    assert page['people'][str(owner)] == 'Владелец Портала' and page['people']['2'] == 'Бекова Дана'
    assert page['departments'] == [{'id': 6, 'name': 'Отдел продаж'}, {'id': 5, 'name': 'СЗоВ'}]
    assert page['restored_until'] is None and page['next_before'] is None
    first = _log(db, owner, limit=2)
    rest = _log(db, owner, before=first['next_before'])
    assert first['next_before'] == first['entries'][-1]['id']
    assert [e['id'] for e in first['entries'] + rest['entries']] == [e['id'] for e in page['entries']]
    assert [e['action'] for e in _log(db, owner, kind='leaders')['entries']] == ['department_on', 'preset_set', 'wish_edit']
    assert [e['action'] for e in _log(db, owner, kind='players')['entries']] == ['join'] * 3
    assert [e['action'] for e in _log(db, owner, department_id=6)['entries']] == ['department_on', 'preset_set']
    assert _log(db, owner, department_id=7)['entries'] == []
    # Руководитель группы (здесь 1) — журнал только своего отдела; ОП 6 в игре, его журнал ему не виден.
    with db._get_cursor() as cur:
        cur.execute('UPDATE departments SET head_user_id = 1 WHERE id = 5')
    head = _log(db, 1)
    assert {e['department_id'] for e in head['entries']} == {5} and head['departments'] == [{'id': 5, 'name': 'СЗоВ'}]
    with pytest.raises(service.SantaError) as error:
        _log(db, 1, department_id=6)
    assert error.value.code == 'SANTA_LOG_FORBIDDEN'
    # Глава ОП (12) — журнал своей группы, и строки заданных там пар он видит: задаёт их сам.
    with db._get_cursor() as cur:
        cur.execute('UPDATE departments SET head_user_id = 12 WHERE id = 6')
    op_head = _log(db, 12)
    assert [e['action'] for e in op_head['entries']] == ['department_on', 'preset_set']
    assert op_head['departments'] == [{'id': 6, 'name': 'Отдел продаж'}]
    for who in (9, 4):
        with pytest.raises(service.SantaError) as error:
            _log(db, who)
        assert error.value.code == 'SANTA_LOG_FORBIDDEN'


def _change(db, giver, receiver, who=4, today=DRAW_DAY):
    with db._get_cursor() as cur:
        return service.change_pair(cur, _ctx(db, who), season=SEASON, today=today, department_id=5,
                                   giver_id=giver, receiver_id=receiver)


def test_pair_change_on_real_sql(db):
    """Поменять подопечного после жеребьёвки (владелец 08.12.2026): обмен двумя строками
    не упирается в «одно имя — один Санта», время вытягивания прежнее, отметка «Принёс
    подарок» на новой паре снята, журнал — две строки."""
    _schedule(db, gift_limit=10000)
    _join(db, 1, 2, 3, 4)
    with db._get_cursor() as cur:
        for giver, receiver in ((1, 2), (2, 3), (3, 4), (4, 1)):
            queries.insert_pair(cur, SEASON, 5, giver, receiver)
        cur.execute("UPDATE secret_santa_pairs SET drawn_at = drawn_at - interval '1 day' * giver_id")
        cur.execute('SELECT giver_id, drawn_at FROM secret_santa_pairs ORDER BY giver_id')
        drawn = dict(cur.fetchall())
        queries.mark_gift(cur, SEASON, 5, 1, True, 4)
        queries.mark_gift(cur, SEASON, 5, 2, True, 4)
    assert _change(db, 1, 4) == {1: (2, 4), 3: (4, 2)}
    with db._get_cursor() as cur:
        assert dict(queries.load_pairs(cur, SEASON, 5)) == {1: 4, 2: 3, 3: 2, 4: 1}
        cur.execute('SELECT giver_id, drawn_at, gift_marked_at IS NOT NULL FROM secret_santa_pairs ORDER BY giver_id')
        rows = cur.fetchall()
        assert [(g, at) for g, at, _m in rows] == sorted(drawn.items())          # когда вытянули — прежнее
        assert [g for g, _at, marked in rows if marked] == [2]                  # у 1 пара новая, у 2 — та же
        cur.execute("SELECT user_id, target_id, details FROM secret_santa_log WHERE action = 'pair_change' ORDER BY id")
        assert cur.fetchall() == [(1, 4, {'before_id': 2, 'swap_id': 3, 'gift_cleared': True}),
                                  (3, 2, {'before_id': 4, 'swap_id': 1})]
    assert _change(db, 4, 1) == {}                                              # тот же подопечный — ничего
    with pytest.raises(service.SantaError) as error:
        _change(db, 4, 4)
    assert error.value.code == 'SANTA_PAIR_SELF'
    with pytest.raises(service.SantaError) as error:
        _change(db, 1, 3, who=9)                                                # другой супер-админ
    assert error.value.code == 'SANTA_PAIR_FORBIDDEN'


def test_gift_mark_says_whether_it_changed(db):
    _schedule(db)
    _join(db, 1, 2)
    with db._get_cursor() as cur:
        queries.insert_pair(cur, SEASON, 5, 1, 2)
        got = [queries.mark_gift(cur, SEASON, 5, 1, brought, 4)['changed'] for brought in (True, True, False, False)]
        assert queries.mark_gift(cur, SEASON, 5, 1, True, 4)['receiver_id'] == 2
    assert got == [True, False, True, False]


def test_log_is_filled_from_the_game_once(db):
    """Журнал появился, когда игра уже шла: пустой при старте — заполняется по данным
    игры (кто и когда включил отдел, поставил сроки, задал пару, открыл вступление,
    вступил, поменял пожелание, вытянул имя, отметил подарок) — один раз."""
    owner = _owner(db)
    with db._get_cursor() as cur:
        queries.save_schedule(cur, SEASON, 5, dict(DAYS, gift_limit=5000), 4)
        for uid in (1, 2, 3):
            queries.insert_wish(cur, SEASON, uid, 'Пожелание %d' % uid)
            queries.insert_agreement(cur, SEASON, uid, 5, SIGNATURE)
        queries.update_wish(cur, SEASON, 2, 'Плед', owner)
        queries.save_preset(cur, SEASON, 5, 1, 2, 4)
        queries.save_late_join(cur, SEASON, 5, 5, 9)
        queries.insert_pair(cur, SEASON, 5, 1, 2)
        queries.mark_gift(cur, SEASON, 5, 1, True, 4)
        cur.execute('SELECT count(*) FROM secret_santa_log')
        assert cur.fetchone()[0] == 0
        schema.init_secret_santa_schema(cur)
        schema.init_secret_santa_schema(cur)                  # второй старт не дублирует
        cur.execute('SELECT action, department_id, actor_id, user_id, target_id, details, restored '
                    'FROM secret_santa_log ORDER BY id')
        rows = cur.fetchall()
    assert all(row[6] for row in rows)
    assert sorted(rows[:2]) == [('department_on', 5, None, None, None, None, True),
                                ('department_on', 7, None, None, None, None, True)]
    assert rows[2:] == [
        ('schedule', 5, 4, None, None, {'after': {'wish_deadline': '2026-12-10', 'draw_from': '2026-12-15',
                                                  'gift_day': '2026-12-25', 'gift_limit': 5000}}, True),
        ('preset_set', 5, 4, 1, 2, None, True),
        ('late_open', 5, 9, 5, None, None, True),
        ('join', 5, 1, 1, None, None, True),
        ('join', 5, 2, 2, None, None, True),
        ('join', 5, 3, 3, None, None, True),
        ('wish_edit', 5, owner, 2, None, {'after': 'Плед'}, True),
        ('draw', 5, 1, 1, 2, None, True),
        ('gift_mark', 5, 4, 1, 2, None, True),
    ]
    page = _log(db, owner)
    assert page['restored_until'] and page['entries'][0]['restored'] is True
    # Дальше — обычные строки, а следующий старт журнал уже не трогает.
    _join(db, 4)
    with db._get_cursor() as cur:
        schema.init_secret_santa_schema(cur)
        cur.execute('SELECT count(*), count(*) FILTER (WHERE NOT restored) FROM secret_santa_log')
        assert cur.fetchone() == (len(rows) + 1, 1)


def test_exclusions_and_log_appear_on_live_base(db):
    """Живая база до 08.12.2026 — без таблиц: раздел «не готов», пока старт их не
    создаст; триггер колокола на убранных — вместе с таблицей."""
    with db._get_cursor() as cur:
        cur.execute('DROP TABLE secret_santa_exclusions, secret_santa_log')
        assert not schema.schema_is_ready(cur)
        schema.init_secret_santa_schema(cur)
        assert schema.schema_is_ready(cur)
        cur.execute("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_secret_santa_bell_exclusions' "
                    "AND tgrelid = 'secret_santa_exclusions'::regclass")
        assert cur.fetchone()[0] == 1


def test_members_carry_gender_and_draws_avoid_mutual_pairs(db):
    """Распределение (владелец 08.12.2026): пол — из карточки, а если там пусто — по
    ФИО; настоящая жеребьёвка под замком отдела не делает «1 дарит 2, а 2 — 1» и даёт
    «парень — девушка», пока так складывается."""
    with db._get_cursor() as cur:
        cur.execute("UPDATE users SET name = 'Арманов Айдос', gender = NULL WHERE id = 1")      # по ФИО — парень
        cur.execute("UPDATE users SET gender = 'female' WHERE id = 2")                         # Бекова — по карточке
        cur.execute("UPDATE users SET name = 'Ветрова Илья', gender = 'male' WHERE id = 3")    # карточка главнее ФИО
        cur.execute("UPDATE users SET name = 'Ким Алия', gender = NULL WHERE id = 5")
        members = queries.load_members(cur, SEASON, 5)
    assert {uid: members[uid]['gender'] for uid in (1, 2, 3, 5)} == {1: 'male', 2: 'female', 3: 'male', 5: 'female'}
    _schedule(db)
    _join(db, 1, 2, 3, 5)
    for seed, uid in enumerate((2, 1, 5, 3)):
        assert _draw(db, uid, seed=seed) == {'drawn': True}
    with db._get_cursor() as cur:
        pairs = dict(queries.load_pairs(cur, SEASON, 5))
    assert sorted(pairs) == [1, 2, 3, 5] and sorted(pairs.values()) == [1, 2, 3, 5]
    assert all(pairs[pairs[giver]] != giver for giver in pairs), pairs                    # взаимных нет
    gender = {1: 'male', 2: 'female', 3: 'male', 5: 'female'}
    assert all(gender[giver] != gender[receiver] for giver, receiver in pairs.items()), pairs


def test_two_recruiters_play_in_szov(db):
    """Владелец 08.12.2026: «для отдела сзов двух рекрутеров нужно добавить в тайную
    санту — Айсулу и Дамели» (на вопрос — «только этих двоих»): учётки из
    rules.ROSTER_EXTRA_MEMBERS играют в СЗоВ, хотя их роль и отдел в карточке в состав
    не входят, — даже если отдел из карточки тоже в игре; коллега из того же отдела —
    нет; убрать их можно, как любого."""
    extra = [uid for code, uid in rules.ROSTER_EXTRA_MEMBERS if code == 'szov']
    assert sorted(extra) == [521, 543]
    with db._get_cursor() as cur:
        cur.execute("INSERT INTO departments (id, code, name) VALUES (9, 'hr', 'Кадры')")
        cur.execute("INSERT INTO users (id, name, role, status, department_id) VALUES "
                    "(543, 'Рекрутер Первая', 'hr_manager', 'working', 9), "
                    "(521, 'Рекрутер Вторая', 'operator', 'working', 9), "
                    "(600, 'Кадровик Отдела', 'hr_manager', 'working', 9)")
        members = queries.load_members(cur, SEASON, 5)
    assert {521, 543} <= set(members) and 600 not in members
    assert _ctx(db, 543)['department_id'] == 5 and _ctx(db, 543)['department_enabled'] is True
    with db._get_cursor() as cur:
        cur.execute('INSERT INTO secret_santa_departments (season, department_id) VALUES (%s, 9)', (SEASON,))
    assert _ctx(db, 521)['department_id'] == 5                       # отдел карточки тоже в игре — всё равно СЗоВ
    assert _ctx(db, 600)['department_id'] == 9
    _schedule(db)
    _join(db, 543)
    with db._get_cursor() as cur:
        rows = {p['id']: p for p in queries.department_people(cur, SEASON, 5)}
    assert rows[543]['joined'] is True and 521 in rows
    owner = _owner(db)
    _exclude(db, owner, 521)
    with db._get_cursor() as cur:
        assert 521 not in queries.load_members(cur, SEASON, 5)
        assert [p['id'] for p in queries.removed_people(cur, SEASON, 5)] == [521]


# ─────────────────────────────────────────────────────────────────────────────
# Игра без жеребьёвки (владелец 09.12.2026, СЗоВ: «сделай так чтобы сейчас у всех
# сбросились выборы тайной санты»; на вопрос — «жеребьёвки нет, сотрудник будет видеть
# весь список участвующих и их пожелания», сброс — «один раз сейчас»)
# ─────────────────────────────────────────────────────────────────────────────

NOON = datetime(2026, 12, 15, 12, 0)


def _stop_draw(db, who):
    with db._get_cursor() as cur:
        return service.stop_draw(cur, _ctx(db, who), season=SEASON, department_id=5)


def _screen(db, uid, when=NOON):
    with db._get_cursor() as cur:
        return service.screen(cur, _ctx(db, uid), season=SEASON, today=when.date(), now=when)


def _enable_sales(db):
    """Отдел продаж (6) в игре со своими парами — сброс СЗоВ его не задевает."""
    with db._get_cursor() as cur:
        cur.execute('INSERT INTO secret_santa_departments (season, department_id) VALUES (%s, 6)', (SEASON,))
    _schedule(db, department_id=6, actor=12)
    _join(db, 8, 12)
    with db._get_cursor() as cur:
        queries.insert_pair(cur, SEASON, 6, 8, 12)
        queries.mark_gift(cur, SEASON, 6, 8, True, 12)


def test_stop_draw_resets_pairs_and_keeps_the_rest(db):
    """Один запрос владельца портала: вытянутые и заданные заранее пары СЗоВ стёрты,
    отметка «Принёс подарок» перешла на дарящего, вступления, пожелания (и правка
    руководителя), сроки и сумма — на месте, у сроков — no_draw; в журнале одна строка.
    Повтор ничего не меняет. Отдел продаж со своими парами не задет. Руководитель группы
    и остальные супер-админы сбросить не могут."""
    owner = _owner(db)
    _enable_sales(db)
    _schedule(db, gift_limit=7000)
    _join(db, 1, 2, 3, 4)
    _preset(db, 3, 1)
    _preset(db, 4, 3)
    with db._get_cursor() as cur:
        queries.insert_pair(cur, SEASON, 5, 1, 2)
        queries.insert_pair(cur, SEASON, 5, 2, 4)
        queries.mark_gift(cur, SEASON, 5, 1, True, 4)
        service.edit_wish(cur, _ctx(db, owner), season=SEASON, department_id=5, user_id=2, wish='Тёплый плед')
    for who in (4, 9, 1):                                   # руководитель, другой супер-админ, участник
        with pytest.raises(service.SantaError) as error:
            _stop_draw(db, who)
        assert error.value.code == 'SANTA_STOP_DRAW_FORBIDDEN', who
    assert _stop_draw(db, owner) == {'pairs': 2, 'presets': 2, 'gifts': 1}
    with db._get_cursor() as cur:
        assert queries.load_pairs(cur, SEASON, 5) == [] and queries.load_presets(cur, SEASON, 5) == []
        assert queries.load_pairs(cur, SEASON, 6) == [(8, 12)]                    # другой отдел — как был
        cur.execute('SELECT count(*) FROM secret_santa_pairs WHERE department_id = 6 AND gift_marked_at IS NOT NULL')
        assert cur.fetchone()[0] == 1
        schedule = queries.get_schedule(cur, SEASON, 5)
        assert (schedule['no_draw'], schedule['gift_limit'], schedule['draw_from']) == (True, 7000, DRAW_DAY)
        assert queries.get_schedule(cur, SEASON, 6)['no_draw'] is False
        cur.execute('SELECT user_id, gift_marked_by FROM secret_santa_wishes '
                    'WHERE gift_marked_at IS NOT NULL ORDER BY user_id')
        assert cur.fetchall() == [(1, 4)]
        members = queries.load_members(cur, SEASON, 5)
        assert sorted(uid for uid, m in members.items() if m['joined']) == [1, 2, 3, 4]
        assert queries.get_wish(cur, SEASON, 2)['text'] == 'Тёплый плед'
        cur.execute("SELECT actor_id, user_id, target_id, details FROM secret_santa_log WHERE action = 'draw_off'")
        assert cur.fetchall() == [(owner, None, None, {'pairs': 2, 'presets': 2, 'gifts': 1})]
    assert _stop_draw(db, owner) == {'pairs': 0, 'presets': 0, 'gifts': 0}       # повтор — ничего
    with db._get_cursor() as cur:
        cur.execute("SELECT count(*) FROM secret_santa_log WHERE action = 'draw_off'")
        assert cur.fetchone()[0] == 1


def test_stop_draw_needs_a_schedule_and_a_department_in_game(db):
    owner = _owner(db)
    for department_id, code in ((5, 'SANTA_STOP_DRAW_NO_SCHEDULE'), (6, 'SANTA_DEPARTMENT_DISABLED')):
        with pytest.raises(service.SantaError) as error:
            with db._get_cursor() as cur:
                service.stop_draw(cur, _ctx(db, owner), season=SEASON, department_id=department_id)
        assert error.value.code == code


def test_no_draw_screen_lists_everyone_who_joined(db):
    """Вступивший видит всех вступивших отдела — ФИО и пожелание, себя с пометкой; не
    вступивший — без списка; убранного из игры в списке нет. Имя не тянется, пары не
    задаются и не меняются; колокол и Telegram о жеребьёвке молчат."""
    owner = _owner(db)
    _schedule(db, gift_limit=7000)
    _join(db, 1, 2, 3)
    with db._get_cursor() as cur:
        queries.insert_wish(cur, SEASON, 5, 'Пожелание без подписи')             # не вступил: условий нет
    _stop_draw(db, owner)
    screen = _screen(db, 2)
    assert (screen['mode'], screen['pair'], screen['draw']) == ('list', None, {'available': False, 'reason': 'no_draw'})
    assert screen['schedule']['no_draw'] is True
    assert [(p['id'], p['name'], p['wish'], p['me']) for p in screen['participants']] == [
        (1, 'Арманова Айгерим', 'Пожелание 1', False),
        (2, 'Бекова Дана', 'Пожелание 2', True),
        (3, 'Ветров Илья', 'Пожелание 3', False),
    ]
    assert set(screen['participants'][0]) == {'id', 'name', 'avatar_url', 'wish', 'me'}
    outsider = _screen(db, 5)                                                    # не вступил
    assert (outsider['mode'], outsider['joined'], outsider['draw']['reason']) == ('list', False, 'not_joined')
    assert 'participants' not in outsider
    _exclude(db, owner, 3, today=DRAW_DAY)
    assert [p['id'] for p in _screen(db, 1)['participants']] == [1, 2]
    def draw_before_its_day():
        with db._get_cursor() as cur:
            service.draw(cur, _ctx(db, 1), season=SEASON, today=TODAY, rng=random.Random(1))

    for action, code in ((lambda: _draw(db, 1), 'SANTA_NO_DRAW'),
                         (draw_before_its_day, 'SANTA_NO_DRAW'),          # и до дня жеребьёвки — «её нет», а не «скоро»
                         (lambda: _preset(db, 1, 2, today=DRAW_DAY), 'SANTA_NO_DRAW'),
                         (lambda: _change(db, 1, 2), 'SANTA_NO_DRAW')):
        with pytest.raises(service.SantaError) as error:
            action()
        assert error.value.code == code
    with db._get_cursor() as cur:
        assert queries.load_pairs(cur, SEASON, 5) == []
        assert queries.draw_reminder_state(cur, SEASON, 1) is None
        assert service.bell_reminder(cur, 1, today=DRAW_DAY, now=NOON) is None
        assert queries.claim_draw_announcements(cur, SEASON, NOON) == []
        cur.execute('SELECT MIN(moment) FROM (%s) AS m(moment)' % queries.next_draw_day_sql(),
                    {'user_id': 1, 'now': datetime(2026, 12, 14, 23, 0), 'santa_season': SEASON})
        assert cur.fetchone()[0] is None
    sent = []
    assert notify.announce_draws(db, lambda chat, text: sent.append(chat), now=NOON) == (0, 0) and sent == []


def test_no_draw_people_gifts_and_export(db):
    """Учёт без жеребьёвки: флаг no_draw, ни пар, ни заданных пар; «Принёс подарок» — у
    вступившего (не вступившему — отказ), повторная отметка не сдвигает автора; журнал —
    без «кому»; выгрузка — четыре колонки."""
    from secret_santa import report
    owner = _owner(db)
    _schedule(db, gift_limit=7000)
    _join(db, 1, 2, 3)
    _stop_draw(db, owner)
    with db._get_cursor() as cur:
        head = service.department_people(cur, _ctx(db, 4), season=SEASON, department_id=5, today=DRAW_DAY, now=NOON)
    assert head['no_draw'] is True and 'presets' not in head and head['counts']['drawn'] == 0
    assert head['gifts'] == {'can_mark': True} and head['export'] is True
    assert all(p['receiver'] is None and p['santa'] is None and p['pair'] == 'none' for p in head['people'])
    first = _mark(db, 4, 2)
    assert first['gift']['by_name'] == 'Глава Отдела' and _mark(db, 4, 2) == first
    assert _mark(db, owner, 3)['gift']['by_name'] == 'Владелец Портала'
    with db._get_cursor() as cur:
        queries.insert_wish(cur, SEASON, 4, 'Пожелание без подписи')             # не вступил: условий нет
    for who, user_id, code in ((4, 5, 'SANTA_GIFT_NOT_JOINED'), (4, 4, 'SANTA_GIFT_NOT_JOINED'),
                               (4, 6, 'SANTA_GIFT_NOT_MEMBER'),
                               (9, 2, 'SANTA_GIFT_FORBIDDEN'), (1, 2, 'SANTA_GIFT_FORBIDDEN')):
        with pytest.raises(service.SantaError) as error:
            _mark(db, who, user_id)
        assert error.value.code == code, (who, user_id)
    assert _mark(db, 4, 3, brought=False) == {'id': 3, 'gift': None}
    with db._get_cursor() as cur:
        rows = {p['id']: p for p in service.department_people(cur, _ctx(db, 9), season=SEASON, department_id=5,
                                                              today=DRAW_DAY, now=NOON)['people']}
        cur.execute("SELECT action, actor_id, user_id, target_id FROM secret_santa_log "
                    "WHERE action LIKE 'gift%%' ORDER BY id")
        log = cur.fetchall()
        export = service.export_people(cur, _ctx(db, 9), season=SEASON, department_id=5)
    assert rows[2]['gift'] == first['gift'] and rows[1]['gift'] is None and rows[5]['gift'] is None
    assert rows[4]['gift'] is None                                               # пожелание без подписи — без отметки
    assert log == [('gift_mark', 4, 2, None), ('gift_mark', owner, 3, None), ('gift_unmark', 4, 3, None)]
    assert export['no_draw'] is True
    values = [report.row_values(p, no_draw=True) for p in export['people']]
    assert [(v[0], v[3]) for v in values] == [('Арманова Айгерим', 'Нет'), ('Бекова Дана', 'Да'),
                                              ('Ветров Илья', 'Нет'), ('Глава Отдела', '—'),
                                              ('Не Вступивший', '—')]


def test_no_draw_late_join_and_restore_need_no_room(db):
    """Без жеребьёвки место для новичка есть всегда: при жеребьёвке, где все имена
    разобраны, вступление после срока не открылось бы, а без неё открывается — и человек
    сразу в списке; вернуть убранного тоже можно."""
    owner = _owner(db)
    _schedule(db, gift_limit=7000)
    _join(db, 1, 2, 3)
    with db._get_cursor() as cur:
        for giver, receiver in ((1, 2), (2, 3), (3, 1)):
            queries.insert_pair(cur, SEASON, 5, giver, receiver)
    admin = _ctx(db, 9)
    with pytest.raises(service.SantaError) as error:
        with db._get_cursor() as cur:
            service.set_late_join(cur, admin, season=SEASON, today=DRAW_DAY, department_id=5, user_id=5,
                                  opened=True, now=NOON)
    assert error.value.code == 'SANTA_LATE_NO_PAIR'
    _stop_draw(db, owner)
    with db._get_cursor() as cur:
        service.set_late_join(cur, admin, season=SEASON, today=DRAW_DAY, department_id=5, user_id=5,
                              opened=True, now=NOON)
    screen = _screen(db, 5)
    assert (screen['mode'], screen['can_join'], screen['late_join']) == ('list', True, 'open')
    with db._get_cursor() as cur:
        service.join(cur, _ctx(db, 5), season=SEASON, today=DRAW_DAY, wish='Книга', signature_json=SIGNATURE,
                     now=NOON)
    assert [p['id'] for p in _screen(db, 5)['participants']] == [1, 2, 3, 5]
    _exclude(db, owner, 2, today=DRAW_DAY)
    _exclude(db, owner, 2, excluded=False, today=DRAW_DAY)
    assert [p['id'] for p in _screen(db, 1)['participants']] == [1, 2, 3, 5]


def test_no_draw_settings_and_schedule(db):
    """В обзоре отделов — no_draw вместо вытянувших, сроки после дня жеребьёвки закрыты так
    же, как при парах: меняется только день подарков; сохранение сроков отметку не снимает."""
    owner = _owner(db)
    _schedule(db, gift_limit=7000)
    _join(db, 1, 2)
    _stop_draw(db, owner)
    with db._get_cursor() as cur:
        overview = service.settings(cur, _ctx(db, owner), season=SEASON, today=DRAW_DAY, now=NOON)
    department = next(d for d in overview['departments'] if d['id'] == 5)
    assert (department['no_draw'], department['dates_locked'], department['drawn']) == (True, True, 0)
    assert department['schedule']['no_draw'] is True
    raw = {key: value.isoformat() for key, value in DAYS.items()}
    with pytest.raises(service.SantaError) as error:
        with db._get_cursor() as cur:
            service.set_schedule(cur, _ctx(db, 4), season=SEASON, today=DRAW_DAY, department_id=5,
                                 raw=dict(raw, wish_deadline='2026-12-16', draw_from='2026-12-17', gift_limit=7000),
                                 now=NOON)
    assert error.value.code == 'SANTA_DATES_LOCKED'
    with db._get_cursor() as cur:
        service.set_schedule(cur, _ctx(db, 4), season=SEASON, today=DRAW_DAY, department_id=5,
                             raw=dict(raw, gift_day='2026-12-26', gift_limit=7000), now=NOON)
        schedule = queries.get_schedule(cur, SEASON, 5)
    assert (schedule['gift_day'], schedule['no_draw']) == (date(2026, 12, 26), True)


def test_no_draw_switch_wakes_the_department_bell(db):
    """Сброс гасит «пора выбрать подопечного» у всего отдела сразу: триггер сроков следит и
    за no_draw."""
    owner = _owner(db)
    _schedule(db, gift_limit=7000)
    _join(db, 1, 2)
    listener = db.connect()
    listener.autocommit = True
    try:
        with listener.cursor() as cur:
            cur.execute('LISTEN bell_events')
        _stop_draw(db, owner)
        woken = set()
        deadline = time.time() + 3
        while time.time() < deadline and not {1, 2, 3, 4, 5}.issubset(woken):
            if select.select([listener], [], [], 0.5) == ([], [], []):
                continue
            listener.poll()
            while listener.notifies:
                woken.update(json.loads(listener.notifies.pop(0).payload)['u'])
        assert {1, 2, 3, 4, 5}.issubset(woken)
    finally:
        listener.close()


def test_no_draw_columns_appear_on_live_base(db):
    """Живая база до 09.12.2026: у сроков нет no_draw, у пожеланий — отметки подарка, триггер
    сроков за no_draw не следит. Старт добавляет колонки (отделы тянут имена, как было) и один
    раз пересобирает триггер."""
    _schedule(db)
    _join(db, 1)
    with db._get_cursor() as cur:
        cur.execute('DROP TRIGGER trg_secret_santa_bell_schedules ON secret_santa_schedules')
        cur.execute('ALTER TABLE secret_santa_schedules DROP COLUMN no_draw')
        cur.execute('ALTER TABLE secret_santa_wishes DROP COLUMN gift_marked_at, DROP COLUMN gift_marked_by')
        cur.execute('CREATE TRIGGER trg_secret_santa_bell_schedules '
                    'AFTER INSERT OR UPDATE OF wish_deadline, draw_from, draw_time, gift_day, gift_time '
                    'ON secret_santa_schedules FOR EACH ROW EXECUTE FUNCTION secret_santa_bell_notify()')
        schema.init_secret_santa_schema(cur)
        schema.init_secret_santa_schema(cur)                                     # повторный старт — без ошибок
        assert queries.get_schedule(cur, SEASON, 5)['no_draw'] is False
        rows = {p['id']: p for p in queries.department_people(cur, SEASON, 5, details=True, no_draw=True)}
        assert rows[1]['gift'] is None and rows[1]['joined'] is True
        cur.execute("""
            SELECT array_agg(a.attname ORDER BY a.attname)
              FROM pg_trigger t JOIN pg_attribute a ON a.attrelid = t.tgrelid AND a.attnum = ANY (t.tgattr::int2[])
             WHERE t.tgname = 'trg_secret_santa_bell_schedules' AND t.tgrelid = 'secret_santa_schedules'::regclass
        """)
        assert cur.fetchone()[0] == ['draw_from', 'draw_time', 'gift_day', 'gift_time', 'no_draw', 'wish_deadline']


def test_no_draw_route_on_real_sql(db):
    """POST /settings/departments/<id>/no_draw — владельцу портала 200 и сводка, руководителю
    группы — 403; после — экран участника со списком."""
    flask = pytest.importorskip('flask')
    from secret_santa import routes
    owner = _owner(db)
    _schedule(db, gift_limit=7000)
    _join(db, 1, 2)
    with db._get_cursor() as cur:
        queries.insert_pair(cur, SEASON, 5, 1, 2)
    viewer = {'id': 4}
    app = flask.Flask(__name__)
    app.register_blueprint(routes.build_secret_santa_blueprint(
        db=db, require_api_key=lambda f: f, build_cors_preflight_response=lambda: ('', 204),
        resolve_requester=lambda: (viewer['id'], None, None), clock=lambda: NOON))
    client = app.test_client()
    response = client.post('/api/secret_santa/settings/departments/5/no_draw')
    assert (response.status_code, response.get_json()['code']) == (403, 'SANTA_STOP_DRAW_FORBIDDEN')
    viewer['id'] = owner
    response = client.post('/api/secret_santa/settings/departments/5/no_draw')
    assert (response.status_code, response.get_json()) == (200, {'pairs': 1, 'presets': 0, 'gifts': 0})
    viewer['id'] = 1
    screen = client.get('/api/secret_santa').get_json()
    assert screen['mode'] == 'list' and [p['id'] for p in screen['participants']] == [1, 2]


def test_reset_wins_over_a_draw_waiting_for_the_lock(db):
    """Гонка: человек нажал «Вытянуть имя» (или ведущий меняет пару) ровно во время сброса —
    его запрос ждёт замок отдела, а сброс за это время прошёл. Пара после сброса не
    пишется: отказ «жеребьёвки нет». Здесь сброс случается «внутри» замка."""
    from unittest import mock
    _schedule(db, gift_limit=7000)
    _join(db, 1, 2, 3)
    with db._get_cursor() as cur:
        queries.insert_pair(cur, SEASON, 5, 2, 3)
    real_lock = queries.lock_department

    def lock_then_reset(cursor, department_id):
        real_lock(cursor, department_id)
        cursor.execute('UPDATE secret_santa_schedules SET no_draw = TRUE WHERE season = %s AND department_id = %s',
                       (SEASON, department_id))

    actions = ((lambda: _draw(db, 1), 'SANTA_NO_DRAW'),
               (lambda: _preset(db, 1, 2, today=DRAW_DAY), 'SANTA_NO_DRAW'),
               (lambda: _change(db, 2, 1), 'SANTA_NO_DRAW'))
    with mock.patch.object(queries, 'lock_department', lock_then_reset):
        for action, code in actions:
            with pytest.raises(service.SantaError) as error:
                action()
            assert error.value.code == code
    with db._get_cursor() as cur:
        assert queries.load_pairs(cur, SEASON, 5) == [(2, 3)] and queries.load_presets(cur, SEASON, 5) == []
        assert queries.get_schedule(cur, SEASON, 5)['no_draw'] is False      # отказ откатил и «сброс» теста


def test_no_draw_people_never_show_pairs(db):
    """Без жеребьёвки учёт пар не показывает, даже если строка пары откуда-то осталась:
    ни «вытянул», ни «его Санта», и вытянувшим её не считают."""
    _schedule(db, gift_limit=7000)
    _join(db, 1, 2)
    with db._get_cursor() as cur:
        queries.insert_pair(cur, SEASON, 5, 1, 2)
        cur.execute('UPDATE secret_santa_schedules SET no_draw = TRUE WHERE season = %s AND department_id = 5',
                    (SEASON,))
        view = service.department_people(cur, _ctx(db, 4), season=SEASON, department_id=5, today=DRAW_DAY, now=NOON)
    rows = {p['id']: p for p in view['people']}
    assert (rows[1]['pair'], rows[1]['receiver'], rows[2]['santa'], rows[2]['has_santa']) == ('none', None, None, False)
    assert view['counts']['drawn'] == 0 and view['counts']['with_santa'] == 0
