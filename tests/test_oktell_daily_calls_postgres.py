# -*- coding: utf-8 -*-
"""Необязательная проверка настоящим SQL: OKTELL_CALLS_TEST_PORT — порт локального Postgres.

Синк звонков из Oktell пишет ТОЛЬКО daily_hours.calls (`Database.upsert_daily_calls`) и
пересчитывает месячный итог там, где число изменилось. 18.10.2026 прокси Oktell не отвечал
до утра, день застыл на срезе 14:20, а повторный синк чинил день, но не месяц: итог и
«звонки в час» оставались прежними до следующего пересчёта часов. Ночной прогон теперь
дозабирает дни, которые синк так и не добрал (`get_oktell_calls_unfinished_days` по истории
`oktell_calls_sync_runs`). Здесь настоящие методы и настоящая DDL истории на настоящем SQL.

Ни боевых учёток, ни импорта приложения: только 127.0.0.1, своя схема внутри одной
транзакции, в конце откат. Запуск:

    OKTELL_CALLS_TEST_PORT=55461 python -m pytest tests/test_oktell_daily_calls_postgres.py
"""
import ast
import contextlib
import logging
import os
import re
import textwrap
import uuid
from datetime import date, datetime
from pathlib import Path

import pytest

from tests import source_cache

PORT = os.environ.get('OKTELL_CALLS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (OKTELL_CALLS_TEST_PORT)')

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (source_cache.database_flat_path()).read_text(encoding='utf-8-sig')
MODULE = source_cache.parse(SOURCE)
DATABASE_CLASS = next(n for n in MODULE.body if isinstance(n, ast.ClassDef) and n.name == 'Database')
_LINES = SOURCE.splitlines(keepends=True)
_MODULE_SQL = ('MEMBERSHIP_MONTH_OVERLAP_SQL', 'MEMBERSHIP_DAY_DISTANCE_SQL')
_METHODS = ('upsert_daily_calls', '_recount_calls_months', 'upsert_daily_phone_calls',
            'upsert_daily_pbx_calls', '_upsert_daily_calls_part', 'upsert_daily_syntony_chats',
            '_get_operator_group_id_tx',
            'record_oktell_calls_sync_run', 'get_oktell_calls_unfinished_days')


def _segment(node):
    lines = list(_LINES[node.lineno - 1:node.end_lineno])
    lines[0] = lines[0][node.col_offset:]
    return ''.join(lines)


def _runs_ddl():
    """DDL истории прогонов ровно как в _init_db."""
    table = re.search(r'CREATE TABLE IF NOT EXISTS oktell_calls_sync_runs \(.*?\);', SOURCE, re.S)
    index = re.search(r'CREATE INDEX IF NOT EXISTS idx_oktell_calls_sync_runs_dates.*?;', SOURCE, re.S)
    return table.group(0) + '\n' + index.group(0)


def _database_double(cursor, aggregated, failing_months=()):
    """Настоящие методы синка; месячный пересчёт — запись вызова (или сбой для failing_months)."""
    from psycopg2.extras import execute_values

    namespace = {'datetime': datetime, 'execute_values': execute_values, 'logging': logging}
    for node in MODULE.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id in _MODULE_SQL for t in node.targets):
            exec(_segment(node), namespace)

    class Double:
        group_lookups = 0

        @contextlib.contextmanager
        def _get_cursor(self):
            yield cursor

        def aggregate_month_from_daily(self, operator_id, month):
            if (operator_id, month) in failing_months:
                raise RuntimeError('aggregation failed')
            aggregated.append((operator_id, month))

    for node in DATABASE_CLASS.body:
        if isinstance(node, ast.FunctionDef) and node.name in _METHODS:
            exec(textwrap.dedent(_segment(node)), namespace)
            setattr(Double, node.name, namespace[node.name])

    real_group_lookup = Double._get_operator_group_id_tx

    def counted_group_lookup(self, cur, operator_id, as_of):
        Double.group_lookups += 1
        return real_group_lookup(self, cur, operator_id, as_of)

    Double._get_operator_group_id_tx = counted_group_lookup
    return Double()


