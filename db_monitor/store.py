# -*- coding: utf-8 -*-
"""Весь SQL своих таблиц: запись снимков и окон, ряды для графиков, верх запросов за период.

Скорости в рядах считает база: разность соседних снимков (LAG) по накопительным счётчикам pg_stat_database и
сумма готовых приростов запросов (q_*), затем точки по шагу периода (date_bin). Интервал засчитывается, только
если он не длиннее пяти минут и счётчики не обнулялись (stats_reset тот же, разность не отрицательная): пауза
сборщика (выкладка, сбой) — это пропуск на графике, а не всплеск в одной точке.
"""
from decimal import Decimal

from psycopg2 import sql
from psycopg2.extras import execute_values

from .rates import FIELDS

MAX_STEP_SECONDS = 300
# Сетка точек — от полуночи по Алматы: при шаге в час и четыре часа подписи оси встают на ровные часы.
ORIGIN = "TIMESTAMPTZ '2000-01-03 00:00:00+05'"

SAMPLE_FIELDS = (
    'sampled_at', 'stats_reset', 'xact_commit', 'xact_rollback', 'blks_read', 'blks_hit', 'tup_returned',
    'tup_fetched', 'tup_inserted', 'tup_updated', 'tup_deleted', 'temp_files', 'temp_bytes', 'deadlocks',
    'blk_read_ms', 'q_seconds', 'q_calls', 'q_exec_ms', 'q_rows', 'conn_total', 'conn_app', 'conn_active',
    'conn_idle', 'conn_idle_tx', 'conn_waiting', 'longest_query_s', 'longest_xact_s', 'db_size_bytes',
)


