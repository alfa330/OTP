"""SQL экрана «Чаты Syntony» (IC-358) поверх готового курсора. Ни Flask, ни сети.

Правило вкладок — то же, что rules.chat_tabs, словами SQL (тест сверяет их на базе).
Время в таблицах — TIMESTAMPTZ (Syntony отдаёт UTC), сессия базы — UTC.

Индексы под эти выборки — idx_syntony_chat_conversations_last_message и _closed
(syntony_chats/schema.py): открытые за сутки и закрытые за сегодня — несколько тысяч строк
из десятков тысяч, и экран спрашивает их раз в 15 секунд у каждого, кто его держит открытым.
"""

from . import rules

_USER = "coalesce(c.assigned_kind, '') = 'user'"
_AI = "coalesce(c.assigned_kind, '') = 'ai'"
_HANDOFF_OPEN = "((c.handoff ->> 'requestedAt') IS NOT NULL AND (c.handoff ->> 'resolvedAt') IS NULL)"
_HANDOFF_RESOLVED = "((c.handoff ->> 'requestedAt') IS NOT NULL AND (c.handoff ->> 'resolvedAt') IS NOT NULL)"
_CLIENT_LAST = "(c.last_inbound_at IS NOT NULL AND c.last_inbound_at >= c.last_message_at)"
_ACTIVE = "(c.status = 'active' AND c.last_message_at >= %(since)s)"
_CLOSED = "(c.status = 'closed' AND c.closed_at >= %(day_start)s)"
_MINE = "coalesce(c.assigned_user_id, '') = ANY(%(me)s::text[])"

TAB_SQL = {
    rules.TAB_AI: "({a} AND NOT {u} AND NOT {ho} AND NOT ({ai} AND {hr}))".format(
        a=_ACTIVE, u=_USER, ho=_HANDOFF_OPEN, ai=_AI, hr=_HANDOFF_RESOLVED),
    rules.TAB_OPERATOR: "({a} AND {u})".format(a=_ACTIVE, u=_USER),
    rules.TAB_RETURNED: "({a} AND NOT {u} AND NOT {ho} AND {ai} AND {hr})".format(
        a=_ACTIVE, u=_USER, ho=_HANDOFF_OPEN, ai=_AI, hr=_HANDOFF_RESOLVED),
    rules.TAB_WAITING: "({a} AND (({ho} AND NOT {u}) OR ({u} AND {cl})))".format(
        a=_ACTIVE, ho=_HANDOFF_OPEN, u=_USER, cl=_CLIENT_LAST),
    rules.TAB_MINE: "({a} AND {u} AND {m})".format(a=_ACTIVE, u=_USER, m=_MINE),
    rules.TAB_COLLEAGUES: "({a} AND {u} AND NOT {m})".format(a=_ACTIVE, u=_USER, m=_MINE),
    rules.TAB_CLOSED: _CLOSED,
}


def _filters(park, operator, scope=None):
    """Отбор «Все парки / Все операторы» и направления (rules.channel_scope: номера СЗоВ или
    все, кроме них) — общий для счётчиков, списка, подписей фильтров и уведомлений."""
    parts, params = [], {}
    if scope:
        mode, ids = scope
        if mode == 'only':
            parts.append('c.channel_id = ANY(%(scope_channels)s::text[])')
        else:
            parts.append("NOT (coalesce(c.channel_id, '') = ANY(%(scope_channels)s::text[]))")
        params['scope_channels'] = [str(item) for item in ids]
    if park:
        parts.append('c.park_id = %(park)s')
        params['park'] = str(park)
    if operator:
        parts.append('c.assigned_user_id = %(operator)s')
        params['operator'] = str(operator)
    return (' AND ' + ' AND '.join(parts)) if parts else '', params


def _params(since, day_start, me_ids, extra):
    params = {'since': since, 'day_start': day_start, 'me': [str(item) for item in me_ids or ()]}
    params.update(extra)
    return params


def tab_counts(cursor, *, since, day_start, me_ids=(), park=None, operator=None, scope=None):
    """{вкладка: число} по всем вкладкам чатов — одним проходом по окну."""
    where, extra = _filters(park, operator, scope)
    columns = ',\n'.join('count(*) FILTER (WHERE %s) AS %s' % (TAB_SQL[tab], tab)
                         for tab in rules.CHAT_TABS)
    cursor.execute(
        'SELECT {columns}\n  FROM syntony_chat_conversations c\n WHERE ({a} OR {cl}){where}'.format(
            columns=columns, a=_ACTIVE, cl=_CLOSED, where=where),
        _params(since, day_start, me_ids, extra))
    row = cursor.fetchone() or ()
    return {tab: int(row[index] or 0) if index < len(row) else 0
            for index, tab in enumerate(rules.CHAT_TABS)}


