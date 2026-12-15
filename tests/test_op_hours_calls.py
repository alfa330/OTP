# -*- coding: utf-8 -*-
"""«Звонки» «Учёта часов» звонковых групп ОП — из «Касаний» (cdr/hours_calls.py, 15.12.2026).

Владелец 15.12.2026: «в учете часов ОП именно по их группам сделать такие же статы по типу на
скриншоте». Чистая часть — чей звонок (справочник номеров с периодами владения, состав групп по
суткам, номер в карточке), окна прогона и отрезки суток — без базы. Часть на настоящем SQL (схема
«Касаний» целиком, свой схемный каталог в одной транзакции, в конце откат) — по
OP_HOURS_CALLS_TEST_PORT:

    OP_HOURS_CALLS_TEST_PORT=55593 python -m pytest tests/test_op_hours_calls.py

Люди и номера выдуманы.
"""
import json
import os
import uuid
from datetime import date, datetime

import pytest

from cdr import directory as cdr_directory
from cdr import hours_calls

PORT = os.environ.get('OP_HOURS_CALLS_TEST_PORT')

D1 = date(2026, 12, 1)
D2 = date(2026, 12, 2)

PEOPLE = {
    5: {'name': 'Кайратов Асет', 'ext': '6101'},
    6: {'name': 'Бекова Дана', 'ext': '6102'},
    7: {'name': 'Нурланова Мадина', 'ext': '6199'},
    8: {'name': 'Ахметова Айгерим Болатовна', 'ext': '6103'},
    9: {'name': 'Ахметова Айгерим Ержановна', 'ext': '6104'},
    20: {'name': 'Старый Владелец', 'ext': '6102'},
}

DIRECTORY = {
    '6101': {'periods': [{'since': None, 'name': 'Кайратов Асет', 'direction': 'Основа ОП'}]},
    # Номер ушедшего отдали Дане со 2-го: 1-е — его, 2-е — её.
    '6102': {'periods': [{'since': None, 'name': 'Старый Владелец', 'direction': 'Поток'},
                         {'since': '2026-12-02', 'name': 'Бекова Дана', 'direction': 'Поток'}]},
    # Справочник пишет тёзок одинаково (станция без отчеств) — решает номер в карточке.
    '6103': {'periods': [{'since': None, 'name': 'Ахметова Айгерим', 'direction': 'Основа ОП'}]},
    '6104': {'periods': [{'since': None, 'name': 'Ахметова Айгерим', 'direction': 'Основа ОП'}]},
    # Номер сотрудницы СЗоВ: в карточке ОП-шника он ещё висит, но звонки — не его.
    '6150': {'periods': [{'since': None, 'name': 'Сотрудница Сзов', 'direction': 'Линия'}]},
}


def _resolve():
    return cdr_directory.resolver(DIRECTORY)


def _owner(ext, day, members):
    return hours_calls.owner(ext, day, sorted(members), PEOPLE, _resolve(), set(DIRECTORY))


def test_owner_by_directory_period_of_a_reused_number():
    members = {5, 6, 20}
    assert _owner('6101', '2026-12-01', members) == 5
    assert _owner('6102', '2026-12-01', members) == 20
    assert _owner('6102', '2026-12-02', members) == 6
    # Прежний владелец уже не в составе — звонок ничей, а не Данин.
    assert _owner('6102', '2026-12-01', {5, 6}) is None


def test_namesakes_are_told_apart_by_the_card_number():
    assert _owner('6103', '2026-12-01', {8, 9}) == 8
    assert _owner('6104', '2026-12-01', {8, 9}) == 9


def test_number_outside_the_directory_goes_by_the_card():
    assert _owner('6199', '2026-12-01', {5, 7}) == 7
    # Номер в двух карточках состава и без справочника — ничей: лучше недописать, чем чужое.
    people = {**PEOPLE, 21: {'name': 'Другой Человек', 'ext': '6199'}}
    assert hours_calls.owner('6199', '2026-12-01', [7, 21], people, _resolve(), set(DIRECTORY)) is None
    assert _owner('6198', '2026-12-01', {5, 7}) is None


def test_directory_naming_someone_else_beats_the_card():
    people = {**PEOPLE, 22: {'name': 'Забытый Номер', 'ext': '6150'}}
    assert hours_calls.owner('6150', '2026-12-01', [22], people, _resolve(), set(DIRECTORY)) is None


def test_names_match_in_any_order_and_kazakh_letters():
    directory = {'6105': {'periods': [{'since': None, 'name': 'Асет Қайратов', 'direction': ''}]}}
    people = {5: {'name': 'Кайратов Асет', 'ext': ''}}
    assert hours_calls.owner('6105', '2026-12-01', [5], people,
                             cdr_directory.resolver(directory), set(directory)) == 5


