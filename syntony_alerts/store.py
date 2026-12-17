"""SQL отбивки «ИИ Syntony не зарегистрировал водителя» поверх готового курсора. Ни сети, ни
правил: что считать случаем, решает service.py.

Очередь делят несколько процессов (поды api и worker): строку берут в аренду одним UPDATE …
FOR UPDATE SKIP LOCKED, сеть идёт при закрытой транзакции, брошенная аренда кончается сама.
"""

from collections import defaultdict
from datetime import timedelta

from syntony_chats.sync import MARK_CONVERSATIONS

from . import rules

ALERT_LEASE = '3 minutes'        # расшифровка голосового — до минуты, проверка отказа — ещё до минуты
DELIVERY_LEASE = '2 minutes'
MAX_DECIDE_ATTEMPTS = 5
CONTEXT_LIMIT = 80               # сообщений переписки до случая
REPLY_WITHIN = timedelta(days=3)  # ответ сотрудника позже — уже про другое

_ALERT_COLUMNS = (
    'id', 'conversation_id', 'message_id', 'kind', 'detail', 'certain', 'event_at', 'ai_text', 'state', 'topic',
    'park', 'channel_phone', 'phone', 'contact_name', 'client_text', 'summary', 'reason', 'repeats',
    'human_reply_at', 'human_name',
)


def _row(columns, values):
    return dict(zip(columns, values)) if values is not None else None


# ── Очередь случаев ─────────────────────────────────────────────────────────
def add_candidate(cursor, *, source_key, conversation_id, kind, detail, event_at, certain=False,
                  message_id=None, ai_text=None, summary=None, reason=None):
    """Завести случай. Повтор того же события — ничего. Вернёт True, если строка новая.

    WHERE NOT EXISTS перед ON CONFLICT: снимок диалога приходит с каждым его сообщением, и без
    него каждая передача сжигала бы номера последовательности."""
    cursor.execute("""
        INSERT INTO syntony_ai_alerts (source_key, conversation_id, message_id, kind, detail, certain, event_at, ai_text,
                                       summary, reason)
        SELECT %(source_key)s, %(conversation_id)s, %(message_id)s, %(kind)s, %(detail)s, %(certain)s, %(event_at)s,
               %(ai_text)s, %(summary)s, %(reason)s
         WHERE NOT EXISTS (SELECT 1 FROM syntony_ai_alerts WHERE source_key = %(source_key)s)
        ON CONFLICT (source_key) DO NOTHING
    """, {'source_key': source_key, 'conversation_id': conversation_id, 'message_id': message_id, 'kind': kind,
          'detail': detail, 'certain': certain, 'event_at': event_at, 'ai_text': ai_text,
          'summary': summary or None, 'reason': reason or None})
    return cursor.rowcount > 0


def claim_candidate(cursor):
    """Взять один неразобранный случай в аренду → строка или None."""
    cursor.execute("""
        UPDATE syntony_ai_alerts SET lease_until = now() + interval '{lease}', attempts = attempts + 1
         WHERE id = (SELECT id FROM syntony_ai_alerts
                      WHERE state = 'new' AND attempts < %s AND (lease_until IS NULL OR lease_until < now())
                      ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING {columns}
    """.format(lease=ALERT_LEASE, columns=', '.join(_ALERT_COLUMNS)), (MAX_DECIDE_ATTEMPTS,))
    return _row(_ALERT_COLUMNS, cursor.fetchone())


def get_alert(cursor, alert_id):
    cursor.execute('SELECT %s FROM syntony_ai_alerts WHERE id = %%s' % ', '.join(_ALERT_COLUMNS), (alert_id,))
    return _row(_ALERT_COLUMNS, cursor.fetchone())


def set_state(cursor, alert_id, state):
    cursor.execute('UPDATE syntony_ai_alerts SET state = %s, lease_until = NULL WHERE id = %s', (state, alert_id))


