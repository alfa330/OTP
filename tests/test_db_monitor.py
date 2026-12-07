# -*- coding: utf-8 -*-
"""Раздел «База данных» (db_monitor/): приросты запросов с обнулениями, окна, ответы ручек — без базы.

Настоящий Postgres с pg_stat_statements — tests/test_db_monitor_postgres.py. Тексты запросов и имена таблиц
выдуманы, числа — в масштабе прода (замер 07.12.2026: ~150 вызовов в секунду, ~1050 разных запросов за 10 минут).
"""
import contextlib
import os
from datetime import datetime, timedelta, timezone

import pytest
from flask import Flask

from common import pg_session
from db_monitor import collect, rates, report, routes, sampler, schema, store
from tests import source_cache

UTC = timezone.utc
T0 = datetime(2026, 12, 7, 8, 0, 0, tzinfo=UTC)          # 13:00 по Алматы
KEY_A = (16384, 111, True)
KEY_B = (16384, 222, True)
KEY_C = (16384, 333, False)


def stat(calls, exec_ms=0.0, rows=0, read=0, hit=0, temp=0, since=None):
    return (calls, float(exec_ms), rows, read, hit, temp, since)


# ── приросты записей pg_stat_statements ──────────────────────────────────────────────────────────────────

def test_delta_is_difference_of_the_same_entry():
    since = T0 - timedelta(hours=2)
    prev = {KEY_A: stat(100, 500.0, 1000, 10, 900, 0, since)}
    cur = {KEY_A: stat(130, 650.5, 1300, 12, 1180, 3, since)}
    assert rates.statement_deltas(prev, cur, T0) == {KEY_A: (30, 150.5, 300, 2, 280, 3)}


def test_entry_created_after_previous_snapshot_counts_whole():
    """Запись, которой не было (или её пересоздали после сброса всей статистики), — всё её содержимое и есть
    прирост: её stats_since позже прошлого снимка."""
    cur = {KEY_A: stat(7, 70.0, 7, since=T0 + timedelta(seconds=20))}
    assert rates.statement_deltas({}, cur, T0) == {KEY_A: (7, 70.0, 7, 0, 0, 0)}
    prev = {KEY_A: stat(5000, 9000.0, since=T0 - timedelta(hours=3))}
    assert rates.statement_deltas(prev, cur, T0) == {KEY_A: (7, 70.0, 7, 0, 0, 0)}, 'сброс всей статистики'


def test_reset_of_one_entry_counts_from_zero_not_negative():
    prev = {KEY_A: stat(5000, 9000.0, since=T0 - timedelta(hours=3))}
    same_since = {KEY_A: stat(40, 80.0, since=T0 - timedelta(hours=3))}
    assert rates.statement_deltas(prev, same_since, T0) == {KEY_A: (40, 80.0, 0, 0, 0, 0)}
    moved = {KEY_A: stat(40, 80.0, since=T0 - timedelta(minutes=30))}
    assert rates.statement_deltas(prev, moved, T0) == {KEY_A: (40, 80.0, 0, 0, 0, 0)}


def test_entry_without_baseline_is_skipped_not_counted_whole():
    """Первый снимок после старта сборщика: записи жили давно — их накопленное за часы не прирост минуты."""
    cur = {KEY_A: stat(9000, 50000.0, since=T0 - timedelta(hours=4))}
    assert rates.statement_deltas({}, cur, T0) == {}


def test_entries_without_calls_are_dropped():
    since = T0 - timedelta(hours=1)
    prev = {KEY_A: stat(10, 1.0, since=since), KEY_B: stat(3, 1.0, since=since)}
    cur = {KEY_A: stat(10, 1.0, since=since), KEY_B: stat(4, 2.0, since=since)}
    assert rates.statement_deltas(prev, cur, T0) == {KEY_B: (1, 1.0, 0, 0, 0, 0)}


def test_without_stats_since_reset_is_taken_from_statements_info():
    """Postgres до 17: stats_since нет — обнуление узнаётся по pg_stat_statements_info.stats_reset."""
    prev = {KEY_A: stat(100, 10.0), KEY_B: stat(50, 5.0)}
    cur = {KEY_A: stat(120, 12.0), KEY_B: stat(60, 6.0)}
    assert rates.statement_deltas(prev, cur, T0) == {KEY_A: (20, 2.0, 0, 0, 0, 0), KEY_B: (10, 1.0, 0, 0, 0, 0)}
    after_reset = {KEY_A: stat(3, 0.5), KEY_C: stat(2, 0.25)}
    assert rates.statement_deltas(prev, after_reset, T0, reset_changed=True) == {
        KEY_A: (3, 0.5, 0, 0, 0, 0), KEY_C: (2, 0.25, 0, 0, 0, 0)}
    assert rates.statement_deltas(prev, {KEY_C: stat(2, 0.25)}, T0) == {}, 'новая запись без сброса — без базы'


