# -*- coding: utf-8 -*-
"""«Итоги года» на настоящем SQL: YEAR_REVIEW_TEST_PORT — порт локального Postgres.

Здесь исполняются выборки year_review/queries.py, которые tests/test_year_review.py
подменяет: человек с отделом, месяцы «Учёта часов», рабочие дни и показатели коллег
за год. Ни боевых учёток, ни импорта приложения: только 127.0.0.1, своя схема со
случайным именем, в конце она удаляется. Запуск:

    YEAR_REVIEW_TEST_PORT=55491 python -m pytest tests/test_year_review_postgres.py

Люди выдуманы.
"""
import contextlib
import os
import uuid
from datetime import date, datetime, time

import pytest

from year_review import queries, service

PORT = os.environ.get('YEAR_REVIEW_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (YEAR_REVIEW_TEST_PORT)')

DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, code text, name text NOT NULL, is_active boolean NOT NULL DEFAULT TRUE,
                              head_user_id integer);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text NOT NULL, status text,
                        department_id integer REFERENCES departments(id), hire_date date);
    CREATE TABLE work_hours (operator_id integer NOT NULL REFERENCES users(id), month varchar(7) NOT NULL,
                             regular_hours float NOT NULL DEFAULT 0, total_talk_time float NOT NULL DEFAULT 0,
                             total_calls integer NOT NULL DEFAULT 0, UNIQUE (operator_id, month));
    CREATE TABLE daily_hours (operator_id integer NOT NULL REFERENCES users(id), day date NOT NULL,
                              work_time float NOT NULL DEFAULT 0, calls integer NOT NULL DEFAULT 0,
                              talk_time float NOT NULL DEFAULT 0, extra_metrics jsonb,
                              UNIQUE (operator_id, day));
    CREATE TABLE groups (id integer PRIMARY KEY, name text NOT NULL, calculation_model_code varchar(32) NOT NULL DEFAULT 'operator');
    CREATE TABLE group_supervisor_memberships (group_id integer NOT NULL REFERENCES groups(id), supervisor_id integer NOT NULL,
                                               start_date date NOT NULL, end_date date);
    CREATE TABLE group_operator_memberships (group_id integer NOT NULL REFERENCES groups(id), operator_id integer NOT NULL,
                                             start_date date NOT NULL, end_date date);
    CREATE TABLE chat_manager_daily_metrics (operator_id integer NOT NULL, day date NOT NULL, chats_count integer NOT NULL DEFAULT 0,
                                             avg_score float, avg_response_time_seconds float, score_sum float, score_count integer,
                                             UNIQUE (operator_id, day));
    CREATE TABLE imported_calls (id serial PRIMARY KEY, duration_sec double precision);
    CREATE TABLE c2d_chat_snapshots (id serial PRIMARY KEY, operator_id integer, c2d_operator_name text, messages_count integer NOT NULL DEFAULT 0);
    CREATE TABLE syntony_chat_billing_operators (day date NOT NULL, conversation_id text NOT NULL, operator_key text NOT NULL,
                                                 operator_id integer, replied boolean NOT NULL DEFAULT TRUE,
                                                 incoming_messages integer NOT NULL DEFAULT 0, outgoing_messages integer NOT NULL DEFAULT 0);
    CREATE TABLE c2d_archive_chats (id serial PRIMARY KEY, operator_name text, started_at timestamp NOT NULL,
                                    messages_count integer NOT NULL DEFAULT 0, service_only boolean NOT NULL DEFAULT FALSE);
    CREATE TABLE calls (id serial PRIMARY KEY, evaluator_id integer NOT NULL, operator_id integer NOT NULL, month varchar(7) NOT NULL,
                        phone_number text NOT NULL, appeal_date timestamp, score float NOT NULL, is_draft boolean NOT NULL DEFAULT FALSE,
                        created_at timestamp NOT NULL, ai_subject_kind text, survey_response_id integer,
                        imported_call_id integer REFERENCES imported_calls(id), c2d_snapshot_id integer REFERENCES c2d_chat_snapshots(id));
    CREATE TABLE call_feedbacks (id serial PRIMARY KEY, call_id integer NOT NULL, operator_id integer NOT NULL,
                                 supervisor_id integer NOT NULL, feedback_date date NOT NULL, start_time time NOT NULL, end_time time NOT NULL);
    INSERT INTO departments VALUES (5, 'szov', 'СЗоВ');