@pytest.fixture
def cursor():
    import psycopg2

    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres')
    cur = conn.cursor()
    schema = 't_oktell_calls_' + uuid.uuid4().hex
    cur.execute('CREATE SCHEMA ' + schema)
    cur.execute('SET LOCAL search_path TO ' + schema)
    cur.execute(_runs_ddl())
    cur.execute('''
        CREATE TABLE groups (id integer PRIMARY KEY, name text);
        CREATE TABLE group_operator_memberships (id serial PRIMARY KEY, group_id integer NOT NULL,
                                                 operator_id integer NOT NULL, start_date date NOT NULL,
                                                 end_date date);
        CREATE TABLE daily_hours (
            id serial PRIMARY KEY,
            operator_id integer NOT NULL,
            day date NOT NULL,
            work_time float NOT NULL DEFAULT 0,
            talk_time float NOT NULL DEFAULT 0,
            calls integer NOT NULL DEFAULT 0,
            late_minutes integer NOT NULL DEFAULT 0,
            group_id integer,
            extra_metrics jsonb NOT NULL DEFAULT '{}'::jsonb,
            auto_aggregated boolean NOT NULL DEFAULT FALSE,
            UNIQUE (operator_id, day)
        );
        INSERT INTO groups VALUES (6, 'Чат менеджеры'), (8, 'Основа');
        INSERT INTO group_operator_memberships (group_id, operator_id, start_date, end_date) VALUES
            (8, 613, '2026-10-12', NULL),
            (8, 77, '2026-01-01', NULL),
            (8, 518, '2026-09-23', '2026-10-18'), (6, 518, '2026-10-19', NULL),
            (8, 47, '2026-09-01', NULL);
        -- Строки дня уже собраны пересчётом часов по статусам; звонки — срез 14:20.
        INSERT INTO daily_hours (operator_id, day, work_time, talk_time, calls, late_minutes,
                                 group_id, extra_metrics, auto_aggregated) VALUES
            (613, '2026-10-17', 3.77, 2.42, 120, 0, 8, '{}', TRUE),
            (613, '2026-10-18', 4.53, 2.93, 0, 1, 8, '{"note": 1}', TRUE),
            (77, '2026-10-18', 7.10, 4.00, 88, 0, NULL, '{}', TRUE),
            (47, '2026-09-30', 6.00, 3.00, 10, 0, 5, '{}', TRUE);
    ''')
    try:
        yield cur
    finally:
        conn.rollback()
        conn.close()


def _row(cur, operator_id, day):
    cur.execute('''
        SELECT work_time, talk_time, calls, late_minutes, group_id, extra_metrics, auto_aggregated
        FROM daily_hours WHERE operator_id = %s AND day = %s
    ''', (operator_id, day))
    return cur.fetchone()


def test_writes_only_calls_and_recounts_months_where_calls_changed(cursor):
    aggregated = []
    db = _database_double(cursor, aggregated)

    result = db.upsert_daily_calls([
        (613, '2026-10-18', 126),   # застывший ноль -> настоящее число
        (613, '2026-10-17', 120),   # тот же срез, что уже записан
        (77, date(2026, 10, 18), 232),
        (518, '2026-10-18', 6),     # строки ещё не было
        (47, '2026-09-30', 28),     # прошлый месяц тоже пересчитывается
    ])

    assert result == {'saved_days': 5, 'changed_days': 4, 'aggregated_months': 4, 'aggregate_errors': 0}
    assert aggregated == [(47, '2026-09'), (77, '2026-10'), (518, '2026-10'), (613, '2026-10')]
    # Группа на дату запрашивается только для новой строки (518) и строки без группы (77).
    assert type(db).group_lookups == 2
    # Часы, опоздание, метрики и пометка пересчёта — как были; поменялось только число звонков.
    assert _row(cursor, 613, '2026-10-18') == (4.53, 2.93, 126, 1, 8, {'note': 1}, True)
    assert _row(cursor, 613, '2026-10-17') == (3.77, 2.42, 120, 0, 8, {}, True)
    # Пустая группа дополняется по членству на дату, заполненная не перетирается.
    assert _row(cursor, 77, '2026-10-18')[2:5] == (232, 0, 8)
    assert _row(cursor, 47, '2026-09-30')[2:5] == (28, 0, 5)
    # Новая строка: только звонки, остальное по умолчанию; группа — та, что была 18.10.
    assert _row(cursor, 518, '2026-10-18') == (0.0, 0.0, 6, 0, 8, {}, False)