def test_minute_with_full_reset_is_measured_from_the_reset():
    prev_reset = T0 - timedelta(hours=4)
    reset = T0 + timedelta(seconds=40)
    assert rates.covered_seconds(T0, T0 + timedelta(seconds=60), prev_reset, reset) == 20.0
    assert rates.covered_seconds(T0, T0 + timedelta(seconds=60), prev_reset, prev_reset) == 60.0
    assert rates.covered_seconds(T0, T0 + timedelta(seconds=60), None, None) == 60.0
    assert rates.covered_seconds(T0, T0 + timedelta(seconds=60), prev_reset, T0 + timedelta(seconds=60)) == 1.0
    assert rates.covered_seconds(T0, T0 + timedelta(seconds=0.4), prev_reset, T0 + timedelta(seconds=0.3)) == 0.4
    assert rates.covered_seconds(T0, T0 + timedelta(seconds=60), prev_reset, T0 - timedelta(seconds=5)) == 60.0,         'сброс до прошлого снимка — уже учтён прошлым интервалом'


def test_totals_sum_every_entry():
    assert rates.totals({KEY_A: (3, 1.5, 3, 0, 9, 0), KEY_B: (7, 2.5, 70, 1, 1, 2)}) == (10, 4.0, 73, 1, 10, 2)
    assert rates.totals({}) == (0, 0, 0, 0, 0, 0)


# ── окна и верх ──────────────────────────────────────────────────────────────────────────────────────────

def test_interval_belongs_to_window_of_its_middle():
    tick = datetime(2026, 12, 7, 8, 10, 0, 300000, tzinfo=UTC)
    assert rates.interval_window(tick - timedelta(minutes=1), tick) == datetime(2026, 12, 7, 8, 0, tzinfo=UTC)
    later = tick + timedelta(minutes=1)
    assert rates.interval_window(tick, later) == datetime(2026, 12, 7, 8, 10, tzinfo=UTC)
    assert rates.window_start(datetime(2026, 12, 7, 8, 59, 59, tzinfo=UTC)) == datetime(2026, 12, 7, 8, 50, tzinfo=UTC)


def test_window_accumulates_minutes():
    window = rates.Window(T0)
    assert not window
    window.add({KEY_A: (2, 1.0, 2, 0, 4, 0)}, 60.0)
    window.add({KEY_A: (3, 2.0, 3, 1, 5, 0), KEY_B: (1, 9.0, 0, 0, 0, 0)}, 60.0)
    assert window and window.seconds == 120.0
    assert window.items == {KEY_A: [5, 3.0, 5, 1, 9, 0], KEY_B: [1, 9.0, 0, 0, 0, 0]}


def test_split_keeps_top_by_time_and_by_calls_and_sums_the_rest():
    items = {
        (1, 1, True): [1, 900.0, 1, 0, 0, 0],      # тяжёлый редкий
        (1, 2, True): [5000, 50.0, 5000, 0, 0, 0],  # частый лёгкий
        (1, 3, True): [10, 30.0, 10, 0, 0, 0],
        (1, 4, True): [20, 20.0, 20, 0, 0, 0],
        (1, 5, True): [30, 10.0, 30, 0, 0, 0],
    }
    kept, rest = rates.split_top(items, by_time=1, by_calls=1)
    assert [key for key, _ in kept] == [(1, 1, True), (1, 2, True)]
    assert rest == (60, 60.0, 60, 0, 0, 0)
    assert sum(v[0] for _, v in kept) + rest[0] == sum(v[0] for v in items.values())
    everything, nothing = rates.split_top(items, by_time=10, by_calls=0)
    assert len(everything) == 5 and nothing == (0, 0, 0, 0, 0, 0)


# ── текст запроса ────────────────────────────────────────────────────────────────────────────────────────

def test_tables_are_read_from_from_join_update_into():
    text = """
        -- выборка для табло
        SELECT u.id FROM users u
        JOIN public.departments d ON d.id = u.department_id
        LEFT JOIN LATERAL (SELECT 1 FROM "work_hours" w WHERE w.user_id = u.id) x ON TRUE
        WHERE u.id IN (SELECT user_id FROM unnest($1::int[]) AS t(user_id))
    """
    assert rates.tables_in_query(text) == ['users', 'departments', 'work_hours']
    assert rates.tables_in_query('UPDATE ONLY shifts SET a = $1') == ['shifts']
    assert rates.tables_in_query('INSERT INTO db_monitor_samples (a) VALUES ($1)') == ['db_monitor_samples']
    assert rates.tables_in_query('SELECT * FROM pg_catalog.pg_class JOIN pg_namespace n ON TRUE') == []
    assert rates.tables_in_query('SELECT 1 FROM a JOIN b ON TRUE JOIN c ON TRUE JOIN d ON TRUE') == ['a', 'b', 'c']
    assert rates.tables_in_query(None) == [] and rates.tables_in_query('') == []
    assert rates.tables_in_query('/* FROM secret */ SELECT now()') == []
    cte = '''WITH variants AS (SELECT DISTINCT translate(v, $1, $2) AS txt FROM unnest(ARRAY[$3]::text[]) AS v),
             q AS (SELECT v.txt FROM variants v), RECURSIVE_LIKE AS MATERIALIZED (SELECT 1)
             SELECT c.id FROM wiki_ai_chunks c JOIN q ON TRUE JOIN recursive_like ON TRUE'''
    assert rates.tables_in_query(cte) == ['wiki_ai_chunks'], 'имена CTE — не таблицы'
    recursive = 'WITH RECURSIVE t(n) AS (SELECT 1 UNION SELECT n + 1 FROM t) SELECT * FROM t JOIN users u ON TRUE'
    assert rates.tables_in_query(recursive) == ['users']


