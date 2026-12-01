"""Запись и чтение архива Chat2Desk (таблицы — schema.py).

Запись — по суткам, частями: скрипт scripts/c2d_archive_push.py присылает чаты суток
с сообщениями Chat2Desk как есть. Чат через полночь (и чат без обращения, собранный за
месяц) приходит несколькими частями и СКЛЕИВАЕТСЯ по ключу: сообщения — объединением по
id, поля — непустым из пришедшего. Повтор той же части ничего не меняет, поэтому
перезалить сутки безопасно.

Время: сообщение Chat2Desk отдаёт в UTC с пометкой « UTC», начало обращения из отчёта
request_stats уже местное без пояса (сверено 30.11.2026 — scripts/chat2desk_archive.py,
stats_time). В базе и в ответах — местное время Алматы без пояса.
"""
import gzip
import html
import json
import re
from datetime import date, datetime, timedelta

from psycopg2.extras import execute_values

from c2d_archive import files as archive_files

ALMATY_OFFSET = timedelta(hours=5)
SERVICE_KINDS = frozenset({'system', 'autoreply', 'survey'})
SEARCH_KINDS = frozenset({'from_client', 'to_client', 'comment'})
PREVIEW_LIMIT = 160
SEARCH_TEXT_LIMIT = 200_000      # tsvector не больше 1 МБ — с запасом
PAGE_LIMIT = 50

CHAT_FIELDS = ('request_id', 'dialog_id', 'client_id', 'channel_id', 'park', 'driver_name',
               'phone', 'operator_name', 'reaction_sec', 'rating', 'rating_text')


# ── сообщения ────────────────────────────────────────────────────────────────

def message_kind(message):
    """Вид сообщения Chat2Desk; без вида вендор отдаёт опрос оценки (вопрос, ответ, «спасибо»)."""
    return str(message.get('type') or '').strip() or 'survey'


def created_local(message):
    """created Chat2Desk («2026-11-16T19:00:00 UTC») → naive Алматы; None — не разобрать."""
    text = str(message.get('created') or '').strip()
    if not text:
        return None
    text = text.replace(' UTC', '').replace('Z', '')
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.replace(tzinfo=None) - parsed.utcoffset()
    return parsed + ALMATY_OFFSET


_HTML_HINT = re.compile(r'<\s*/?\s*(?:ol|ul|li|br|p|div)\b[^>]*>', re.IGNORECASE)
_TAG = re.compile(r'<\s*(/?)\s*([a-zA-Z][a-zA-Z0-9]*)[^>]*>')


def plain_text(text):
    """Текст сообщения для показа и поиска. Шаблоны Chat2Desk изредка приходят HTML-списком
    (<ol><li>…; 7 сообщений из 1,1 млн за 01.09–30.11.2026) — такой текст становится
    нумерованным списком строками; обычный текст не трогается."""
    text = str(text or '')
    if not _HTML_HINT.search(text):
        return text
    out, lists, position = [], [], 0

    def newline():
        if out and not out[-1].endswith('\n'):
            out.append('\n')

    for match in _TAG.finditer(text):
        segment = text[position:match.start()]
        if segment.strip():
            out.append(segment.strip('\n'))
        position = match.end()
        closing, tag = match.group(1) == '/', match.group(2).lower()
        if tag in ('ol', 'ul'):
            if closing:
                if lists:
                    lists.pop()
            else:
                lists.append([tag, 0])
            newline()
        elif tag == 'li' and not closing:
            newline()
            if lists and lists[-1][0] == 'ol':
                lists[-1][1] += 1
                out.append(f'{lists[-1][1]}. ')
            else:
                out.append('• ')
        elif tag == 'br' or (closing and tag in ('p', 'div', 'li')):
            newline()
    tail = text[position:]
    if tail.strip():
        out.append(tail.strip('\n'))
    return html.unescape(''.join(out)).strip()


def _local_time(value):
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _order(message):
    return (created_local(message) or datetime.min, int(message.get('id') or 0))