'''


class _Db:
    """Тот же контракт, что Database._get_cursor: коммит по выходу, откат по исключению."""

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
    schema = 'yr_' + uuid.uuid4().hex[:10]
    base = _Db('public')
    with base._get_cursor() as cur:
        cur.execute(f'CREATE SCHEMA {schema}')
    database = _Db(schema)
    with database._get_cursor() as cur:
        cur.execute(DDL)
        people = [(i, f'Оператор{i} Имя{i}', 'operator', 5, date(2024, 1, 1)) for i in range(1, 13)]
        people.append((20, 'Новикова Дана', 'operator', 5, date(2026, 4, 1)))
        people.append((30, 'Без Звонков', 'operator', 5, None))
        people += [(40, 'Чатова Жанель', 'operator', 5, date(2024, 6, 1)), (41, 'Чатов Ерлан', 'operator', 5, None),
                   (50, 'Сапарбеков Тимур', 'sv', 5, date(2023, 5, 15)), (51, 'Мусина Алина', 'sv', 5, None)]
        cur.executemany('INSERT INTO users (id, name, role, department_id, hire_date) VALUES (%s, %s, %s, %s, %s)', people)
        for operator_id in range(1, 13):
            for month in range(1, 13):
                cur.execute('INSERT INTO work_hours VALUES (%s, %s, %s, %s, %s)',
                            (operator_id, f'2026-{month:02d}', 150.0, 20.0 + operator_id, 900 + operator_id * 10))
            for day in range(1, 29):
                cur.execute('INSERT INTO daily_hours VALUES (%s, %s, 8, %s)', (operator_id, date(2026, 2, day), 40 + day))
        # Новичок года: прошлый год не считается, день без работы — не смена.
        cur.execute("INSERT INTO work_hours VALUES (20, '2025-12', 100, 99, 9999)")
        # Обычные темп (6,25 в час) и средний звонок (72 с) — ни одного сильного места, образ решает найм.
        cur.execute("INSERT INTO work_hours VALUES (20, '2026-05', 240, 30, 1500)")
        cur.executemany('INSERT INTO daily_hours VALUES (20, %s, %s, %s)',
                        [(date(2026, 5, 4), 8, 70), (date(2026, 5, 5), 8, 213), (date(2026, 5, 6), 0, 0),
                         (date(2025, 12, 30), 8, 500)])
        # Чаты: группа с моделью чатов; день прошлого года не считается.
        cur.execute("INSERT INTO groups VALUES (1, 'Линия', 'operator'), (2, 'Чаты', 'chat_manager'), (3, 'Тез', 'tez_op')")
        cur.executemany('INSERT INTO chat_manager_daily_metrics VALUES (%s, %s, %s, %s, %s, %s, %s)', [
            (40, date(2026, 3, 9), 171, 4.88, 22.0, 200.0, 41), (40, date(2026, 3, 10), 60, 4.9, 26.0, None, None),
            (40, date(2025, 12, 31), 999, 1.0, 999.0, 5.0, 5), (41, date(2026, 3, 9), 50, None, 80.0, 90.0, 20),
        ])
        # Тимур — СВ группы «Линия» весь год (операторы 1–3; оператор 3 ушёл в июне), с июля ещё и группы «Тез»
        # (оператор 4, разговор — из extra_metrics). Алина — СВ «Чатов».
        cur.executemany('INSERT INTO group_supervisor_memberships VALUES (%s, %s, %s, %s)', [
            (1, 50, date(2026, 1, 1), None), (3, 50, date(2026, 7, 1), None), (2, 51, date(2026, 1, 1), None)])
        cur.executemany('INSERT INTO group_operator_memberships VALUES (%s, %s, %s, %s)', [
            (1, 1, date(2025, 6, 1), None), (1, 2, date(2026, 1, 1), None), (1, 3, date(2026, 1, 1), date(2026, 6, 30)),
            (3, 4, date(2026, 1, 1), None), (2, 40, date(2026, 1, 1), None), (2, 41, date(2026, 1, 1), None)])
        cur.execute("UPDATE daily_hours SET talk_time = 1.5 WHERE operator_id IN (1, 2, 3, 4)")
        cur.execute("""UPDATE daily_hours SET extra_metrics = '{"talk_time": 2.0}'::jsonb WHERE operator_id = 4""")
        # Звонки с длительностью и снимки чатов для оценок; сообщения чатов Жанель — Syntony (по id) и Chat2Desk (по имени).
        cur.executemany('INSERT INTO imported_calls (id, duration_sec) VALUES (%s, %s)', [(1, 300.0), (2, 1500.0), (3, 600.0)])
        cur.executemany('INSERT INTO c2d_chat_snapshots (id, operator_id, c2d_operator_name, messages_count) VALUES (%s, %s, %s, %s)',
                        [(1, 40, 'Жанель И.', 14), (2, 41, None, 9)])
        cur.executemany('INSERT INTO syntony_chat_billing_operators VALUES (%s, %s, %s, %s, %s, %s, %s)', [
            (date(2026, 11, 20), 'c1', 'k40', 40, True, 7, 5), (date(2026, 11, 21), 'c2', 'k40', 40, False, 3, 0),
            (date(2025, 12, 1), 'c3', 'k40', 40, True, 100, 100)])
        cur.executemany('INSERT INTO c2d_archive_chats (operator_name, started_at, messages_count, service_only) VALUES (%s, %s, %s, %s)', [
            ('Чатова  Жанель', datetime(2026, 9, 3, 12), 20, False), ('жанель и.', datetime(2026, 9, 4, 12), 8, False),
            ('Чатова Жанель', datetime(2026, 9, 5, 12), 50, True), ('Другой Оператор', datetime(2026, 9, 3, 12), 99, False)])
        # Оценки: у Тимура 3 своих звонка (один исправлен — считается последняя версия, черновик и ИИ — нет) и чат.
        cur.executemany('INSERT INTO calls (evaluator_id, operator_id, month, phone_number, score, is_draft, created_at, ai_subject_kind, '
                        'imported_call_id, c2d_snapshot_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)', [
            (50, 1, '2026-03', '+77010000001', 80.0, False, datetime(2026, 3, 2, 10), None, 1, None),
            (50, 1, '2026-03', '+77010000001', 90.0, False, datetime(2026, 3, 3, 10), None, 1, None),
            (50, 2, '2026-04', '+77010000002', 96.0, False, datetime(2026, 4, 2, 10), None, 2, None),
            (50, 2, '2026-04', '+77010000003', 50.0, True, datetime(2026, 4, 2, 11), None, 3, None),
            (50, 2, '2026-04', '+77010000004', 70.0, False, datetime(2026, 4, 2, 12), 'imported_call', 3, None),
            (51, 40, '2026-04', '+77010000005', 88.0, False, datetime(2026, 4, 5, 10), None, None, 1),
            (50, 40, '2026-05', 'wa:+77010000006', 84.0, False, datetime(2026, 5, 5, 10), None, None, 1),
            (50, 41, '2026-05', 'wa:+77010000007', 90.0, False, datetime(2026, 5, 6, 10), None, None, 2),
        ])
        cur.executemany('INSERT INTO call_feedbacks (call_id, operator_id, supervisor_id, feedback_date, start_time, end_time) '
                        'VALUES (%s, %s, %s, %s, %s, %s)', [
            (2, 1, 50, date(2026, 3, 4), time(10, 0), time(10, 30)), (3, 2, 50, date(2026, 4, 3), time(11, 0), time(11, 45)),
            (6, 40, 51, date(2025, 12, 1), time(9, 0), time(9, 20))])
    service.reset_cache()
    yield database
    service.reset_cache()
    with base._get_cursor() as cur:
        cur.execute(f'DROP SCHEMA {schema} CASCADE')


def test_person_months_and_days(db):
    with db._get_cursor() as cur:
        person = queries.load_person(cur, 20)
        months = queries.load_months(cur, 20, 2026)
        days = queries.load_days(cur, 20, date(2026, 1, 1), date(2026, 12, 11))
        assert queries.load_person(cur, 999) is None
    assert person == {'id': 20, 'name': 'Новикова Дана', 'role': 'operator', 'status': None,
                      'hire_date': date(2026, 4, 1), 'department': 'СЗоВ'}
    assert months == [('2026-05', 30.0, 1500, 240.0)]
    assert days == [(date(2026, 5, 4), 70, 8.0), (date(2026, 5, 5), 213, 8.0)]


def test_population_counts_year_only(db):
    with db._get_cursor() as cur:
        pop = queries.load_population(cur, 2026, date(2026, 1, 1), date(2026, 12, 11))
    assert set(pop['talk']) == set(range(1, 13)) | {20}
    assert pop['talk'][20] == 1800 and pop['calls'][20] == 1500
    assert pop['talk'][12] == 12 * 32 * 60
    assert pop['days'][20] == 2 and pop['days'][1] == 28
    assert 30 not in pop['talk']


def test_build_review_end_to_end(db):
    review = service.build_review(db, person_id=20, year=2026, today=date(2026, 12, 11))
    assert review['has_data'] is True
    assert review['talk']['minutes'] == 1800
    assert review['calls']['total'] == 1500
    assert review['calls']['busiest_day'] == {'date': '2026-05-05', 'calls': 213}
    assert review['shifts']['days'] == 2
    assert review['archetype'] == {'code': 'rookie', 'top_percent': None}
    leader = service.build_review(db, person_id=12, year=2026, today=date(2026, 12, 11))
    assert leader['talk']['top_percent'] == 8  # лучший из 13
    assert leader['archetype']['code'] == 'voice'
    empty = service.build_review(db, person_id=30, year=2026, today=date(2026, 12, 11))
    assert empty['has_data'] is False


def test_chat_queries_and_review(db):
    with db._get_cursor() as cur:
        days = queries.load_chat_days(cur, 40, date(2026, 1, 1), date(2026, 12, 11))
        pop = queries.load_chat_population(cur, date(2026, 1, 1), date(2026, 12, 11))
        assert queries.load_operator_model(cur, 40, date(2026, 1, 1), date(2026, 12, 11)) == 'chat_manager'
        assert queries.load_operator_model(cur, 1, date(2026, 1, 1), date(2026, 12, 11)) == 'operator'
        assert queries.load_operator_model(cur, 30, date(2026, 1, 1), date(2026, 12, 11)) is None
    assert [row[:2] for row in days] == [(date(2026, 3, 9), 171), (date(2026, 3, 10), 60)]
    assert pop['chats'] == {40: 231, 41: 50}
    assert pop['response'][40] == 24.0
    assert pop['rating_count'] == {40: 42, 41: 20}
    assert abs(pop['rating'][40] - (200.0 + 4.9) / 42) < 1e-9
    review = service.build_review(db, person_id=40, year=2026, today=date(2026, 12, 11))
    assert review['kind'] == 'chat'
    assert review['chats']['total'] == 231
    assert review['rating']['count'] == 42
    # Syntony — только дни, когда сама отвечала (21.11 не в счёт); Chat2Desk — по ФИО и по имени из снимка
    # («жанель и.»), без служебных чатов и без чужих.
    assert review['messages']['total'] == 12 + 28
    assert review['messages']['since'] == '2026-09-03'


def test_chat_messages_without_archive_tables(db):
    with db._get_cursor() as cur:
        cur.execute('DROP TABLE c2d_archive_chats')
        cur.execute('DROP TABLE syntony_chat_billing_operators')
        assert queries.load_chat_messages(cur, 40, 'Чатова Жанель', date(2026, 1, 1), date(2026, 12, 11)) == {}


def test_supervisor_queries_and_review(db):
    start, end = date(2026, 1, 1), date(2026, 12, 11)
    with db._get_cursor() as cur:
        team_days = queries.load_team_days(cur, 50, start, end)
        members = queries.load_team_members(cur, 50, start, end)
        evaluations = queries.load_evaluations_by(cur, 50, start, end)
        feedbacks = queries.load_feedbacks_by(cur, 50, start, end)
        pop = queries.load_sv_population(cur, start, end)
        models = ('chat_manager', 'op_verificator')
        assert queries.load_sv_kind(cur, 50, start, end, models) == 'calls'   # «Линия» и «Тез»
        assert queries.load_sv_kind(cur, 51, start, end, models) == 'chats'   # только «Чаты»
        assert queries.load_sv_kind(cur, 99, start, end, models) == 'calls'   # групп нет
        team_chat = queries.load_team_chat_stats(cur, 51, start, end)
        team_messages = queries.load_team_messages(cur, 51, start, end)
    by_id = {m[0]: m for m in members}
    assert set(by_id) == {1, 2, 3, 4}
    assert by_id[3][5] is False and by_id[1][5] is True        # оператор 3 ушёл в июне
    assert by_id[4][2] == 0                                      # минуты: в «Тез» Тимур пришёл в июле — февраль не его
    # Февраль: операторы 1–3 в «Линии» (1,5 ч в день), Тез (оператор 4) ещё не Тимура.
    feb = [row for row in team_days if row[0].month == 2]
    assert feb and all(abs(row[1] - 4.5) < 1e-9 for row in feb)
    # Звонки: 90 (последняя версия, 300 с) и 96 (1500 с); чаты: 84 и 90 (14 + 9 сообщений).
    assert evaluations == {'count': 4, 'calls': 2, 'chats': 2, 'avg': 90.0, 'avg_calls': 93.0, 'avg_chats': 87.0,
                           'listened_seconds': 1800.0, 'linked_calls': 2, 'longest_seconds': 1500.0, 'chat_messages': 23}
    # Чаты команды Алины (Жанель и Ерлан в «Чатах» с 1 января): оценка — взвешенно, ответ — среднее дневных.
    assert team_chat['rating_count'] == 41 + 1 + 20
    assert abs(team_chat['rating'] - (200.0 + 4.9 + 90.0) / 62) < 1e-9
    assert abs(team_chat['response'] - (22.0 + 26.0 + 80.0) / 3) < 1e-9
    # Сообщения команды: Syntony — 12 (день, когда отвечала), Chat2Desk — только по ФИО сотрудника («Чатова Жанель»).
    assert team_messages == {date(2026, 11, 20): 12, date(2026, 9, 3): 20}
    assert feedbacks == {'count': 2, 'minutes': 75.0}
    assert pop['team_size'] == {50: 4, 51: 2}
    assert pop['evaluations'] == {50: 4, 51: 1}
    assert pop['kinds'] == {50: 'calls', 51: 'chats'}
    assert pop['evaluations_calls'] == {50: 2, 51: 0} and pop['evaluations_chats'] == {50: 2, 51: 1}
    assert pop['contacts_chats'][51] == 281
    assert pop['feedbacks'] == {50: 2}
    assert pop['members'][51] == {40, 41}
    review = service.build_review(db, person_id=50, year=2026, today=end,
                                  quality_loader=lambda a, b: {'operators': {1: {'count': 4, 'avg_score': 90.0},
                                                                             2: {'count': 2, 'avg_score': 96.0}}})
    assert (review['kind'], review['sv_kind']) == ('sv', 'calls')
    assert review['team']['size'] == 4 and review['team']['current'] == 3
    assert 'chats' not in review['team'] and review['evaluations']['count'] == 2   # чаты у СВ по звонкам не считаются
    assert review['team_quality'] == {'count': 6, 'avg': 92.0, 'top_percent': None}
    assert review['star']['name'] in {'Оператор1 Имя1', 'Оператор2 Имя2', 'Оператор3 Имя3', 'Оператор4 Имя4'}


def test_chats_supervisor_review(db):
    review = service.build_review(db, person_id=51, year=2026, today=date(2026, 12, 11))
    assert (review['kind'], review['sv_kind']) == ('sv', 'chats')
    assert review['team']['chats'] == 281
    assert review['team']['messages'] == {'total': 32, 'since': '2026-09-03'}
    assert review['team']['rating']['count'] == 62
    assert review['evaluations'] == {'count': 1, 'avg': 88.0, 'top_percent': None, 'chat_messages': 14}
    assert 'minutes' not in review['team']


def _verifiers(db):
    """ОП с верификаторами (владелец 18.12.2026: у верификатора в итогах не было его чатов). Адия — верификатор с 11.02
    по 30.11, с 01.12 — «Основа»; Алина — верификатор с 05.10 (нанята после начала данных); Айым — Тез, тем же ключом
    extra_metrics.chats; Зарина — глава ОП."""
    with db._get_cursor() as cur:
        cur.execute('ALTER TABLE groups ADD COLUMN department_id integer, ADD COLUMN status text')
        cur.execute("INSERT INTO departments (id, code, name, head_user_id) VALUES (6, 'op', 'Отдел продаж', 70), "
                    "(7, 'tez', 'Тез КЦ', NULL)")
        cur.execute('''CREATE TABLE op_funnel_daily (direction_code varchar(24) NOT NULL, work_day date NOT NULL,
                       user_id integer NOT NULL, chats integer NOT NULL DEFAULT 0, PRIMARY KEY (direction_code, work_day, user_id))''')
        cur.executemany('INSERT INTO users (id, name, role, department_id, hire_date) VALUES (%s, %s, %s, %s, %s)', [
            (60, 'Верификаторова Адия', 'operator', 6, date(2026, 2, 11)), (61, 'Перепискина Алина', 'operator', 6, date(2026, 10, 5)),
            (62, 'Тезова Айым', 'operator', 7, None), (70, 'Отделова Зарина', 'sv', 6, date(2022, 1, 10))])
        cur.execute("INSERT INTO groups (id, name, calculation_model_code, department_id) VALUES "
                    "(13, 'Верификаторы', 'op_verificator', 6), (36, 'Основа', 'op_osnova', 6), (77, 'Тез ОП', 'tez_op', 7)")
        cur.executemany('INSERT INTO group_operator_memberships VALUES (%s, %s, %s, %s)', [
            (13, 60, date(2026, 2, 11), date(2026, 11, 30)), (36, 60, date(2026, 12, 1), None),
            (13, 61, date(2026, 10, 5), None), (77, 62, date(2026, 1, 1), None)])
        cur.executemany('INSERT INTO op_funnel_daily VALUES (%s, %s, %s, %s)', [
            ('op_verificator', date(2026, 9, 1), 60, 0),      # начало «Воронки ОП»: строка без чатов
            ('op_verificator', date(2026, 9, 19), 60, 40),
            ('op_verificator', date(2026, 10, 14), 60, 120),
            ('op_verificator', date(2026, 11, 16), 60, 30),
            ('op_verificator', date(2026, 11, 17), 60, 33),   # день перехода — уже Syntony
            ('op_verificator', date(2026, 11, 20), 60, 99),   # Wazzup после перехода в Syntony — не в счёт
            ('op_verificator', date(2026, 12, 2), 60, 50),    # уже «Основа» — не работа верификатора
            ('op_potok', date(2026, 9, 19), 60, 500),         # другое направление
            ('op_verificator', date(2026, 10, 10), 61, 15),
        ])
        cur.executemany('INSERT INTO daily_hours (operator_id, day, work_time, extra_metrics) VALUES (%s, %s, %s, %s::jsonb)', [
            (60, date(2026, 10, 14), 8, None),
            (60, date(2026, 11, 18), 4, '{"chats": 25}'),
            (60, date(2026, 11, 20), 6, '{"chats": 79.0}'),   # число с точкой — тоже число
            (60, date(2026, 12, 3), 0.9, '{"chats": 8}'),     # «Основа» — не верификатор
            (61, date(2026, 11, 10), 0, '{"chats": 11}'),     # до перехода — сутки Wazzup, их даёт «Воронка ОП»
            (61, date(2026, 11, 17), 2, '{"chats": 3}'),      # день перехода — Syntony
            (61, date(2026, 11, 25), 5, '{"chats": 12}'),
            (62, date(2026, 11, 20), 0, '{"chats": 300}'),    # Тез
            (61, date(2026, 11, 26), 0, '{"chats": "много"}'),  # не число
        ])


def test_verifier_chats_wazzup_then_syntony(db):
    _verifiers(db)
    start, end, cut = date(2026, 1, 1), date(2026, 12, 18), date(2026, 11, 17)
    with db._get_cursor() as cur:
        chats = queries.load_verifier_chats(cur, start, end, cut)
        only = queries.load_verifier_chats(cur, start, end, cut, operator_ids=[61])
        nobody = queries.load_verifier_chats(cur, start, end, cut, operator_ids=[])
        window = queries.load_verifier_chats(cur, date(2026, 10, 1), cut, cut)  # обе границы периода
        wazzup = queries.load_verifier_chats(cur, start, end, None)
        first = queries.load_verifier_chats_start(cur, cut)
        cur.execute('DROP TABLE op_funnel_daily')
        syntony_only = queries.load_verifier_chats(cur, start, end, cut)
        assert queries.load_verifier_chats_start(cur, cut) == cut
        assert queries.load_verifier_chats_start(cur, None) is None
    assert chats == {
        60: {date(2026, 9, 19): 40, date(2026, 10, 14): 120, date(2026, 11, 16): 30, date(2026, 11, 18): 25,
             date(2026, 11, 20): 79},
        61: {date(2026, 10, 10): 15, date(2026, 11, 17): 3, date(2026, 11, 25): 12},
    }
    assert only == {61: chats[61]} and nobody == {}
    assert window == {60: {date(2026, 10, 14): 120, date(2026, 11, 16): 30},
                      61: {date(2026, 10, 10): 15, date(2026, 11, 17): 3}}
    # Syntony выключен (откат на Wazzup): все сутки — «Воронка ОП», «Учёт часов» не читается.
    assert wazzup == {60: {date(2026, 9, 19): 40, date(2026, 10, 14): 120, date(2026, 11, 16): 30, date(2026, 11, 17): 33,
                           date(2026, 11, 20): 99},
                      61: {date(2026, 10, 10): 15}}
    assert first == date(2026, 9, 1)
    assert syntony_only == {60: {date(2026, 11, 18): 25, date(2026, 11, 20): 79},
                            61: {date(2026, 11, 17): 3, date(2026, 11, 25): 12}}


def test_verifier_and_op_head_reviews(db, monkeypatch):
    _verifiers(db)
    monkeypatch.setattr(service, 'verifier_syntony_from', lambda: date(2026, 11, 17))
    today = date(2026, 12, 18)
    review = service.build_review(db, person_id=60, year=2026, today=today, department='op')
    assert review['kind'] == 'operator'
    assert review['chats'] == {'total': 294, 'since': '2026-09-01', 'per_shift': 49, 'top_percent': None,
                               'busiest_day': {'date': '2026-10-14', 'chats': 120}}
    # Смены — дни с часами и с чатами: 19.09, 14.10, 16.11, 18.11, 20.11, 03.12; раньше сентября их нет — «с 1 сентября».
    assert review['shifts']['days'] == 6 and review['shifts']['since'] == '2026-09-01'
    late = service.build_review(db, person_id=61, year=2026, today=today, department='op')
    assert late['chats']['total'] == 30 and late['chats']['since'] is None  # нанята после 1 сентября — её чаты все
    head = service.build_review(db, person_id=70, year=2026, today=today)
    assert head['kind'] == 'head'
    assert head['chats'] == {'total': 324, 'since': '2026-09-01', 'rating': None, 'response_seconds': None}
    assert head['chat_star']['name'] == 'Верификаторова Адия'
    assert head['team']['people'] == 2  # Тез — не ОП