def test_repeat_of_the_same_numbers_recounts_nothing(cursor):
    aggregated = []
    db = _database_double(cursor, aggregated)
    rows = [(613, '2026-10-17', 120), (77, '2026-10-18', 88)]

    assert db.upsert_daily_calls(rows) == {
        'saved_days': 2, 'changed_days': 0, 'aggregated_months': 0, 'aggregate_errors': 0}
    assert aggregated == []


def test_failed_month_recount_keeps_everyones_calls(cursor):
    # Сбой пересчёта месяца у одного оператора не откатывает звонки остальных.
    aggregated = []
    db = _database_double(cursor, aggregated, failing_months={(77, '2026-10')})

    result = db.upsert_daily_calls([(613, '2026-10-18', 126), (77, '2026-10-18', 232)])

    assert result == {'saved_days': 2, 'changed_days': 2, 'aggregated_months': 1, 'aggregate_errors': 1}
    assert aggregated == [(613, '2026-10')]
    assert _row(cursor, 613, '2026-10-18')[2] == 126
    assert _row(cursor, 77, '2026-10-18')[2] == 232


def test_zero_calls_for_a_missing_row_is_not_a_change(cursor):
    aggregated = []
    db = _database_double(cursor, aggregated)

    result = db.upsert_daily_calls([(613, '2026-10-20', 0)])

    assert result == {'saved_days': 1, 'changed_days': 0, 'aggregated_months': 0, 'aggregate_errors': 0}
    assert aggregated == []
    assert _row(cursor, 613, '2026-10-20')[2] == 0


def test_empty_input_touches_nothing(cursor):
    aggregated = []
    db = _database_double(cursor, aggregated)

    assert db.upsert_daily_calls(iter(())) == {
        'saved_days': 0, 'changed_days': 0, 'aggregated_months': 0, 'aggregate_errors': 0}
    cursor.execute('SELECT COUNT(*) FROM daily_hours')
    assert cursor.fetchone()[0] == 4
    assert aggregated == []


# ── Звонки из iCORE Phone (задача SZOV-4) ────────────────────────────────────────────────────
# calls дня = звонки Oktell + звонки телефона; часть телефона помнит extra_metrics.phone_calls,
# и каждая сторона меняет только свою. 10–11.11.2026 шлюз Oktell лежал сутки: звонки телефона,
# ехавшие одним числом со звонками Oktell, не записались ни разу — теперь Oktell им не нужен.

_NOTHING = {'saved_days': 0, 'changed_days': 0, 'aggregated_months': 0, 'aggregate_errors': 0}


def _calls(cur, operator_id, day):
    cur.execute('SELECT calls, extra_metrics FROM daily_hours WHERE operator_id = %s AND day = %s',
                (operator_id, day))
    return cur.fetchone()


def test_phone_calls_join_the_oktell_calls_and_are_remembered(cursor):
    aggregated = []
    db = _database_double(cursor, aggregated)

    result = db.upsert_daily_phone_calls([
        (77, '2026-10-18', 112),            # в дне уже 88 звонков Oktell
        (613, date(2026, 10, 18), 95),      # звонков Oktell нет; в extra_metrics лежит чужой ключ
        (518, '2026-10-18', 30),            # строки дня ещё не было
    ])

    assert result == {'saved_days': 3, 'changed_days': 3, 'aggregated_months': 3, 'aggregate_errors': 0}
    assert aggregated == [(77, '2026-10'), (518, '2026-10'), (613, '2026-10')]
    # Часы, опоздание и пометка пересчёта — как были; пустая группа дополнена по членству.
    assert _row(cursor, 77, '2026-10-18') == (7.10, 4.00, 200, 0, 8, {'phone_calls': 112}, True)
    assert _row(cursor, 613, '2026-10-18') == (4.53, 2.93, 95, 1, 8, {'note': 1, 'phone_calls': 95}, True)
    assert _row(cursor, 518, '2026-10-18') == (0.0, 0.0, 30, 0, 8, {'phone_calls': 30}, False)


