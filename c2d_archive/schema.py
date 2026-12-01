"""Схема архива Chat2Desk (таблицы c2d_archive_*). Идемпотентно: CREATE … IF NOT EXISTS.

Создаётся своей транзакцией при первом обращении к разделу (ensure_schema, как у озвучки
роликов), а не из db/schema.py: сбой схемы не роняет приложение — ручки отвечают 503 и
пробуют снова не чаще раза в 10 минут.

    c2d_archive_chats   чат строкой: поля списка и поиска + сообщения Chat2Desk и строка
                        отчёта request_stats КАК ЕСТЬ одним сжатым блоком (gzip JSON). Архив
                        только читается, сообщения по одному не ищутся и не правятся — блок
                        даёт одно чтение на открытие чата. Без потерь: в блоке все поля
                        вендора. На 01.09–30.11.2026 (122 тыс. чатов, 1,1 млн сообщений)
                        таблица с индексами ≈ 0,4 ГБ, из них поиск по тексту ≈ 0,12 ГБ.
    c2d_archive_dialogs диалог Chat2Desk (водитель в канале) — строка списка раздела
    c2d_archive_days    принятые сутки и сверка с Chat2Desk (у вендора N — у нас N)
    c2d_archive_meta    справочники Chat2Desk на момент выгрузки (операторы, каналы)

Ключ чата — `r:<request_id>` (обращение Chat2Desk), у сообщений без обращения —
`d:<dialog_id>:<client_id>:<ГГГГ-ММ>`, как блоки в месячной книге архива. Чат через
полночь приходит частями двух суток и склеивается по ключу (store.py).

Поиск по тексту — tsvector без позиций (strip) с GIN: встроенный в Postgres, без
расширений, которых в управляемой базе может не быть.
"""
import logging
import threading
import time

log = logging.getLogger(__name__)

STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS c2d_archive_chats (
        id              BIGSERIAL PRIMARY KEY,
        chat_key        TEXT NOT NULL UNIQUE,
        request_id      BIGINT,
        dialog_id       BIGINT,
        client_id       BIGINT,
        channel_id      INTEGER,
        park            TEXT,
        driver_name     TEXT,
        phone           TEXT,
        operator_name   TEXT,
        started_at      TIMESTAMP NOT NULL,
        ended_at        TIMESTAMP NOT NULL,
        reaction_sec    INTEGER,
        rating          NUMERIC(4, 1),
        rating_text     TEXT,
        messages_count  INTEGER NOT NULL DEFAULT 0,
        files_count     INTEGER NOT NULL DEFAULT 0,
        service_only    BOOLEAN NOT NULL DEFAULT FALSE,
        search          TSVECTOR,
        transport       TEXT,
        last_text       TEXT,
        messages        BYTEA NOT NULL,
        updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "ALTER TABLE c2d_archive_chats ADD COLUMN IF NOT EXISTS transport TEXT",
    "ALTER TABLE c2d_archive_chats ADD COLUMN IF NOT EXISTS last_text TEXT",
    # Диалог Chat2Desk (водитель в одном канале) открывается всей историей обращений.
    "CREATE INDEX IF NOT EXISTS idx_c2d_archive_chats_dialog ON c2d_archive_chats (dialog_id, started_at)",
    # Список — новые сверху; чаты из одних служебных отметок в списке не показываются.
    """
    CREATE INDEX IF NOT EXISTS idx_c2d_archive_chats_started
        ON c2d_archive_chats (started_at DESC, id DESC) WHERE NOT service_only
    """,
    "CREATE INDEX IF NOT EXISTS idx_c2d_archive_chats_search ON c2d_archive_chats USING GIN (search)",
    # Период — по пересечению с чатом (store.list_chats): начало раньше конца периода и конец
    # не раньше его начала; второй край берёт этот индекс.
    "CREATE INDEX IF NOT EXISTS idx_c2d_archive_chats_ended ON c2d_archive_chats (ended_at) WHERE NOT service_only",
    "CREATE INDEX IF NOT EXISTS idx_c2d_archive_chats_request ON c2d_archive_chats (request_id)",
    """
    CREATE TABLE IF NOT EXISTS c2d_archive_days (
        day             DATE PRIMARY KEY,
        vendor_total    INTEGER,
        saved           INTEGER,
        ok              BOOLEAN NOT NULL DEFAULT FALSE,
        imported_by     INTEGER,
        imported_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    # Список раздела — диалоги, как в Chat2Desk: строка на водителя в канале, итоги по его
    # обращениям пересчитываются при каждом приёме (store.refresh_dialogs). Диалоги из одних
    # служебных отметок сюда не попадают.
    """
    CREATE TABLE IF NOT EXISTS c2d_archive_dialogs (
        dialog_id       BIGINT PRIMARY KEY,
        client_id       BIGINT,
        channel_id      INTEGER,
        park            TEXT,
        transport       TEXT,
        driver_name     TEXT,
        phone           TEXT,
        operator_name   TEXT,
        first_at        TIMESTAMP NOT NULL,
        last_at         TIMESTAMP NOT NULL,
        requests        INTEGER NOT NULL DEFAULT 0,
        files_count     INTEGER NOT NULL DEFAULT 0,
        last_text       TEXT,
        updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_c2d_archive_dialogs_last ON c2d_archive_dialogs (last_at DESC, dialog_id DESC)",
    """
    CREATE TABLE IF NOT EXISTS c2d_archive_meta (
        key         TEXT PRIMARY KEY,
        value       JSONB NOT NULL,
        updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
)

RETRY_AFTER_FAILURE_SEC = 600
_lock = threading.Lock()
_ready = False
_last_failure = 0.0


def apply(cursor):
    for statement in STATEMENTS:
        cursor.execute(statement)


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
                cursor.execute("SET LOCAL lock_timeout = '5s'")
                apply(cursor)
        except Exception:
            _last_failure = time.monotonic()
            log.exception('Архив Chat2Desk: схема не создана — ручки ответят 503')
            return False
        _ready = True
        return True


def _reset_for_tests():
    global _ready, _last_failure
    _ready = False
    _last_failure = 0.0