def _plain(value):
    """SUM по BIGINT Postgres отдаёт как numeric (Decimal в psycopg2), AVG — тоже: дальше с ними делят на float и
    кладут в JSON. Целое — int, дробное — float."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def _plain_row(names, row):
    return {name: _plain(value) for name, value in zip(names, row)}


# ── запись ───────────────────────────────────────────────────────────────────────────────────────────────

def insert_sample(cursor, sample):
    """Снимок минуты. Тот же момент второй раз (повтор после сбоя) — не вторая строка."""
    columns = [name for name in SAMPLE_FIELDS if name in sample]
    cursor.execute(sql.SQL('INSERT INTO db_monitor_samples ({}) VALUES ({}) ON CONFLICT (sampled_at) DO NOTHING').format(
        sql.SQL(', ').join(map(sql.Identifier, columns)), sql.SQL(', ').join(sql.Placeholder() * len(columns))),
        [sample[name] for name in columns])


def known_queries(cursor, keys):
    """{ключ: (id, текст известен)} для уже сохранённых запросов."""
    if not keys:
        return {}
    cursor.execute("""
        SELECT id, userid, queryid, toplevel, query IS NOT NULL
        FROM db_monitor_queries WHERE queryid = ANY(%s)
    """, (sorted({key[1] for key in keys}),))
    wanted = set(keys)
    out = {}
    for ref, userid, queryid, toplevel, has_text in cursor.fetchall():
        key = (int(userid), int(queryid), bool(toplevel))
        if key in wanted:
            out[key] = (int(ref), bool(has_text))
    return out


def add_queries(cursor, entries):
    """Новые запросы (или текст к уже известному без текста). entries — {ключ: (роль, текст)}. Ответ — {ключ: id}."""
    if not entries:
        return {}
    rows = [(key[1], key[0], key[2], role, text) for key, (role, text) in sorted(entries.items())]
    result = execute_values(cursor, """
        INSERT INTO db_monitor_queries (queryid, userid, toplevel, role_name, query)
        VALUES %s
        ON CONFLICT (queryid, userid, toplevel) DO UPDATE
            SET query = COALESCE(db_monitor_queries.query, EXCLUDED.query),
                role_name = COALESCE(EXCLUDED.role_name, db_monitor_queries.role_name),
                last_seen_at = NOW()
        RETURNING id, userid, queryid, toplevel
    """, rows, fetch=True)
    return {(int(userid), int(queryid), bool(toplevel)): int(ref) for ref, userid, queryid, toplevel in result}


def touch_queries(cursor, refs):
    if refs:
        cursor.execute('UPDATE db_monitor_queries SET last_seen_at = NOW() WHERE id = ANY(%s)', (sorted(set(refs)),))


def insert_window(cursor, bucket_at, rows, rest):
    """Окно: строки верхних запросов (id, приросты) и «прочие» (id 0). Окно, которое уже писали (сборщик
    перезапустился посреди окна), — дописывается суммой, а не теряется."""
    values = [(bucket_at, ref) + tuple(delta) for ref, delta in rows]
    if rest and rest[0] > 0:
        values.append((bucket_at, 0) + tuple(rest))
    if not values:
        return 0
    execute_values(cursor, """
        INSERT INTO db_monitor_query_stats (bucket_at, query_ref, calls, exec_ms, row_count, shared_read,
                                            shared_hit, temp_written)
        VALUES %s
        ON CONFLICT (bucket_at, query_ref) DO UPDATE
            SET calls = db_monitor_query_stats.calls + EXCLUDED.calls,
                exec_ms = db_monitor_query_stats.exec_ms + EXCLUDED.exec_ms,
                row_count = db_monitor_query_stats.row_count + EXCLUDED.row_count,
                shared_read = db_monitor_query_stats.shared_read + EXCLUDED.shared_read,
                shared_hit = db_monitor_query_stats.shared_hit + EXCLUDED.shared_hit,
                temp_written = db_monitor_query_stats.temp_written + EXCLUDED.temp_written
    """, values)
    return len(values)


def prune(cursor, samples_days, query_days):
    """Старое — прочь. Текст запроса живёт, пока на него есть строки окон или он встречался за срок хранения."""
    cursor.execute('DELETE FROM db_monitor_samples WHERE sampled_at < NOW() - make_interval(days => %s)',
                   (samples_days,))
    samples = cursor.rowcount
    cursor.execute('DELETE FROM db_monitor_query_stats WHERE bucket_at < NOW() - make_interval(days => %s)',
                   (query_days,))
    windows = cursor.rowcount
    cursor.execute("""
        DELETE FROM db_monitor_queries q
        WHERE q.last_seen_at < NOW() - make_interval(days => %s)
          AND NOT EXISTS (SELECT 1 FROM db_monitor_query_stats s WHERE s.query_ref = q.id)
    """, (query_days,))
    return {'samples': samples, 'windows': windows, 'queries': cursor.rowcount}


# ── чтение: ряды ─────────────────────────────────────────────────────────────────────────────────────────

SERIES_COLUMNS = (
    'bucket', 'secs', 'xacts', 'rollbacks', 'blks_read', 'blks_hit', 'tup_read', 'tup_written', 'temp_files',
    'temp_bytes', 'deadlocks', 'blk_read_ms', 'q_secs', 'q_calls', 'q_exec_ms', 'q_rows', 'q_peak',
    'conn_app', 'conn_app_max', 'conn_active', 'conn_active_max', 'conn_idle', 'conn_idle_tx_max',
    'conn_waiting_max', 'conn_total_max', 'longest_query_s', 'longest_xact_s', 'db_size_bytes',
)

SERIES_SQL = """
WITH base AS (
    SELECT sampled_at, stats_reset,
           xact_commit + xact_rollback AS xacts, xact_rollback, blks_read, blks_hit,
           tup_returned + tup_fetched AS tup_read, tup_inserted + tup_updated + tup_deleted AS tup_written,
           temp_files, temp_bytes, deadlocks, blk_read_ms,
           q_seconds, q_calls, q_exec_ms, q_rows,
           conn_total, conn_app, conn_active, conn_idle, conn_idle_tx, conn_waiting,
           longest_query_s, longest_xact_s, db_size_bytes
    FROM db_monitor_samples
    WHERE sampled_at > %(start)s - INTERVAL '10 minutes' AND sampled_at <= %(end)s
), steps AS (
    SELECT b.*,
           EXTRACT(EPOCH FROM sampled_at - LAG(sampled_at) OVER w)::double precision AS dt,
           stats_reset IS NOT DISTINCT FROM LAG(stats_reset) OVER w AS same_reset,
           xacts - LAG(xacts) OVER w AS d_xacts,
           xact_rollback - LAG(xact_rollback) OVER w AS d_rollbacks,
           blks_read - LAG(blks_read) OVER w AS d_read,
           blks_hit - LAG(blks_hit) OVER w AS d_hit,
           tup_read - LAG(tup_read) OVER w AS d_tup_read,
           tup_written - LAG(tup_written) OVER w AS d_tup_written,
           temp_files - LAG(temp_files) OVER w AS d_temp_files,
           temp_bytes - LAG(temp_bytes) OVER w AS d_temp_bytes,
           deadlocks - LAG(deadlocks) OVER w AS d_deadlocks,
           blk_read_ms - LAG(blk_read_ms) OVER w AS d_blk_read_ms
    FROM base b
    WINDOW w AS (ORDER BY sampled_at)
), marked AS (
    SELECT *,
           COALESCE(same_reset AND dt > 0 AND dt <= %(gap)s AND d_xacts >= 0 AND d_read >= 0 AND d_hit >= 0
                    AND d_tup_read >= 0 AND d_tup_written >= 0 AND d_temp_files >= 0 AND d_temp_bytes >= 0
                    AND d_deadlocks >= 0 AND d_blk_read_ms >= 0, FALSE) AS ok,
           COALESCE(q_seconds > 0 AND q_seconds <= %(gap)s, FALSE) AS q_ok
    FROM steps
    WHERE sampled_at > %(start)s
)
SELECT date_bin(%(step)s * INTERVAL '1 second', sampled_at, """ + ORIGIN + """) AS bucket,
       SUM(dt) FILTER (WHERE ok),
       SUM(d_xacts) FILTER (WHERE ok),
       SUM(d_rollbacks) FILTER (WHERE ok),
       SUM(d_read) FILTER (WHERE ok),
       SUM(d_hit) FILTER (WHERE ok),
       SUM(d_tup_read) FILTER (WHERE ok),
       SUM(d_tup_written) FILTER (WHERE ok),
       SUM(d_temp_files) FILTER (WHERE ok),
       SUM(d_temp_bytes) FILTER (WHERE ok),
       SUM(d_deadlocks) FILTER (WHERE ok),
       SUM(d_blk_read_ms) FILTER (WHERE ok),
       SUM(q_seconds) FILTER (WHERE q_ok),
       SUM(q_calls) FILTER (WHERE q_ok),
       SUM(q_exec_ms) FILTER (WHERE q_ok),
       SUM(q_rows) FILTER (WHERE q_ok),
       MAX(q_calls / q_seconds) FILTER (WHERE q_ok),
       AVG(conn_app), MAX(conn_app), AVG(conn_active), MAX(conn_active), AVG(conn_idle),
       MAX(conn_idle_tx), MAX(conn_waiting), MAX(conn_total),
       MAX(longest_query_s), MAX(longest_xact_s),
       (ARRAY_AGG(db_size_bytes ORDER BY sampled_at DESC) FILTER (WHERE db_size_bytes IS NOT NULL))[1]
