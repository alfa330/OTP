# -*- coding: utf-8 -*-
"""Схема журнала телефона (icore_phone_diag_chunks). Идемпотентно: CREATE … IF NOT EXISTS.

Создаётся своей транзакцией при подключении ручек (ensure_schema, как у video_tts), а не из db/schema.py:
сбой схемы не роняет приложение — ручки отвечают 503 и пробуют снова не чаще раза в 10 мин.

На готовой схеме DDL не исполняется вовсе: сначала каталог (to_regclass), и только если чего-то нет —
CREATE под рекомендательной блокировкой. Иначе каждый старт каждого пода брал бы блокировку таблицы
(см. db/schema_guard.py, дедлоки 26.11.2026), а два пода при первой выкладке спорили бы за CREATE TABLE.

    icore_phone_diag_chunks   кусок журнала: кто прислал (user_id из токена), с какой машины и из какого
                              файла (file_id + смещение — ключ повтора), время первой и последней строки
                              (часы компьютера оператора, без пояса — как в самом журнале), сырой размер и
                              тело gzip. Живёт ICORE_PHONE_DIAG_RETENTION_DAYS (7) суток от received_at.
"""
import logging
import threading
import time

log = logging.getLogger(__name__)

TABLE = 'icore_phone_diag_chunks'
INDEXES = ('uq_icore_phone_diag_piece', 'idx_icore_phone_diag_user_time', 'idx_icore_phone_diag_received')
LOCK_KEY = 'icore_phone_diag_schema'

STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS icore_phone_diag_chunks (
        id             BIGSERIAL PRIMARY KEY,
        user_id        INTEGER NOT NULL,
        machine        TEXT NOT NULL DEFAULT '',
        win_user       TEXT NOT NULL DEFAULT '',
        phone_version  TEXT NOT NULL DEFAULT '',
        file_name      TEXT NOT NULL DEFAULT '',
        file_id        TEXT NOT NULL DEFAULT '',
        file_offset    BIGINT NOT NULL DEFAULT 0,
        raw_bytes      INTEGER NOT NULL,
        first_line_at  TIMESTAMP,
        last_line_at   TIMESTAMP,
        body_gz        BYTEA NOT NULL,
        received_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    # Повтор того же куска (ответ потерялся, телефон прислал снова) — не вторая строка.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_icore_phone_diag_piece
        ON icore_phone_diag_chunks (machine, file_id, file_offset) WHERE file_id <> ''
    """,
    "CREATE INDEX IF NOT EXISTS idx_icore_phone_diag_user_time ON icore_phone_diag_chunks (user_id, last_line_at)",
    "CREATE INDEX IF NOT EXISTS idx_icore_phone_diag_received ON icore_phone_diag_chunks (received_at)",
)

RETRY_AFTER_FAILURE_SEC = 600
_lock = threading.Lock()
_ready = False
_last_failure = 0.0


def is_complete(cursor):
    names = (TABLE,) + INDEXES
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
    """Создать таблицу своей транзакцией. True — готово. Неудача — повтор не чаще раза в 10 мин."""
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
            log.exception('Журнал телефона: схема не создана — ручки ответят 503')
            return False
        _ready = True
        return True


def _reset_for_tests():
    global _ready, _last_failure
    _ready = False
    _last_failure = 0.0