def test_preview_is_one_line_without_comments():
    text = 'SELECT a,\n       b   -- зачем\nFROM   t /* блок\n комментария */ WHERE x = $1'
    assert rates.preview(text) == 'SELECT a, b FROM t WHERE x = $1'
    long_text = 'SELECT ' + ', '.join('col%d' % i for i in range(200)) + ' FROM t'
    short = rates.preview(long_text, limit=50)
    assert len(short) <= 50 and short.endswith('…') and not short[:-1].endswith(' ')


def test_unknown_period_falls_back_to_default_not_error():
    assert rates.period_of('7d') == '7d'
    assert rates.period_of('2y') == rates.DEFAULT_PERIOD
    assert rates.period_of('30d', rates.QUERY_PERIODS) == rates.DEFAULT_PERIOD
    assert rates.period_of(None) == rates.DEFAULT_PERIOD


# ── ответы ───────────────────────────────────────────────────────────────────────────────────────────────

def test_grid_matches_database_date_bin_origin_at_almaty_midnight():
    start = datetime(2026, 12, 7, 7, 23, tzinfo=UTC)        # 12:23 по Алматы
    end = start + timedelta(hours=8)
    points = report.grid(start, end, 4 * 3600)
    assert points[0] == datetime(2026, 12, 7, 7, 0, tzinfo=UTC), 'шаг 4 часа — от 12:00 по Алматы'
    assert [(p.astimezone(report.ALMATY).hour) for p in points] == [12, 16, 20]
    minutes = report.grid(start, start + timedelta(minutes=3), 60)
    assert minutes[0] == start and len(minutes) == 4


def _series_row(bucket, **values):
    row = {name: None for name in store.SERIES_COLUMNS}
    row['bucket'] = bucket
    row.update(values)
    return row


def test_series_point_rates_are_per_second_of_data_and_gaps_are_null():
    start = T0
    end = T0 + timedelta(minutes=14, seconds=59)
    rows = [
        _series_row(T0, secs=300.0, xacts=3000, rollbacks=30, blks_read=100, blks_hit=9900, tup_read=600000,
                    tup_written=1500, q_secs=240.0, q_calls=36000, q_exec_ms=7200.0, q_peak=180.0,
                    conn_app=48.5, conn_app_max=52, conn_active=2.4, conn_active_max=6, deadlocks=0, temp_bytes=0,
                    db_size_bytes=5_500_000_000),
        _series_row(T0 + timedelta(minutes=10), secs=150.0, xacts=1500, blks_read=0, blks_hit=0, q_secs=None,
                    q_calls=None, q_exec_ms=None),
    ]
    series = report.build_series(rows, start, end, 300, block_size=8192)
    assert [p['t'] for p in series] == [report.ms(T0 + timedelta(minutes=m)) for m in (0, 5, 10)]
    first = series[0]
    assert first['qps'] == 150.0, '36000 вызовов за 240 с данных, а не за 300 с шага'
    assert first['avg_ms'] == 0.2 and first['qps_peak'] == 180.0
    assert first['tps'] == 10.0 and first['rollback_share'] == 0.01
    assert first['cache_hit'] == 0.99 and first['read_bps'] == round(100 * 8192 / 300.0, 1)
    assert first['rows_read_s'] == 2000.0 and first['rows_written_s'] == 5.0
    assert first['conn_app_max'] == 52 and first['db_size_bytes'] == 5_500_000_000
    assert series[1]['qps'] is None and series[1]['tps'] is None, 'шаг без снимков — разрыв, не ноль'
    assert series[2]['tps'] == 10.0 and series[2]['qps'] is None and series[2]['cache_hit'] is None


def test_totals_come_from_the_same_rows_as_the_chart():
    rows = [
        _series_row(T0, secs=600.0, xacts=6000, rollbacks=6, blks_read=10, blks_hit=990, q_secs=600.0,
                    q_calls=60000, q_exec_ms=30000.0, q_peak=150.0, deadlocks=1, temp_bytes=1024, tup_written=10,
                    longest_query_s=3.5, conn_app_max=40, conn_waiting_max=0),
        _series_row(T0 + timedelta(minutes=10), secs=600.0, xacts=12000, rollbacks=0, blks_read=0, blks_hit=1000,
                    q_secs=600.0, q_calls=120000, q_exec_ms=30000.0, q_peak=400.0, deadlocks=0, temp_bytes=0,
                    tup_written=5, longest_query_s=1.0, conn_app_max=61, conn_waiting_max=2),
    ]
    totals = report.build_totals(rows)
    assert totals['queries'] == 180000 and totals['qps_avg'] == 150.0 and totals['qps_peak'] == 400.0
    assert totals['avg_ms'] == round(60000.0 / 180000, 3) and totals['exec_seconds'] == 60.0
    assert totals['transactions'] == 18000 and totals['tps_avg'] == 15.0 and totals['rollbacks'] == 6
    assert totals['deadlocks'] == 1 and totals['temp_bytes'] == 1024 and totals['rows_written'] == 15
    assert totals['cache_hit'] == round(1990 / 2000, 5)
    assert totals['longest_query_s'] == 3.5 and totals['conn_app_max'] == 61 and totals['conn_waiting_max'] == 2
    empty = report.build_totals([])
    assert empty['queries'] is None and empty['qps_avg'] is None and empty['cache_hit'] is None


