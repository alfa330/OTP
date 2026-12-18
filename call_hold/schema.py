# -*- coding: utf-8 -*-
"""Схема удержания звонка. Идемпотентно, своей транзакцией при первом обращении (как phone_control): сбой схемы не роняет
приложение — ручка отвечает 503, табло живёт без удержания, повтор не чаще раза в 10 минут.

    icore_phone_call_holds  user_id — сотрудник; held — держит ли звонок сейчас; since — когда поставил на удержание,
                            местное время Алматы без пояса, как event_at статусов телефона; updated_at — последняя
                            присылка телефона.
"""
import logging
import threading
import time

log = logging.getLogger(__name__)

TABLE = 'icore_phone_call_holds'
LOCK_KEY = 'icore_phone_call_holds_schema'
STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS icore_phone_call_holds (
        user_id     INTEGER PRIMARY KEY,
        held        BOOLEAN NOT NULL DEFAULT FALSE,
        since       TIMESTAMP,
        updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
)
RETRY_AFTER_FAILURE_SEC = 600
_lock = threading.Lock()
_ready = False
_last_failure = 0.0


def apply(cursor):
    """Создать недостающее. True — что-то исполнялось. На готовой схеме DDL не идёт: сначала каталог."""
    cursor.execute('SELECT to_regclass(%s) IS NOT NULL', (TABLE,))
    if cursor.fetchone()[0]:
        return False
    cursor.execute("SET LOCAL lock_timeout = '5s'")
    cursor.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (LOCK_KEY,))
    for statement in STATEMENTS:
        cursor.execute(statement)
    return True


def ensure_schema(db):
    """Таблица своей транзакцией. True — готово; неудача — повтор не чаще раза в 10 минут."""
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
        except Exception:  # noqa: BLE001
            _last_failure = time.monotonic()
            log.exception('Удержание звонка: схема не создана — ручка ответит 503, табло без удержания')
            return False
        _ready = True
        return True
