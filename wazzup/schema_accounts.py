"""Ограничение account у таблиц режима обработки: «Верификаторы» ('op') и «Чаты Тез» ('tez').

Заметки и вложения заводились, когда писать из iCORE можно было только в аккаунте «op», и их
таблицы держали это ограничением CHECK (account='op'). С «Чатами Тез» (18.12.2026) обработка есть
и у 'tez' — прежнее ограничение заменяется на PROCESSING_CHECK. Идемпотентно: при каждом старте
ничего не меняет, если ограничение уже новое.
"""

PROCESSING_CHECK = "account IN ('op','tez')"


def widen_account_check(cursor, table):
    """Снять CHECK на account без 'tez' и поставить PROCESSING_CHECK, если ограничения на account нет."""
    cursor.execute(f"""
        DO $$
        DECLARE c RECORD;
        BEGIN
            FOR c IN SELECT conname FROM pg_constraint
                      WHERE conrelid = '{table}'::regclass AND contype = 'c'
                        AND pg_get_constraintdef(oid) ~ 'account'
                        AND pg_get_constraintdef(oid) !~ 'tez'
            LOOP
                EXECUTE format('ALTER TABLE {table} DROP CONSTRAINT %I', c.conname);
            END LOOP;
            IF NOT EXISTS (SELECT 1 FROM pg_constraint
                            WHERE conrelid = '{table}'::regclass AND contype = 'c'
                              AND pg_get_constraintdef(oid) ~ 'account') THEN
                ALTER TABLE {table} ADD CONSTRAINT {table}_account_processing CHECK ({PROCESSING_CHECK});
            END IF;
        END $$;
    """)
