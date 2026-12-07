# -*- coding: utf-8 -*-
"""Чтение системных представлений Postgres — только чтение, своя база (current_database()).

Учётка портала (на проде otp) без pg_read_all_stats видит свои сеансы и свои запросы целиком, у чужих ролей —
только факт соединения (state, backend_type и текст — NULL), у чужих записей pg_stat_statements queryid — NULL.
Поэтому разрез «по запросам» — записи с queryid, а соединения по состояниям — свои; общее число соединений с
базой даёт pg_stat_database.numbackends.

pg_stat_statements может не быть (dev-база, локальный стенд): statements_source() отвечает None, и раздел
показывает нагрузку без разреза по запросам. Вызов функции, а не представления: pg_stat_statements(false) не
читает файл текстов — снимок раз в минуту стоит десятки миллисекунд, а не сотни.
"""
from collections import namedtuple

from psycopg2 import sql

Source = namedtuple('Source', 'schema has_since')

_DB_OID = '(SELECT oid FROM pg_database WHERE datname = current_database())'
HIDDEN_TEXT = '<insufficient privilege>'


def statements_source(cursor):
    """Где расширение pg_stat_statements и есть ли у записи stats_since (Postgres 17+). None — расширения нет.

    Расширение может стоять в базе, но не быть загруженным (нет в shared_preload_libraries) — тогда вызов
    функции падает; это ловит вызывающий (под SAVEPOINT) и больше не пробует."""
    cursor.execute("""
        SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
        WHERE e.extname = 'pg_stat_statements'
    """)
    row = cursor.fetchone()
    if not row:
        return None
    schema = row[0]
    cursor.execute("""
        SELECT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                       WHERE n.nspname = %s AND p.proname = 'pg_stat_statements'
                         AND 'stats_since' = ANY(p.proargnames))
    """, (schema,))
    return Source(schema, bool(cursor.fetchone()[0]))


def _fn(source, name):
    return sql.SQL('{}.{}').format(sql.Identifier(source.schema), sql.Identifier(name))


def statements_snapshot(cursor, source):
    """Снимок счётчиков запросов своей базы без текстов.

    Возвращает (снято_в, обнуление, {(userid, queryid, toplevel): (calls, exec_ms, rows, shared_read,
    shared_hit, temp_written, stats_since)}). Время снимка — clock_timestamp() ПОСЛЕ чтения: запись, созданная
    позже, в снимок не попала и в следующий раз честно считается новой (stats_since позже снимка), а
    попавшая — не будет посчитана второй раз."""
    since = sql.SQL('s.stats_since') if source.has_since else sql.SQL('NULL::timestamptz')
    cursor.execute(sql.SQL("""
        SELECT s.userid, s.queryid, s.toplevel, s.calls, s.total_exec_time, s.rows,
               s.shared_blks_read, s.shared_blks_hit, s.temp_blks_written, {since}
        FROM {fn}(false) s
        WHERE s.dbid = {db} AND s.queryid IS NOT NULL
    """).format(since=since, fn=_fn(source, 'pg_stat_statements'), db=sql.SQL(_DB_OID)))
    snapshot = {}
    for userid, queryid, toplevel, calls, exec_ms, rows, read, hit, temp, stats_since in cursor.fetchall():
        snapshot[(int(userid), int(queryid), bool(toplevel))] = (
            int(calls or 0), float(exec_ms or 0.0), int(rows or 0), int(read or 0), int(hit or 0), int(temp or 0),
            stats_since)
    cursor.execute(sql.SQL('SELECT (SELECT stats_reset FROM {info}), clock_timestamp()').format(
        info=_fn(source, 'pg_stat_statements_info')))
    reset_at, taken_at = cursor.fetchone()
    return taken_at, reset_at, snapshot