def pack_chat(messages, stats):
    """Сжатый блок чата: сообщения Chat2Desk и строка отчёта request_stats как есть.
    Отчёт — здесь, а не колонкой: в строке таблицы он занимал бы больше места, чем всё
    остальное (~1 КБ на чат), и тянул бы за собой каждое чтение списка."""
    body = {'messages': messages, 'stats': stats or None}
    return gzip.compress(json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), 6)


def unpack_chat(blob):
    """(сообщения, отчёт) из блока."""
    if not blob:
        return [], None
    body = json.loads(gzip.decompress(bytes(blob)).decode('utf-8'))
    if isinstance(body, list):
        return body, None
    return body.get('messages') or [], body.get('stats')


def merge_messages(*parts):
    by_id = {}
    for part in parts:
        for message in part or ():
            if isinstance(message, dict) and message.get('id') is not None:
                by_id[int(message['id'])] = message
    return sorted(by_id.values(), key=_order)


# ── чат: склейка и вычисляемые поля ──────────────────────────────────────────

def merge_chat(existing, incoming):
    """Две части одного чата → одна. Поле — из пришедшей части, если оно там есть."""
    if not existing:
        merged = dict(incoming)
        merged['messages'] = merge_messages(incoming.get('messages'))
        return merged
    merged = dict(existing)
    for field in CHAT_FIELDS + ('stats',):
        if incoming.get(field) not in (None, '', {}):
            merged[field] = incoming[field]
    starts = [s for s in (_local_time(existing.get('start')), _local_time(incoming.get('start'))) if s]
    merged['start'] = min(starts) if starts else None
    merged['messages'] = merge_messages(existing.get('messages'), incoming.get('messages'))
    return merged


# ── чат: вычисляемые поля ────────────────────────────────────────────────────

FILE_WORDS = {'photo': 'Фото', 'video': 'Видео', 'audio': 'Голосовое сообщение', 'pdf': 'PDF-документ',
              'file': 'Файл'}


def _message_line(message):
    """Строка сообщения для списка: текст, иначе подпись вложения или геопозиции."""
    text = ' '.join(plain_text(message.get('text')).split())
    if text:
        return text[:PREVIEW_LIMIT]
    for item in message.get('_files') or ():
        if isinstance(item, dict):
            name = item.get('path') or str(item.get('url') or '').split('?', 1)[0]
            return FILE_WORDS.get(archive_files.kind(name), 'Файл')
    if location(message.get('coordinates')):
        return 'Геопозиция'
    return None


def last_line(messages):
    """Последняя реплика водителя или оператора — строка диалога в списке. Как в Chat2Desk,
    только без одинакового у всех опроса оценки и автоответов: по ним диалоги не различить."""
    for message in reversed(messages):
        if message_kind(message) in ('from_client', 'to_client'):
            line = _message_line(message)
            if line:
                return line
    return None


def chat_transport(messages):
    """Мессенджер чата из сообщений (wa_dialog, whatsapp, wa_gupshup — WhatsApp; tg_user — Telegram)."""
    for message in reversed(messages):
        if message.get('transport'):
            return str(message['transport'])
    return None


WORD_RE = re.compile(r'[^\W_]+', re.UNICODE)


def search_words(text):
    """Слова для поиска: регистр сложен, «ё» — «е», знаки отброшены.

    Делится здесь, а не парсером Postgres: в базе с локалью C (так на проде — см.
    dial_list/service.search_key) to_tsvector считает любой не-ASCII символ буквой,
    и «ёлочки», № и тире прилипают к слову: «Яндекс» в кавычках не нашёлся бы по
    «яндекс», а «№48213» — по «48213». Слова, разделённые пробелами, парсер любой
    локали оставляет как есть."""
    return WORD_RE.findall(str(text or '').casefold().replace('ё', 'е'))


def search_text(chat):
    parts = [chat.get('driver_name'), chat.get('park'), chat.get('operator_name')]
    parts += [plain_text(message.get('text')) for message in chat['messages']
              if message_kind(message) in SEARCH_KINDS]
    return ' '.join(search_words(' '.join(str(p) for p in parts if p)))[:SEARCH_TEXT_LIMIT]


def answered_by(messages):
    """Кто ответил водителю первым — когда в отчёте Chat2Desk оператора нет (чат без строки
    request_stats, чат без обращения)."""
    for message in messages:
        if message_kind(message) == 'to_client' and message.get('_who'):
            return message['_who']
    return None