_LIST_COLUMNS = (
    'id', 'contact_name', 'contact_phone', 'contact_external_id', 'park_id', 'park_name',
    'channel_type', 'channel_name', 'status', 'assigned_kind', 'assigned_user_id',
    'assigned_user_name', 'handoff', 'last_message_at', 'last_inbound_at', 'closed_at',
    'closed_reason', 'created_at', 'last_text', 'last_content_type', 'last_direction',
    'last_sender_type', 'last_delete_scope', 'last_author_name', 'unanswered',
)

# Последнее сообщение и «сколько написал водитель после последнего ответа» — для строки
# списка. Оба подзапроса идут по индексу (conversation_id, created_at).
_LIST_SQL = """
    SELECT c.id, c.contact_name, c.contact_phone, c.contact_external_id, c.park_id, c.park_name,
           c.channel_type, c.channel_name, c.status, c.assigned_kind, c.assigned_user_id,
           c.assigned_user_name, c.handoff, c.last_message_at, c.last_inbound_at, c.closed_at,
           c.closed_reason, c.created_at,
           last.text, last.content_type, last.direction, last.sender_type, last.delete_scope,
           last.author_name,
           (SELECT count(*) FROM syntony_chat_messages i
             WHERE i.conversation_id = c.id AND i.direction = 'inbound'
               AND i.created_at > coalesce(
                   (SELECT max(o.created_at) FROM syntony_chat_messages o
                     WHERE o.conversation_id = c.id AND o.direction = 'outbound'),
                   '-infinity'::timestamptz))
      FROM syntony_chat_conversations c
      LEFT JOIN LATERAL (
            SELECT m.text, m.content_type, m.direction, m.sender_type, m.delete_scope, m.author_name
              FROM syntony_chat_messages m
             WHERE m.conversation_id = c.id AND coalesce(m.delete_scope, '') <> 'unsent'
             ORDER BY m.created_at DESC, m.id DESC
             LIMIT 1) last ON TRUE
     WHERE {tab}{where}{search}
     ORDER BY {order} DESC NULLS LAST, c.id
     LIMIT %(limit)s
"""

_SEARCH_SQL = """
       AND (c.contact_name ILIKE %(like)s{phone}
            OR EXISTS (SELECT 1 FROM syntony_chat_messages s
                        WHERE s.conversation_id = c.id AND s.created_at >= %(search_since)s
                          AND s.text ILIKE %(like)s))"""


def list_chats(cursor, tab, *, since, day_start, me_ids=(), park=None, operator=None, search='',
               scope=None, limit=rules.LIST_LIMIT):
    """Чаты вкладки → (строки словарями, обрезан ли список). Свежие сверху."""
    where, extra = _filters(park, operator, scope)
    search_sql = ''
    if search:
        digits = rules.search_digits(search)
        phone = (" OR regexp_replace(coalesce(c.contact_phone, ''), '\\D', '', 'g') LIKE %(digits)s"
                 if digits else '')
        search_sql = _SEARCH_SQL.format(phone=phone)
        extra.update({'like': rules.like_pattern(search),
                      'search_since': min(since, day_start)})
        if digits:
            extra['digits'] = '%' + digits + '%'
    order = 'c.closed_at' if tab == rules.TAB_CLOSED else 'c.last_message_at'
    params = _params(since, day_start, me_ids, extra)
    params['limit'] = int(limit) + 1
    cursor.execute(_LIST_SQL.format(tab=TAB_SQL[tab], where=where, search=search_sql, order=order),
                   params)
    rows = [dict(zip(_LIST_COLUMNS, row)) for row in cursor.fetchall()]
    return rows[:limit], len(rows) > limit


_FILTERS_SQL = """
    SELECT 'park', c.park_id, max(c.park_name), count(*)
      FROM syntony_chat_conversations c
     WHERE ({a} OR {cl}) AND c.park_id IS NOT NULL{{where}}
     GROUP BY c.park_id
    UNION ALL
    SELECT 'operator', c.assigned_user_id, max(c.assigned_user_name), count(*)
      FROM syntony_chat_conversations c
     WHERE {a} AND {u} AND c.assigned_user_id IS NOT NULL{{where}}
     GROUP BY c.assigned_user_id
""".format(a=_ACTIVE, cl=_CLOSED, u=_USER)


def filter_options(cursor, *, since, day_start, scope=None):
    """Парки и сотрудники окна для «Все парки» / «Все операторы»: {'parks': [...], 'operators': [...]}."""
    where, extra = _filters(None, None, scope)
    params = {'since': since, 'day_start': day_start}
    params.update(extra)
    cursor.execute(_FILTERS_SQL.format(where=where), params)
    parks, operators = [], []
    for kind, value_id, name, count in cursor.fetchall():
        item = {'id': str(value_id), 'name': (name or '').strip() or 'Без названия', 'count': int(count or 0)}
        (parks if kind == 'park' else operators).append(item)
    parks.sort(key=lambda item: item['name'].lower())
    operators.sort(key=lambda item: item['name'].lower())
    return {'parks': parks, 'operators': operators}


