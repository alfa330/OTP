# -*- coding: utf-8 -*-
"""Раздел «База данных» на настоящем Postgres с pg_stat_statements: DB_MONITOR_TEST_PORT — порт локального кластера.

Кластеру нужна строка shared_preload_libraries = 'pg_stat_statements' (без неё тесты сборщика пропускаются);
учётка — postgres без пароля (initdb -A trust). Таблицы раздела — в своей схеме со случайным именем (search_path),
в конце она удаляется; статистика запросов — общая на базу, поэтому сравнения — по своим запросам (demo_orders).

    DB_MONITOR_TEST_PORT=55611 DB_MONITOR_TEST_DB=otp_test python -m pytest tests/test_db_monitor_postgres.py
"""
import contextlib
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import psycopg2
import pytest
from flask import Flask

from common.pg_session import UtcConnection
from db_monitor import collect, rates, report, routes, sampler, schema, store

PORT = os.environ.get('DB_MONITOR_TEST_PORT')
DBNAME = os.environ.get('DB_MONITOR_TEST_DB', 'postgres')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (DB_MONITOR_TEST_PORT)')

UTC = timezone.utc


def _connect(search_path=None, application_name=None):
    options = '-c search_path=%s,public' % search_path if search_path else None
    return psycopg2.connect(host='127.0.0.1', port=PORT, dbname=DBNAME, user='postgres', options=options,
                            application_name=application_name, connection_factory=UtcConnection)


class _Db:
    """Как Database: _get_cursor() — соединение, коммит на выходе, откат при ошибке."""

    def __init__(self, search_path):
        self.search_path = search_path

    @contextlib.contextmanager
    def _get_cursor(self):
        conn = _connect(self.search_path)
        try:
            cursor = conn.cursor()
            yield cursor
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


@pytest.fixture
def db():
    name = 'dbm_' + uuid.uuid4().hex[:10]
    admin = _connect()
    admin.autocommit = True
    with admin.cursor() as cursor:
        cursor.execute('CREATE SCHEMA ' + name)
        try:
            cursor.execute('CREATE EXTENSION IF NOT EXISTS pg_stat_statements')
        except psycopg2.Error:
            pass
        cursor.execute('CREATE TABLE %s.demo_orders (id int PRIMARY KEY, status text, amount numeric)' % name)
        cursor.execute("INSERT INTO %s.demo_orders SELECT g, 'new', g * 10 FROM generate_series(1, 200) g" % name)
    schema._reset_for_tests()
    handle = _Db(name)
    assert schema.ensure_schema(handle)
    yield handle
    schema._reset_for_tests()
    with admin.cursor() as cursor:
        cursor.execute('DROP SCHEMA %s CASCADE' % name)
    admin.close()


def _statements_ready(db):
    with db._get_cursor() as cursor:
        cursor.execute('SAVEPOINT probe')
        try:
            source = collect.statements_source(cursor)
            if source is None:
                return False
            collect.statements_snapshot(cursor, source)
            return True
        except psycopg2.Error:
            cursor.execute('ROLLBACK TO SAVEPOINT probe')
            return False


def _run_demo(db, times, extra=None):
    conn = _connect(db.search_path)
    try:
        with conn.cursor() as cursor:
            for index in range(times):
                cursor.execute('SELECT status, amount FROM demo_orders WHERE id = %s', (index % 200 + 1,))
                cursor.fetchall()
            if extra:
                cursor.execute(extra)
        conn.commit()
    finally:
        conn.close()


def _demo_key(db):
    with db._get_cursor() as cursor:
        cursor.execute("""
            SELECT userid, queryid, toplevel FROM pg_stat_statements
            WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
              AND query LIKE 'SELECT status, amount FROM demo_orders WHERE id = $1%%'
        """)
        rows = cursor.fetchall()
    return [(int(u), int(q), bool(t)) for u, q, t in rows]


# ── схема ────────────────────────────────────────────────────────────────────────────────────────────────

def test_schema_is_catalog_first_and_idempotent(db):
    with db._get_cursor() as cursor:
        assert schema.is_complete(cursor)
        assert schema.apply(cursor) is False, 'на готовой схеме DDL не исполняется'
        cursor.execute("SELECT count(*) FROM pg_tables WHERE schemaname = %s AND tablename LIKE 'db_monitor_%%'",
                       (db.search_path,))
        assert cursor.fetchone()[0] == 3