def _sample(at, *, xacts=0, reset=None, q_seconds=60.0, q_calls=9000, q_exec_ms=4500.0, **extra):
    row = {'sampled_at': at, 'stats_reset': reset, 'xact_commit': xacts, 'xact_rollback': 0,
           'q_seconds': q_seconds, 'q_calls': q_calls, 'q_exec_ms': q_exec_ms, 'conn_total': 60, 'conn_app': 49,
           'conn_active': 3, 'conn_idle': 44, 'conn_idle_tx': 2, 'conn_waiting': 0, 'longest_query_s': 0.8,
           'longest_xact_s': 1.2}
    row.update(extra)
    return row


def test_now_is_the_last_minute_and_stale_when_collector_is_silent():
    last = _sample(T0, xacts=10_000_600)
    prev = _sample(T0 - timedelta(seconds=60), xacts=10_000_000)
    now = report.build_now([last, prev], T0 + timedelta(seconds=20))
    assert now['qps'] == 150.0 and now['avg_ms'] == 0.5 and now['tps'] == 10.0
    assert now['conn_app'] == 49 and now['stale'] is False and now['at'] == report.ms(T0)
    assert report.build_now([last, prev], T0 + timedelta(minutes=4))['stale'] is True
    reset = report.build_now([_sample(T0, xacts=5, reset=T0), prev], T0)
    assert reset['tps'] is None, 'счётчики базы обнулились — скорости за эту минуту нет'
    gap = report.build_now([_sample(T0, q_seconds=900.0), prev], T0)
    assert gap['qps'] is None, 'после паузы сборщика скорость не размазывается'
    assert report.build_now([], T0) == {'at': None, 'stale': True}


def test_queries_other_is_everything_outside_the_list():
    totals = {'calls': 1000, 'exec_ms': 10000.0, 'row_count': 5000, 'shared_read': 2, 'windows': 6,
              'first_window': T0, 'last_window': T0 + timedelta(minutes=50)}
    rows = [{'ref': 7, 'calls': 100, 'exec_ms': 6000.0, 'row_count': 100, 'shared_read': 1, 'shared_hit': 99,
             'temp_written': 0, 'last_window': T0, 'role': 'otp', 'toplevel': True,
             'query': 'SELECT * FROM operator_status_events WHERE user_id = $1'}]
    items, other, summary = report.build_queries(rows, totals, 8192)
    assert items[0]['share_time'] == 0.6 and items[0]['share_calls'] == 0.1 and items[0]['mean_ms'] == 60.0
    assert items[0]['tables'] == ['operator_status_events'] and items[0]['hit_ratio'] == 0.99
    assert other == {'calls': 900, 'exec_ms': 4000.0, 'share_time': 0.4, 'share_calls': 0.9}
    assert summary['windows'] == 6 and summary['read_bytes'] == 2 * 8192
    _, no_other, _ = report.build_queries(rows, totals, 8192, with_other=False)
    assert no_other is None, 'при поиске «прочие» не считаются — список отфильтрован'


@pytest.mark.parametrize('name, expected', [
    ('icore-api-x2kqz - 10.21.0.18:24487', {'app': 'api', 'pod': 'x2kqz', 'host': '10.21.0.18'}),
    ('icore-worker-7fk2p', {'app': 'worker', 'pod': '7fk2p', 'host': None}),
    ('unknown - 10.21.0.9:5805', {'app': None, 'pod': None, 'host': '10.21.0.9'}),
    ('', {'app': None, 'pod': None, 'host': None}),
    ('codex-ro-dbstats-probe - 10.19.0.10:6049', {'app': 'other', 'pod': None, 'host': '10.19.0.10'}),
])
def test_connection_holder_is_read_from_application_name(name, expected):
    who = report.app_of(name)
    assert {key: who[key] for key in expected} == expected