def save_check(cursor, alert_id, verdict):
    """Что сказала модель об отказе (judge.Verdict); None — не ответила: спросим ещё раз позже."""
    cursor.execute('UPDATE syntony_ai_alerts SET checked_at = now(), check_refused = %s, check_why = %s WHERE id = %s',
                   (verdict.refused, verdict.why or None, alert_id) if verdict is not None else (None, None, alert_id))


def next_unchecked(cursor, since):
    """Отказ из таблицы, которого модель ещё не видела, — свежие первыми. Не ответила — через час снова."""
    cursor.execute("""
        SELECT {columns} FROM syntony_ai_alerts
         WHERE state = 'alert' AND kind = %s AND check_refused IS NULL AND event_at >= %s
           AND (checked_at IS NULL OR checked_at < now() - interval '1 hour')
         ORDER BY event_at DESC LIMIT 1
    """.format(columns=', '.join(_ALERT_COLUMNS)), (rules.KIND_REFUSAL, since))
    return _row(_ALERT_COLUMNS, cursor.fetchone())


def forget_checks(cursor, since):
    """Поменялся вопрос модели — подтверждённые ею отказы с момента since она прочтёт заново → сколько."""
    cursor.execute("UPDATE syntony_ai_alerts SET checked_at = NULL, check_refused = NULL, check_why = NULL "
                   "WHERE state = 'alert' AND kind = %s AND event_at >= %s AND checked_at IS NOT NULL",
                   (rules.KIND_REFUSAL, since))
    return cursor.rowcount


def lock_conversation(cursor, conversation_id):
    """Решения по одному диалогу — по очереди: ИИ шлёт два-три сообщения в одну секунду, и два
    процесса завели бы по уведомлению."""
    cursor.execute("SELECT pg_advisory_xact_lock(hashtext('syntony-ai-alert'), hashtext(%s))", (conversation_id,))


def recent_alert(cursor, *, conversation_id, kind, event_at, exclude_id):
    """Уже бывший случай того же вида в этом чате за последние 12 часов → строка или None."""
    cursor.execute("""
        SELECT {columns} FROM syntony_ai_alerts
         WHERE state = 'alert' AND conversation_id = %s AND kind = %s AND id <> %s
           AND event_at > %s AND event_at <= %s
         ORDER BY event_at DESC LIMIT 1
    """.format(columns=', '.join(_ALERT_COLUMNS)),
        (conversation_id, kind, exclude_id, event_at - rules.REPEAT_WINDOW, event_at + rules.REPEAT_WINDOW))
    return _row(_ALERT_COLUMNS, cursor.fetchone())


def note_repeat(cursor, alert_id, *, summary=None, reason=None):
    """Повтор к прежнему случаю. Краткое содержание и причина приходят со снимком диалога и могут
    опоздать за самим ответом ИИ — дописываются, если их ещё нет."""
    cursor.execute("""
        UPDATE syntony_ai_alerts
           SET repeats = repeats + 1, summary = COALESCE(summary, %s), reason = COALESCE(reason, %s)
         WHERE id = %s
    """, (summary or None, reason or None, alert_id))


def confirm(cursor, alert_id, **fields):
    """Случай подтверждён: тема, водитель, слова — и очередь отправки в подписанные группы."""
    names = ('topic', 'park', 'channel_phone', 'phone', 'contact_name', 'client_text', 'summary', 'reason')
    cursor.execute(
        "UPDATE syntony_ai_alerts SET state = 'alert', lease_until = NULL, %s WHERE id = %%s"
        % ', '.join('%s = %%s' % name for name in names),
        [fields.get(name) or None for name in names] + [alert_id])


def queue_deliveries(cursor, alert_id, kind):
    """Отправка во все привязанные группы, которым нужен этот вид случаев → сколько."""
    cursor.execute("""
        INSERT INTO syntony_ai_alert_deliveries (alert_id, chat_id)
        SELECT %s, chat_id FROM syntony_ai_alert_chats WHERE %s = ANY(kinds)
        ON CONFLICT DO NOTHING
    """, (alert_id, kind))
    return cursor.rowcount


