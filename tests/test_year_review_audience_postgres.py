# -*- coding: utf-8 -*-
"""«Итоги года»: кому показываются и звонки ОП из «Касаний» — на настоящем SQL.

Владелец 14.12.2026: итоги — супервайзерам СЗоВ и ОП и операторам их групп; стажёрам, тренерам и руководителям
(главам отделов) — нет; Тез КЦ и остальным — нет. Показ сезона включает админ, он же скрывает людям. Звонки ОП —
из «Касаний» (cdr_touches), номер → человек по справочнику раздела с периодами владения.

Своя схема со случайным именем на локальном Postgres, в конце удаляется. Запуск:

    YEAR_REVIEW_TEST_PORT=55491 python -m pytest tests/test_year_review_audience_postgres.py

Люди выдуманы.
"""
import contextlib
import json
import os
import uuid
from datetime import date, datetime

import pytest

from year_review import audience, queries, service
from year_review.schema import init_year_review_schema

PORT = os.environ.get('YEAR_REVIEW_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (YEAR_REVIEW_TEST_PORT)')

TODAY = date(2026, 12, 14)

DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, code text, name text NOT NULL, is_active boolean NOT NULL DEFAULT TRUE,
                              head_user_id integer);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text NOT NULL, status text,
                        department_id integer REFERENCES departments(id), hire_date date);
    CREATE TABLE groups (id integer PRIMARY KEY, name text NOT NULL, department_id integer REFERENCES departments(id),
                         status varchar(16) NOT NULL DEFAULT 'active',
                         calculation_model_code varchar(32) NOT NULL DEFAULT 'operator');
    CREATE TABLE group_supervisor_memberships (group_id integer NOT NULL REFERENCES groups(id), supervisor_id integer NOT NULL,
                                               start_date date NOT NULL, end_date date);
    CREATE TABLE group_operator_memberships (group_id integer NOT NULL REFERENCES groups(id), operator_id integer NOT NULL,
                                             start_date date NOT NULL, end_date date);
    CREATE TABLE daily_hours (operator_id integer NOT NULL REFERENCES users(id), day date NOT NULL,
                              work_time float NOT NULL DEFAULT 0, calls integer NOT NULL DEFAULT 0,
                              talk_time float NOT NULL DEFAULT 0, extra_metrics jsonb,
                              UNIQUE (operator_id, day));
    CREATE TABLE chat_manager_daily_metrics (operator_id integer NOT NULL, day date NOT NULL, chats_count integer NOT NULL DEFAULT 0,
                                             avg_score float, avg_response_time_seconds float, score_sum float, score_count integer,
                                             UNIQUE (operator_id, day));
    CREATE TABLE call_feedbacks (id serial PRIMARY KEY, call_id integer NOT NULL, operator_id integer NOT NULL,
                                 supervisor_id integer NOT NULL, feedback_date date NOT NULL, start_time time NOT NULL, end_time time NOT NULL);
    INSERT INTO departments (id, code, name) VALUES (1, 'szov', 'СЗоВ — Служба заботы о водителях'), (2, 'op', 'ОП'),
                                                    (3, 'tez', 'Тез КЦ');