# ── сборщик на настоящей pg_stat_statements ─────────────────────────────────────────────────────────────

def test_sampler_counts_real_statements_and_writes_window_with_text(db):
    if not _statements_ready(db):
        pytest.skip('pg_stat_statements не загружена (shared_preload_libraries)')
    sampler_ = sampler.Sampler(db, top_by_time=5, top_by_calls=5)
    first = sampler_.tick()
    assert first['db_size_bytes'] > 0 and first['conn_total'] >= 1
    _run_demo(db, 25)
    second = sampler_.tick()
    assert second['q_calls'] >= 25 and second['q_seconds'] > 0 and second['q_exec_ms'] > 0
    keys = _demo_key(db)
    assert len(keys) == 1
    window = sampler_._window
    assert window.items[keys[0]][0] == 25, 'ровно 25 вызовов своего запроса за интервал'
    sampler_._flush(window)
    with db._get_cursor() as cursor:
        cursor.execute("""
            SELECT s.calls, s.bucket_at, q.query, q.role_name FROM db_monitor_query_stats s
            JOIN db_monitor_queries q ON q.id = s.query_ref
            WHERE q.queryid = %s
        """, (keys[0][1],))
        calls, bucket_at, text, role = cursor.fetchone()
        assert calls == 25 and bucket_at == window.start
        assert 'demo_orders' in text and '$1' in text and role == 'postgres'
        rows, matched = store.top_queries(cursor, window.start - timedelta(hours=1), 'calls', 'demo_orders')
        assert matched >= 1 and rows[0]['calls'] == 25
        cursor.execute('SELECT count(*) FROM db_monitor_samples')
        assert cursor.fetchone()[0] == 2


def test_statistics_reset_between_ticks_counts_only_after_reset(db):
    if not _statements_ready(db):
        pytest.skip('pg_stat_statements не загружена (shared_preload_libraries)')
    sampler_ = sampler.Sampler(db)
    _run_demo(db, 3)
    sampler_.tick()
    _run_demo(db, 10, extra='SELECT pg_stat_statements_reset()')
    _run_demo(db, 4)
    sample = sampler_.tick()
    keys = _demo_key(db)
    assert sampler_._window.items[keys[0]][0] == 4, 'вызовы до сброса потеряны, после — посчитаны, без минуса'
    assert sample['q_calls'] >= 4 and sample['q_exec_ms'] >= 0
    interval = (sampler_._prev[0] - sampler_._window.start).total_seconds()
    assert 0 < sample['q_seconds'] <= max(1.0, interval), 'скорость — по секундам после сброса'


def test_text_survives_statistics_reset_before_window_is_written(db):
    """Тяжёлый редкий запрос, вызванный до сброса статистики, не остаётся в окне без текста: текст сохраняется
    в минуту, когда сборщик увидел запрос, а не через 10 минут при записи окна."""
    if not _statements_ready(db):
        pytest.skip('pg_stat_statements не загружена (shared_preload_libraries)')
    sampler_ = sampler.Sampler(db, top_by_time=50, top_by_calls=50)
    sampler_.tick()
    _run_demo(db, 7)
    sampler_.tick()
    _run_demo(db, 0, extra='SELECT pg_stat_statements_reset()')
    assert _demo_key(db) == [], 'запрос ушёл из статистики'
    sampler_._flush(sampler_._window)
    with db._get_cursor() as cursor:
        cursor.execute("""
            SELECT q.query, s.calls FROM db_monitor_queries q JOIN db_monitor_query_stats s ON s.query_ref = q.id
            WHERE q.query LIKE 'SELECT status, amount FROM demo_orders WHERE id = $1%%'
        """)
        rows = cursor.fetchall()
    assert len(rows) == 1 and rows[0][1] == 7 and 'demo_orders' in rows[0][0]


# ── ряды: обнуления и паузы ─────────────────────────────────────────────────────────────────────────────