ROW_COLUMNS = ('chat_key', 'request_id', 'dialog_id', 'client_id', 'channel_id', 'park', 'driver_name',
               'phone', 'operator_name', 'started_at', 'ended_at', 'reaction_sec', 'rating',
               'rating_text', 'messages_count', 'files_count', 'service_only', 'transport',
               'last_text', 'search', 'messages')


def chat_row(key, chat):
    """Строка c2d_archive_chats по склеенному чату: {колонка: значение}."""
    messages = chat['messages']
    if not chat.get('operator_name'):
        chat = dict(chat, operator_name=answered_by(messages))
    times = [t for t in (created_local(m) for m in messages) if t]
    start_candidates = times[:1] + [t for t in (_local_time(chat.get('start')),) if t]
    started = min(start_candidates) if start_candidates else datetime(1970, 1, 1)
    rating = chat.get('rating')
    return {
        'chat_key': key, 'request_id': chat.get('request_id'), 'dialog_id': chat.get('dialog_id'),
        'client_id': chat.get('client_id'), 'channel_id': chat.get('channel_id'), 'park': chat.get('park'),
        'driver_name': chat.get('driver_name'), 'phone': chat.get('phone'),
        'operator_name': chat.get('operator_name'), 'started_at': started,
        'ended_at': max(times) if times else started, 'reaction_sec': chat.get('reaction_sec'),
        'rating': rating if rating not in ('', None) else None, 'rating_text': chat.get('rating_text'),
        'messages_count': len(messages),
        'files_count': sum(len(m.get('_files') or ()) for m in messages),
        'service_only': all(message_kind(m) in SERVICE_KINDS for m in messages),
        'transport': chat_transport(messages), 'last_text': last_line(messages),
        'search': search_text(chat), 'messages': pack_chat(messages, chat.get('stats')),
    }


UPSERT = (
    f"INSERT INTO c2d_archive_chats ({', '.join(ROW_COLUMNS)}, updated_at) VALUES %s "
    "ON CONFLICT (chat_key) DO UPDATE SET "
    + ', '.join(f'{column} = EXCLUDED.{column}' for column in ROW_COLUMNS if column != 'chat_key')
    + ', updated_at = NOW()'
)
UPSERT_TEMPLATE = '(' + ', '.join(
    "strip(to_tsvector('simple', %s))" if column == 'search' else '%s' for column in ROW_COLUMNS) + ', NOW())'


def _existing(cursor, keys):
    cursor.execute(
        """
        SELECT chat_key, request_id, dialog_id, client_id, channel_id, park, driver_name, phone,
               operator_name, reaction_sec, rating, rating_text, started_at, messages
          FROM c2d_archive_chats WHERE chat_key = ANY(%s)
        """, (list(keys),))
    found = {}
    for row in cursor.fetchall():
        chat = dict(zip(('key',) + CHAT_FIELDS, row[:12]))
        chat['rating'] = float(chat['rating']) if chat['rating'] is not None else None
        chat['start'] = row[12]
        chat['messages'], chat['stats'] = unpack_chat(row[13])
        found[row[0]] = chat
    return found


def save_chats(cursor, chats):
    """Принять часть суток: [{key, …поля, start, stats, messages}] → (чатов записано, файлов)."""
    incoming = {}
    for chat in chats or ():
        key = str(chat.get('key') or '').strip()
        if not key or not isinstance(chat.get('messages'), list) or not chat['messages']:
            continue
        incoming[key] = merge_chat(incoming.get(key), chat)
    if not incoming:
        return 0, 0
    existing = _existing(cursor, incoming)
    rows = [chat_row(key, merge_chat(existing.get(key), chat)) for key, chat in incoming.items()]
    execute_values(cursor, UPSERT, [tuple(row[column] for column in ROW_COLUMNS) for row in rows],
                   template=UPSERT_TEMPLATE, page_size=200)
    refresh_dialogs(cursor, {row['dialog_id'] for row in rows if row['dialog_id']})
    return len(rows), sum(row['files_count'] for row in rows)


