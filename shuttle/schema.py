# -*- coding: utf-8 -*-
"""Схема раздела «Шаттл» — доска СЗоК для регистраций водителей в тарифе.

Разворачивается при старте из Database._init_db через init_shuttle_schema(cursor)
своим SAVEPOINT'ом. Идемпотентно: CREATE TABLE / INDEX IF NOT EXISTS.

Само обращение здесь не хранится: его заводят в «Обращениях» (тематика
shuttle_registration, crm/scenarios.py), и оно лежит в crm_tickets со всеми
ответами. Раздел хранит только то, что знает он один, — выгрузки:

    shuttle_exports        одна строка на нажатие «Выгрузить»: кто, когда,
                           сколько. Она же — строка журнала, и откат
                           суперадмина пишется в неё же (кто и когда откатил)
    shuttle_export_items   какие обращения ушли в эту выгрузку

«Новое» = обращение тематики, у которого нет ЖИВОЙ строки в
shuttle_export_items. Откат не удаляет строки, а гасит их (active = FALSE):
журнал продолжает знать, что было в откатанной выгрузке, и файл её можно
скачать снова, а обращения вернулись в «Новые» и уйдут в следующую.

Частичный уникальный индекс по ticket_id среди живых строк — не оптимизация, а
правило: обращение не может сидеть в двух живых выгрузках. Два супервайзера
нажали «Выгрузить» одновременно — второй получит только то, что не успел
забрать первый (INSERT … ON CONFLICT DO NOTHING в queries.export_new).
"""

_NOW = "(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')"

_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS shuttle_exports (
        id                   SERIAL PRIMARY KEY,
        created_by           INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_by_name      VARCHAR(255),
        created_at           TIMESTAMP NOT NULL DEFAULT %(now)s,
        -- Сколько обращений ушло в файл. Хранится, а не считается по
        -- shuttle_export_items: обращение могут удалить из «Обращений»
        -- (строка уйдёт каскадом), а журнал должен помнить, сколько было.
        items_count          INTEGER NOT NULL DEFAULT 0,
        rolled_back_at       TIMESTAMP,
        rolled_back_by       INTEGER REFERENCES users(id) ON DELETE SET NULL,
        rolled_back_by_name  VARCHAR(255)
    )
    """ % {'now': _NOW},
    """
    CREATE TABLE IF NOT EXISTS shuttle_export_items (
        export_id  INTEGER NOT NULL REFERENCES shuttle_exports(id) ON DELETE CASCADE,
        ticket_id  INTEGER NOT NULL REFERENCES crm_tickets(id) ON DELETE CASCADE,
        active     BOOLEAN NOT NULL DEFAULT TRUE,
        PRIMARY KEY (export_id, ticket_id)
    )
    """,
    # Правило «одна живая выгрузка на обращение» и заодно индекс, по которому
    # доска отличает новое от обработанного (LEFT JOIN … ON ticket_id AND active).
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_shuttle_export_items_active
        ON shuttle_export_items(ticket_id)
        WHERE active
    """,
    # Журнал — от свежих выгрузок к старым.
    """
    CREATE INDEX IF NOT EXISTS idx_shuttle_exports_recent
        ON shuttle_exports(created_at DESC, id DESC)
    """,
]


def _is_table(statement):
    return 'CREATE TABLE' in statement.upper()


def init_shuttle_schema(cursor):
    """Таблицы → индексы. crm_tickets к этому моменту уже есть: схема
    «Обращений» разворачивается раньше (Database._init_db)."""
    for statement in _STATEMENTS:
        if _is_table(statement):
            cursor.execute(statement)
    for statement in _STATEMENTS:
        if not _is_table(statement):
            cursor.execute(statement)


def schema_is_ready(cursor):
    # Без схемы — по search_path: на проде это public, в тестах — своя схема.
    cursor.execute("SELECT to_regclass('shuttle_export_items') IS NOT NULL")
    row = cursor.fetchone()
    return bool(row and row[0])