def test_repeat_changes_nothing_and_a_new_count_replaces_only_the_phone_part(cursor):
    aggregated = []
    db = _database_double(cursor, aggregated)
    db.upsert_daily_phone_calls([(77, '2026-10-18', 112)])
    del aggregated[:]

    # Тот же срез ещё раз (каждый прогон синка): день не тронут, месяц не пересчитан.
    assert db.upsert_daily_phone_calls([(77, '2026-10-18', 112)]) == _NOTHING
    assert aggregated == []
    assert _calls(cursor, 77, '2026-10-18') == (200, {'phone_calls': 112})
    # Звонков стало больше: 88 + 120, а не 200 + 120.
    assert db.upsert_daily_phone_calls([(77, '2026-10-18', 120)])['changed_days'] == 1
    assert _calls(cursor, 77, '2026-10-18') == (208, {'phone_calls': 120})
    # И меньше (номер попал в «Реестр тестовых номеров»).
    db.upsert_daily_phone_calls([(77, '2026-10-18', 100)])
    assert _calls(cursor, 77, '2026-10-18') == (188, {'phone_calls': 100})
    assert aggregated == [(77, '2026-10'), (77, '2026-10')]


def test_oktell_sync_adds_its_calls_to_the_phone_part_in_any_order(cursor):
    aggregated = []
    db = _database_double(cursor, aggregated)
    db.upsert_daily_phone_calls([(77, '2026-10-18', 112), (613, '2026-10-18', 95)])
    del aggregated[:]

    # Синк Oktell приносит только свои числа — звонки телефона он не стирает.
    result = db.upsert_daily_calls([(77, '2026-10-18', 232), (613, '2026-10-18', 126)])
    assert result == {'saved_days': 2, 'changed_days': 2, 'aggregated_months': 2, 'aggregate_errors': 0}
    assert _calls(cursor, 77, '2026-10-18') == (344, {'phone_calls': 112})
    assert _calls(cursor, 613, '2026-10-18') == (221, {'note': 1, 'phone_calls': 95})
    # Повтор тех же чисел Oktell: «изменилось ли» сравнивается с суммой, месяц не пересчитан.
    del aggregated[:]
    assert db.upsert_daily_calls([(77, '2026-10-18', 232), (613, '2026-10-18', 126)]) == {
        'saved_days': 2, 'changed_days': 0, 'aggregated_months': 0, 'aggregate_errors': 0}
    assert aggregated == []
    assert _calls(cursor, 77, '2026-10-18')[0] == 344
    # Обратный порядок: телефон после Oktell.
    db.upsert_daily_phone_calls([(77, '2026-10-18', 120)])
    assert _calls(cursor, 77, '2026-10-18') == (352, {'phone_calls': 120})
    # Новая строка от Oktell — без части телефона.
    db.upsert_daily_calls([(518, '2026-10-18', 6)])
    assert _calls(cursor, 518, '2026-10-18') == (6, {})


def test_days_of_the_period_that_lost_their_phone_calls_are_zeroed(cursor):
    aggregated = []
    db = _database_double(cursor, aggregated)
    db.upsert_daily_phone_calls([(77, '2026-10-18', 112), (613, '2026-10-17', 9), (47, '2026-09-30', 5)])
    del aggregated[:]

    # Период 17–18.10: у 77 звонков из телефона больше нет (оказались отказами АТС, рубильник
    # выключен), у 613 — те же; 30.09 в период не входит.
    result = db.upsert_daily_phone_calls([(613, '2026-10-17', 9)],
                                         day_from=date(2026, 10, 17), day_to=date(2026, 10, 18))

    assert result == {'saved_days': 1, 'changed_days': 1, 'aggregated_months': 1, 'aggregate_errors': 0}
    assert aggregated == [(77, '2026-10')]
    assert _calls(cursor, 77, '2026-10-18') == (88, {'phone_calls': 0})
    assert _calls(cursor, 613, '2026-10-17') == (129, {'phone_calls': 9})
    assert _calls(cursor, 47, '2026-09-30') == (15, {'phone_calls': 5})
    # Пустой период без записанных звонков и пустой список без периода — ничего не трогают.
    assert db.upsert_daily_phone_calls([], day_from=date(2026, 10, 19), day_to=date(2026, 10, 20)) == _NOTHING
    assert db.upsert_daily_phone_calls([]) == _NOTHING
    assert _calls(cursor, 613, '2026-10-17') == (129, {'phone_calls': 9})