def refresh_dialogs(cursor, dialog_ids):
    """Пересчитать строки списка у затронутых диалогов: последнее непустое — с самого свежего
    обращения. Диалог, где остались одни служебные отметки, из списка уходит."""
    ids = sorted(int(value) for value in dialog_ids)
    if not ids:
        return
    cursor.execute(
        """
        DELETE FROM c2d_archive_dialogs d
         WHERE d.dialog_id = ANY(%s)
           AND NOT EXISTS (SELECT 1 FROM c2d_archive_chats c
                            WHERE c.dialog_id = d.dialog_id AND NOT c.service_only)
        """, (ids,))
    latest = "(array_agg({0} ORDER BY ended_at DESC, id DESC) FILTER (WHERE {0} IS NOT NULL))[1]"
    cursor.execute(
        f"""
        INSERT INTO c2d_archive_dialogs (dialog_id, client_id, channel_id, park, transport, driver_name,
                                         phone, operator_name, first_at, last_at, requests, files_count,
                                         last_text, updated_at)
        SELECT dialog_id, {latest.format('client_id')}, {latest.format('channel_id')},
               {latest.format('park')}, {latest.format('transport')}, {latest.format('driver_name')},
               {latest.format('phone')}, {latest.format('operator_name')},
               MIN(started_at), MAX(ended_at), COUNT(*), COALESCE(SUM(files_count), 0),
               {latest.format('last_text')}, NOW()
          FROM c2d_archive_chats
         WHERE dialog_id = ANY(%s) AND NOT service_only
         GROUP BY dialog_id
        ON CONFLICT (dialog_id) DO UPDATE SET
            client_id = EXCLUDED.client_id, channel_id = EXCLUDED.channel_id, park = EXCLUDED.park,
            transport = EXCLUDED.transport, driver_name = EXCLUDED.driver_name, phone = EXCLUDED.phone,
            operator_name = EXCLUDED.operator_name, first_at = EXCLUDED.first_at,
            last_at = EXCLUDED.last_at, requests = EXCLUDED.requests,
            files_count = EXCLUDED.files_count, last_text = EXCLUDED.last_text, updated_at = NOW()
        """, (ids,))


def save_day(cursor, day, user_id):
    """Сверка суток: у Chat2Desk N сообщений — у нас N. Пишется с последней частью суток,
    поэтому сутки, принятые не до конца, скрипт переноса перезальёт целиком.

    Числа чатов и файлов «по суткам» здесь нет намеренно: чат через полночь приходит
    частями двух суток, и счёт в момент приёма расходился бы с итогом архива."""
    cursor.execute(
        """
        INSERT INTO c2d_archive_days (day, vendor_total, saved, ok, imported_by, imported_at)
        VALUES (%s, %s, %s, %s, %s, NOW())
        ON CONFLICT (day) DO UPDATE SET vendor_total = EXCLUDED.vendor_total, saved = EXCLUDED.saved,
            ok = EXCLUDED.ok, imported_by = EXCLUDED.imported_by, imported_at = NOW()
        """, (date.fromisoformat(str(day['day'])), day.get('vendor_total'), day.get('saved'),
              bool(day.get('ok')), user_id))


def save_meta(cursor, meta):
    for key, value in (meta or {}).items():
        if key in ('operators', 'channels') and isinstance(value, list):
            cursor.execute(
                """
                INSERT INTO c2d_archive_meta (key, value, updated_at) VALUES (%s, %s::jsonb, NOW())
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
                """, (key, json.dumps(value, ensure_ascii=False)))


# ── чтение ───────────────────────────────────────────────────────────────────

def phone_digits(query):
    """Цифры номера для поиска: «8 747 …» → «7747…» (казахстанский номер с восьмёрки)."""
    digits = re.sub(r'\D', '', query or '')
    if len(digits) == 11 and digits.startswith('8'):
        digits = '7' + digits[1:]
    return digits