def test_live_counts_holders_and_busy_sessions():
    sessions = [
        {'pid': 10, 'role': 'otp', 'application': 'icore-api-aaaaa - 10.21.0.18:1', 'state': 'idle',
         'wait_type': 'Client', 'wait_event': 'ClientRead', 'query_s': 30.0, 'xact_s': None, 'blocked_by': [],
         'query': 'COMMIT'},
        {'pid': 11, 'role': 'otp', 'application': 'icore-api-aaaaa - 10.21.0.18:2', 'state': 'active',
         'wait_type': 'Lock', 'wait_event': 'transactionid', 'query_s': 4.0, 'xact_s': 4.0, 'blocked_by': [12],
         'query': 'UPDATE users SET name = $1 WHERE id = 5'},
        {'pid': 12, 'role': 'otp', 'application': 'icore-worker-bbbbb - 10.21.0.9:3',
         'state': 'idle in transaction', 'wait_type': 'Client', 'wait_event': 'ClientRead', 'query_s': 9.0,
         'xact_s': 12.0, 'blocked_by': [], 'query': 'UPDATE users SET name = $1 WHERE id = 5'},
        {'pid': 13, 'role': 'otp', 'application': 'unknown - 10.21.0.9:4', 'state': 'active', 'wait_type': None,
         'wait_event': None, 'query_s': 0.5, 'xact_s': 0.5, 'blocked_by': [], 'query': 'SELECT 1'},
        {'pid': 20, 'role': 'monitor', 'application': None, 'state': None, 'backend_type': None},
        {'pid': 21, 'role': None, 'application': None, 'state': None, 'backend_type': 'autovacuum worker'},
    ]
    live = report.build_live(sessions, 'otp', T0)
    assert live['counts'] == {'total': 6, 'app': 4, 'active': 2, 'idle': 1, 'idle_tx': 1, 'waiting': 1,
                              'other_roles': 2}
    assert [(h['app'], h['pod'], h['host'], h['total']) for h in live['holders']] == [
        ('api', 'aaaaa', None, 2), ('worker', 'bbbbb', None, 1), (None, None, '10.21.0.9', 1)]
    assert [s['pid'] for s in live['sessions']] == [12, 11, 13], 'простаивающая транзакция — по её длительности'
    holder = next(s for s in live['sessions'] if s['pid'] == 12)
    assert holder['blocking'] == 1 and holder['app'] == 'worker'
    assert next(s for s in live['sessions'] if s['pid'] == 11)['wait'] == 'Lock · transactionid'
    assert {o['role'] for o in live['others']} == {'monitor', 'autovacuum worker'}
    odd = report.build_live([{'pid': 30, 'role': 'otp', 'application': '', 'state': 'idle in transaction',
                              'xact_s': None, 'query_s': None, 'blocked_by': []}], 'otp', T0)
    assert odd['sessions'][0]['pid'] == 30, 'сеанс без времени начала не роняет сортировку'


def test_tables_sorted_by_size_with_dead_and_seq_shares():
    rows = [
        {'schema': 'public', 'name': 'small', 'total_bytes': 10, 'heap_bytes': 8, 'index_bytes': 2,
         'live_rows': 0, 'dead_rows': 0, 'seq_scans': 0, 'index_scans': 0},
        {'schema': 'public', 'name': 'big', 'total_bytes': 1000, 'heap_bytes': 600, 'index_bytes': 400,
         'live_rows': 900, 'dead_rows': 100, 'seq_scans': 25, 'index_scans': 75, 'inserted': 5, 'updated': 3,
         'deleted': 1, 'vacuumed_at': T0},
        {'schema': 'audit', 'name': 'log', 'total_bytes': 50, 'heap_bytes': 50, 'index_bytes': 0,
         'live_rows': 1, 'dead_rows': 0, 'seq_scans': 3, 'index_scans': 0},
    ]
    items, totals = report.build_tables(rows)
    assert [item['name'] for item in items] == ['big', 'audit.log', 'small']
    assert items[0]['dead_share'] == 0.1 and items[0]['seq_share'] == 0.25 and items[0]['written_rows'] == 9
    assert items[0]['vacuumed_at'] == report.ms(T0)
    assert items[2]['dead_share'] is None and items[2]['seq_share'] is None
    assert totals == {'count': 3, 'total_bytes': 1060, 'index_bytes': 402, 'live_rows': 901, 'dead_rows': 100}


# ── сборщик ──────────────────────────────────────────────────────────────────────────────────────────────

class FakeCursor:
    def __init__(self, log):
        self.log = log

    def execute(self, statement, params=None):
        self.log.append(str(statement))


class FakeDb:
    def __init__(self):
        self.log = []
        self.commits = 0
        self.fail_next = False

    @contextlib.contextmanager
    def _get_cursor(self):
        cursor = FakeCursor(self.log)
        yield cursor
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError('связь с базой оборвалась')
        self.commits += 1


@pytest.fixture
def fake_sampler(monkeypatch):
    db = FakeDb()
    state = {'samples': [], 'windows': [], 'snapshots': [], 'texts_asked': [], 'clock': 1000.0,
             'source': collect.Source('public', True), 'known': {}, 'added': {}}

    monkeypatch.setattr(schema, 'ensure_schema', lambda db: True)
    monkeypatch.setattr(collect, 'database_counters', lambda cursor: {
        'stats_reset': None, 'xact_commit': 1, 'xact_rollback': 0, 'blks_read': 0, 'blks_hit': 0,
        'tup_returned': 0, 'tup_fetched': 0, 'tup_inserted': 0, 'tup_updated': 0, 'tup_deleted': 0,
        'temp_files': 0, 'temp_bytes': 0, 'deadlocks': 0, 'blk_read_ms': 0.0, 'conn_total': 50,
        'at': state['snapshots'][0][0] if state['snapshots'] else T0})
    monkeypatch.setattr(collect, 'activity', lambda cursor: {'conn_app': 40})
    monkeypatch.setattr(collect, 'database_size', lambda cursor: 123)
    monkeypatch.setattr(collect, 'statements_source', lambda cursor: state['source'])
    monkeypatch.setattr(collect, 'statements_snapshot', lambda cursor, source: state['snapshots'].pop(0))

    def texts(cursor, source, keys):
        state['texts_asked'].append(sorted(keys))
        return {key: ('otp', 'SELECT %d FROM t' % key[1]) for key in keys}

    monkeypatch.setattr(collect, 'statement_texts', texts)
    monkeypatch.setattr(store, 'insert_sample', lambda cursor, sample: state['samples'].append(dict(sample)))
    monkeypatch.setattr(store, 'known_queries', lambda cursor, keys: {k: v for k, v in state['known'].items()
                                                                       if k in keys})

    def add_queries(cursor, entries):
        out = {}
        for key, value in entries.items():
            state['added'][key] = value
            out[key] = 1000 + key[1]
            state['known'][key] = (out[key], bool(value[1]))
        return out

    monkeypatch.setattr(store, 'add_queries', add_queries)
    monkeypatch.setattr(store, 'touch_queries', lambda cursor, refs: None)
    monkeypatch.setattr(store, 'insert_window', lambda cursor, bucket_at, rows, rest: state['windows'].append(
        (bucket_at, list(rows), rest)))
    monkeypatch.setattr(store, 'prune', lambda cursor, a, b: {'samples': 0, 'windows': 0, 'queries': 0})
    instance = sampler.Sampler(db, top_by_time=1, top_by_calls=1, monotonic=lambda: state['clock'])
    state['db'] = db
    state['sampler'] = instance
    return state


