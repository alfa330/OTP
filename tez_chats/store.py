# -*- coding: utf-8 -*-
"""SQL «Чатов Тез» поверх готового курсора: отметки сторожа, аренда, авторы, секрет вебхука.

Сама переписка лежит в общих таблицах «Архивных чатов» (wazzup_messages, wazzup_chats) с
account='tez' и пишется их же методом db.store_wazzup_messages — здесь только своё.
"""

import secrets

from . import ACCOUNT

STATE_TABLE = 'tez_chats_state'

MARK_CHATS_SINCE = 'chats_since'          # unix lastTime самого свежего чата, уже прочитанного сторожем
MARK_BACKFILL_DONE = 'backfill_done'      # первая загрузка истории закончена ('1')
MARK_WEBHOOK_SECRET = 'webhook_secret'    # секрет пути вебхука ChatApp
MARK_WEBHOOK_URL = 'webhook_url'          # адрес, который подключён в ChatApp (для экрана настройки)
MARK_WEBHOOK_AT = 'webhook_last_at'       # когда пришло последнее событие вебхука (ISO)
MARK_CLEANUP_DAY = 'cleanup_day'          # день последней уборки отметок чатов
MARK_QUICK_AT = 'quick_responses_at'      # unix-время последнего обновления копии быстрых ответов ChatApp
LEASE_NAME = 'sync_lease'


READ_TABLE = 'tez_chats_read'