def number_today(cursor, alert):
    """Который это случай такого вида за сутки Алматы — вместе с ним самим."""
    cursor.execute("""
        SELECT count(*) FROM syntony_ai_alerts
         WHERE state = 'alert' AND kind = %s AND event_at >= %s AND event_at <= %s AND id <= %s
    """, (alert['kind'], rules.day_start(alert['event_at']), alert['event_at'], alert['id']))
    return cursor.fetchone()[0] or 1


# ── Переписка Syntony ───────────────────────────────────────────────────────
_CONVERSATION_COLUMNS = ('id', 'park_name', 'channel_id', 'channel_phone', 'contact_phone', 'contact_name',
                         'contact_external_id', 'assigned_kind', 'handoff')
_MESSAGE_COLUMNS = ('id', 'direction', 'sender_type', 'content_type', 'text', 'created_at')


def get_conversation(cursor, conversation_id):
    cursor.execute('SELECT %s FROM syntony_chat_conversations WHERE id = %%s' % ', '.join(_CONVERSATION_COLUMNS),
                   (conversation_id,))
    return _row(_CONVERSATION_COLUMNS, cursor.fetchone())


def load_messages(cursor, conversation_id, until, limit=CONTEXT_LIMIT):
    """Переписка диалога за сутки до момента until — последние limit сообщений, старые первыми.
    Удалённое водителем и не ушедшее — не слова переписки."""
    cursor.execute("""
        SELECT {columns} FROM syntony_chat_messages
         WHERE conversation_id = %s AND created_at >= %s AND created_at <= %s AND delete_scope IS NULL
         ORDER BY created_at DESC, id DESC LIMIT %s
    """.format(columns=', '.join(_MESSAGE_COLUMNS)),
        (conversation_id, until - rules.CONTEXT_WINDOW, until, limit))
    return [_row(_MESSAGE_COLUMNS, row) for row in reversed(cursor.fetchall())]


def snapshots_are_fresh(cursor):
    """Сторож API истории недавно обновил снимки диалогов (раз в 3 минуты, отметка — минус 5):
    иначе «нет ответа» может означать «ответ до нас ещё не доехал»."""
    cursor.execute("SELECT mark >= now() - interval '12 minutes' FROM syntony_chat_sync_marks WHERE name = %s",
                   (MARK_CONVERSATIONS,))
    row = cursor.fetchone()
    return bool(row and row[0])


def silent_conversations(cursor, now, limit=200):
    """Чаты у ИИ, где последнее слово — водителя, и оно ждёт дольше положенного →
    [(id диалога, когда написал, id номера)]. Открытая передача — не молчание: её ждёт сотрудник."""
    cursor.execute("""
        SELECT c.id, c.last_inbound_at, c.channel_id FROM syntony_chat_conversations c
         WHERE c.last_message_at >= %s AND c.last_message_at <= %s
           AND c.status = 'active' AND c.assigned_kind = 'ai' AND c.last_inbound_at >= c.last_message_at
           AND ((c.handoff ->> 'requestedAt') IS NULL OR (c.handoff ->> 'resolvedAt') IS NOT NULL)
         ORDER BY c.last_message_at LIMIT %s
    """, (now - rules.FRESH_FOR, now - rules.SILENT_AFTER, limit))
    return cursor.fetchall()


def fill_human_replies(cursor, since):
    """Первый ответ сотрудника после случая — для таблицы: ответили или водитель потерян. since —
    случаи с какого момента проверять."""
    cursor.execute("""
        UPDATE syntony_ai_alerts a SET human_reply_at = r.created_at, human_name = r.author_name
          FROM (SELECT DISTINCT ON (x.id) x.id, m.created_at, m.author_name
                  FROM syntony_ai_alerts x
                  JOIN syntony_chat_messages m
                    ON m.conversation_id = x.conversation_id AND m.created_at > x.event_at
                   AND m.created_at <= x.event_at + %s
                   AND m.direction = 'outbound' AND m.sender_type = 'human'
                 WHERE x.state = 'alert' AND x.human_reply_at IS NULL AND x.event_at >= %s
                 ORDER BY x.id, m.created_at) r
         WHERE a.id = r.id
    """, (REPLY_WITHIN, since))
    return cursor.rowcount