def _snap(at, entries, reset=None):
    return (at, reset, entries)


def test_first_tick_sets_baseline_second_counts_the_minute(fake_sampler):
    s = fake_sampler
    since = T0 - timedelta(hours=1)
    s['snapshots'] = [_snap(T0 + timedelta(seconds=1), {KEY_A: stat(100, 50.0, since=since)}),
                      _snap(T0 + timedelta(seconds=61), {KEY_A: stat(160, 80.0, 60, since=since),
                                                         KEY_B: stat(9, 9.0, since=T0 + timedelta(seconds=30))})]
    first = s['sampler'].tick()
    assert 'q_calls' not in first and first['sampled_at'] == T0 + timedelta(seconds=1)
    assert first['db_size_bytes'] == 123
    second = s['sampler'].tick()
    assert second['q_calls'] == 69 and second['q_exec_ms'] == 39.0 and second['q_seconds'] == 60.0
    assert 'db_size_bytes' not in second, 'размер — раз в 10 минут'
    assert s['sampler']._window.start == T0 and s['sampler']._window.items[KEY_B] == [9, 9.0, 0, 0, 0, 0]
    assert s['texts_asked'] == [[KEY_A, KEY_B]], 'тексты новых запросов — сразу, в минуту, когда их увидели'


def test_full_reset_between_ticks_counts_seconds_after_it(fake_sampler):
    s = fake_sampler
    old = T0 - timedelta(hours=3)
    reset = T0 + timedelta(seconds=45)
    s['snapshots'] = [_snap(T0, {KEY_A: stat(900, since=old)}, reset=old),
                      _snap(T0 + timedelta(seconds=60), {KEY_A: stat(30, 3.0, since=reset)}, reset=reset)]
    s['sampler'].tick()
    sample = s['sampler'].tick()
    assert sample['q_calls'] == 30 and sample['q_seconds'] == 15.0, '30 вызовов за 15 с после сброса, а не за минуту'


def test_failed_write_keeps_baseline_so_next_minute_counts_both(fake_sampler):
    s = fake_sampler
    since = T0 - timedelta(hours=1)
    s['snapshots'] = [_snap(T0, {KEY_A: stat(100, since=since)}),
                      _snap(T0 + timedelta(seconds=60), {KEY_A: stat(130, since=since)}),
                      _snap(T0 + timedelta(seconds=120), {KEY_A: stat(170, since=since)})]
    s['sampler'].tick()
    s['db'].fail_next = True
    assert s['sampler'].step() is None, 'сбой минуты не роняет поток'
    third = s['sampler'].tick()
    assert third['q_calls'] == 70 and third['q_seconds'] == 120.0
    assert s['sampler']._window.items[KEY_A][0] == 70, 'окно не получило первую попытку дважды'


def test_window_is_flushed_with_texts_only_for_new_queries(fake_sampler):
    s = fake_sampler
    since = T0 - timedelta(hours=1)
    s['known'] = {KEY_A: (501, True)}
    s['snapshots'] = [
        _snap(T0 + timedelta(minutes=8), {KEY_A: stat(0, since=since), KEY_B: stat(0, since=since),
                                          KEY_C: stat(0, since=since)}),
        _snap(T0 + timedelta(minutes=9), {KEY_A: stat(1, 500.0, since=since), KEY_B: stat(900, 90.0, since=since),
                                          KEY_C: stat(5, 5.0, since=since)}),
        _snap(T0 + timedelta(minutes=11), {KEY_A: stat(2, 600.0, since=since),
                                                       KEY_B: stat(950, 95.0, since=since),
                                                       KEY_C: stat(6, 6.0, since=since)}),
    ]
    for _ in range(3):
        s['sampler'].tick()
    assert len(s['windows']) == 1
    bucket_at, rows, rest = s['windows'][0]
    assert bucket_at == T0
    assert [ref for ref, _ in rows] == [501, 1222], 'верх по времени (A) и по вызовам (B), C — в «прочих»'
    assert rest == (5, 5.0, 0, 0, 0, 0)
    assert s['texts_asked'] == [[KEY_B, KEY_C]], 'текст спрашивается один раз — в минуту, когда запрос появился'
    assert s['added'] == {KEY_B: ('otp', 'SELECT 222 FROM t'), KEY_C: ('otp', 'SELECT 333 FROM t')}
    assert s['sampler']._window.start == T0 + timedelta(minutes=10)


