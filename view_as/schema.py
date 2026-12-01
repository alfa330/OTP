"""Журнал режима «Посмотреть как» (таблица view_as_sessions). Идемпотентно: CREATE … IF NOT EXISTS.

Создаётся своей транзакцией при первом обращении к ручкам, как у озвучки роликов (video_tts/schema.py):
сбой схемы не роняет приложение — ручки отвечают 503 и пробуют снова не чаще раза в 10 минут.

    view_as_sessions  строка на ссылку: кто (admin_id) и кого (target_id) открыл, хеш одноразового кода,
                      до какого времени ссылка годится, когда её открыли (launched_at), какая сессия
                      выдана (session_id) и когда просмотр закончили кнопкой (ended_at)
"""
import logging
import threading
import time

log = logging.getLogger(__name__)

STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS view_as_sessions (
        id                 BIGSERIAL PRIMARY KEY,
        code_hash          TEXT NOT NULL UNIQUE,
        admin_id           INTEGER NOT NULL,
        target_id          INTEGER NOT NULL,
        session_id         UUID,
        client_ip          TEXT,
        created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        launch_expires_at  TIMESTAMPTZ NOT NULL,
        launched_at        TIMESTAMPTZ,
        ended_at           TIMESTAMPTZ
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_view_as_sessions_session ON view_as_sessions (session_id)",
    "CREATE INDEX IF NOT EXISTS idx_view_as_sessions_target ON view_as_sessions (target_id, created_at DESC)",
)

RETRY_AFTER_FAILURE_SEC = 600
_lock = threading.Lock()
_ready = False
_last_failure = 0.0


def apply(cursor):
    for statement in STATEMENTS:
        cursor.execute(statement)


def ensure_schema(db):
    """Создать таблицу своей транзакцией. True — готово. Неудача — повтор не чаще раза в 10 минут."""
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
                cursor.execute("SET LOCAL lock_timeout = '5s'")
                apply(cursor)
        except Exception:
            _last_failure = time.monotonic()
            log.exception('«Посмотреть как»: схема не создана — ручки ответят 503')
            return False
        _ready = True
        return True


def _reset_for_tests():
    global _ready, _last_failure
    _ready = False
    _last_failure = 0.0