def test_manual_edit_of_the_day_survives_the_phone_sync(cursor):
    db = _database_double(cursor, [])
    db.upsert_daily_phone_calls([(77, '2026-10-18', 112)])                       # 88 + 112
    cursor.execute("UPDATE daily_hours SET calls = 150 WHERE operator_id = 77 AND day = '2026-10-18'")

    # СВ поправил число руками: тот же срез телефона правку не трогает…
    db.upsert_daily_phone_calls([(77, '2026-10-18', 112)],
                                day_from=date(2026, 10, 18), day_to=date(2026, 10, 18))
    assert _calls(cursor, 77, '2026-10-18')[0] == 150
    # …а новый меняет только часть телефона: (150 − 112) + 115.
    db.upsert_daily_phone_calls([(77, '2026-10-18', 115)])
    assert _calls(cursor, 77, '2026-10-18') == (153, {'phone_calls': 115})
    # Правка ниже части телефона: основа в минус не уходит.
    cursor.execute("UPDATE daily_hours SET calls = 50 WHERE operator_id = 77 AND day = '2026-10-18'")
    db.upsert_daily_phone_calls([(77, '2026-10-18', 120)])
    assert _calls(cursor, 77, '2026-10-18') == (120, {'phone_calls': 120})


def test_zero_phone_calls_for_a_missing_row_create_nothing(cursor):
    aggregated = []
    db = _database_double(cursor, aggregated)

    assert db.upsert_daily_phone_calls([(613, '2026-10-20', 0), (77, '2026-10-18', 0)]) == _NOTHING
    assert _calls(cursor, 613, '2026-10-20') is None
    assert _calls(cursor, 77, '2026-10-18') == (88, {})
    assert aggregated == []


# ── Звонки отдела продаж с его АТС — из «Касаний» (15.12.2026) ─────────────────────────────────
# Третья часть того же числа: extra_metrics.pbx_calls. Каждая сторона меняет только свою часть,
# синк Oktell прибавляет обе чужие.


def test_pbx_calls_are_a_third_part_next_to_oktell_and_phone(cursor):
    aggregated = []
    db = _database_double(cursor, aggregated)
    db.upsert_daily_phone_calls([(77, '2026-10-18', 12)])                         # 88 + 12

    result = db.upsert_daily_pbx_calls([(77, '2026-10-18', 40), (518, '2026-10-18', 7)])
    assert result == {'saved_days': 2, 'changed_days': 2, 'aggregated_months': 2, 'aggregate_errors': 0}
    assert _calls(cursor, 77, '2026-10-18') == (140, {'phone_calls': 12, 'pbx_calls': 40})
    # Новая строка — с группой на дату, как у телефона.
    assert _row(cursor, 518, '2026-10-18') == (0.0, 0.0, 7, 0, 8, {'pbx_calls': 7}, False)

    # Синк Oktell приносит свои числа и не стирает ни телефон, ни АТС: 90 + 12 + 40.
    db.upsert_daily_calls([(77, '2026-10-18', 90)])
    assert _calls(cursor, 77, '2026-10-18') == (142, {'phone_calls': 12, 'pbx_calls': 40})
    # Повтор Oktell: сравнение с суммой всех частей — ничего не изменилось.
    del aggregated[:]
    assert db.upsert_daily_calls([(77, '2026-10-18', 90)])['changed_days'] == 0
    assert aggregated == []
    # Телефон меняет только свою часть, АТС — свою.
    db.upsert_daily_phone_calls([(77, '2026-10-18', 20)])
    assert _calls(cursor, 77, '2026-10-18') == (150, {'phone_calls': 20, 'pbx_calls': 40})
    db.upsert_daily_pbx_calls([(77, '2026-10-18', 45)])
    assert _calls(cursor, 77, '2026-10-18') == (155, {'phone_calls': 20, 'pbx_calls': 45})
    # Тот же срез АТС — день не тронут, месяц не пересчитан.
    del aggregated[:]
    assert db.upsert_daily_pbx_calls([(77, '2026-10-18', 45)]) == _NOTHING
    assert aggregated == []