def test_without_pg_stat_statements_sampling_goes_on_and_retries_hourly(fake_sampler):
    s = fake_sampler
    s['source'] = None
    sample = s['sampler'].tick()
    assert sample['sampled_at'] == T0 and 'q_calls' not in sample
    s['source'] = collect.Source('public', True)            # расширение включили
    s['snapshots'] = [_snap(T0 + timedelta(minutes=1), {})]
    s['clock'] += 60
    assert 'q_calls' not in s['sampler'].tick() and len(s['snapshots']) == 1, 'час не прошёл — не проверяем'
    s['clock'] += 3600
    assert s['sampler'].tick()['sampled_at'] == T0 + timedelta(minutes=1)
    assert s['snapshots'] == [], 'через час расширение найдено и снимок взят'


def test_step_logs_failures_at_most_every_15_minutes(fake_sampler, monkeypatch, caplog):
    s = fake_sampler

    def broken(cursor, sample):
        raise RuntimeError('диск переполнен')

    monkeypatch.setattr(store, 'insert_sample', broken)
    s['snapshots'] = [_snap(T0, {}) for _ in range(5)]
    for _ in range(3):
        assert s['sampler'].step() is None
    assert sum('снимок не записан' in r.getMessage() for r in caplog.records) == 1
    s['clock'] += sampler.ERROR_LOG_EVERY_SEC
    s['sampler'].step()
    assert sum('снимок не записан' in r.getMessage() for r in caplog.records) == 2


def test_sampler_can_be_switched_off(monkeypatch):
    monkeypatch.setenv('DB_MONITOR', '0')
    assert sampler.start(object()) is False
    monkeypatch.setenv('DB_MONITOR_TOP_TIME', '5')
    monkeypatch.setenv('DB_MONITOR_QUERY_DAYS', '999')
    built = sampler.build_sampler(object())
    assert built.top_by_time == 10 and built.keep_query_days == 90, 'значения окружения зажаты в пределы'


# ── ручки ────────────────────────────────────────────────────────────────────────────────────────────────

class RouteDb:
    @contextlib.contextmanager
    def _get_cursor(self):
        yield FakeCursor([])


@pytest.fixture
def api(monkeypatch):
    who = {'id': 2, 'role': 'super_admin'}
    monkeypatch.setattr(schema, 'ensure_schema', lambda db: True)
    monkeypatch.setattr(collect, 'limits', lambda cursor: {
        'role_limit': 200, 'database_limit': None, 'max_connections': 400, 'reserved': 3, 'block_size': 8192,
        'version': '17.11', 'started_at': T0 - timedelta(days=18), 'role': 'otp', 'database': 'otp'})
    monkeypatch.setattr(collect, 'statements_source', lambda cursor: collect.Source('public', True))
    monkeypatch.setattr(store, 'series', lambda cursor, start, end, step: [])
    monkeypatch.setattr(store, 'latest', lambda cursor: [])
    monkeypatch.setattr(store, 'last_size', lambda cursor: (5_500_000_000, 5_400_000_000))
    monkeypatch.setattr(store, 'first_sample_at', lambda cursor: None)
    monkeypatch.setattr(store, 'window_totals', lambda cursor, start: {
        'calls': 0, 'exec_ms': 0.0, 'row_count': 0, 'shared_read': 0, 'shared_hit': 0, 'temp_written': 0,
        'windows': 0, 'first_window': None, 'last_window': None})
    asked = []

    def top_queries(cursor, start, sort='time', search=None, limit=100):
        asked.append((sort, search, limit))
        return [], 0

    monkeypatch.setattr(store, 'top_queries', top_queries)
    monkeypatch.setattr(store, 'query_row', lambda cursor, ref: None)
    monkeypatch.setattr(collect, 'sessions', lambda cursor: [])
    monkeypatch.setattr(collect, 'tables', lambda cursor: [])
    app = Flask(__name__)
    app.register_blueprint(routes.build_db_monitor_blueprint(
        db=RouteDb(), require_api_key=lambda f: f, preflight=lambda: ('', 204),
        resolve_requester=lambda: (who['id'], (who['id'], 'Имя', 'login', who['role']), None),
        is_super_admin=lambda requester_id, requester: requester[3] == 'super_admin'))
    return {'client': app.test_client(), 'who': who, 'asked': asked}


ENDPOINTS = ['/api/admin/db-monitor/overview', '/api/admin/db-monitor/queries', '/api/admin/db-monitor/queries/5',
             '/api/admin/db-monitor/live', '/api/admin/db-monitor/tables']


@pytest.mark.parametrize('path', ENDPOINTS)
def test_section_is_for_super_admin_only(api, path):
    for role in ('admin', 'sv', 'operator'):
        api['who']['role'] = role
        assert api['client'].get(path).status_code == 403