# ── Прошлые дни (history.py) ────────────────────────────────────────────────
def oldest_message(cursor):
    """Самое раннее сообщение в базе — с него таблица и может быть полной."""
    cursor.execute('SELECT min(created_at) FROM syntony_chat_messages')
    return cursor.fetchone()[0]


def first_case_at(cursor):
    """Когда отбивка завела первую строку — с этого момента она видит случаи сама."""
    cursor.execute('SELECT min(created_at) FROM syntony_ai_alerts')
    return cursor.fetchone()[0]


_ANSWER_COLUMNS = ('id', 'conversation_id', 'direction', 'sender_type', 'text', 'created_at', 'delete_scope')


def ai_answers(cursor, start, end):
    """Ответы ИИ за [start, end)."""
    cursor.execute("""
        SELECT {columns} FROM syntony_chat_messages
         WHERE created_at >= %s AND created_at < %s AND direction = 'outbound' AND sender_type = 'ai'
           AND text <> '' AND delete_scope IS NULL
    """.format(columns=', '.join(_ANSWER_COLUMNS)), (start, end))
    return [_row(_ANSWER_COLUMNS, row) for row in cursor.fetchall()]


def handoff_snapshots(cursor, since):
    """Последняя передача каждого диалога, в котором писали с момента since."""
    cursor.execute("""
        SELECT id, handoff FROM syntony_chat_conversations
         WHERE last_message_at >= %s AND (handoff ->> 'requestedAt') IS NOT NULL
    """, (since,))
    return [{'id': row[0], 'handoff': row[1]} for row in cursor.fetchall()]


def known_sources(cursor, source_keys):
    cursor.execute('SELECT source_key FROM syntony_ai_alerts WHERE source_key = ANY(%s)', (list(source_keys),))
    return {row[0] for row in cursor.fetchall()}


def get_conversations(cursor, ids):
    """{id: диалог} — сразу несколько."""
    cursor.execute('SELECT %s FROM syntony_chat_conversations WHERE id = ANY(%%s)' % ', '.join(_CONVERSATION_COLUMNS),
                   (list(ids),))
    return {row[0]: _row(_CONVERSATION_COLUMNS, row) for row in cursor.fetchall()}


def load_messages_of(cursor, ids, start, end):
    """{id диалога: переписка за [start, end), старые первыми} — сразу несколько диалогов."""
    cursor.execute("""
        SELECT conversation_id, {columns} FROM syntony_chat_messages
         WHERE conversation_id = ANY(%s) AND created_at >= %s AND created_at < %s AND delete_scope IS NULL
         ORDER BY created_at, id
    """.format(columns=', '.join(_MESSAGE_COLUMNS)), (list(ids), start, end))
    found = defaultdict(list)
    for row in cursor.fetchall():
        found[row[0]].append(_row(_MESSAGE_COLUMNS, row[1:]))
    return found


def alerts_of(cursor, ids, start, end):
    """{id диалога: [{'id', 'kind', 'event_at'}]} — случаи, которые уже есть."""
    cursor.execute("""
        SELECT conversation_id, id, kind, event_at FROM syntony_ai_alerts
         WHERE state = 'alert' AND conversation_id = ANY(%s) AND event_at > %s AND event_at < %s ORDER BY event_at
    """, (list(ids), start, end))
    found = defaultdict(list)
    for conversation_id, alert_id, kind, event_at in cursor.fetchall():
        found[conversation_id].append({'id': alert_id, 'kind': kind, 'event_at': event_at})
    return found