def init_schema(cursor):
    cursor.execute(f"""
        CREATE TABLE IF NOT EXISTS {STATE_TABLE} (
            name TEXT PRIMARY KEY,
            value TEXT,
            holder TEXT,
            leased_until TIMESTAMPTZ,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    # До какого lastTime ChatApp чат уже прочитан сторожем. Время последнего сообщения в архиве для
    # этого не годится: чат, где после окна истории были только служебные события ChatApp, строк в
    # архиве не оставляет и перечитывался бы каждый прогон.
    cursor.execute(f"""
        CREATE TABLE IF NOT EXISTS {READ_TABLE} (
            channel_id TEXT NOT NULL,
            chat_id TEXT NOT NULL,
            last_time BIGINT NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (channel_id, chat_id)
        )
    """)
    from . import quick_responses
    quick_responses.init_schema(cursor)


def read_marks(cursor, chat_keys):
    """(канал, чат) → lastTime ChatApp, до которого чат прочитан."""
    keys = [(str(c), str(k)) for c, k in chat_keys]
    if not keys:
        return {}
    cursor.execute(f"""
        SELECT r.channel_id, r.chat_id, r.last_time
          FROM {READ_TABLE} r
          JOIN unnest(%s::text[], %s::text[]) AS k(channel_id, chat_id)
            ON k.channel_id = r.channel_id AND k.chat_id = r.chat_id
    """, ([k[0] for k in keys], [k[1] for k in keys]))
    return {(row[0], row[1]): int(row[2]) for row in cursor.fetchall()}


def set_read_mark(cursor, channel_id, chat_id, last_time):
    cursor.execute(f"""
        INSERT INTO {READ_TABLE} (channel_id, chat_id, last_time, updated_at) VALUES (%s, %s, %s, now())
        ON CONFLICT (channel_id, chat_id) DO UPDATE SET
            last_time = GREATEST({READ_TABLE}.last_time, EXCLUDED.last_time), updated_at = now()
    """, (str(channel_id), str(chat_id), int(last_time)))


def cleanup_read_marks(cursor, days):
    """Отметки чатов, молчащих дольше срока архива: при новом сообщении чат прочитается заново."""
    cursor.execute(f"DELETE FROM {READ_TABLE} WHERE updated_at < now() - make_interval(days => %s)", (int(days),))
    return cursor.rowcount


def get_marks(cursor):
    cursor.execute(f"SELECT name, value FROM {STATE_TABLE} WHERE name <> %s", (LEASE_NAME,))
    return {row[0]: row[1] for row in cursor.fetchall()}


def set_mark(cursor, name, value):
    cursor.execute(f"""
        INSERT INTO {STATE_TABLE} (name, value, updated_at) VALUES (%s, %s, now())
        ON CONFLICT (name) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
    """, (name, None if value is None else str(value)))


def take_lease(cursor, holder, seconds):
    """Аренда прогона сторожа: True — прогон наш. Фон идёт в нескольких процессах (api ×2 и worker
    в облаке), а ChatApp и база не должны получать каждый запрос втрое. Аренда истекает сама —
    упавший процесс её не держит."""
    cursor.execute(f"""
        INSERT INTO {STATE_TABLE} (name, holder, leased_until, updated_at)
        VALUES (%s, %s, now() + make_interval(secs => %s), now())
        ON CONFLICT (name) DO UPDATE SET holder = EXCLUDED.holder,
               leased_until = EXCLUDED.leased_until, updated_at = now()
         WHERE {STATE_TABLE}.leased_until IS NULL OR {STATE_TABLE}.leased_until < now()
            OR {STATE_TABLE}.holder = EXCLUDED.holder
        RETURNING holder
    """, (LEASE_NAME, holder, int(seconds)))
    row = cursor.fetchone()
    return bool(row and row[0] == holder)


def release_lease(cursor, holder):
    cursor.execute(f"UPDATE {STATE_TABLE} SET leased_until = NULL WHERE name = %s AND holder = %s",
                   (LEASE_NAME, holder))


def webhook_secret(cursor, create=False):
    """Секрет пути вебхука ChatApp; create — завести, если его ещё нет (при подключении)."""
    cursor.execute(f"SELECT value FROM {STATE_TABLE} WHERE name = %s", (MARK_WEBHOOK_SECRET,))
    row = cursor.fetchone()
    if row and row[0]:
        return row[0]
    if not create:
        return None
    value = secrets.token_urlsafe(24)
    cursor.execute(f"""
        INSERT INTO {STATE_TABLE} (name, value, updated_at) VALUES (%s, %s, now())
        ON CONFLICT (name) DO NOTHING
    """, (MARK_WEBHOOK_SECRET, value))
    cursor.execute(f"SELECT value FROM {STATE_TABLE} WHERE name = %s", (MARK_WEBHOOK_SECRET,))
    return cursor.fetchone()[0]


def rotate_webhook_secret(cursor):
    """Новый секрет пути вебхука (переподключение со сменой секрета): прежний сразу недействителен."""
    value = secrets.token_urlsafe(24)
    cursor.execute(f"""
        INSERT INTO {STATE_TABLE} (name, value, updated_at) VALUES (%s, %s, now())
        ON CONFLICT (name) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
    """, (MARK_WEBHOOK_SECRET, value))
    return value


def employee_names(cursor):
    """id сотрудника ChatApp → имя для подписи над пузырём: ФИО из users, если сотрудник привязан
    к нашему человеку, иначе имя из кабинета ChatApp."""
    cursor.execute("""
        SELECT m.employee_id, COALESCE(NULLIF(BTRIM(u.name), ''), NULLIF(BTRIM(m.employee_name), ''))
          FROM chatapp_operator_map m
          LEFT JOIN users u ON u.id = m.user_id
    """)
    return {int(row[0]): row[1] for row in cursor.fetchall() if row[1]}


def seed_author_map(cursor):
    """Привязка авторов «Чатов Тез» (wazzup_operator_map, ключ 'ca:<id сотрудника>') — из уже
    сделанной привязки сотрудников ChatApp к нашим людям (раздел «Чаты ChatApp», автопривязка по ФИО).
    Ручной выбор в самой wazzup_operator_map не перетирается."""
    cursor.execute("""
        INSERT INTO wazzup_operator_map (author_id, author_name, user_id, is_bot, updated_at, account)
        SELECT 'ca:' || m.employee_id, m.employee_name, m.user_id, m.is_bot, now(), %s
          FROM chatapp_operator_map m
        ON CONFLICT (author_id) DO UPDATE SET
            author_name = COALESCE(EXCLUDED.author_name, wazzup_operator_map.author_name),
            user_id = COALESCE(wazzup_operator_map.user_id, EXCLUDED.user_id),
            is_bot = wazzup_operator_map.is_bot OR EXCLUDED.is_bot
         WHERE wazzup_operator_map.account = EXCLUDED.account
    """, (ACCOUNT,))
    return cursor.rowcount


def dial_authors(cursor, message_ids):
    """Шаблоны автообзвона Тез (dial_list_wa_messages): id сообщения ChatApp → (ключ автора, имя).

    Шаблон уходит нашим приложением, и в ChatApp его автор — владелец кабинета; кто нажал «Отправить»
    в iCORE Phone, знает только журнал автообзвона."""
    ids = sorted({str(value) for value in message_ids if value})
    if not ids:
        return {}
    cursor.execute("SELECT to_regclass('dial_list_wa_messages') IS NOT NULL")
    if not cursor.fetchone()[0]:
        return {}
    cursor.execute("""
        SELECT w.provider_message_id, w.operator_id, u.name
          FROM dial_list_wa_messages w
          LEFT JOIN users u ON u.id = w.operator_id
         WHERE w.provider_message_id = ANY(%s) AND w.operator_id IS NOT NULL
    """, (ids,))
    return {row[0]: (f'icore:{int(row[1])}', row[2]) for row in cursor.fetchall()}


def drop_stale_waiting(cursor, channel_id, chat_id, before):
    """Чат прочитан сторожем впервые: неотвеченные входящие старше before из «ждут ответа» уходят.

    Триггер wazzup_track_unread считает ожидающим любое входящее, которое ложится в архив без ответа
    после него, — и загрузка истории за 45 дней сделала бы ожидающими все старые чаты, где последним
    писал водитель. Порядок блокировок тот же, что у триггера: строка счётчика, потом его сообщения.
    last_inbound_id — самое новое из оставшихся: история, дочитанная после свежего сообщения из вебхука,
    сдвинула его на старое, а по нему «Ответ не нужен» сверяет, что оператор видел последнее.
    Возвращает число снятых сообщений."""
    params = {'account': ACCOUNT, 'channel': str(channel_id), 'chat': str(chat_id), 'before': before}
    cursor.execute("""
        SELECT 1 FROM wazzup_chat_read_state
         WHERE account = %(account)s AND channel_id = %(channel)s AND chat_id = %(chat)s FOR UPDATE
    """, params)
    if not cursor.fetchone():
        return 0
    cursor.execute("""
        DELETE FROM wazzup_unanswered_messages
         WHERE account = %(account)s AND channel_id = %(channel)s AND chat_id = %(chat)s
           AND sent_at < %(before)s
    """, params)
    removed = cursor.rowcount
    cursor.execute("""
        UPDATE wazzup_chat_read_state s
           SET unread_count = w.n, last_inbound_id = COALESCE(w.newest, s.last_inbound_id),
               revision = s.revision + 1, updated_at = now()
          FROM (SELECT COUNT(*)::int AS n,
                       (array_agg(message_id ORDER BY sent_at DESC, message_id DESC))[1] AS newest
                  FROM wazzup_unanswered_messages
                 WHERE account = %(account)s AND channel_id = %(channel)s AND chat_id = %(chat)s) w
         WHERE s.account = %(account)s AND s.channel_id = %(channel)s AND s.chat_id = %(chat)s
           AND (s.unread_count <> w.n OR s.last_inbound_id IS DISTINCT FROM COALESCE(w.newest, s.last_inbound_id))
    """, params)
    return removed


def chats_with_open_outbound(cursor, minutes):
    """Чаты, где наше исходящее за последние minutes минут ещё не дошло до «прочитано» или «ошибки»:
    статус доставки меняет сообщение, а не время чата, и сторож иначе его не увидел бы."""
    cursor.execute("""
        SELECT DISTINCT channel_id, chat_id
          FROM wazzup_messages
         WHERE account = %s AND is_echo AND NOT is_deleted
           AND dt >= now() - make_interval(mins => %s)
           AND COALESCE(status, '') NOT IN ('read', 'error')
    """, (ACCOUNT, int(minutes)))
    return [(row[0], row[1]) for row in cursor.fetchall()]


def chats_sending(cursor, seconds):
    """Чаты, где отправка из iCORE ещё ждёт ответа ChatApp (outbox 'sending' моложе seconds секунд)."""
    cursor.execute("""
        SELECT DISTINCT channel_id, chat_id
          FROM wazzup_pilot_outbox
         WHERE account = %s AND state = 'sending'
           AND created_at >= now() - make_interval(secs => %s)
    """, (ACCOUNT, int(seconds)))
    return {(row[0], row[1]) for row in cursor.fetchall()}


def mark_deleted(cursor, message_ids):
    """Событие удаления ChatApp: строки сообщения помечаются удалёнными, текст остаётся (как у Wazzup)."""
    ids = sorted({str(value) for value in message_ids if value})
    if not ids:
        return []
    cursor.execute("""
        UPDATE wazzup_messages SET is_deleted = TRUE
         WHERE account = %s AND message_id = ANY(%s) AND NOT is_deleted
        RETURNING channel_id, chat_id
    """, (ACCOUNT, ids))
    return sorted({(row[0], row[1]) for row in cursor.fetchall()})


def settle_outbox(cursor, request_id, message_id):
    """Эхо нашей отправки с меткой tracking пришло раньше ответа ChatApp на POST (или ответ потерялся):
    запись outbox узнаёт id своего сообщения — «Проверить» у пузыря и автор в ленте работают."""
    cursor.execute("""
        UPDATE wazzup_pilot_outbox SET message_id = %s, state = 'sent', error_code = NULL,
               error_message = NULL, updated_at = now()
         WHERE request_id = %s::uuid AND account = %s AND message_id IS NULL
           AND state IN ('sending', 'unknown')
    """, (message_id, request_id, ACCOUNT))
    return cursor.rowcount


def chat_phone(cursor, channel_id, chat_id):
    cursor.execute("SELECT contact_phone FROM wazzup_chats WHERE account = %s AND channel_id = %s AND chat_id = %s",
                   (ACCOUNT, channel_id, chat_id))
    row = cursor.fetchone()
    return row[0] if row else None