def _insert_samples(db, rows):
    with db._get_cursor() as cursor:
        for at, commits, reset, q_seconds, q_calls in rows:
            store.insert_sample(cursor, {
                'sampled_at': at, 'stats_reset': reset, 'xact_commit': commits, 'xact_rollback': 0,
                'blks_read': commits // 100, 'blks_hit': commits, 'tup_returned': commits * 10, 'tup_fetched': 0,
                'tup_inserted': commits // 10, 'tup_updated': 0, 'tup_deleted': 0, 'temp_files': 0,
                'temp_bytes': 0, 'deadlocks': 0, 'blk_read_ms': 0.0, 'q_seconds': q_seconds, 'q_calls': q_calls,
                'q_exec_ms': None if q_calls is None else q_calls * 0.5, 'q_rows': q_calls,
                'conn_total': 50, 'conn_app': 40, 'conn_active': 2, 'conn_idle': 36, 'conn_idle_tx': 2,
                'conn_waiting': 0, 'longest_query_s': 0.4, 'longest_xact_s': 0.9,
                'db_size_bytes': 5_000_000_000 if at.minute % 10 == 0 else None})


def test_series_skips_counter_resets_and_collector_pauses(db):
    t0 = datetime(2026, 12, 7, 8, 0, tzinfo=UTC)
    r1, r2 = t0 - timedelta(days=5), t0 + timedelta(minutes=2, seconds=30)
    _insert_samples(db, [
        (t0, 1000, r1, None, None),
        (t0 + timedelta(minutes=1), 1600, r1, 60.0, 6000),
        (t0 + timedelta(minutes=2), 2200, r1, 60.0, 6000),
        (t0 + timedelta(minutes=3), 50, r2, 60.0, 6000),           # счётчики базы обнулились
        (t0 + timedelta(minutes=4), 650, r2, 60.0, 6000),
        (t0 + timedelta(minutes=15), 900, r2, 660.0, 66000),      # сборщик стоял 11 минут
    ])
    with db._get_cursor() as cursor:
        rows = store.series(cursor, t0 - timedelta(seconds=30), t0 + timedelta(minutes=16), 300)
    by_bucket = {row['bucket']: row for row in rows}
    first = by_bucket[t0]
    assert first['secs'] == 180.0 and first['xacts'] == 1800, 'интервал с обнулением не засчитан'
    assert first['q_secs'] == 240.0 and first['q_calls'] == 24000 and first['q_peak'] == 100.0
    assert first['conn_app_max'] == 40 and first['db_size_bytes'] == 5_000_000_000
    pause = by_bucket[t0 + timedelta(minutes=15)]
    assert pause['secs'] is None and pause['q_calls'] is None, 'пауза — пропуск, а не всплеск'
    series = report.build_series(rows, t0 - timedelta(seconds=30), t0 + timedelta(minutes=16), 300)
    # Сетка — с шага, в который попало начало периода (07:55 при начале в 07:59:30).
    assert [p['t'] for p in series] == [report.ms(t0 + timedelta(minutes=m)) for m in (-5, 0, 5, 10, 15)]
    assert series[0]['tps'] is None, 'до первого снимка — пусто'
    assert series[1]['tps'] == 10.0 and series[1]['qps'] == 100.0 and series[1]['avg_ms'] == 0.5
    assert series[2]['tps'] is None and series[4]['tps'] is None


# ── запросы: итоги, сортировка, поиск ───────────────────────────────────────────────────────────────────