_PAST_COLUMNS = ('source_key', 'conversation_id', 'message_id', 'kind', 'detail', 'certain', 'event_at', 'ai_text',
                 'topic', 'park', 'channel_phone', 'phone', 'contact_name', 'client_text', 'summary', 'reason')


def add_past(cursor, case, state):
    """Случай прошлых дней — сразу разобранным, мимо очереди: в группу он не уходит → id."""
    cursor.execute("""
        INSERT INTO syntony_ai_alerts ({columns}, state) VALUES ({places}, %s)
        ON CONFLICT (source_key) DO UPDATE SET source_key = EXCLUDED.source_key RETURNING id
    """.format(columns=', '.join(_PAST_COLUMNS), places=', '.join(['%s'] * len(_PAST_COLUMNS))),
        [case.get(name) if isinstance(case.get(name), bool) else (case.get(name) or None) for name in _PAST_COLUMNS]
        + [state])
    return cursor.fetchone()[0]


def alerts_to_recheck(cursor):
    """Случаи в таблице, старые первыми. Молчание ИИ по прошлой переписке не проверить."""
    cursor.execute("""
        SELECT {columns} FROM syntony_ai_alerts
         WHERE state = 'alert' AND kind <> %s ORDER BY event_at, id
    """.format(columns=', '.join(_ALERT_COLUMNS)), (rules.KIND_SILENT,))
    return [_row(_ALERT_COLUMNS, row) for row in cursor.fetchall()]


def set_topic(cursor, alert_id, topic):
    cursor.execute('UPDATE syntony_ai_alerts SET topic = %s WHERE id = %s', (topic, alert_id))


def count_alerts(cursor, start, end):
    """{вид: сколько случаев} за [start, end]."""
    cursor.execute("SELECT kind, count(*) FROM syntony_ai_alerts WHERE state = 'alert' AND event_at >= %s "
                   "AND event_at <= %s GROUP BY kind", (start, end))
    return dict(cursor.fetchall())


# ── Группы ──────────────────────────────────────────────────────────────────
_CHAT_COLUMNS = ('chat_id', 'title', 'kinds', 'added_at', 'last_error', 'last_error_at')


def get_chat(cursor, chat_id):
    cursor.execute('SELECT %s FROM syntony_ai_alert_chats WHERE chat_id = %%s' % ', '.join(_CHAT_COLUMNS), (int(chat_id),))
    return _row(_CHAT_COLUMNS, cursor.fetchone())


def list_chats(cursor):
    cursor.execute('SELECT %s FROM syntony_ai_alert_chats ORDER BY added_at' % ', '.join(_CHAT_COLUMNS))
    return [_row(_CHAT_COLUMNS, row) for row in cursor.fetchall()]


def add_chat(cursor, chat_id, title, user_id):
    """Привязать группу → True, если её ещё не было. Повторная команда виды не сбрасывает."""
    cursor.execute("""
        INSERT INTO syntony_ai_alert_chats AS c (chat_id, title, kinds, added_by) VALUES (%s, %s, %s, %s)
        ON CONFLICT (chat_id) DO UPDATE SET title = EXCLUDED.title, last_error = NULL, last_error_at = NULL
        RETURNING (xmax = 0)
    """, (int(chat_id), title, list(rules.KINDS), user_id))
    return bool(cursor.fetchone()[0])


def remove_chat(cursor, chat_id):
    """Отвязать группу: и подписку, и то, что ещё не ушло. True — подписка была."""
    cursor.execute('DELETE FROM syntony_ai_alert_deliveries WHERE chat_id = %s AND sent_at IS NULL', (int(chat_id),))
    cursor.execute('DELETE FROM syntony_ai_alert_chats WHERE chat_id = %s', (int(chat_id),))
    return cursor.rowcount > 0


