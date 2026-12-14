"""«Итоги года»: показ по сезонам — общий выключатель и люди, которым итоги скрыты (владелец 14.12.2026).

year_review_settings — включён ли показ сотрудникам в сезоне `year`. Строки нет — выключен: сначала админ
сверяет список «Кому показываются» (Ивенты → Итоги года), потом включает.
year_review_hidden — кому админ скрыл итоги сезона `year`: человек из правила аудитории, которому
итоги не нужны. По сезонам — скрытие одного года не переходит на следующий.
year_review_included — кому админ включил итоги вручную, хотя правило его не берёт (владелец 15.12.2026: «почему у
супервайзера … его нету?» → «да сделай»: причина при поиске и включение вручную). Тоже по сезонам.
DDL разворачивает db/schema.py (_init_year_review_schema_tx) своим SAVEPOINT'ом.
"""

STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS year_review_settings (
        year INTEGER PRIMARY KEY,
        enabled BOOLEAN NOT NULL DEFAULT FALSE,
        updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        updated_at TIMESTAMP NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS year_review_hidden (
        year INTEGER NOT NULL,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        hidden_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        hidden_at TIMESTAMP NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'),
        PRIMARY KEY (year, user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS year_review_included (
        year INTEGER NOT NULL,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        included_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        included_at TIMESTAMP NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'),
        PRIMARY KEY (year, user_id)
    )
    """,
)


def init_year_review_schema(cursor):
    """Разворачивает таблицы показа. Курсор из _init_db, транзакцией правит вызывающий."""
    for statement in STATEMENTS:
        cursor.execute(statement)
