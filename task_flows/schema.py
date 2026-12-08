# -*- coding: utf-8 -*-
"""Таблицы «Процессов». Идемпотентны: применяются на каждом старте своим SAVEPOINT'ом
(db/schema.py: _init_task_flows_schema_tx), не развернулись — вкладки «Процессы» нет,
задачи работают как прежде.

Решения, видные в DDL:
* **Внешних ключей на users и tasks нет.** Схема идёт на каждом старте пода, а REFERENCES
  на горячую таблицу при первом создании берёт её блокировку (разбор «Кадров» 26.11.2026,
  db/schema_guard.py). Удалённая задача шага видна по LEFT JOIN — этап она не держит.
* **Запуск хранит снимок шаблона** (definition): правка процесса не трогает уже идущие —
  исполнитель заполняет те пункты, с которыми задача поступила.
* **Процесс не удаляется, а уходит в архив**: у запусков остаётся, откуда они.
* Пароли полей — в secret_values шифротекстом (task_flows/crypto.py), строки —
  в field_values открытым текстом.
* Время — местное (Asia/Almaty) без пояса, как у задач.
"""

_NOW = "(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')"

STATEMENTS = (
    f"""
    CREATE TABLE IF NOT EXISTS task_flow_templates (
        id                       SERIAL PRIMARY KEY,
        name                     VARCHAR(120) NOT NULL,
        description              TEXT,
        definition               JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        launcher_department_ids  INTEGER[] NOT NULL DEFAULT '{{}}',
        launcher_user_ids        INTEGER[] NOT NULL DEFAULT '{{}}',
        is_archived              BOOLEAN NOT NULL DEFAULT FALSE,
        revision                 INTEGER NOT NULL DEFAULT 1,
        created_by               INTEGER,
        created_at               TIMESTAMP NOT NULL DEFAULT {_NOW},
        updated_by               INTEGER,
        updated_at               TIMESTAMP NOT NULL DEFAULT {_NOW}
    )
    """,
    f"""
    CREATE TABLE IF NOT EXISTS task_flow_runs (
        id                      SERIAL PRIMARY KEY,
        template_id             INTEGER NOT NULL REFERENCES task_flow_templates(id),
        template_revision       INTEGER NOT NULL DEFAULT 1,
        name                    VARCHAR(120) NOT NULL,
        title                   VARCHAR(200) NOT NULL,
        definition              JSONB NOT NULL,
        launch_values           JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        status                  VARCHAR(16) NOT NULL DEFAULT 'active'
                                CHECK (status IN ('active', 'done', 'cancelled')),
        current_stage           INTEGER NOT NULL DEFAULT 0,
        launched_by             INTEGER NOT NULL,
        launcher_department_id  INTEGER,
        created_at              TIMESTAMP NOT NULL DEFAULT {_NOW},
        updated_at              TIMESTAMP NOT NULL DEFAULT {_NOW},
        finished_at             TIMESTAMP,
        cancelled_at            TIMESTAMP,
        cancelled_by            INTEGER,
        -- Telegram запустившему, когда процесс прошёл все этапы: pending → sent / dropped / failed.
        done_notice             VARCHAR(8),
        done_notice_tries       SMALLINT NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_task_flow_runs_template ON task_flow_runs (template_id, status, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_task_flow_runs_active ON task_flow_runs (id) WHERE status = 'active'",
    "CREATE INDEX IF NOT EXISTS idx_task_flow_runs_done_notice ON task_flow_runs (id) WHERE done_notice = 'pending'",
    """
    CREATE TABLE IF NOT EXISTS task_flow_run_steps (
        id                 SERIAL PRIMARY KEY,
        run_id             INTEGER NOT NULL REFERENCES task_flow_runs(id) ON DELETE CASCADE,
        stage_index        INTEGER NOT NULL,
        step_key           VARCHAR(24) NOT NULL,
        position           INTEGER NOT NULL DEFAULT 0,
        state              VARCHAR(16) NOT NULL DEFAULT 'waiting'
                           CHECK (state IN ('waiting', 'scheduled', 'open', 'blocked', 'cancelled')),
        open_at            TIMESTAMP,
        opened_at          TIMESTAMP,
        task_id            INTEGER,
        blocked_reason     VARCHAR(32),
        completed_at       TIMESTAMP,
        completed_by       INTEGER,
        checks             JSONB NOT NULL DEFAULT '{}'::jsonb,
        field_values       JSONB NOT NULL DEFAULT '{}'::jsonb,
        secret_values      JSONB NOT NULL DEFAULT '{}'::jsonb,
        values_updated_at  TIMESTAMP,
        values_updated_by  INTEGER,
        -- Telegram исполнителям о поступившей задаче: pending → sent / dropped / failed.
        notice_state       VARCHAR(8),
        notice_tries       SMALLINT NOT NULL DEFAULT 0,
        UNIQUE (run_id, step_key)
    )
    """,
    # Задача несёт один шаг — и по ней шаг ищут смена статуса и карточка задачи.
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_task_flow_run_steps_task "
    "ON task_flow_run_steps (task_id) WHERE task_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_task_flow_run_steps_run "
    "ON task_flow_run_steps (run_id, stage_index, position)",
    "CREATE INDEX IF NOT EXISTS idx_task_flow_run_steps_due "
    "ON task_flow_run_steps (open_at) WHERE state = 'scheduled'",
    "CREATE INDEX IF NOT EXISTS idx_task_flow_run_steps_notice "
    "ON task_flow_run_steps (id) WHERE notice_state = 'pending'",
)


def init_task_flows_schema(cursor):
    for statement in STATEMENTS:
        cursor.execute(statement)