def test_top_queries_totals_sorting_and_literal_search(db):
    t0 = rates.window_start(datetime.now(UTC)) - timedelta(minutes=30)
    with db._get_cursor() as cursor:
        refs = store.add_queries(cursor, {
            (10, 1, True): ('otp', "SELECT * FROM users WHERE login LIKE 'a_b%' AND id = $1"),
            (10, 2, True): ('otp', 'UPDATE shifts SET status = $1 WHERE id = $2'),
            (10, 3, False): ('otp', 'SELECT 100% FROM user_sessions'),
        })
        assert len(refs) == 3
        again = store.add_queries(cursor, {(10, 1, True): ('otp', 'другой текст')})
        assert again[(10, 1, True)] == refs[(10, 1, True)], 'тот же запрос — та же строка, текст не затирается'
        store.insert_window(cursor, t0, [(refs[(10, 1, True)], (10, 9000.0, 10, 5, 95, 0)),
                                         (refs[(10, 2, True)], (5000, 1000.0, 5000, 0, 100, 0))],
                            (1000, 500.0, 0, 0, 0, 0))
        store.insert_window(cursor, t0 + timedelta(minutes=10),
                            [(refs[(10, 2, True)], (5000, 1000.0, 5000, 0, 100, 0)),
                             (refs[(10, 3, False)], (1, 1.0, 1, 0, 0, 0))], (0, 0.0, 0, 0, 0, 0))
        # Перезапуск сборщика посреди окна: то же окно второй раз — сумма, а не потеря.
        store.insert_window(cursor, t0, [(refs[(10, 1, True)], (2, 100.0, 2, 0, 0, 0))], None)
        totals = store.window_totals(cursor, t0)
        assert totals['calls'] == 11013 and totals['exec_ms'] == 11601.0 and totals['windows'] == 2
        by_time, matched = store.top_queries(cursor, t0, 'time')
        assert matched == 3 and [r['ref'] for r in by_time] == [refs[(10, 1, True)], refs[(10, 2, True)],
                                                                refs[(10, 3, False)]]
        assert by_time[0]['calls'] == 12 and by_time[0]['mean_ms'] == pytest.approx(9100.0 / 12)
        by_calls, _ = store.top_queries(cursor, t0, 'calls')
        assert by_calls[0]['ref'] == refs[(10, 2, True)] and by_calls[0]['calls'] == 10000
        percent, _ = store.top_queries(cursor, t0, 'time', '100%')
        assert [r['ref'] for r in percent] == [refs[(10, 3, False)]], '% в поиске — буква, а не шаблон'
        underscore, _ = store.top_queries(cursor, t0, 'time', 'a_b')
        assert [r['ref'] for r in underscore] == [refs[(10, 1, True)]]
        nothing, count = store.top_queries(cursor, t0, 'time', 'a_x')
        assert nothing == [] and count == 0
        series = store.query_series(cursor, refs[(10, 2, True)], t0, 1800)
        assert sum(row['calls'] for row in series) == 10000
        items, other, _ = report.build_queries(by_time[:1], totals, 8192)
        assert other['calls'] == 11013 - 12


def test_prune_removes_old_rows_and_unreferenced_texts(db):
    now = datetime.now(UTC)
    with db._get_cursor() as cursor:
        _insert = lambda at: store.insert_sample(cursor, {  # noqa: E731
            'sampled_at': at, 'xact_commit': 1, 'xact_rollback': 0, 'blks_read': 0, 'blks_hit': 0,
            'tup_returned': 0, 'tup_fetched': 0, 'tup_inserted': 0, 'tup_updated': 0, 'tup_deleted': 0,
            'temp_files': 0, 'temp_bytes': 0, 'deadlocks': 0})
        _insert(now - timedelta(days=50))
        _insert(now - timedelta(days=1))
        refs = store.add_queries(cursor, {(1, 1, True): ('otp', 'SELECT 1'), (1, 2, True): ('otp', 'SELECT 2'),
                                          (1, 3, True): ('otp', 'SELECT 3')})
        cursor.execute("UPDATE db_monitor_queries SET last_seen_at = NOW() - INTERVAL '20 days' WHERE id <> %s",
                       (refs[(1, 3, True)],))
        store.insert_window(cursor, rates.window_start(now - timedelta(days=10)), [(refs[(1, 1, True)], (1, 1.0, 1, 0, 0, 0))], None)
        store.insert_window(cursor, rates.window_start(now - timedelta(days=2)), [(refs[(1, 2, True)], (1, 1.0, 1, 0, 0, 0))], None)
        removed = store.prune(cursor, 45, 8)
        assert removed == {'samples': 1, 'windows': 1, 'queries': 1}
        cursor.execute('SELECT queryid FROM db_monitor_queries ORDER BY queryid')
        assert [row[0] for row in cursor.fetchall()] == [2, 3], 'старый без окон — прочь; с окном и свежий — живут'


# ── сеансы и таблицы ─────────────────────────────────────────────────────────────────────────────────────