def search_clause(query):
    """(SQL, параметры) поиска: слова — префиксами по тексту, имени, парку и оператору;
    номер — по цифрам телефона; число — ещё и номер обращения Chat2Desk."""
    query = str(query or '').strip()[:200]
    if not query:
        return '', []
    words = [w[:40] for w in search_words(query)[:8]]
    conditions, params = [], []
    if words:
        conditions.append("search @@ to_tsquery('simple', %s)")
        params.append(' & '.join(f'{w}:*' for w in words))
    if not re.search(r'[^\d\s+()\-]', query):
        digits = phone_digits(query)
        if len(digits) >= 4:
            conditions.append('phone LIKE %s')
            params.append(f'%{digits[-10:] if len(digits) > 10 else digits}%')
        if digits and len(digits) <= 12:
            conditions.append('request_id = %s')
            params.append(int(digits))
    if not conditions:
        # В запросе одни знаки или эмодзи — искать нечего: пустой ответ, а не весь архив.
        return 'FALSE', []
    if len(conditions) == 1:
        return conditions[0], params
    # OR по всей таблице дал бы последовательный проход с распаковкой search у каждой
    # строки (0,3–0,4 с на 122 тыс. чатов); объединение берёт каждую ветку своим индексом.
    union = ' UNION '.join(f'SELECT id FROM c2d_archive_chats WHERE {c}' for c in conditions)
    return f'id IN ({union})', params


def encode_cursor(when, item_id):
    return f'{when.isoformat()}|{item_id}'


def decode_cursor(value):
    try:
        when, item_id = str(value).split('|', 1)
        return datetime.fromisoformat(when), int(item_id)
    except (ValueError, TypeError):
        return None


def _iso(value):
    return value.isoformat() if isinstance(value, (datetime, date)) else value


def chat_filters(*, query='', day_from=None, day_to=None, park=None):
    """(условия, параметры) отбора обращений. Период — по пересечению: чат, начатый накануне и
    продолженный в периоде, в него входит (14 чатов с началом 31.08 иначе не попадали бы ни в
    один период архива)."""
    where, params = ['NOT service_only'], []
    if day_from:
        where.append('ended_at >= %s')
        params.append(datetime.combine(day_from, datetime.min.time()))
    if day_to:
        where.append('started_at < %s')
        params.append(datetime.combine(day_to + timedelta(days=1), datetime.min.time()))
    if park:
        where.append('park = %s')
        params.append(park)
    clause, clause_params = search_clause(query)
    if clause:
        where.append(clause)
        params.extend(clause_params)
    return where, params


DIALOG_COLUMNS = ('dialog_id', 'driver_name', 'phone', 'park', 'transport', 'operator_name', 'requests',
                  'files_count')


def _dialog_item(row, at, last_text, hit_chat_id):
    item = dict(zip(DIALOG_COLUMNS, row))
    item.update(id=item.pop('dialog_id'), at=_iso(at), last_text=last_text, hit_chat_id=hit_chat_id)
    return item


def list_dialogs(cursor, *, query='', day_from=None, day_to=None, park=None, cursor_value=None,
                 limit=PAGE_LIMIT):
    """Диалоги, как в списке Chat2Desk: свежие сверху. С поиском или фильтром — диалоги, где
    нашлось хоть одно обращение; время и строка — найденного обращения, hit_chat_id — к нему
    раздел и прокрутит переписку."""
    where, params = chat_filters(query=query, day_from=day_from, day_to=day_to, park=park)
    limit = max(1, min(int(limit or PAGE_LIMIT), 100))
    position = decode_cursor(cursor_value) if cursor_value else None
    columns = ', '.join(f'd.{column}' for column in DIALOG_COLUMNS)
    total = None
    if len(where) == 1:
        if cursor_value is None:
            cursor.execute('SELECT COUNT(*) FROM c2d_archive_dialogs')
            total = int(cursor.fetchone()[0])
        page_sql = f"SELECT {columns}, d.last_at, d.last_text, NULL FROM c2d_archive_dialogs d"
        page_params = []
        if position:
            page_sql += ' WHERE (d.last_at, d.dialog_id) < (%s, %s)'
            page_params.extend(position)
        page_sql += ' ORDER BY d.last_at DESC, d.dialog_id DESC LIMIT %s'
    else:
        condition = ' AND '.join(where)
        if cursor_value is None:
            cursor.execute(f'SELECT COUNT(DISTINCT dialog_id) FROM c2d_archive_chats WHERE {condition}', params)
            total = int(cursor.fetchone()[0])
        page_sql = (
            "WITH hits AS (SELECT DISTINCT ON (dialog_id) dialog_id, id AS hit_id, ended_at AS at, last_text "
            f"FROM c2d_archive_chats WHERE {condition} ORDER BY dialog_id, ended_at DESC, id DESC) "
            f"SELECT {columns}, hits.at, COALESCE(hits.last_text, d.last_text), hits.hit_id "
            "FROM hits JOIN c2d_archive_dialogs d USING (dialog_id)")
        page_params = list(params)
        if position:
            page_sql += ' WHERE (hits.at, d.dialog_id) < (%s, %s)'
            page_params.extend(position)
        page_sql += ' ORDER BY hits.at DESC, d.dialog_id DESC LIMIT %s'
    cursor.execute(page_sql, page_params + [limit + 1])
    rows = cursor.fetchall()
    width = len(DIALOG_COLUMNS)
    items = [_dialog_item(row[:width], row[width], row[width + 1], row[width + 2]) for row in rows[:limit]]
    next_cursor = (encode_cursor(rows[limit - 1][width], rows[limit - 1][0]) if len(rows) > limit else None)
    _attach_hit_messages(cursor, items, query)
    result = {'items': items, 'next_cursor': next_cursor, 'total': total}
    if cursor_value is None:
        result['facets'] = facets(cursor, query=query, day_from=day_from, day_to=day_to, park=park)
    return result