def test_pbx_period_zeroes_only_its_own_part(cursor):
    db = _database_double(cursor, [])
    db.upsert_daily_phone_calls([(77, '2026-10-18', 12)])
    db.upsert_daily_pbx_calls([(77, '2026-10-18', 40), (613, '2026-10-17', 9), (47, '2026-09-30', 5)])

    # Период 17–18.10: у 77 звонков АТС больше нет (номер стал чужим), у 613 — те же; 30.09 вне
    # периода. Часть телефона у 77 остаётся.
    db.upsert_daily_pbx_calls([(613, '2026-10-17', 9)], day_from=date(2026, 10, 17), day_to=date(2026, 10, 18))
    assert _calls(cursor, 77, '2026-10-18') == (100, {'phone_calls': 12, 'pbx_calls': 0})
    assert _calls(cursor, 613, '2026-10-17') == (129, {'pbx_calls': 9})
    assert _calls(cursor, 47, '2026-09-30') == (15, {'pbx_calls': 5})
    # И наоборот: период телефона не трогает часть АТС.
    db.upsert_daily_phone_calls([], day_from=date(2026, 10, 17), day_to=date(2026, 10, 18))
    assert _calls(cursor, 77, '2026-10-18') == (88, {'phone_calls': 0, 'pbx_calls': 0})
    assert _calls(cursor, 613, '2026-10-17') == (129, {'pbx_calls': 9})


def test_unknown_calls_part_is_refused(cursor):
    db = _database_double(cursor, [])
    with pytest.raises(ValueError):
        db._upsert_daily_calls_part("phone_calls')::int; --", [(77, '2026-10-18', 1)], None, None, 'x')


# ── Чаты верификаторов ОП из Syntony (15.12.2026) ─────────────────────────────────────────────
# extra_metrics.chats дня; rows полны только для пар (сотрудник, сутки) из scope.


def _chats(cur, operator_id, day):
    cur.execute('SELECT calls, group_id, extra_metrics FROM daily_hours WHERE operator_id = %s AND day = %s',
                (operator_id, day))
    return cur.fetchone()


def test_syntony_chats_are_written_and_repeat_changes_nothing(cursor):
    db = _database_double(cursor, [])
    scope = [(613, '2026-10-17'), (613, '2026-10-18'), (518, '2026-10-18')]

    result = db.upsert_daily_syntony_chats(
        [(613, '2026-10-17', 14), (613, date(2026, 10, 18), 9), (518, '2026-10-18', 3),
         (77, '2026-10-18', 50)],                       # 77 не в scope — не пишется
        scope)
    assert result == {'written': 3, 'removed': 0}
    # Звонки, группа и чужие ключи дня — как были.
    assert _chats(cursor, 613, '2026-10-17') == (120, 8, {'chats': 14})
    assert _chats(cursor, 613, '2026-10-18') == (0, 8, {'note': 1, 'chats': 9})
    # Строки не было — заведена с группой на дату.
    assert _chats(cursor, 518, '2026-10-18') == (0, 8, {'chats': 3})
    assert _chats(cursor, 77, '2026-10-18') == (88, None, {})
    assert type(db).group_lookups == 1

    assert db.upsert_daily_syntony_chats(
        [(613, '2026-10-17', 14), (613, '2026-10-18', 9), (518, '2026-10-18', 3)], scope) == {
        'written': 0, 'removed': 0}


def test_syntony_chats_vanish_only_inside_scope(cursor):
    db = _database_double(cursor, [])
    db.upsert_daily_syntony_chats(
        [(613, '2026-10-17', 14), (613, '2026-10-18', 9), (47, '2026-09-30', 4)],
        [(613, '2026-10-17'), (613, '2026-10-18'), (47, '2026-09-30')])

    # Новый прогон за 18.10: у 613 чатов больше нет (ответы сопоставились другому человеку).
    # 17.10 и 30.09 вне scope — записанное остаётся (сутки старше хранения Syntony).
    result = db.upsert_daily_syntony_chats([], [(613, '2026-10-18')])
    assert result == {'written': 0, 'removed': 1}
    assert _chats(cursor, 613, '2026-10-18') == (0, 8, {'note': 1})
    assert _chats(cursor, 613, '2026-10-17') == (120, 8, {'chats': 14})
    assert _chats(cursor, 47, '2026-09-30') == (10, 5, {'chats': 4})
    # Пустой scope ничего не трогает, ноль на сутки без строки строку не заводит.
    assert db.upsert_daily_syntony_chats([(613, '2026-10-17', 1)], []) == {'written': 0, 'removed': 0}
    assert db.upsert_daily_syntony_chats([(613, '2026-10-20', 0)], [(613, '2026-10-20')]) == {
        'written': 0, 'removed': 0}
    assert _chats(cursor, 613, '2026-10-20') is None