def toggle_kind(cursor, chat_id, kind):
    """Включить или выключить вид случаев для группы → новый набор или None (группа не привязана)."""
    cursor.execute("""
        UPDATE syntony_ai_alert_chats
           SET kinds = CASE WHEN %s = ANY(kinds) THEN array_remove(kinds, %s) ELSE array_append(kinds, %s) END
         WHERE chat_id = %s RETURNING kinds
    """, (kind, kind, kind, int(chat_id)))
    row = cursor.fetchone()
    return list(row[0]) if row else None


# ── Отправка ────────────────────────────────────────────────────────────────
def claim_deliveries(cursor, limit=10):
    """Взять отправки, которым пора, → [(alert_id, chat_id, attempts)], старые первыми."""
    cursor.execute("""
        UPDATE syntony_ai_alert_deliveries d
           SET next_attempt_at = now() + interval '%s', attempts = d.attempts + 1
          FROM (SELECT alert_id, chat_id FROM syntony_ai_alert_deliveries
                 WHERE sent_at IS NULL AND next_attempt_at <= now()
                 ORDER BY alert_id LIMIT %%s FOR UPDATE SKIP LOCKED) due
         WHERE d.alert_id = due.alert_id AND d.chat_id = due.chat_id
        RETURNING d.alert_id, d.chat_id, d.attempts
    """ % DELIVERY_LEASE, (limit,))
    return sorted(cursor.fetchall())


def mark_sent(cursor, alert_id, chat_id, message_id):
    cursor.execute("""
        UPDATE syntony_ai_alert_deliveries SET sent_at = now(), next_attempt_at = NULL, message_id = %s, error = NULL
         WHERE alert_id = %s AND chat_id = %s
    """, (message_id, alert_id, chat_id))


def mark_failed(cursor, alert_id, chat_id, error, retry_seconds):
    """Не ушло. retry_seconds — через сколько пробовать снова; None — больше не пробовать."""
    cursor.execute("""
        UPDATE syntony_ai_alert_deliveries
           SET error = %s, next_attempt_at = now() + make_interval(secs => %s)
         WHERE alert_id = %s AND chat_id = %s
    """, (error, retry_seconds, alert_id, chat_id))


def hold_chat(cursor, chat_id, seconds):
    """Telegram просит подождать (429): всё, что ждёт отправки в этот чат, — не раньше срока."""
    cursor.execute("""
        UPDATE syntony_ai_alert_deliveries
           SET next_attempt_at = GREATEST(next_attempt_at, now() + make_interval(secs => %s))
         WHERE chat_id = %s AND sent_at IS NULL AND next_attempt_at IS NOT NULL
    """, (seconds, chat_id))


def note_chat_error(cursor, chat_id, error):
    cursor.execute('UPDATE syntony_ai_alert_chats SET last_error = %s, last_error_at = now() WHERE chat_id = %s',
                   (error, chat_id))


# ── Таблица за период и уборка ──────────────────────────────────────────────
def load_report(cursor, start, end):
    """Случаи за [start, end) — для таблицы, старые первыми."""
    cursor.execute("""
        SELECT {columns} FROM syntony_ai_alerts
         WHERE state = 'alert' AND event_at >= %s AND event_at < %s ORDER BY event_at, id
    """.format(columns=', '.join(_ALERT_COLUMNS)), (start, end))
    return [_row(_ALERT_COLUMNS, row) for row in cursor.fetchall()]


def cleanup(cursor, now, *, keep_days, keep_rest_days):
    """Случаи — keep_days; повторы, «не про регистрацию» и не разобранное — keep_rest_days."""
    cursor.execute("UPDATE syntony_ai_alerts SET state = 'error' WHERE state = 'new' AND attempts >= %s",
                   (MAX_DECIDE_ATTEMPTS,))
    cursor.execute("""
        DELETE FROM syntony_ai_alerts
         WHERE (state = 'alert' AND event_at < %s) OR (state <> 'alert' AND event_at < %s)
    """, (now - timedelta(days=keep_days), now - timedelta(days=keep_rest_days)))
    return cursor.rowcount