SNIPPET_BEFORE = 40
SNIPPET_LENGTH = 170


def _words_match(tokens, words):
    return all(any(token.startswith(word) for token in tokens) for word in words)


def hit_message(messages, words):
    """(id, отрывок) первого сообщения водителя, оператора или заметки, где есть все слова
    запроса (префиксами, как в поиске) — его строка списка и показывает, и к нему диалог
    откроется. Нет такого (нашлось по имени, парку, оператору) — (None, None)."""
    for message in messages:
        if message_kind(message) not in SEARCH_KINDS:
            continue
        text = ' '.join(plain_text(message.get('text')).split())
        if not text or not _words_match(search_words(text), words):
            continue
        folded = text.casefold().replace('ё', 'е')
        first = min((match.start() for word in words
                     for match in re.finditer(r'(?<![^\W_])' + re.escape(word), folded)), default=0)
        start = max(0, first - SNIPPET_BEFORE)
        if start:
            space = text.find(' ', start)
            start = space + 1 if 0 <= space < first else start
        snippet = text[start:start + SNIPPET_LENGTH]
        return int(message.get('id') or 0), ('…' if start else '') + snippet + ('…' if start + SNIPPET_LENGTH < len(text) else '')
    return None, None


def _attach_hit_messages(cursor, items, query):
    """Найденное — на виду: к строке списка отрывок найденного сообщения и его id."""
    words = [w[:40] for w in search_words(query)[:8]]
    hits = [item['hit_chat_id'] for item in items if item.get('hit_chat_id')]
    for item in items:
        item['hit_message_id'], item['hit_text'] = None, None
    if not words or not hits:
        return
    cursor.execute('SELECT id, messages FROM c2d_archive_chats WHERE id = ANY(%s)', (hits,))
    found = {}
    for chat_id, blob in cursor.fetchall():
        messages, _stats = unpack_chat(blob)
        found[chat_id] = hit_message(messages, words)
    for item in items:
        if item.get('hit_chat_id') in found:
            item['hit_message_id'], item['hit_text'] = found[item['hit_chat_id']]


def archive_months(cursor):
    """Месяцы архива [(первый день, следующий за последним, 'ГГГГ-ММ')] по принятым суткам."""
    cursor.execute('SELECT MIN(day), MAX(day) FROM c2d_archive_days')
    first, last = cursor.fetchone()
    months = []
    if not first or not last:
        return months
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        start = datetime(year, month, 1)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        months.append((start, datetime(year, month, 1), start.strftime('%Y-%m')))
    return months


