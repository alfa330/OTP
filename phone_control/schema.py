# -*- coding: utf-8 -*-
"""Схема связи телефона с сервером. Идемпотентно: CREATE … IF NOT EXISTS, ADD COLUMN IF NOT EXISTS.

Создаётся своей транзакцией при подключении ручек (как у phone_diag), а не из db/schema.py: сбой схемы не
роняет приложение — ручки отвечают 503 и пробуют снова не чаще раза в 10 минут. На готовой схеме DDL не
исполняется вовсе: сначала каталог (to_regclass, information_schema), и только если чего-то нет — DDL под
рекомендательной блокировкой (db/schema_guard.py, дедлоки 26.11.2026).

    icore_phone_devices   компьютер, с которого оператор работает в iCORE Phone: id компьютера (GUID в реестре
                          Windows), имя машины, версия, последняя сверка, статус на нём; claimed_at — когда
                          стал рабочим (вход, запуск), superseded_at — когда его вытеснил другой компьютер,
                          logged_out_at — оператор вышел из аккаунта на этом компьютере; stream_id, stream_at,
                          stream_closed_at — живой канал (live.py): какой поток открыт, когда открыт, когда
                          закрылся (по ним «на связи» без единого периодического запроса); reassert_at —
                          другой компьютер оператора только что трогал общую линию и presence (проснулся
                          вытесненным, перезапуск уступил): рабочему — повторить регистрацию и статус.
    icore_phone_commands  команда руководителя телефону: сменить статус или выйти. Кто и когда отдал,
                          когда телефон забрал, чем кончилось — она же журнал удалённых действий.
"""
import logging
import threading
import time

log = logging.getLogger(__name__)

DEVICES = 'icore_phone_devices'
COMMANDS = 'icore_phone_commands'
INDEXES = ('uq_icore_phone_device', 'idx_icore_phone_devices_seen', 'idx_icore_phone_commands_open',
           'idx_icore_phone_commands_user')
LOCK_KEY = 'icore_phone_control_schema'
STREAM_COLUMNS = ('stream_id', 'stream_at', 'stream_closed_at', 'reassert_at')

STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS icore_phone_devices (
        id             BIGSERIAL PRIMARY KEY,
        user_id        INTEGER NOT NULL,
        device_id      TEXT NOT NULL,
        machine        TEXT NOT NULL DEFAULT '',
        win_user       TEXT NOT NULL DEFAULT '',
        phone_version  TEXT NOT NULL DEFAULT '',
        session_id     TEXT NOT NULL DEFAULT '',
        status         TEXT NOT NULL DEFAULT '',
        statuses       TEXT NOT NULL DEFAULT '',
        in_call        BOOLEAN NOT NULL DEFAULT FALSE,
        first_seen_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        last_seen_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        claimed_at     TIMESTAMPTZ,
        superseded_at  TIMESTAMPTZ,
        superseded_by  TEXT NOT NULL DEFAULT '',
        logged_out_at  TIMESTAMPTZ,
        stream_id      TEXT,
        stream_at      TIMESTAMPTZ,
        stream_closed_at TIMESTAMPTZ,
        reassert_at    TIMESTAMPTZ
    )
    """,
    # Таблица из первой версии (опрос; на проде с выкладкой a3412bbf 03.12.2026) — без полей канала.
    "ALTER TABLE icore_phone_devices ADD COLUMN IF NOT EXISTS stream_id TEXT",
    "ALTER TABLE icore_phone_devices ADD COLUMN IF NOT EXISTS stream_at TIMESTAMPTZ",
    "ALTER TABLE icore_phone_devices ADD COLUMN IF NOT EXISTS stream_closed_at TIMESTAMPTZ",
    "ALTER TABLE icore_phone_devices ADD COLUMN IF NOT EXISTS reassert_at TIMESTAMPTZ",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_icore_phone_device ON icore_phone_devices (user_id, device_id)",
    "CREATE INDEX IF NOT EXISTS idx_icore_phone_devices_seen ON icore_phone_devices (last_seen_at)",
    """
    CREATE TABLE IF NOT EXISTS icore_phone_commands (
        id             BIGSERIAL PRIMARY KEY,
        user_id        INTEGER NOT NULL,
        device_id      TEXT NOT NULL DEFAULT '',
        kind           TEXT NOT NULL,
        status         TEXT NOT NULL DEFAULT '',
        created_by     INTEGER,
        created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        expires_at     TIMESTAMPTZ NOT NULL,
        delivered_at   TIMESTAMPTZ,
        done_at        TIMESTAMPTZ,
        result         TEXT NOT NULL DEFAULT '',
        result_text    TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_icore_phone_commands_open ON icore_phone_commands (user_id) WHERE done_at IS NULL",
    "CREATE INDEX IF NOT EXISTS idx_icore_phone_commands_user ON icore_phone_commands (user_id, created_at)",
)

RETRY_AFTER_FAILURE_SEC = 600
_lock = threading.Lock()
_ready = False
_last_failure = 0.0


def is_complete(cursor):
    names = (DEVICES, COMMANDS) + INDEXES
    cursor.execute('SELECT ' + ', '.join(['to_regclass(%s) IS NOT NULL'] * len(names)), names)
    if not all(cursor.fetchone()):
        return False
    cursor.execute(
        """
        SELECT COUNT(*) FROM information_schema.columns
         WHERE table_schema = current_schema() AND table_name = %s AND column_name = ANY(%s)
        """,
        (DEVICES, list(STREAM_COLUMNS)))
    return cursor.fetchone()[0] == len(STREAM_COLUMNS)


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
            log.exception('Пульс телефона: схема не создана — ручки ответят 503')
            return False
        _ready = True
        return True


def is_ready():
    return _ready


def _reset_for_tests():
    global _ready, _last_failure
    _ready = False
    _last_failure = 0.0