'''

USERS = [
    (1, 'Сапарбеков Тимур', 'sv', None, 1), (2, 'Арманова Айгерим', 'operator', None, 1),
    (3, 'Ибраева Жанель', 'operator', 'working', 1), (4, 'Оспанов Ержан', 'supervisor', None, 2),
    (5, 'Кайратов Асет', 'operator', None, 2), (6, 'Бекова Дана', 'operator', None, 2),
    (7, 'Глава Отдела', 'sv', None, 1), (8, 'Стажёр Новый', 'trainee', None, 1), (9, 'Тренер Опытный', 'trainer', None, 1),
    (10, 'Тезов СВ', 'sv', None, 3), (11, 'Тезова Оператор', 'operator', None, 3), (12, 'Уволенный Оператор', 'operator', 'fired', 1),
    (13, 'Ушедший Изгруппы', 'operator', None, 1), (14, 'Архивная Группа', 'operator', None, 1),
    (15, 'Карточкабез Отдела', 'sv', None, None), (16, 'Старый Владелец', 'operator', 'dismissal', 2),
]
GROUPS = [
    (101, 'Линия 1', 1, 'active', 'operator'), (102, 'Чаты', 1, 'active', 'chat_manager'),
    (103, 'Старая линия', 1, 'archived', 'operator'), (201, 'Основа', 2, 'active', 'op_osnova'),
    (202, 'Верификаторы', 2, 'active', 'op_verificator'), (203, 'Поток', 2, 'active', 'op_potok'),
    (301, 'Тез линия', 3, 'active', 'tez_line'),
]
SV_MEMBERSHIPS = [
    (101, 1, date(2026, 1, 1), None), (102, 7, date(2026, 1, 1), None), (301, 10, date(2026, 1, 1), None),
    (203, 15, date(2026, 6, 1), None), (201, 4, date(2026, 1, 1), None), (202, 4, date(2026, 1, 1), None),
]
OPERATOR_MEMBERSHIPS = [
    (101, 2, date(2026, 1, 1), None), (102, 3, date(2026, 1, 1), None), (201, 5, date(2026, 1, 1), None),
    (202, 6, date(2026, 11, 1), None), (101, 8, date(2026, 11, 1), None), (101, 9, date(2026, 1, 1), None),
    (301, 11, date(2026, 1, 1), None), (101, 12, date(2026, 1, 1), None), (101, 13, date(2026, 1, 1), date(2026, 11, 30)),
    (103, 14, date(2026, 1, 1), None), (201, 16, date(2026, 1, 1), date(2026, 10, 31)),
    # Дана до верификаторов была в «Основе» у Ержана — команда считает её звонки только в группе.
    (201, 6, date(2026, 9, 1), date(2026, 10, 31)),
]


class _Db:
    def __init__(self, schema):
        self.schema = schema

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres', connect_timeout=3)
        with conn.cursor() as cur:
            cur.execute('SET search_path TO ' + self.schema)
        conn.commit()
        return conn

    @contextlib.contextmanager
    def _get_cursor(self):
        conn = self.connect()
        try:
            with conn.cursor() as cur:
                yield cur
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


@pytest.fixture()
def db():
    schema = 'yra_' + uuid.uuid4().hex[:10]
    base = _Db('public')
    with base._get_cursor() as cur:
        cur.execute(f'CREATE SCHEMA {schema}')
    database = _Db(schema)
    with database._get_cursor() as cur:
        cur.execute(DDL)
        cur.executemany('INSERT INTO users (id, name, role, status, department_id) VALUES (%s, %s, %s, %s, %s)', USERS)
        cur.execute('UPDATE departments SET head_user_id = 7 WHERE id = 1')
        cur.executemany('INSERT INTO groups VALUES (%s, %s, %s, %s, %s)', GROUPS)
        cur.executemany('INSERT INTO group_supervisor_memberships VALUES (%s, %s, %s, %s)', SV_MEMBERSHIPS)
        cur.executemany('INSERT INTO group_operator_memberships VALUES (%s, %s, %s, %s)', OPERATOR_MEMBERSHIPS)
        init_year_review_schema(cur)
    try:
        yield database
    finally:
        with base._get_cursor() as cur:
            cur.execute(f'DROP SCHEMA {schema} CASCADE')


def test_audience_rule_on_sql(db):
    with db._get_cursor() as cur:
        users, memberships, heads = queries.load_audience_inputs(cur, TODAY, audience.AUDIENCE_DEPARTMENTS)
    people = audience.build_audience(users, memberships, heads)
    by_id = {person['id']: person for person in people}
    # СЗоВ: глава отдела (итоги руководителя, 15.12.2026), Тимур (СВ), Айгерим, Жанель; ОП: Ержан, СВ без отдела в
    # карточке (ведёт «Поток»), Дана, Асет.
    assert sorted(by_id) == [1, 2, 3, 4, 5, 6, 7, 15]
    assert (by_id[7]['role'], by_id[7]['title'], by_id[7]['department']) == ('head', 'Руководитель отдела', 'szov')
    assert [person['id'] for person in people][:2] == [7, 1]  # руководитель — первым в отделе
    assert by_id[3]['title'] == 'Чат-менеджер'
    assert by_id[6]['title'] == 'Верификатор'
    assert by_id[6]['groups'] == ['Верификаторы']  # «Основа» у неё закончилась 31.10
    assert by_id[4]['groups'] == ['Верификаторы', 'Основа']
    assert by_id[15]['department'] == 'op'
    # Стажёр (8), тренер (9), Тез КЦ (10, 11), уволенные (12, 16), без группы сегодня (13), архивная группа (14) —
    # не попадают.


def test_one_person_check_matches_listing(db):
    with db._get_cursor() as cur:
        for person_id, expected in ((2, 'szov'), (5, 'op'), (7, 'szov'), (8, None), (11, None), (13, None)):
            entry = service.audience_entry(cur, person_id, TODAY)
            assert (entry['department'] if entry else None) == expected, person_id


def test_show_switch_and_hidden(db):
    with db._get_cursor() as cur:
        assert queries.load_show_state(cur, 2026) == (False, set())
    entry, reason = service.availability(db, 2, TODAY)
    assert (entry['id'], reason) == (2, 'disabled')  # пока админ не включил показ — никому
    with db._get_cursor() as cur:
        queries.save_enabled(cur, 2026, True, 1)
        queries.save_hidden(cur, 2026, 3, True, 1)
        queries.save_hidden(cur, 2026, 3, True, 1)  # повтор — не ошибка
        queries.save_hidden(cur, 2025, 2, True, 1)  # прошлый сезон этот не трогает
    with db._get_cursor() as cur:
        assert queries.load_show_state(cur, 2026) == (True, {3})
    assert service.availability(db, 2, TODAY)[1] is None
    assert service.availability(db, 3, TODAY)[1] == 'hidden'
    assert service.availability(db, 9, TODAY) == (None, 'audience')
    assert service.availability(db, 2, date(2026, 6, 1)) == (None, 'season')
    listing = service.load_audience(db, TODAY)
    assert (listing['year'], listing['enabled']) == (2026, True)
    assert [person['id'] for person in listing['people'] if person['hidden']] == [3]
    assert listing['counts']['shown'] == 7
    with db._get_cursor() as cur:
        queries.save_hidden(cur, 2026, 3, False, 1)
        queries.save_enabled(cur, 2026, False, 1)
    with db._get_cursor() as cur:
        assert queries.load_show_state(cur, 2026) == (False, set())


def _cdr_schema(cur):
    from cdr.schema import init_cdr_schema
    from test_numbers.schema import init_test_numbers_schema

    init_cdr_schema(cur)
    init_test_numbers_schema(cur)


def _touch(cur, linkedid, phone, day, ext, call_type, talk, hour=10):
    cur.execute(
        """
        INSERT INTO cdr_touches (linkedid, phone, call_day, started_at, ext, call_type, result, talk_seconds)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (linkedid, phone, day, datetime.combine(day, datetime.min.time()).replace(hour=hour), ext, call_type,
         'Отвечен' if talk else 'Не отвечен', talk),
    )


def test_touch_table_resolves_numbers_by_period(db):
    with db._get_cursor() as cur:
        _cdr_schema(cur)
        cur.executemany('INSERT INTO cdr_operators (ext, periods, source) VALUES (%s, %s, %s)', [
            ('6101', json.dumps([{'since': None, 'name': 'Кайратов  Асет', 'direction': 'Основа'}]), 'база'),
            # Номер ушедшего отдали Дане с 01.11: октябрь — его, ноябрь — её.
            ('6102', json.dumps([{'since': None, 'name': 'Старый Владелец', 'direction': 'Основа'},
                                 {'since': '2026-11-01', 'name': 'Бекова Дана', 'direction': 'Верификатор'}]), 'база'),
        ])
        _touch(cur, 'a1', '7011111111', date(2026, 10, 1), '6101', 'Исходящий', 60)
        _touch(cur, 'a2', '7011111112', date(2026, 10, 1), '6101', 'Входящий', 120, hour=11)
        _touch(cur, 'a3', '7011111113', date(2026, 10, 1), '6101', 'Исходящий', 0, hour=12)  # не дозвонился — не звонок
        _touch(cur, 'a4', '7011111114', date(2026, 10, 20), '6102', 'Исходящий', 45)
        _touch(cur, 'a5', '7011111115', date(2026, 11, 5), '6102', 'Исходящий', 30)
        _touch(cur, 'a6', '7019999999', date(2026, 11, 5), '6102', 'Исходящий', 600, hour=13)  # тестовый номер
        cur.execute("INSERT INTO test_phone_numbers (phone_key, phone_display) VALUES ('7019999999', '+7 701 999 99 99')")
    with db._get_cursor() as cur:
        first, table = queries.load_touch_table(cur, date(2026, 1, 1), TODAY)
    assert first == date(2026, 10, 1)
    assert table['кайратов асет'] == {date(2026, 10, 1): (2, 180)}
    assert table['старый владелец'] == {date(2026, 10, 20): (1, 45)}
    assert table['бекова дана'] == {date(2026, 11, 5): (1, 30)}


def test_touch_table_without_section_tables(db):
    with db._get_cursor() as cur:
        assert queries.load_touch_table(cur, date(2026, 1, 1), TODAY) == (None, {})


def test_team_intervals_hours_and_work_days(db):
    with db._get_cursor() as cur:
        cur.executemany('INSERT INTO daily_hours (operator_id, day, work_time) VALUES (%s, %s, %s)', [
            (5, date(2026, 9, 30), 8.0), (5, date(2026, 10, 1), 7.5), (5, date(2026, 10, 2), 0.0), (6, date(2026, 11, 3), 6.0)])
        intervals = queries.load_team_intervals(cur, 4, date(2026, 1, 1), TODAY)
        assert intervals[5] == [(date(2026, 1, 1), TODAY)]
        assert sorted(intervals[6]) == [(date(2026, 9, 1), date(2026, 10, 31)), (date(2026, 11, 1), TODAY)]
        assert intervals[16] == [(date(2026, 1, 1), date(2026, 10, 31))]
        assert queries.load_hours_by_operator(cur, [5, 6], date(2026, 10, 1), TODAY) == {5: 7.5, 6: 6.0}
        assert queries.load_work_days(cur, [5, 6, 99], date(2026, 1, 1), TODAY) == {
            5: {date(2026, 9, 30), date(2026, 10, 1)}, 6: {date(2026, 11, 3)}}


def test_lookup_explains_and_manual_include(db):
    # Владелец 15.12.2026: «почему у супервайзера … его нету?» → причина при поиске и включение вручную.
    with db._get_cursor() as cur:
        cur.execute('UPDATE departments SET head_user_id = 10 WHERE id = 3')
    assert service.lookup(db, TODAY, 'глава') == []  # глава СЗоВ — в списке как руководитель
    tez = {person['name']: person for person in service.lookup(db, TODAY, 'тезов')}
    assert tez['Тезов СВ']['reason'] == 'Глава отдела «Тез КЦ» — итоги руководителей только у СЗоВ и ОП'
    assert tez['Тезова Оператор']['reason'] == 'В группе «Тез линия» (Тез КЦ) — итоги только СЗоВ и ОП'
    # Люди из правила в поиске «не в списке» не появляются; «ё» и лишние пробелы не мешают.
    assert service.lookup(db, TODAY, 'арманова') == []
    trainee = service.lookup(db, TODAY, 'стажер  новый')
    assert [(person['name'], person['reason']) for person in trainee] == [
        ('Стажёр Новый', 'Стажёр — итоги только супервайзерам и операторам')]
    fired = service.lookup(db, TODAY, 'уволенный')
    assert fired[0]['fired'] is True and fired[0]['reason'] == 'Уволен'
    gone = service.lookup(db, TODAY, 'ушедший')
    assert gone[0]['reason'] == 'Сейчас не состоит ни в одной группе' and gone[0]['included'] is False

    with db._get_cursor() as cur:
        queries.save_enabled(cur, 2026, True, 1)
    assert service.availability(db, 13, TODAY) == (None, 'audience')
    assert service.set_person_show(db, TODAY, 13, True, 1)['included'] is True
    entry, reason = service.availability(db, 13, TODAY)
    assert reason is None and entry['manual'] is True and entry['department'] == 'szov'
    listing = service.load_audience(db, TODAY)
    manual = [person for person in listing['people'] if person.get('manual')]
    assert [(person['id'], person['hidden'], person['reason']) for person in manual] == [
        (13, False, 'Сейчас не состоит ни в одной группе')]
    assert listing['counts']['shown'] == 9
    assert service.lookup(db, TODAY, 'ушедший')[0]['included'] is True  # в поиске — с отметкой «включён»
    # Убрать — человек уходит из списка, правило не тронуто; человек из правила — скрывается, а не «убирается».
    assert service.set_person_show(db, TODAY, 13, False, 1)['included'] is False
    assert service.availability(db, 13, TODAY) == (None, 'audience')
    assert service.set_person_show(db, TODAY, 2, False, 1) == {
        'year': 2026, 'id': 2, 'show': False, 'in_rule': True, 'hidden': True, 'included': False}
    assert service.availability(db, 2, TODAY)[1] == 'hidden'
    with db._get_cursor() as cur:
        assert queries.load_included(cur, 2026) == set()
        assert queries.load_show_state(cur, 2026) == (True, {2})


def test_head_review_for_department(db):
    # Владелец 15.12.2026: «такие же итоги для руководителя сзов и оп … отдельно для Ару и Абдраман Зарины».
    with db._get_cursor() as cur:
        cur.execute("UPDATE users SET hire_date = '2026-03-02' WHERE id = 3")
        cur.executemany('INSERT INTO daily_hours (operator_id, day, work_time, calls, talk_time) VALUES (%s, %s, %s, %s, %s)', [
            (2, date(2026, 3, 9), 8.0, 120, 4.0), (2, date(2026, 3, 10), 8.0, 80, 3.0),
            (3, date(2026, 3, 9), 7.5, 0, 0.0),
            (13, date(2026, 11, 30), 8.0, 50, 2.0), (13, date(2026, 12, 2), 8.0, 999, 9.0),  # 02.12 уже не в отделе
            (11, date(2026, 3, 9), 8.0, 500, 9.0),  # Тез КЦ — не СЗоВ
        ])
        cur.executemany('INSERT INTO chat_manager_daily_metrics (operator_id, day, chats_count, score_sum, score_count, '
                        'avg_response_time_seconds) VALUES (%s, %s, %s, %s, %s, %s)', [
            (3, date(2026, 3, 9), 150, 120.0, 25, 30.0), (3, date(2026, 3, 10), 50, None, None, None)])
        cur.execute("INSERT INTO call_feedbacks (call_id, operator_id, supervisor_id, feedback_date, start_time, end_time) "
                    "VALUES (1, 2, 1, '2026-04-01', '10:00', '10:30')")
    review = service.build_review(db, person_id=7, year=2026, today=TODAY)
    assert review['kind'] == 'head' and review['department_label'] == 'СЗоВ'
    team = review['team']
    # За год в группах СЗоВ: Айгерим, Жанель, стажёр, тренер, уволенный, ушедший, архивная группа (не по правилу показа,
    # но в отделе работали); сейчас — те, кто в группах сегодня.
    assert (team['people'], team['newcomers'], team['supervisors']) == (7, 1, 2)
    assert team['current'] == 4  # уволенный с незакрытым членством — не «сейчас»
    assert review['calls']['total'] == 250 and review['talk']['minutes'] == 540
    assert review['chats']['total'] == 200 and review['chats']['response_seconds'] == 30
    assert review['chats']['rating'] == {'avg': 4.8, 'count': 25, 'scale': 5}
    assert review['busiest_day'] == {'date': '2026-03-09', 'contacts': 270, 'calls': 120, 'chats': 150}
    assert review['hours'] == {'total': 32, 'shifts': 4}  # 8 + 8 + 7,5 + 8; смена 02.12 — уже не в отделе
    assert review['feedbacks'] == {'count': 1, 'minutes': 30}
    assert review['star']['name'] == 'Арманова Айгерим' and review['star']['metric'] == 'minutes'
    assert review['chat_star']['name'] == 'Ибраева Жанель'
    assert review['archetype']['code'] == 'dept_captain'
    assert review['talk']['since'] is None and review['best_month']['month'] == '2026-03'