def test_short_names_match_only_exactly():
    # «Ли Ан»: слова из двух букв правило «два общих слова» не видит — такое ФИО сверяется целиком.
    directory = {'6106': {'periods': [{'since': None, 'name': 'Ли Ан', 'direction': ''}]}}
    people = {5: {'name': 'Ли Ен', 'ext': ''}, 6: {'name': 'ли ан', 'ext': ''}}
    assert hours_calls.owner('6106', '2026-12-01', [5, 6], people,
                             cdr_directory.resolver(directory), set(directory)) == 6


def test_attribute_counts_only_talks_of_members_of_the_day():
    stats = [
        {'ext': '6101', 'day': '2026-12-01', 'talks': 12, 'touches': 30},
        {'ext': '6101', 'day': '2026-12-02', 'talks': 4, 'touches': 9},    # 2-го Асета в составе нет
        {'ext': '6102', 'day': '2026-12-01', 'talks': 3, 'touches': 3},
        {'ext': '6102', 'day': '2026-12-02', 'talks': 7, 'touches': 8},
        {'ext': '6199', 'day': '2026-12-02', 'talks': 0, 'touches': 5},    # без разговора — не звонок
        {'ext': '', 'day': '2026-12-01', 'talks': 9, 'touches': 9},        # без номера — ничей
    ]
    members_by_day = {D1: {5, 20}, D2: {6, 7}}
    assert hours_calls.attribute(stats, members_by_day, PEOPLE, _resolve(), set(DIRECTORY)) == {
        (5, '2026-12-01'): 12, (20, '2026-12-01'): 3, (6, '2026-12-02'): 7}


def test_runs_split_on_days_without_touches():
    days = [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 4), date(2026, 12, 2)]
    assert hours_calls.runs(days) == [(date(2026, 12, 1), date(2026, 12, 2)),
                                      (date(2026, 12, 4), date(2026, 12, 4))]
    assert hours_calls.runs([]) == []


def test_window_full_from_the_first_day_otherwise_the_last_days():
    first = date(2026, 10, 1)
    today = date(2026, 12, 15)
    assert hours_calls.window(today, first=first, full=True) == (first, today)
    assert hours_calls.window(today, first=first, full=False) == (date(2026, 12, 13), today)
    assert hours_calls.window(date(2026, 10, 1), first=first, full=False) == (first, first)
    assert hours_calls.window(date(2026, 9, 30), first=first, full=True) is None


def test_first_day_from_the_environment():
    assert hours_calls.first_day({}) == date(2026, 10, 1)
    assert hours_calls.first_day({'OP_HOURS_CALLS_FROM': '2026-12-01'}) == date(2026, 12, 1)
    assert hours_calls.first_day({'OP_HOURS_CALLS_FROM': 'вчера'}) == date(2026, 10, 1)


def test_call_models_are_the_call_models_of_the_registry():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / 'db' / 'core.py').read_text(encoding='utf-8')
    block = source[source.index('CALCULATION_MODEL_OP_CALL_CODES = {'):]
    block = block[:block.index('}')]
    constants = {'CALCULATION_MODEL_OP_YANDEX_REG': 'op_yandex_reg', 'CALCULATION_MODEL_OP_OSNOVA': 'op_osnova',
                 'CALCULATION_MODEL_OP_POTOK': 'op_potok', 'CALCULATION_MODEL_OP_VERIFICATOR': 'op_verificator'}
    listed = {value for name, value in constants.items() if name in block}
    assert listed == set(hours_calls.CALL_MODELS)


# ── Настоящий SQL ──────────────────────────────────────────────────────────────────────────────

DDL = '''
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, sip_number varchar(64));
    CREATE TABLE operator_profiles (user_id integer PRIMARY KEY, sip_number varchar(64));
    CREATE TABLE groups (id integer PRIMARY KEY, name text NOT NULL, calculation_model_code varchar(32));
    CREATE TABLE group_operator_memberships (id serial PRIMARY KEY, group_id integer NOT NULL,
                                             operator_id integer NOT NULL, start_date date NOT NULL,
                                             end_date date);
'''


@pytest.fixture
def cursor():
    if not PORT:
        pytest.skip('needs local PostgreSQL (OP_HOURS_CALLS_TEST_PORT)')
    import psycopg2

    from cdr.schema import init_cdr_schema
    from test_numbers.schema import init_test_numbers_schema

    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres')
    cur = conn.cursor()
    schema = 't_op_hours_calls_' + uuid.uuid4().hex
    cur.execute('CREATE SCHEMA ' + schema)
    cur.execute('SET LOCAL search_path TO ' + schema)
    cur.execute(DDL)
    init_cdr_schema(cur)
    init_test_numbers_schema(cur)
    try:
        yield cur
    finally:
        conn.rollback()
        conn.close()