def test_syntony_chats_inside_the_span_but_outside_scope_stay(cursor):
    db = _database_double(cursor, [])
    db.upsert_daily_syntony_chats([(613, '2026-10-18', 9)], [(613, '2026-10-18')])

    # Тот же человек, сутки до и после: 18.10 в scope не входит (в тот день он не верификатор) —
    # его чаты не снимаются, хотя сутки лежат между запрошенными.
    result = db.upsert_daily_syntony_chats([(613, '2026-10-17', 2), (613, '2026-10-19', 3)],
                                           [(613, '2026-10-17'), (613, '2026-10-19')])
    assert result == {'written': 2, 'removed': 0}
    assert _chats(cursor, 613, '2026-10-18') == (0, 8, {'note': 1, 'chats': 9})


def _record(db, started_at, date_from, date_to, status, triggered_by='scheduler'):
    db.record_oktell_calls_sync_run(
        started_at=started_at, finished_at=started_at, date_from=date_from, date_to=date_to,
        triggered_by=triggered_by, status=status, updated_days=0,
        error=None if status == 'success' else 'Connection refused')


def test_without_history_no_day_is_unfinished(cursor):
    # До первой записи истории прогоны не писались: такие дни ночью не трогаем.
    db = _database_double(cursor, [])
    assert db.get_oktell_calls_unfinished_days(date(2026, 10, 10), date(2026, 10, 19)) == []


def test_unfinished_days_follow_the_18_october_outage(cursor):
    db = _database_double(cursor, [])
    # История начинается 15.10: только внутридневной прогон, ночного за 15.10 нет.
    _record(db, datetime(2026, 10, 15, 11, 20), date(2026, 10, 15), date(2026, 10, 15), 'success')
    # 16.10 и 17.10 добраны ночными прогонами после окончания дня.
    _record(db, datetime(2026, 10, 17, 5, 25), date(2026, 10, 16), date(2026, 10, 16), 'success')
    _record(db, datetime(2026, 10, 18, 5, 25), date(2026, 10, 17), date(2026, 10, 17), 'success')
    # 18.10: удачный срез 14:20 — ещё до конца дня; ночной прогон 19.10 упал.
    _record(db, datetime(2026, 10, 18, 14, 20), date(2026, 10, 18), date(2026, 10, 18), 'success')
    _record(db, datetime(2026, 10, 18, 17, 20), date(2026, 10, 18), date(2026, 10, 18), 'failed')
    _record(db, datetime(2026, 10, 19, 5, 25), date(2026, 10, 18), date(2026, 10, 18), 'failed')

    unfinished = db.get_oktell_calls_unfinished_days(date(2026, 10, 10), date(2026, 10, 19))
    # До 15.10 истории нет — не в счёт; 19.10 ещё никто не забирал после его окончания.
    assert unfinished == [date(2026, 10, 15), date(2026, 10, 18), date(2026, 10, 19)]

    # Ручной синк за 18.10 после окончания дня добирает его.
    _record(db, datetime(2026, 10, 20, 10, 0), date(2026, 10, 18), date(2026, 10, 18), 'success', 'manual')
    assert db.get_oktell_calls_unfinished_days(date(2026, 10, 16), date(2026, 10, 18)) == []


def test_run_record_keeps_short_fields(cursor):
    db = _database_double(cursor, [])
    db.record_oktell_calls_sync_run(
        started_at=datetime(2026, 10, 19, 5, 25), finished_at=datetime(2026, 10, 19, 5, 25, 1),
        date_from=date(2026, 10, 18), date_to=date(2026, 10, 18), triggered_by='scheduler',
        status='failed', updated_days=0, error='x' * 5000)
    cursor.execute('SELECT triggered_by, status, updated_days, LENGTH(error) FROM oktell_calls_sync_runs')
    assert cursor.fetchone() == ('scheduler', 'failed', 0, 1000)
