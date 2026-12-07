# -*- coding: utf-8 -*-
"""Таблицы раздела «База данных». Идемпотентно: CREATE … IF NOT EXISTS.

Своей транзакцией при подключении ручек и перед шагом сборщика (как у phone_diag), а не из db/schema.py: сбой
схемы не роняет приложение — ручки отвечают 503, сборщик пропускает минуту и пробует снова не чаще раза в 10 минут.
На готовой схеме DDL не исполняется вовсе: сначала каталог (to_regclass), и только если чего-то нет — DDL под
рекомендательной блокировкой (каждый старт каждого пода брал бы блокировку таблицы — дедлоки 26.11.2026).

    db_monitor_samples      снимок раз в минуту. Накопительные счётчики pg_stat_database — как прочитаны (разность
                            соседних строк считает чтение, обнуление видно по stats_reset), приросты запросов
                            (q_*) — уже за интервал q_seconds от прошлого снимка: их считает сборщик по каждой
                            записи pg_stat_statements (rates.statement_deltas). Плюс состояние на момент снимка:
                            соединения, самые долгие запрос и транзакция, размер базы (раз в 10 минут). Живёт
                            DB_MONITOR_SAMPLES_DAYS (45) суток.
    db_monitor_queries      запрос (ключ записи pg_stat_statements: queryid, роль, верхнего ли уровня) и его текст —
                            нормализованный, с $1 вместо значений; у чужой роли текст NULL.
    db_monitor_query_stats  приросты запроса за десятиминутное окно (bucket_at — начало окна). В окне хранятся
                            верхние записи по времени и по вызовам, остальное — строкой query_ref = 0 («прочие»).
                            Живёт DB_MONITOR_QUERY_DAYS (8) суток — период «Неделя» целиком.
"""
import logging
import threading
import time

log = logging.getLogger(__name__)

SAMPLES = 'db_monitor_samples'
QUERIES = 'db_monitor_queries'
QUERY_STATS = 'db_monitor_query_stats'
INDEXES = ('uq_db_monitor_queries_key', 'idx_db_monitor_query_stats_ref')
LOCK_KEY = 'db_monitor_schema'

STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS db_monitor_samples (
        sampled_at       TIMESTAMPTZ PRIMARY KEY,
        stats_reset      TIMESTAMPTZ,
        xact_commit      BIGINT NOT NULL,
        xact_rollback    BIGINT NOT NULL,
        blks_read        BIGINT NOT NULL,
        blks_hit         BIGINT NOT NULL,
        tup_returned     BIGINT NOT NULL,
        tup_fetched      BIGINT NOT NULL,
        tup_inserted     BIGINT NOT NULL,
        tup_updated      BIGINT NOT NULL,
        tup_deleted      BIGINT NOT NULL,
        temp_files       BIGINT NOT NULL,
        temp_bytes       BIGINT NOT NULL,
        deadlocks        BIGINT NOT NULL,
        blk_read_ms      DOUBLE PRECISION NOT NULL DEFAULT 0,
        q_seconds        DOUBLE PRECISION,
        q_calls          BIGINT,
        q_exec_ms        DOUBLE PRECISION,
        q_rows           BIGINT,
        conn_total       INTEGER NOT NULL DEFAULT 0,
        conn_app         INTEGER NOT NULL DEFAULT 0,
        conn_active      INTEGER NOT NULL DEFAULT 0,
        conn_idle        INTEGER NOT NULL DEFAULT 0,
        conn_idle_tx     INTEGER NOT NULL DEFAULT 0,
        conn_waiting     INTEGER NOT NULL DEFAULT 0,
        longest_query_s  DOUBLE PRECISION,
        longest_xact_s   DOUBLE PRECISION,
        db_size_bytes    BIGINT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS db_monitor_queries (
        id             BIGSERIAL PRIMARY KEY,
        queryid        BIGINT NOT NULL,
        userid         BIGINT NOT NULL,
        toplevel       BOOLEAN NOT NULL DEFAULT TRUE,
        role_name      TEXT,
        query          TEXT,
        first_seen_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        last_seen_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_db_monitor_queries_key ON db_monitor_queries (queryid, userid, toplevel)",
    """
    CREATE TABLE IF NOT EXISTS db_monitor_query_stats (
        bucket_at     TIMESTAMPTZ NOT NULL,
        query_ref     BIGINT NOT NULL,
        calls         BIGINT NOT NULL,
        exec_ms       DOUBLE PRECISION NOT NULL,
        row_count     BIGINT NOT NULL,
        shared_read   BIGINT NOT NULL,
        shared_hit    BIGINT NOT NULL,
        temp_written  BIGINT NOT NULL,
        PRIMARY KEY (bucket_at, query_ref)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_db_monitor_query_stats_ref ON db_monitor_query_stats (query_ref, bucket_at)",
)

RETRY_AFTER_FAILURE_SEC = 600
_lock = threading.Lock()
_ready = False
_last_failure = 0.0


def is_complete(cursor):
    names = (SAMPLES, QUERIES, QUERY_STATS) + INDEXES
    cursor.execute('SELECT ' + ', '.join(['to_regclass(%s) IS NOT NULL'] * len(names)), names)
    return all(cursor.fetchone())


def apply(cursor):
    """Создать недостающее. Возвращает True, если что-то исполнялось."""
    if is_complete(cursor):
        return False
    cursor.execute("SET LOCAL lock_timeout = '5s'")
    cursor.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (LOCK_KEY,))
    for statement in STATEMENTS:
        cursor.execute(statement)
    return True


def ensure_schema(db):
    """Создать таблицы своей транзакцией. True — готово. Неудача — повтор не чаще раза в 10 мин."""
    global _ready, _last_failure
    if _ready:
        return True
    with _lock:
        if _ready:
            return True
        if _last_failure and time.monotonic() - _last_failure < RETRY_AFTER_FAILURE_SEC:
            return False
        try:
            with db._get_cursor() as cursor:
                apply(cursor)
        except Exception:
            _last_failure = time.monotonic()
            log.exception('База данных (раздел): схема не создана — ручки ответят 503')
            return False
        _ready = True
        return True


def _reset_for_tests():
    global _ready, _last_failure
    _ready = False
    _last_failure = 0.0