def test_live_shows_pod_of_connection_and_who_blocks_whom(db):
    holder = _connect(db.search_path, application_name='icore-api-aaaaa')
    waiter = _connect(db.search_path, application_name='icore-worker-bbbbb')
    try:
        with holder.cursor() as cursor:
            cursor.execute("UPDATE demo_orders SET status = 'paid' WHERE id = 1")
            cursor.execute('SELECT pg_backend_pid()')
            holder_pid = cursor.fetchone()[0]
        done = threading.Event()

        def wait_for_lock():
            with waiter.cursor() as cursor:
                cursor.execute("UPDATE demo_orders SET status = 'void' WHERE id = 1")
            waiter.rollback()
            done.set()

        thread = threading.Thread(target=wait_for_lock, daemon=True)
        thread.start()
        deadline = time.time() + 5
        live = None
        while time.time() < deadline:
            with db._get_cursor() as cursor:
                live = report.build_live(collect.sessions(cursor), 'postgres', datetime.now(UTC))
            if live['counts']['waiting']:
                break
            time.sleep(0.1)
        assert live['counts']['waiting'] == 1
        waiting = next(s for s in live['sessions'] if s['wait'] and s['wait'].startswith('Lock'))
        assert waiting['app'] == 'worker' and waiting['pod'] == 'bbbbb' and waiting['blocked_by'] == [holder_pid]
        blocker = next(s for s in live['sessions'] if s['pid'] == holder_pid)
        assert blocker['state'].startswith('idle in transaction') and blocker['blocking'] == 1
        assert blocker['app'] == 'api' and blocker['pod'] == 'aaaaa'
        assert {('api', 'aaaaa'), ('worker', 'bbbbb')} <= {(h['app'], h['pod']) for h in live['holders']}
        with db._get_cursor() as cursor:
            activity = collect.activity(cursor)
        assert activity['conn_waiting'] >= 1 and activity['conn_idle_tx'] >= 1
        holder.rollback()
        assert done.wait(5)
    finally:
        holder.close()
        waiter.close()


def test_tables_and_limits_on_real_database(db):
    with db._get_cursor() as cursor:
        items, totals = report.build_tables(collect.tables(cursor))
        limits = collect.limits(cursor)
    demo = next(item for item in items if item['name'].endswith('demo_orders'))
    assert demo['live_rows'] in (0, 200) and demo['total_bytes'] > 0 and demo['index_bytes'] > 0
    assert totals['count'] >= 1
    assert limits['max_connections'] > 0 and limits['block_size'] == 8192 and limits['role'] == 'postgres'
    assert limits['role_limit'] is None, 'без предела у роли — «нет предела», а не -1'


# ── ручки целиком ────────────────────────────────────────────────────────────────────────────────────────

def test_routes_answer_from_real_database(db):
    if not _statements_ready(db):
        pytest.skip('pg_stat_statements не загружена (shared_preload_libraries)')
    sampler_ = sampler.Sampler(db, top_by_time=5, top_by_calls=5)
    sampler_.tick()
    _run_demo(db, 12)
    sampler_.tick()
    sampler_._flush(sampler_._window)
    app = Flask(__name__)
    app.register_blueprint(routes.build_db_monitor_blueprint(
        db=db, require_api_key=lambda f: f, preflight=lambda: ('', 204),
        resolve_requester=lambda: (2, (2, 'Суперадмин', 'admin', 'super_admin'), None),
        is_super_admin=lambda requester_id, requester: requester[3] == 'super_admin'))
    client = app.test_client()

    overview = client.get('/api/admin/db-monitor/overview?period=1h')
    assert overview.status_code == 200
    body = overview.get_json()
    assert body['collector']['statements'] is True and body['collector']['stale'] is False
    assert body['now']['conn_total'] >= 1 and body['limits']['block_size'] == 8192
    assert any(point['qps'] is not None for point in body['series'])

    listed = client.get('/api/admin/db-monitor/queries?period=1h&sort=calls&q=demo_orders').get_json()
    assert listed['matched'] >= 1 and listed['other'] is None
    item = listed['items'][0]
    assert item['calls'] == 12 and item['tables'] == ['demo_orders']

    card = client.get('/api/admin/db-monitor/queries/%d?period=1h' % item['ref'])
    assert card.status_code == 200
    card = card.get_json()
    assert 'demo_orders' in card['query']['text'] and card['totals']['calls'] == 12
    assert card['now'] is not None and card['now']['calls'] >= 12 and card['now']['since'] is not None
    assert sum(point['calls'] or 0 for point in card['series']) == 12

    assert client.get('/api/admin/db-monitor/queries/987654321').status_code == 404
    live = client.get('/api/admin/db-monitor/live').get_json()
    assert live['limits']['role'] == 'postgres' and 'holders' in live
    tables = client.get('/api/admin/db-monitor/tables').get_json()
    assert any(item['name'].endswith('demo_orders') for item in tables['items'])
