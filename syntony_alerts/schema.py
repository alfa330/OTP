"""Схема отбивки «ИИ Syntony не зарегистрировал водителя». Идемпотентно: CREATE … IF NOT EXISTS.

Разворачивается при старте из Database._init_db через init_syntony_alerts_schema(cursor) — своим
SAVEPOINT'ом: не развернулась — вебхук чатов пишет переписку как раньше, без отбивки.

* **syntony_ai_alerts** — и очередь, и журнал для таблицы за период. Строку заводит та же
  транзакция, что записала сообщение: упал под сразу после — случай подберёт worker.
  source_key — чем случай узнаётся при повторе события («msg:<id сообщения>»,
  «handoff:<диалог>:<когда передал>», «silent:<диалог>:<последнее сообщение водителя>»).
  state: new — ещё не разобран; alert — случай; repeat — тот же чат и вид раньше 12 часов;
  skipped — не про регистрацию; error — не разобрался за пять попыток.
  checked_at, check_refused, check_why — второе мнение модели об отказе (judge.py): когда спросили,
  подтвердила ли и почему; check_refused пусто — не проверен или модель не ответила.
* **syntony_ai_alert_chats** — группы Telegram, которые привязал супер-админ командой бота, и
  какие виды случаев им слать.
* **syntony_ai_alert_deliveries** — отправка случая в группу: повторяется, пока Telegram не
  примет; next_attempt_at пусто — больше не пробуем.

Имя и номер водителя лежат здесь, а не берутся из syntony_chat_conversations: переписка хранится
30 дней, а случаи разбирают за любой период (KEEP_DAYS — год).
"""

_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS syntony_ai_alerts (
        id               BIGSERIAL PRIMARY KEY,
        source_key       TEXT NOT NULL UNIQUE,
        conversation_id  TEXT NOT NULL,
        message_id       TEXT,
        kind             TEXT NOT NULL,
        detail           TEXT NOT NULL,
        certain          BOOLEAN NOT NULL DEFAULT FALSE,
        event_at         TIMESTAMPTZ NOT NULL,
        ai_text          TEXT,
        state            TEXT NOT NULL DEFAULT 'new',
        attempts         SMALLINT NOT NULL DEFAULT 0,
        lease_until      TIMESTAMPTZ,
        topic            TEXT,
        park             TEXT,
        channel_phone    TEXT,
        phone            TEXT,
        contact_name     TEXT,
        client_text      TEXT,
        summary          TEXT,
        reason           TEXT,
        repeats          INTEGER NOT NULL DEFAULT 0,
        human_reply_at   TIMESTAMPTZ,
        human_name       TEXT,
        created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
        checked_at       TIMESTAMPTZ,
        check_refused    BOOLEAN,
        check_why        TEXT
    )
    """,
    # Очередь — единицы строк, поэтому индекс только по ней.
    "CREATE INDEX IF NOT EXISTS idx_syntony_ai_alerts_new ON syntony_ai_alerts (id) WHERE state = 'new'",
    # Повтор в том же чате и ответ оператора ищутся по диалогу, таблица за период и «который за
    # сегодня» — по времени случая.
    "CREATE INDEX IF NOT EXISTS idx_syntony_ai_alerts_conversation "
    "ON syntony_ai_alerts (conversation_id, event_at) WHERE state = 'alert'",
    "CREATE INDEX IF NOT EXISTS idx_syntony_ai_alerts_event ON syntony_ai_alerts (event_at) WHERE state = 'alert'",
    """
    CREATE TABLE IF NOT EXISTS syntony_ai_alert_chats (
        chat_id        BIGINT PRIMARY KEY,
        title          TEXT,
        kinds          TEXT[] NOT NULL,
        added_by       INTEGER,
        added_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
        last_error     TEXT,
        last_error_at  TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS syntony_ai_alert_deliveries (
        alert_id         BIGINT NOT NULL REFERENCES syntony_ai_alerts (id) ON DELETE CASCADE,
        chat_id          BIGINT NOT NULL,
        attempts         INTEGER NOT NULL DEFAULT 0,
        next_attempt_at  TIMESTAMPTZ DEFAULT now(),
        sent_at          TIMESTAMPTZ,
        message_id       BIGINT,
        error            TEXT,
        PRIMARY KEY (alert_id, chat_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_syntony_ai_alert_deliveries_due "
    "ON syntony_ai_alert_deliveries (next_attempt_at) WHERE sent_at IS NULL AND next_attempt_at IS NOT NULL",
]


# Колонки, которых в первой версии таблицы (15.12.2026, днём) не было.
_ADDED = (('checked_at', 'TIMESTAMPTZ'), ('check_refused', 'BOOLEAN'), ('check_why', 'TEXT'))


def init_syntony_alerts_schema(cursor):
    """Разворачивает схему. Курсор из _init_db, транзакцией правит вызывающий."""
    for statement in _STATEMENTS:
        cursor.execute(statement)
    # ALTER берёт замок таблицы, даже когда добавлять нечего, поэтому сначала смотрим.
    cursor.execute("SELECT attname FROM pg_attribute WHERE attrelid = 'syntony_ai_alerts'::regclass AND attnum > 0")
    present = {row[0] for row in cursor.fetchall()}
    for name, kind in _ADDED:
        if name not in present:
            cursor.execute('ALTER TABLE syntony_ai_alerts ADD COLUMN IF NOT EXISTS %s %s' % (name, kind))
