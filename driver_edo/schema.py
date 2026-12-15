# -*- coding: utf-8 -*-
"""Схема ручки «ЭДО водителя»: последние известные статусы АВР и аккаунты водителя.

Идемпотентно, один раз при старте (db/schema.py: _init_driver_edo_schema_tx).

* **Строка на ИИН**: последнее, что ответил Sapar, — им отвечаем, когда обновление не просили или Sapar молчит.
  months — {"2026-11": {"status", "signed_at", "checked_at"}}; ни ФИО, ни сумм, ни номеров документов.
* **accounts** — пары [ID водителя, парк] из CRM: по ним открывается карточка во Fleet. NULL — CRM ещё не отвечала,
  пустой список — ответила, что водителя нет.
* Провайдера и даты перехода здесь нет: они в общем кеше карточек fleet_edm_card_providers.
* Строка живёт, пока о водителе спрашивают: через STATE_DAYS после последнего вопроса её убирает суточная чистка.
"""

_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS driver_edo_states (
        iin                  VARCHAR(12) PRIMARY KEY,
        months               JSONB NOT NULL DEFAULT '{}'::jsonb,
        accounts             JSONB,
        accounts_checked_at  TIMESTAMPTZ,
        updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_driver_edo_states_updated ON driver_edo_states (updated_at);",
]


def init_driver_edo_schema(cursor):
    for statement in _STATEMENTS:
        cursor.execute(statement)