def statement_texts(cursor, source, keys):
    """Тексты и роли записей по ключам. Чужой роли текст не отдаётся — None (на экране «текст скрыт»)."""
    if not keys:
        return {}
    wanted = set(keys)
    cursor.execute(sql.SQL("""
        SELECT s.userid, s.queryid, s.toplevel, r.rolname, s.query
        FROM {fn}(true) s LEFT JOIN pg_roles r ON r.oid = s.userid
        WHERE s.dbid = {db} AND s.queryid = ANY(%s)
    """).format(fn=_fn(source, 'pg_stat_statements'), db=sql.SQL(_DB_OID)),
        (sorted({key[1] for key in wanted}),))
    found = {}
    for userid, queryid, toplevel, role, text in cursor.fetchall():
        key = (int(userid), int(queryid), bool(toplevel))
        if key in wanted:
            found[key] = (role, None if text in (None, HIDDEN_TEXT) else text)
    return found


def statement_now(cursor, source, userid, queryid, toplevel):
    """Счётчики записи «с начала учёта» (stats_since) — для карточки запроса. None — записи сейчас нет (её
    сбросили, а с тех пор запрос не вызывался)."""
    since = sql.SQL('stats_since') if source.has_since else sql.SQL('NULL::timestamptz')
    cursor.execute(sql.SQL("""
        SELECT calls, total_exec_time, mean_exec_time, min_exec_time, max_exec_time, stddev_exec_time, rows,
               shared_blks_hit, shared_blks_read, temp_blks_written, wal_bytes, {since}
        FROM {fn}(false)
        WHERE dbid = {db} AND userid = %s AND queryid = %s AND toplevel = %s
    """).format(since=since, fn=_fn(source, 'pg_stat_statements'), db=sql.SQL(_DB_OID)),
        (userid, queryid, toplevel))
    row = cursor.fetchone()
    if not row:
        return None
    names = ('calls', 'total_ms', 'mean_ms', 'min_ms', 'max_ms', 'stddev_ms', 'rows', 'shared_hit',
             'shared_read', 'temp_written', 'wal_bytes', 'since')
    return dict(zip(names, row))


def database_counters(cursor):
    """Накопительные счётчики своей базы (pg_stat_database) и общее число соединений с ней."""
    cursor.execute("""
        SELECT stats_reset, xact_commit, xact_rollback, blks_read, blks_hit, tup_returned, tup_fetched,
               tup_inserted, tup_updated, tup_deleted, temp_files, temp_bytes, deadlocks,
               COALESCE(blk_read_time, 0), numbackends, now()
        FROM pg_stat_database WHERE datname = current_database()
    """)
    row = cursor.fetchone()
    names = ('stats_reset', 'xact_commit', 'xact_rollback', 'blks_read', 'blks_hit', 'tup_returned',
             'tup_fetched', 'tup_inserted', 'tup_updated', 'tup_deleted', 'temp_files', 'temp_bytes', 'deadlocks',
             'blk_read_ms', 'conn_total', 'at')
    return dict(zip(names, row))


def activity(cursor):
    """Соединения портала по состояниям и самые долгие запрос и транзакция сейчас (без своего сеанса)."""
    cursor.execute("""
        SELECT count(*) FILTER (WHERE usename = current_user),
               count(*) FILTER (WHERE usename = current_user AND state = 'active'),
               count(*) FILTER (WHERE usename = current_user AND state = 'idle'),
               count(*) FILTER (WHERE usename = current_user
                                  AND state IN ('idle in transaction', 'idle in transaction (aborted)')),
               count(*) FILTER (WHERE wait_event_type = 'Lock'),
               max(EXTRACT(EPOCH FROM now() - query_start))
                   FILTER (WHERE state = 'active' AND backend_type = 'client backend'),
               max(EXTRACT(EPOCH FROM now() - xact_start)) FILTER (WHERE backend_type = 'client backend')
        FROM pg_stat_activity
        WHERE datname = current_database() AND pid <> pg_backend_pid()
    """)
    names = ('conn_app', 'conn_active', 'conn_idle', 'conn_idle_tx', 'conn_waiting', 'longest_query_s',
             'longest_xact_s')
    row = cursor.fetchone()
    out = dict(zip(names, row))
    for name in ('longest_query_s', 'longest_xact_s'):
        out[name] = None if out[name] is None else max(0.0, float(out[name]))
    return out