_HANDOFFS_SQL = """
    SELECT c.id, c.contact_name, c.contact_phone, c.contact_external_id, c.park_name, c.handoff,
           c.assigned_kind, c.assigned_user_name
      FROM syntony_chat_conversations c
     WHERE c.last_message_at >= %(since)s
       AND (c.handoff ->> 'requestedAt') IS NOT NULL{where}
"""

_ERRORS_SQL = """
    SELECT m.id, m.conversation_id, m.text, m.content_type, m.error_code, m.error_message,
           coalesce(m.failed_at, m.status_at, m.created_at), m.author_name, m.sender_type,
           c.contact_name, c.contact_phone, c.contact_external_id, c.park_name
      FROM syntony_chat_messages m
      JOIN syntony_chat_conversations c ON c.id = m.conversation_id
     WHERE m.created_at >= %(since)s AND m.status = 'failed'{where}
     ORDER BY m.created_at DESC
     LIMIT %(limit)s
"""


def notifications(cursor, *, since, park=None, scope=None, limit=rules.NOTIFICATIONS_LIMIT):
    """Уведомления за сутки: ИИ передал чат и ошибки доставки → список (новые сверху), с at_utc."""
    where, extra = _filters(park, None, scope)
    params = {'since': since, 'limit': int(limit)}
    params.update(extra)
    cursor.execute(_HANDOFFS_SQL.format(where=where), params)
    handoffs = []
    for row in cursor.fetchall():
        item = rules.notification_from_handoff({
            'id': row[0], 'contact_name': row[1], 'contact_phone': row[2], 'contact_external_id': row[3],
            'park_name': row[4], 'handoff': row[5], 'assigned_kind': row[6], 'assigned_user_name': row[7],
        })
        if item:
            handoffs.append(item)
    cursor.execute(_ERRORS_SQL.format(where=where), params)
    errors = [rules.notification_from_error({
        'message_id': row[0], 'conversation_id': row[1], 'text': row[2], 'content_type': row[3],
        'error_code': row[4], 'error_message': row[5], 'at': row[6], 'author_name': row[7],
        'sender_type': row[8], 'contact_name': row[9], 'contact_phone': row[10],
        'contact_external_id': row[11], 'park_name': row[12],
    }) for row in cursor.fetchall()]
    items = [item for item in handoffs + errors if item.get('at_utc') is not None and item['at_utc'] >= since]
    items.sort(key=lambda item: (item['at_utc'], item['id']), reverse=True)
    return items[:limit]


# ── «Я» в Syntony ───────────────────────────────────────────────────────────

_ME_BY_PARTNER_SQL = """
    SELECT DISTINCT operator_id FROM syntony_operator_statuses
     WHERE %(uid)s = ANY(partner_user_ids) AND operator_id IS NOT NULL
"""

_ASSIGNEES_SQL = """
    SELECT DISTINCT c.assigned_user_id, c.assigned_user_name
      FROM syntony_chat_conversations c
     WHERE c.assigned_user_id IS NOT NULL AND c.last_message_at >= %(since)s
"""

_AUTHORS_SQL = """
    SELECT DISTINCT m.author_id, m.author_name
      FROM syntony_chat_messages m
     WHERE m.author_id IS NOT NULL AND m.created_at >= %(since)s
"""


def my_syntony_ids(cursor, user_id, user_name, *, since):
    """id сотрудника Syntony, который и есть эта учётка iCORE.

    Сначала — partnerUserIds из статусов операторов (Syntony знает наш id: его передаёт окно
    чатов), потом — ФИО ответивших и ведущих чаты за окно (rules.same_person)."""
    ids = set()
    cursor.execute(_ME_BY_PARTNER_SQL, {'uid': str(int(user_id))})
    ids.update(str(row[0]) for row in cursor.fetchall() if row and row[0])
    if ids or not user_name:
        return sorted(ids)
    for sql in (_ASSIGNEES_SQL, _AUTHORS_SQL):
        cursor.execute(sql, {'since': since})
        for value_id, name in cursor.fetchall():
            if value_id and name and rules.same_person(name, user_name):
                ids.add(str(value_id))
    return sorted(ids)


_MY_STATUS_SQL = """
    SELECT status_key, status_label, started_at, park_name
      FROM syntony_operator_statuses
     WHERE ended_at IS NULL AND operator_id = ANY(%(me)s::text[])
     ORDER BY started_at DESC
     LIMIT 10
"""