FROM marked
GROUP BY 1
ORDER BY 1
"""


def series(cursor, start, end, step_seconds):
    """Точки графиков: суммы приростов и состояния по шагу. Пустые шаги не выдаются — их дорисовывает вызывающий."""
    cursor.execute(SERIES_SQL, {'start': start, 'end': end, 'step': int(step_seconds), 'gap': MAX_STEP_SECONDS})
    return [_plain_row(SERIES_COLUMNS, row) for row in cursor.fetchall()]


def latest(cursor):
    """Два последних снимка — «сейчас» в плитках (скорость за последнюю минуту) и когда сборщик писал в последний раз."""
    columns = sql.SQL(', ').join(map(sql.Identifier, SAMPLE_FIELDS))
    cursor.execute(sql.SQL('SELECT {} FROM db_monitor_samples ORDER BY sampled_at DESC LIMIT 2').format(columns))
    return [dict(zip(SAMPLE_FIELDS, row)) for row in cursor.fetchall()]


def last_size(cursor):
    """Последний замер размера базы и замер сутки назад — для «+N за сутки»."""
    cursor.execute("""
        SELECT (SELECT db_size_bytes FROM db_monitor_samples WHERE db_size_bytes IS NOT NULL
                ORDER BY sampled_at DESC LIMIT 1),
               (SELECT db_size_bytes FROM db_monitor_samples WHERE db_size_bytes IS NOT NULL
                  AND sampled_at <= NOW() - INTERVAL '1 day' ORDER BY sampled_at DESC LIMIT 1)
    """)
    return cursor.fetchone()


def first_sample_at(cursor):
    cursor.execute('SELECT MIN(sampled_at) FROM db_monitor_samples')
    return cursor.fetchone()[0]


# ── чтение: запросы ──────────────────────────────────────────────────────────────────────────────────────

SORTS = {
    'time': 'exec_ms',
    'calls': 'calls',
    'mean': 'mean_ms',
    'rows': 'row_count',
    'read': 'shared_read',
}


def _like(text):
    """Строка поиска для ILIKE: % и _ — буквально, а не шаблон."""
    escaped = str(text).replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return '%' + escaped + '%'


def window_totals(cursor, start):
    """Итог всех запросов за период, вместе с «прочими», — знаменатель долей; и сколько окон есть."""
    cursor.execute("""
        SELECT COALESCE(SUM(calls), 0), COALESCE(SUM(exec_ms), 0), COALESCE(SUM(row_count), 0),
               COALESCE(SUM(shared_read), 0), COALESCE(SUM(shared_hit), 0), COALESCE(SUM(temp_written), 0),
               COUNT(DISTINCT bucket_at), MIN(bucket_at), MAX(bucket_at)
        FROM db_monitor_query_stats WHERE bucket_at >= %s
    """, (start,))
    row = cursor.fetchone()
    names = FIELDS + ('windows', 'first_window', 'last_window')
    return _plain_row(names, row)


def top_queries(cursor, start, sort='time', search=None, limit=100):
    """Запросы за период, по убыванию выбранного: всего времени, вызовов, среднего, строк, чтения с диска.

    Возвращает (строки, сколько запросов подошло всего). Поиск — по тексту запроса (имя таблицы, слово)."""
    order = SORTS.get(sort, SORTS['time'])
    pattern = _like(search) if search else None
    cursor.execute(sql.SQL("""
        WITH agg AS (
            SELECT query_ref, SUM(calls) AS calls, SUM(exec_ms) AS exec_ms, SUM(row_count) AS row_count,
                   SUM(shared_read) AS shared_read, SUM(shared_hit) AS shared_hit,
                   SUM(temp_written) AS temp_written, MAX(bucket_at) AS last_window
            FROM db_monitor_query_stats
            WHERE bucket_at >= %(start)s AND query_ref <> 0
            GROUP BY query_ref
        ), matched AS (
            SELECT a.*, a.exec_ms / NULLIF(a.calls, 0) AS mean_ms,
                   q.queryid, q.userid, q.toplevel, q.role_name, q.query
            FROM agg a JOIN db_monitor_queries q ON q.id = a.query_ref
            WHERE %(pattern)s::text IS NULL OR q.query ILIKE %(pattern)s
        )
        SELECT query_ref, calls, exec_ms, row_count, shared_read, shared_hit, temp_written, last_window, mean_ms,
               queryid, userid, toplevel, role_name, query, COUNT(*) OVER () AS matched
        FROM matched
        ORDER BY {order} DESC NULLS LAST, query_ref
        LIMIT %(limit)s
    """).format(order=sql.Identifier(order)), {'start': start, 'pattern': pattern, 'limit': int(limit)})
    names = ('ref', 'calls', 'exec_ms', 'row_count', 'shared_read', 'shared_hit', 'temp_written', 'last_window',
             'mean_ms', 'queryid', 'userid', 'toplevel', 'role', 'query', 'matched')
    rows = [_plain_row(names, row) for row in cursor.fetchall()]
    matched = int(rows[0]['matched']) if rows else 0
    for row in rows:
        row.pop('matched', None)
    return rows, matched


def query_row(cursor, ref):
    cursor.execute("""
        SELECT id, queryid, userid, toplevel, role_name, query, first_seen_at, last_seen_at
        FROM db_monitor_queries WHERE id = %s
    """, (ref,))
    row = cursor.fetchone()
    if not row:
        return None
    names = ('ref', 'queryid', 'userid', 'toplevel', 'role', 'query', 'first_seen_at', 'last_seen_at')
    return dict(zip(names, row))


def query_series(cursor, ref, start, step_seconds):
    """Приросты одного запроса по шагу периода — график в карточке запроса."""
    cursor.execute("""
        SELECT date_bin(%(step)s * INTERVAL '1 second', bucket_at, """ + ORIGIN + """) AS bucket,
               SUM(calls), SUM(exec_ms), SUM(row_count), SUM(shared_read)
        FROM db_monitor_query_stats
        WHERE query_ref = %(ref)s AND bucket_at >= %(start)s
        GROUP BY 1 ORDER BY 1
    """, {'ref': ref, 'start': start, 'step': int(step_seconds)})
    return [_plain_row(('bucket', 'calls', 'exec_ms', 'row_count', 'shared_read'), row) for row in cursor.fetchall()]