def database_size(cursor):
    cursor.execute('SELECT pg_database_size(current_database())')
    return int(cursor.fetchone()[0])


def limits(cursor):
    """Пределы соединений и сведения о сервере — для плиток и подписи «N из M»."""
    cursor.execute("""
        SELECT (SELECT rolconnlimit FROM pg_roles WHERE rolname = current_user),
               (SELECT datconnlimit FROM pg_database WHERE datname = current_database()),
               current_setting('max_connections')::int,
               current_setting('superuser_reserved_connections')::int,
               current_setting('block_size')::int,
               current_setting('server_version'),
               pg_postmaster_start_time(),
               current_user,
               current_database()
    """)
    role_limit, db_limit, max_conn, reserved, block_size, version, started_at, role, database = cursor.fetchone()
    return {
        'role_limit': None if role_limit is None or role_limit < 0 else int(role_limit),
        'database_limit': None if db_limit is None or db_limit < 0 else int(db_limit),
        'max_connections': int(max_conn),
        'reserved': int(reserved),
        'block_size': int(block_size),
        'version': str(version).split(' ')[0],
        'started_at': started_at,
        'role': role,
        'database': database,
    }


def sessions(cursor):
    """Все сеансы своей базы сейчас (кроме своего): у чужих ролей — только роль и тип, без текста."""
    cursor.execute("""
        SELECT pid, usename, application_name, backend_type, state, wait_event_type, wait_event,
               EXTRACT(EPOCH FROM now() - query_start), EXTRACT(EPOCH FROM now() - xact_start),
               EXTRACT(EPOCH FROM now() - state_change), EXTRACT(EPOCH FROM now() - backend_start),
               CASE WHEN wait_event_type = 'Lock' THEN pg_blocking_pids(pid) END,
               left(query, 4000)
        FROM pg_stat_activity
        WHERE datname = current_database() AND pid <> pg_backend_pid()
    """)
    names = ('pid', 'role', 'application', 'backend_type', 'state', 'wait_type', 'wait_event', 'query_s',
             'xact_s', 'state_s', 'backend_s', 'blocked_by', 'query')
    out = []
    for row in cursor.fetchall():
        item = dict(zip(names, row))
        for name in ('query_s', 'xact_s', 'state_s', 'backend_s'):
            item[name] = None if item[name] is None else max(0.0, float(item[name]))
        item['blocked_by'] = list(item['blocked_by'] or [])
        out.append(item)
    return out


def tables(cursor):
    """Таблицы своей базы: размеры, строки, мёртвые строки, сканы, когда чистились."""
    cursor.execute("""
        SELECT s.schemaname, s.relname, pg_total_relation_size(s.relid), pg_relation_size(s.relid),
               pg_indexes_size(s.relid), s.n_live_tup, s.n_dead_tup, s.n_mod_since_analyze,
               s.seq_scan, s.seq_tup_read, s.idx_scan, s.n_tup_ins, s.n_tup_upd, s.n_tup_del,
               GREATEST(s.last_vacuum, s.last_autovacuum), GREATEST(s.last_analyze, s.last_autoanalyze)
        FROM pg_stat_user_tables s
    """)
    names = ('schema', 'name', 'total_bytes', 'heap_bytes', 'index_bytes', 'live_rows', 'dead_rows',
             'modified_rows', 'seq_scans', 'seq_rows', 'index_scans', 'inserted', 'updated', 'deleted',
             'vacuumed_at', 'analyzed_at')
    return [dict(zip(names, row)) for row in cursor.fetchall()]