def facets(cursor, *, query='', day_from=None, day_to=None, park=None):
    """Сколько диалогов нашлось бы в каждом парке (при том же поиске и периоде) и в каждом месяце
    (при том же поиске и парке) — числа у фильтров, чтобы было видно, куда смотреть."""
    where, params = chat_filters(query=query, day_from=day_from, day_to=day_to)
    cursor.execute(
        f"SELECT park, COUNT(DISTINCT dialog_id) FROM c2d_archive_chats WHERE {' AND '.join(where)} "
        "GROUP BY park ORDER BY COUNT(DISTINCT dialog_id) DESC, park", params)
    parks = [{'value': name, 'dialogs': int(count)} for name, count in cursor.fetchall() if name]
    months = archive_months(cursor)
    month_counts = []
    if months:
        where, params = chat_filters(query=query, park=park)
        columns = ', '.join(
            'COUNT(DISTINCT dialog_id) FILTER (WHERE ended_at >= %s AND started_at < %s)' for _ in months)
        cursor.execute(f"SELECT {columns} FROM c2d_archive_chats WHERE {' AND '.join(where)}",
                       [value for start, end, _key in months for value in (start, end)] + params)
        counts = cursor.fetchone()
        month_counts = [{'month': key, 'dialogs': int(count or 0)} for (_s, _e, key), count in zip(months, counts)]
    return {'parks': parks, 'months': month_counts}


def direction(message):
    """С какой стороны ленты сообщение: in — водитель, out — оператор, автоответ и опрос,
    system — отметки Chat2Desk посередине. Ответ водителя на опрос (цифра 1–5) приходит без
    вида, как и сам опрос, — его отличаем по тексту."""
    kind = message_kind(message)
    if kind == 'from_client':
        return 'in'
    if kind == 'system':
        return 'system'
    if kind == 'survey' and re.fullmatch(r'\s*[1-5]\s*', str(message.get('text') or '')):
        return 'in'
    return 'out'


def display_message(message, signer):
    created = created_local(message)
    files = []
    for item in message.get('_files') or ():
        if not isinstance(item, dict):
            continue
        path, link = item.get('path'), item.get('url')
        if path:
            url = signer.url(path) if signer else None
        elif link:
            # Файл не скачался при выгрузке — ссылка Chat2Desk как была (их хранилище открытое).
            path, url = link.split('?', 1)[0], link
        else:
            continue
        files.append({'kind': archive_files.kind(path), 'label': item.get('label') or 'файл',
                      'name': path.rsplit('/', 1)[-1], 'url': url})
    return {
        'id': int(message.get('id') or 0),
        'at': created.isoformat() if created else None,
        'kind': message_kind(message),
        'direction': direction(message),
        'who': message.get('_who') or None,
        'text': plain_text(message.get('text')),
        'files': files,
        'location': location(message.get('coordinates')),
    }


def location(value):
    """Геопозиция Chat2Desk («77.0642 43.3360» — долгота, широта) → {lat, lon}; иначе None."""
    try:
        lon, lat = (float(part) for part in str(value or '').replace(',', ' ').split())
    except (TypeError, ValueError):
        return None
    return {'lat': lat, 'lon': lon} if -90 <= lat <= 90 and -180 <= lon <= 180 else None