@pytest.mark.parametrize('path', [p for p in ENDPOINTS if not p.endswith('/5')])
def test_answers_are_not_cached(api, path):
    response = api['client'].get(path)
    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'


def test_overview_without_samples_says_collector_is_silent(api):
    body = api['client'].get('/api/admin/db-monitor/overview?period=6h').get_json()
    assert body['period']['code'] == '6h' and body['period']['step'] == 300
    assert body['collector'] == {'first_sample_at': None, 'last_sample_at': None, 'stale': True, 'statements': True}
    assert body['now']['db_size_bytes'] == 5_500_000_000 and body['now']['db_size_day_ago'] == 5_400_000_000
    assert len(body['series']) in (72, 73) and all(p['qps'] is None for p in body['series'])
    assert body['limits']['role_limit'] == 200 and body['top'] == []


def test_queries_sort_is_whitelisted_and_search_trimmed(api):
    client = api['client']
    client.get('/api/admin/db-monitor/queries?sort=calls&q=%20users%20')
    client.get('/api/admin/db-monitor/queries?sort=drop table')
    client.get('/api/admin/db-monitor/queries?q=' + 'x' * 500)
    assert api['asked'][0] == ('calls', 'users', routes.QUERY_LIMIT)
    assert api['asked'][1][0] == 'time'
    assert len(api['asked'][2][1]) == 200
    body = client.get('/api/admin/db-monitor/queries?period=30d').get_json()
    assert body['period']['code'] == rates.DEFAULT_PERIOD, 'разрез по запросам — не длиннее недели'


def test_unknown_query_card_is_404(api):
    response = api['client'].get('/api/admin/db-monitor/queries/5')
    assert response.status_code == 404


def test_live_and_tables_do_not_need_own_tables(api, monkeypatch):
    monkeypatch.setattr(schema, 'ensure_schema', lambda db: False)
    assert api['client'].get('/api/admin/db-monitor/overview').status_code == 503
    assert api['client'].get('/api/admin/db-monitor/live').status_code == 200
    assert api['client'].get('/api/admin/db-monitor/tables').status_code == 200


# ── подпись соединений и проводка ────────────────────────────────────────────────────────────────────────

def test_process_signs_its_connections_with_role_and_pod():
    assert pg_session.process_application_name('api', 'portal-7d9c8b6f5d-x2kqz') == 'icore-api-x2kqz'
    assert pg_session.process_application_name('Realtime', 'portal-realtime-6d7f9-abcde') == 'icore-realtime-abcde'
    assert pg_session.process_application_name('', '') == 'icore-all'
    assert pg_session.process_application_name('worker', 'DESKTOP-AB1 2') == 'icore-worker-AB12'
    name = pg_session.process_application_name('a' * 40, 'b' * 80)
    assert len(name) <= 63 and name.startswith('icore-')
    assert report.app_of(pg_session.process_application_name('api', 'portal-1-zz9') + ' - 10.0.0.1:1') == {
        'app': 'api', 'pod': 'zz9', 'host': '10.0.0.1', 'label': 'icore-api-zz9'}
    assert os.environ.get('PGAPPNAME'), 'имя ставится при импорте модуля — до первого соединения'


def test_monolith_registers_blueprint_for_super_admin_and_starts_sampler_in_worker():
    source = source_cache.read(source_cache.ROOT / 'bot_schedule2.py')
    start = source.index('from db_monitor.routes import build_db_monitor_blueprint')
    block = source[start:start + 900]
    assert '_db_monitor_schema.ensure_schema(db)' in block
    assert '_is_super_admin_role(requester[3])' in block
    main = source[source.index("if __name__ == '__main__':"):]
    assert main.index('if not ROLE_RUNS_BOT:') < main.index('_db_monitor_sampler.start(db)'), \
        'сборщик — только там, где планировщик (worker): api и realtime выходят раньше'


def test_screen_is_wired_for_super_admin_only():
    """Пункт меню, адрес ?view=db_monitor, страж и сам экран — только суперадмину; метки вкладки и периода
    снимаются при уходе из раздела (оба места, где собирается адрес)."""
    app = source_cache.read(source_cache.ROOT / 'src' / 'App.jsx')
    assert "const DbMonitorView = lazyWithRetry(() => import('./components/db_monitor/DbMonitorView'));" in app
    assert "{view === 'db_monitor' && isSuperAdmin && (" in app
    assert "(requestedViewFromUrl !== 'db_monitor' || isSuperAdmin) &&" in app
    assert "if (view === 'db_monitor' && !isSuperAdmin) {" in app
    menu = app[app.index("handleSidebarViewNavigation(e, 'admin_sessions')"):]
    item = menu[:menu.index("<span className=\"sidebar-text\">База данных</span>") + 60]
    assert '{isSuperAdmin && (' in item and "handleSidebarViewNavigation(e, 'db_monitor')" in item
    assert app.count("if (nextView !== 'db_monitor') ['db_tab', 'db_period'].forEach((name) => url.searchParams.delete(name));") == 2
    view = source_cache.read(source_cache.ROOT / 'src' / 'components' / 'db_monitor' / 'DbMonitorView.jsx')
    assert "const TAB_PARAM = 'db_tab';" in view and "const PERIOD_PARAM = 'db_period';" in view