def _touch(cur, linkedid, phone, day, ext, call_type, talk, hour=10):
    cur.execute(
        """
        INSERT INTO cdr_touches (linkedid, phone, call_day, started_at, ext, call_type, result, talk_seconds)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (linkedid, phone, day, datetime.combine(day, datetime.min.time()).replace(hour=hour), ext, call_type,
         'Отвечен' if talk else 'Не отвечен', talk),
    )


def _seed(cur):
    cur.executemany('INSERT INTO users (id, name, sip_number) VALUES (%s, %s, %s)', [
        (5, 'Кайратов Асет', '6101'), (6, 'Бекова Дана', ' 6102 '), (20, 'Старый Владелец', '6102'),
        (7, 'Нурланова Мадина', None), (30, 'Верификатор Чатов', '6130'), (31, 'Переведённый Сотрудник', '6131')])
    cur.execute("INSERT INTO operator_profiles (user_id, sip_number) VALUES (7, '6199')")
    cur.executemany('INSERT INTO groups (id, name, calculation_model_code) VALUES (%s, %s, %s)', [
        (36, 'Основа', 'op_osnova'), (14, 'Поток', 'op_potok'), (13, 'Верификаторы', 'op_verificator'),
        (2, 'Линия СЗоВ', 'operator')])
    cur.executemany(
        'INSERT INTO group_operator_memberships (group_id, operator_id, start_date, end_date) VALUES (%s, %s, %s, %s)', [
            (36, 5, date(2026, 1, 1), None),
            (14, 20, date(2026, 1, 1), date(2026, 12, 1)),
            (14, 6, date(2026, 12, 2), None),
            (36, 7, date(2026, 11, 1), None),
            (13, 30, date(2026, 1, 1), None),
            # Переведён в СЗоВ со 2-го: 1-е — ОП, 2-е — уже нет (членство, начатое позже, главнее).
            (36, 31, date(2026, 1, 1), None),
            (2, 31, date(2026, 12, 2), None),
        ])
    cur.executemany('INSERT INTO cdr_operators (ext, periods, source) VALUES (%s, %s, %s)', [
        (ext, json.dumps(record['periods']), 'база') for ext, record in DIRECTORY.items()] + [
        ('6130', json.dumps([{'since': None, 'name': 'Верификатор Чатов', 'direction': 'Верификатор'}]), 'база'),
        ('6131', json.dumps([{'since': None, 'name': 'Переведённый Сотрудник', 'direction': 'Основа ОП'}]), 'база')])
    _touch(cur, 'a1', '7011111111', D1, '6101', 'Исходящий', 60)
    _touch(cur, 'a2', '7011111112', D1, '6101', 'Входящий', 120, hour=11)
    _touch(cur, 'a3', '7011111113', D1, '6101', 'Исходящий', 0, hour=12)       # без разговора
    _touch(cur, 'a4', '7019999999', D1, '6101', 'Исходящий', 300, hour=13)     # тестовый номер
    cur.execute("INSERT INTO test_phone_numbers (phone_key, phone_display) VALUES ('7019999999', '+7 701 999 99 99')")
    _touch(cur, 'b1', '7012222221', D1, '6102', 'Исходящий', 40)               # прежний владелец
    _touch(cur, 'b2', '7012222222', D2, '6102', 'Исходящий', 50)               # уже Дана
    _touch(cur, 'c1', '7013333331', D2, '6199', 'Исходящий', 70)               # номер из профиля
    _touch(cur, 'v1', '7014444441', D1, '6130', 'Исходящий', 90)               # верификатор — не звонковая
    _touch(cur, 't1', '7015555551', D1, '6131', 'Исходящий', 30)
    _touch(cur, 't2', '7015555552', D2, '6131', 'Исходящий', 30)               # уже в СЗоВ


def test_collect_on_real_sql(cursor):
    _seed(cursor)
    days, counts = hours_calls.collect(cursor, date(2026, 11, 30), date(2026, 12, 3))
    # 30.11 и 3.12 касаний нет — эти сутки не трогаются вовсе.
    assert days == [D1, D2]
    assert counts == {
        (5, '2026-12-01'): 2,
        (20, '2026-12-01'): 1,
        (6, '2026-12-02'): 1,
        (7, '2026-12-02'): 1,
        (31, '2026-12-01'): 1,
    }


def test_collect_without_section_tables_or_touches(cursor):
    assert hours_calls.collect(cursor, D1, D2) == ([], {})
    cursor.execute('DROP TABLE cdr_touches CASCADE')
    assert hours_calls.tables_ready(cursor) is False
    assert hours_calls.collect(cursor, D1, D2) == ([], {})
