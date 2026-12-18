"""Список чатов раздела (GET /api/wazzup/chats).

Чаты, где клиент ждёт ответа команды (общий счётчик wazzup/unread.py), идут
первыми, дальше — по времени последнего сообщения: ответ в соседнем чате больше
не уводит вниз чат, где клиент ждёт (решение владельца 09.10.2026). Счётчик
отдаётся в строке — список при открытии сразу стоит в этом порядке, не дожидаясь
живого счётчика. Счётчик ведётся у аккаунтов с обработкой («op» и «Тез»,
accounts.PROCESSING_ACCOUNTS); остальные аккаунты — по времени, как прежде.
"""

from .accounts import PROCESSING_ACCOUNTS

ITEM_FIELDS = ('channelId', 'chatId', 'chatType', 'contactName', 'contactPhone',
               'lastMessageAt', 'lastMessageText', 'lastMessageIsEcho',
               'messagesCount', 'inboundCount', 'outboundCount', 'unreadCount',
               'lastMessageId', 'lastMessageStatus')

# Последнее сообщение чата — тем же правилом, что и превью в сводке
# (database._refresh_wazzup_chat_tx): последнее неудалённое по времени. Его id
# и статус дают галочки в строке списка, а id — сопоставление с живыми
# статусами доставки. Скалярные подзапросы считаются после LIMIT — только для
# строк страницы, по индексу (channel_id, chat_id, dt).
LAST_MESSAGE_SQL = ('(SELECT x.{column} FROM wazzup_messages x WHERE x.channel_id = {alias}.channel_id'
                    ' AND x.chat_id = {alias}.chat_id AND NOT x.is_deleted'
                    ' ORDER BY x.dt DESC, x.message_id DESC LIMIT 1)')


def last_message_columns(alias):
    return ', '.join(LAST_MESSAGE_SQL.format(column=column, alias=alias)
                     for column in ('message_id', 'status'))


def escape_like(value):
    """Метасимволы LIKE — буквально. Без этого '_' в запросе означал «любой один
    символ», а '%' — «что угодно»: поиск «7_78423714» притягивал чужие чаты, и
    переход по ссылке на такой чат решал «не найден» по разбавленной первой
    странице. Инъекции здесь не было (значение всегда шло параметром), а вот
    выдача врала."""
    return value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def _row_select(account):
    """(SELECT строки списка вместе с FROM, выражение счётчика ждущих) — одно на
    страницу списка и на чаты найденных сообщений (wazzup/chat_search.py):
    открытый из поиска чат несёт ту же строку, что и из списка."""
    if account in PROCESSING_ACCOUNTS:
        waiting = 'COALESCE(s.unread_count, 0)'
        join = (' LEFT JOIN wazzup_chat_read_state s ON s.account = c.account'
                ' AND s.channel_id = c.channel_id AND s.chat_id = c.chat_id')
    else:
        waiting, join = '0', ''
    select = f"""
        SELECT c.channel_id, c.chat_id, c.chat_type, c.contact_name, c.contact_phone,
               c.last_message_at, c.last_message_text, c.last_message_is_echo,
               c.messages_count, c.inbound_count, c.outbound_count, {waiting},
               {last_message_columns('c')}
          FROM wazzup_chats c{join}"""
    return select, waiting


def chat_list_queries(account, channel_id=None, q='', limit=30, offset=0, chat_id=None,
                      channel_ids=None):
    """((SQL, параметры) счёта, (SQL, параметры) страницы).

    chat_id — точный номер: «Чаты по каналам» — чаты этого номера во всех каналах.
    channel_ids — каналы, открытые человеку (группе «Поток» — один); None — все."""
    where, params = ['c.account = %s'], [account]
    if channel_id:
        where.append('c.channel_id = %s')
        params.append(channel_id)
    if channel_ids is not None:
        where.append('c.channel_id = ANY(%s)')
        params.append(sorted(channel_ids))
    if chat_id:
        where.append('c.chat_id = %s')
        params.append(chat_id)
    if q:
        where.append("(c.contact_name ILIKE %s ESCAPE '\\' OR c.contact_phone ILIKE %s ESCAPE '\\'"
                     " OR c.chat_id ILIKE %s ESCAPE '\\')")
        like = f'%{escape_like(q)}%'
        params.extend([like, like, like])
    condition = ' AND '.join(where)
    select, waiting = _row_select(account)
    order = (f'({waiting} > 0) DESC, c.last_message_at DESC NULLS LAST' if account in PROCESSING_ACCOUNTS
             else 'c.last_message_at DESC NULLS LAST')
    count = (f'SELECT COUNT(*) FROM wazzup_chats c WHERE {condition}', list(params))
    page = (f"""{select}
         WHERE {condition}
         ORDER BY {order}
         LIMIT %s OFFSET %s""", params + [limit, offset])
    return count, page


def chat_rows_query(account, pairs):
    """(SQL, параметры) строк списка для чатов pairs = [(канал, номер), …] —
    чаты страницы найденных сообщений. Строк ровно столько, сколько чатов нашлось."""
    channels = [channel for channel, _ in pairs]
    numbers = [number for _, number in pairs]
    select, _ = _row_select(account)
    return (f"""{select}
          JOIN unnest(%s::text[], %s::text[]) AS p(channel_id, chat_id)
            ON p.channel_id = c.channel_id AND p.chat_id = c.chat_id
         WHERE c.account = %s""", [channels, numbers, account])


CHANNEL_COUNTS_SQL = ('SELECT chat_id, COUNT(*) FROM wazzup_chats'
                      ' WHERE account = %s AND chat_id = ANY(%s) GROUP BY chat_id')
CHANNEL_COUNTS_IN_SCOPE_SQL = ('SELECT chat_id, COUNT(*) FROM wazzup_chats'
                               ' WHERE account = %s AND chat_id = ANY(%s) AND channel_id = ANY(%s)'
                               ' GROUP BY chat_id')


def attach_channel_counts(cursor, account, items, channel_ids=None):
    """В скольких каналах аккаунта есть чат с номером строки (channelsCount).

    Стрелка «Чаты по каналам» в строке нужна, только если каналов больше одного:
    иначе она открывала бы список из одного этого же чата. Один запрос на
    страницу, по индексу (account, chat_id). channel_ids — каналы человека:
    чужие каналы стрелку не рисуют, их чаты ему всё равно не открыть."""
    numbers = sorted({item['chatId'] for item in items if item.get('chatId')})
    if not numbers:
        return items
    if channel_ids is not None:
        cursor.execute(CHANNEL_COUNTS_IN_SCOPE_SQL, (account, numbers, sorted(channel_ids)))
    else:
        cursor.execute(CHANNEL_COUNTS_SQL, (account, numbers))
    counts = dict(cursor.fetchall())
    for item in items:
        item['channelsCount'] = counts.get(item.get('chatId'), 1)
    return items


def chat_list_item(row):
    item = dict(zip(ITEM_FIELDS, row))
    item['lastMessageAt'] = row[5].isoformat() if row[5] else None
    return item