def my_status(cursor, me_ids):
    """Мой статус в Syntony сейчас: {'key', 'label', 'since'} или None (не в сети)."""
    if not me_ids:
        return None
    from syntony_chats import statuses
    cursor.execute(_MY_STATUS_SQL, {'me': [str(item) for item in me_ids]})
    best = None
    for key, label, started_at, _park in cursor.fetchall():
        rank = statuses.STATUS_RANK.get(key, statuses.OTHER_RANK)
        if best is None or rank < best[0]:
            best = (rank, key, label, started_at)
    if best is None:
        return None
    _rank, key, label, started_at = best
    shown = statuses.CLOSING_LABEL if key == statuses.CLOSING_STATUS else (
        label or statuses.STATUS_LABELS.get(key) or key or 'Статус')
    return {'key': key, 'label': shown, 'since': rules.local_iso(started_at)}


# ── Переписка ───────────────────────────────────────────────────────────────

_CONVERSATION_SQL = """
    SELECT c.id, c.contact_name, c.contact_phone, c.contact_external_id, c.park_id, c.park_name,
           c.channel_id, c.channel_type, c.channel_name, c.channel_phone, c.status,
           c.assigned_kind, c.assigned_user_id, c.assigned_user_name, c.handoff,
           c.created_at, c.last_message_at, c.last_inbound_at, c.closed_at, c.closed_reason,
           c.lead_id, c.message_count
      FROM syntony_chat_conversations c
     WHERE c.id = %(id)s
"""

_CONVERSATION_COLUMNS = (
    'id', 'contact_name', 'contact_phone', 'contact_external_id', 'park_id', 'park_name',
    'channel_id', 'channel_type', 'channel_name', 'channel_phone', 'status',
    'assigned_kind', 'assigned_user_id', 'assigned_user_name', 'handoff',
    'created_at', 'last_message_at', 'last_inbound_at', 'closed_at', 'closed_reason',
    'lead_id', 'message_count',
)


def conversation(cursor, conversation_id):
    cursor.execute(_CONVERSATION_SQL, {'id': str(conversation_id)})
    row = cursor.fetchone()
    return dict(zip(_CONVERSATION_COLUMNS, row)) if row else None


# Поля 0–11 — форма syntony_chats.thread.message_from_row; дальше — ошибка доставки.
_THREAD_SQL = """
    SELECT m.id, m.conversation_id, m.direction, m.sender_type, m.author_name,
           m.content_type, m.text, m.media, m.created_at, m.delete_scope, m.status,
           c.channel_id, m.error_code, m.error_message
      FROM syntony_chat_messages m
      JOIN syntony_chat_conversations c ON c.id = m.conversation_id
     WHERE m.conversation_id = %(id)s
     ORDER BY m.created_at DESC, m.id DESC
     LIMIT %(limit)s
"""


def thread_rows(cursor, conversation_id, cap=rules.THREAD_CAP):
    """Сообщения диалога → (строки от старых к новым, обрезано ли)."""
    cursor.execute(_THREAD_SQL, {'id': str(conversation_id), 'limit': int(cap) + 1})
    rows = cursor.fetchall()
    return list(reversed(rows[:cap])), len(rows) > cap


_MEDIA_SQL = """
    SELECT m.media, m.delete_scope, c.channel_id
      FROM syntony_chat_messages m
      LEFT JOIN syntony_chat_conversations c ON c.id = m.conversation_id
     WHERE m.id = %(id)s
"""


def media_allowed(cursor, message_id, channel_ok=None):
    """Вложение сообщения можно отдать: сообщение есть, не удалено, вложение у него есть и
    (channel_ok) чат — открытого человеку направления."""
    cursor.execute(_MEDIA_SQL, {'id': str(message_id)})
    row = cursor.fetchone()
    if not row:
        return False
    media, delete_scope, channel_id = row
    if str(delete_scope or '').lower() in ('contact', 'everyone', 'unsent'):
        return False
    if channel_ok is not None and not channel_ok(channel_id):
        return False
    return isinstance(media, dict) and bool(media)


# ── Отдел человека — для направлений (rules.directions_for) ──────────────────

_DEPARTMENT_CODES_SQL = """
    SELECT DISTINCT lower(d.code)
      FROM departments d
     WHERE d.code IS NOT NULL
       AND (d.id = (SELECT u.department_id FROM users u WHERE u.id = %(uid)s)
            OR (d.head_user_id = %(uid)s AND COALESCE(d.is_active, TRUE)))
"""


def department_codes(cursor, user_id):
    """Коды отделов человека: свой и те, которыми он руководит."""
    cursor.execute(_DEPARTMENT_CODES_SQL, {'uid': int(user_id)})
    return tuple(sorted(str(row[0]) for row in cursor.fetchall() if row and row[0]))
