"""Схема озвучки роликов (таблицы video_tts_*). Идемпотентно: CREATE … IF NOT EXISTS.

Создаётся своей транзакцией при подключении раздела (ensure_schema, как у автоинформатора), а не из
db/schema.py: сбой схемы не роняет приложение — ручки отвечают 503 и пробуют снова не чаще раза в 10 мин.

    video_tts_access        кому суперадмин открыл озвучку (отзыв — пометкой: кто и когда выдал и забрал)
    video_tts_device_codes  вход MCP: код, кто разрешил, какая сессия выдана
    video_tts_videos        ролик — группа реплик в журнале и отчётах, владелец — учётка
    video_tts_requests      каждый запрос к Vertex: резерв худшего случая до запроса, настоящая цена
                            и всё, что Google отдал в ответе (usage, версия модели, id ответа, причина
                            конца), — журнал денег и разборов; звук не хранится (он у MCP)

Расход дня человека — по журналу (cost_usd, а у ещё идущего запроса — reserved_usd), отдельного
счётчика нет: счётчик можно забыть поправить, сумму журнала — нет.
"""
import logging
import threading
import time

log = logging.getLogger(__name__)

STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS video_tts_access (
        user_id     INTEGER PRIMARY KEY,
        granted_by  INTEGER,
        granted_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        revoked_by  INTEGER,
        revoked_at  TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS video_tts_device_codes (
        id            BIGSERIAL PRIMARY KEY,
        device_hash   TEXT NOT NULL UNIQUE,
        user_code     TEXT NOT NULL,
        client        TEXT NOT NULL,
        client_ip     TEXT,
        status        TEXT NOT NULL DEFAULT 'pending',
        reason        TEXT,
        user_id       INTEGER,
        session_id    UUID,
        created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        expires_at    TIMESTAMPTZ NOT NULL,
        decided_at    TIMESTAMPTZ,
        used_at       TIMESTAMPTZ,
        last_poll_at  TIMESTAMPTZ
    )
    """,
    # Живой код ищется по user_code: среди ждущих и разрешённых он один.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_video_tts_device_live_code
        ON video_tts_device_codes (user_code) WHERE status IN ('pending', 'approved')
    """,
    "CREATE INDEX IF NOT EXISTS idx_video_tts_device_created ON video_tts_device_codes (created_at)",
    """
    CREATE TABLE IF NOT EXISTS video_tts_videos (
        id          BIGSERIAL PRIMARY KEY,
        user_id     INTEGER NOT NULL,
        title       TEXT NOT NULL,
        created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_video_tts_videos_user ON video_tts_videos (user_id, created_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS video_tts_requests (
        id             BIGSERIAL PRIMARY KEY,
        video_id       BIGINT NOT NULL REFERENCES video_tts_videos (id) ON DELETE CASCADE,
        user_id        INTEGER NOT NULL,
        session_id     TEXT,
        line_id        TEXT,
        voice          TEXT NOT NULL,
        style          TEXT,
        model          TEXT NOT NULL,
        text           TEXT NOT NULL,
        chars          INTEGER NOT NULL,
        status         TEXT NOT NULL DEFAULT 'pending',
        reserved_usd   NUMERIC(12, 6) NOT NULL,
        cost_usd       NUMERIC(12, 6),
        audio_tokens   INTEGER,
        text_tokens    INTEGER,
        audio_ms       INTEGER,
        elapsed_ms     INTEGER,
        http_status    INTEGER,
        finish_reason  TEXT,
        model_version  TEXT,
        response_id    TEXT,
        usage          JSONB,
        meta           JSONB,
        error          TEXT,
        created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        finished_at    TIMESTAMPTZ
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_video_tts_requests_video ON video_tts_requests (video_id)",
    "CREATE INDEX IF NOT EXISTS idx_video_tts_requests_created ON video_tts_requests (created_at)",
    "CREATE INDEX IF NOT EXISTS idx_video_tts_requests_user ON video_tts_requests (user_id, created_at)",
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
            log.exception('Озвучка роликов: схема не создана — ручки ответят 503')
            return False
        _ready = True
        return True


def _reset_for_tests():
    global _ready, _last_failure
    _ready = False
    _last_failure = 0.0