def stats_time(value):
    """Время из отчёта request_stats — уже местное без пояса; с поясом — переводим в Алматы."""
    text = str(value or '').strip()
    if not text:
        return None
    utc = text.endswith(' UTC')
    try:
        parsed = datetime.fromisoformat(text.replace(' UTC', '').replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return parsed.replace(tzinfo=None) - parsed.utcoffset() + ALMATY_OFFSET
    return parsed + ALMATY_OFFSET if utc else parsed


def _split_tags(value):
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [part.strip() for part in re.split(r'[,;\n]', str(value or '')) if part.strip()]


def _custom_fields(value):
    data = value
    if isinstance(value, str):
        if not value.strip():
            return []
        try:
            data = json.loads(value)
        except ValueError:
            return [['Поля карточки', value.strip()]]
    if isinstance(data, dict):
        return [[str(key), str(item)] for key, item in data.items() if item not in (None, '', [], {})]
    return []


def client_card(stats, driver_name):
    """«Карточка клиента» Chat2Desk по последней строке отчёта обращения: страна, комментарий
    (у СЗоВ там ссылка на водителя в Fleet), теги и поля карточки."""
    stats = stats or {}

    def text(field):
        return str(stats.get(field) or '').strip() or None

    assigned = text('assigned_name')
    return {
        'assigned_name': assigned if assigned and assigned != driver_name and not assigned.startswith('[') else None,
        'country': text('client_country'), 'region': text('client_region'),
        'comment': text('client_comment'), 'tags': _split_tags(stats.get('client_tags')),
        'fields': _custom_fields(stats.get('client_custom_fields')),
        'channel_phone': text('channel_phone'),
    }


def get_dialog(cursor, dialog_id, signer):
    """Диалог целиком: все обращения водителя в этом канале по порядку и все сообщения."""
    cursor.execute(
        f"SELECT {', '.join(DIALOG_COLUMNS)}, first_at, last_at FROM c2d_archive_dialogs WHERE dialog_id = %s",
        (int(dialog_id),))
    head = cursor.fetchone()
    if not head:
        return None
    dialog = dict(zip(DIALOG_COLUMNS, head[:len(DIALOG_COLUMNS)]))
    dialog.update(id=dialog.pop('dialog_id'), first_at=_iso(head[-2]), last_at=_iso(head[-1]))
    cursor.execute(
        """
        SELECT id, request_id, started_at, ended_at, operator_name, reaction_sec, rating, rating_text, messages
          FROM c2d_archive_chats WHERE dialog_id = %s ORDER BY started_at, id
        """, (int(dialog_id),))
    requests, messages, latest_stats = [], [], None
    for chat_id, request_id, started, ended, operator, reaction, rating, rating_text, blob in cursor.fetchall():
        chat_messages, stats = unpack_chat(blob)
        if stats:
            latest_stats = stats
        if request_id:
            requests.append({
                'chat_id': chat_id, 'request_id': request_id,
                'started_at': _iso(stats_time((stats or {}).get('request_start')) or started),
                'ended_at': _iso(stats_time((stats or {}).get('request_end')) or ended),
                'operator_name': operator, 'reaction_sec': reaction,
                'rating': float(rating) if rating is not None else None, 'rating_text': rating_text,
                'tags': _split_tags((stats or {}).get('request_tags')),
            })
        for message in chat_messages:
            shown = display_message(message, signer)
            shown['chat_id'] = chat_id
            messages.append(shown)
    messages.sort(key=lambda item: (item['at'] or '', item['id']))
    return {'dialog': dialog, 'card': client_card(latest_stats, dialog.get('driver_name')),
            'requests': requests, 'messages': messages}


def summary(cursor):
    cursor.execute(
        """
        SELECT MIN(day), MAX(day), COUNT(*), COUNT(*) FILTER (WHERE ok),
               COALESCE(SUM(saved), 0), COALESCE(SUM(vendor_total), 0)
          FROM c2d_archive_days
        """)
    first, last, days, days_ok, saved, vendor = cursor.fetchone()
    cursor.execute(
        """
        SELECT park, COUNT(*) FROM c2d_archive_dialogs
         GROUP BY park ORDER BY COUNT(*) DESC, park
        """)
    parks = [{'park': park or 'Без таксопарка', 'value': park, 'dialogs': int(count)}
             for park, count in cursor.fetchall()]
    cursor.execute("SELECT COUNT(*), COALESCE(SUM(files_count), 0) FROM c2d_archive_chats WHERE NOT service_only")
    chats, files = cursor.fetchone()
    cursor.execute("SELECT COUNT(*) FROM c2d_archive_dialogs")
    dialogs = cursor.fetchone()[0]
    cursor.execute("SELECT day, vendor_total, saved, ok FROM c2d_archive_days ORDER BY day")
    day_rows = [{'day': _iso(day), 'vendor_total': vendor_total, 'saved': saved_day, 'ok': bool(ok)}
                for day, vendor_total, saved_day, ok in cursor.fetchall()]
    return {
        'from': _iso(first), 'to': _iso(last), 'days': int(days), 'days_ok': int(days_ok),
        'messages': int(saved), 'vendor_messages': int(vendor), 'chats': int(chats),
        'dialogs': int(dialogs), 'files': int(files), 'parks': parks, 'day_rows': day_rows,
    }
