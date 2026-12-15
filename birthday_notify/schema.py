# -*- coding: utf-8 -*-
"""Таблицы отбивки о днях рождения (IC-2). Только CREATE … IF NOT EXISTS — повторный запуск ничего не меняет."""

DDL = [
    # Выбор человека: о днях рождения в каких группах ему писать. Строка есть — включено. Кто вправе получать, решается
    # при отправке (работает, Telegram привязан, группа активна и в его периметре) — снятые права гасят отбивку без
    # чистки этой таблицы. Группы не удаляют, а архивируют: строка архивной группы молчит и оживает вместе с ней.
    """
    CREATE TABLE IF NOT EXISTS birthday_notify_groups (
        user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        group_id    INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
        created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, group_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_birthday_notify_groups_group ON birthday_notify_groups (group_id)",
    # Журнал: кому о чьём дне рождения уже написали в этот день — повторный заход его не повторяет. sent — Telegram
    # принял; dropped — отказал навсегда (чата нет, бот заблокирован): повтор не поможет, а экран «Уведомлений» по
    # этой строке скажет человеку, что бот не может ему написать. Сбой сети и 429 не пишутся — их повторит следующий
    # заход. chat_id — куда писали: привязал Telegram заново — старый отказ уже не про него. Хранится 30 дней.
    """
    CREATE TABLE IF NOT EXISTS birthday_notify_sent (
        user_id      INTEGER NOT NULL,
        employee_id  INTEGER NOT NULL,
        day          DATE NOT NULL,
        chat_id      BIGINT,
        state        VARCHAR(16) NOT NULL CHECK (state IN ('sent', 'dropped')),
        error        TEXT,
        sent_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, employee_id, day)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_birthday_notify_sent_day ON birthday_notify_sent (day)",
    "CREATE INDEX IF NOT EXISTS idx_birthday_notify_sent_user ON birthday_notify_sent (user_id, sent_at DESC)",
    # Присылать ли отбивку самому человеку в личные сообщения (владелец 15.12.2026: «так же личная возможность
    # получать отбивки»). Строки нет — присылать: так было с первого дня, и выбравшие группы раньше этой настройки
    # получают как прежде.
    """
    CREATE TABLE IF NOT EXISTS birthday_notify_settings (
        user_id     INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        personal    BOOLEAN NOT NULL DEFAULT TRUE,
        updated_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # Группы Telegram, куда отбивка о днях рождения выбранных человеком групп уходит ещё (владелец 15.12.2026:
    # «возможность выбирать группы в которые будет отправляться отбивка»). Выбирают только группу, где состоят и бот,
    # и сам человек, — это проверяет Telegram при выборе. title — название на момент выбора: им подписан выбор, когда
    # бота из группы уже убрали. Ссылки на реестр чатов бота нет намеренно: бота могут выгнать, а выбор должен
    # остаться на экране, чтобы его можно было снять.
    """
    CREATE TABLE IF NOT EXISTS birthday_notify_chats (
        user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        chat_id     BIGINT NOT NULL,
        title       TEXT,
        created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, chat_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_birthday_notify_chats_chat ON birthday_notify_chats (chat_id)",
    # Журнал отправок в группы Telegram: о каждом имениннике группа узнаёт раз в день, сколько бы человек её ни
    # выбрали. sent и dropped — как в личном журнале; последний отказ экран показывает у выбранной группы.
    """
    CREATE TABLE IF NOT EXISTS birthday_notify_chat_sent (
        chat_id      BIGINT NOT NULL,
        employee_id  INTEGER NOT NULL,
        day          DATE NOT NULL,
        state        VARCHAR(16) NOT NULL CHECK (state IN ('sent', 'dropped')),
        error        TEXT,
        sent_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (chat_id, employee_id, day)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_birthday_notify_chat_sent_day ON birthday_notify_chat_sent (day)",
    "CREATE INDEX IF NOT EXISTS idx_birthday_notify_chat_sent_chat ON birthday_notify_chat_sent (chat_id, sent_at DESC)",
]


def init_birthday_notify_schema(cursor):
    for statement in DDL:
        cursor.execute(statement)
