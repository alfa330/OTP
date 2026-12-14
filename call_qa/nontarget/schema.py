# -*- coding: utf-8 -*-
"""Схема разбора нецелевых (IC-365): таблицы qa_nt_*. Идемпотентно: CREATE … IF NOT EXISTS.

Разворачивается при старте из Database._init_db (db/schema.py, _init_qa_nontarget_schema_tx)
своим SAVEPOINT'ом: не развернулась — вкладка «Маркетинг» отвечает «ещё не развёрнута», остальное
приложение работает штатно. Внешних ключей на чужие таблицы нет намеренно: заявка Syntony живёт
своей жизнью, и её строка не должна мешать ни чистке «Касаний», ни переписке.

Решения, видные в DDL:

* **Строка — заявка Syntony** (qa_nt_leads, ключ — id заявки, GUID строкой, как у чатов Syntony).
  Повторный проход дня обновляет её на месте; итог разбора, разметка РОП и реакция ОП живут в той
  же строке — у заявки один вердикт, и истории версий никто не просил.

* **Звонок — отдельной строкой** (qa_nt_calls, ключ как у «Касаний»: linkedid + номер). Один
  разговор бывает в двух заявках того же номера, а расшифровка оплачивается один раз.

* **Время** — TIMESTAMPTZ у всего, что пришло из Syntony (UTC); у звонков — стенные часы Алматы без
  пояса, как в cdr_touches, чтобы сверка окон шла без перевода.

* **Индексы** — только под запросы вкладки и прохода: день отчёта, незаконченные строки, номер.
"""

_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS qa_nt_settings (
        id          SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
        doc         JSONB NOT NULL,
        updated_by  INTEGER,
        updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS qa_nt_leads (
        lead_id           TEXT PRIMARY KEY,
        report_day        DATE NOT NULL,
        created_at        TIMESTAMPTZ NOT NULL,
        closed_at         TIMESTAMPTZ NOT NULL,
        reason            TEXT,
        status_category   TEXT,
        closed_by         TEXT,
        park_id           TEXT,
        park_name         TEXT,
        pipeline_name     TEXT,
        source            TEXT,
        channel           TEXT,
        tags              TEXT,
        utm_source        TEXT,
        utm_medium        TEXT,
        utm_campaign      TEXT,
        utm_content       TEXT,
        form_name         TEXT,
        direction         TEXT,
        city              TEXT,
        assigned_id       TEXT,
        assigned_name     TEXT,
        operator_id       INTEGER,
        phone_masked      TEXT,
        phone             TEXT,
        phone_source      TEXT,
        stages            JSONB,
        driver_registered BOOLEAN,
        driver_first_ride BOOLEAN,
        is_active         BOOLEAN,
        current_stage     TEXT,
        current_reason    TEXT,
        synced_at         TIMESTAMPTZ,
        duplicate_of      TEXT,
        state             TEXT NOT NULL DEFAULT 'new',
        attempts          SMALLINT NOT NULL DEFAULT 0,
        error             TEXT,
        waiting_since     TIMESTAMPTZ,
        timeline          JSONB,
        facts             JSONB,
        checklist         JSONB,
        verdict           TEXT,
        actual_reason     TEXT,
        client_is_target  TEXT,
        summary           TEXT,
        action            TEXT,
        ai_meta           JSONB,
        analyzed_at       TIMESTAMPTZ,
        human_verdict     TEXT,
        human_comment     TEXT,
        human_by          INTEGER,
        human_at          TIMESTAMPTZ,
        reaction          TEXT,
        reaction_comment  TEXT,
        reaction_by       INTEGER,
        reaction_name     TEXT,
        reaction_via      TEXT,
        reaction_at       TIMESTAMPTZ,
        urgent_chat_id    BIGINT,
        urgent_message_id BIGINT,
        urgent_sent_at    TIMESTAMPTZ,
        note_state        TEXT,
        note_at           TIMESTAMPTZ,
        first_seen_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_qa_nt_leads_day ON qa_nt_leads (report_day)",
    "CREATE INDEX IF NOT EXISTS idx_qa_nt_leads_open ON qa_nt_leads (state) WHERE state <> 'done'",
    "CREATE INDEX IF NOT EXISTS idx_qa_nt_leads_phone ON qa_nt_leads (phone) WHERE phone IS NOT NULL",
    """
    CREATE TABLE IF NOT EXISTS qa_nt_calls (
        linkedid       TEXT NOT NULL,
        phone          TEXT NOT NULL,
        started_at     TIMESTAMP NOT NULL,
        call_type      TEXT,
        result         TEXT,
        direction      TEXT,
        ext            TEXT,
        operator_name  TEXT,
        talk_seconds   INTEGER NOT NULL DEFAULT 0,
        recording_url  TEXT,
        audio_job_id   BIGINT,
        audio_path     TEXT,
        state          TEXT NOT NULL DEFAULT 'new',
        transcript     JSONB,
        asr_meta       JSONB,
        error          TEXT,
        transcribed_at TIMESTAMPTZ,
        first_seen_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (linkedid, phone)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_qa_nt_calls_open ON qa_nt_calls (state) "
    "WHERE state IN ('new', 'waiting', 'ready')",
    """
    CREATE TABLE IF NOT EXISTS qa_nt_voice (
        message_id     TEXT PRIMARY KEY,
        text           TEXT,
        duration_ms    INTEGER,
        state          TEXT NOT NULL DEFAULT 'done',
        error          TEXT,
        transcribed_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS qa_nt_runs (
        id           BIGSERIAL PRIMARY KEY,
        day          DATE,
        step         TEXT NOT NULL,
        triggered_by TEXT,
        started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
        finished_at  TIMESTAMPTZ,
        status       TEXT NOT NULL DEFAULT 'running',
        counts       JSONB,
        errors       JSONB
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_qa_nt_runs_started ON qa_nt_runs (started_at)",
    # Знаменатели долей сводки (report.py): все закрытия дня любым исходом по измерениям — канал,
    # источник, кампания, парк, менеджер. Пересобираются каждой выгрузкой дня целиком.
    """
    CREATE TABLE IF NOT EXISTS qa_nt_day_totals (
        day        DATE NOT NULL,
        dimension  TEXT NOT NULL,
        value      TEXT NOT NULL,
        total      INTEGER NOT NULL,
        PRIMARY KEY (day, dimension, value)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS qa_nt_summaries (
        day         DATE PRIMARY KEY,
        sent_at     TIMESTAMPTZ,
        chat_id     BIGINT,
        message_id  BIGINT,
        text        TEXT,
        pending     INTEGER,
        error       TEXT,
        updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
]

TABLES = ('qa_nt_settings', 'qa_nt_leads', 'qa_nt_calls', 'qa_nt_voice', 'qa_nt_runs',
          'qa_nt_day_totals', 'qa_nt_summaries')

READY_SQL = """
SELECT COUNT(*) FROM information_schema.tables
 WHERE table_schema = current_schema() AND table_name = ANY(%s)
"""


def init_qa_nontarget_schema(cursor):
    for statement in _STATEMENTS:
        cursor.execute(statement)


def schema_is_ready(cursor):
    """Все ли таблицы на месте — по каталогу, без DDL на пути запроса."""
    cursor.execute(READY_SQL, (list(TABLES),))
    row = cursor.fetchone()
    count = (row[0] if not isinstance(row, dict) else list(row.values())[0]) if row else 0
    return int(count or 0) >= len(TABLES)
