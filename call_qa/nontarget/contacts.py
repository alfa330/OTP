# -*- coding: utf-8 -*-
"""Номер клиента, звонки и переписка по заявке → единая лента (БФТ, ФТ-1 и ФТ-2).

Номер клиента. API заявок Syntony отдаёт только маску «+7 (***) ***-**-12», поэтому номер ищется:
1. в переписке Syntony — у диалога есть id заявки (syntony_chat_conversations.lead_id) и полный
   номер собеседника; это самый точный путь;
2. у заявки, заведённой звонком на линию, — по заводящему звонку: звонок станции в минуту создания
   (от трёх минут до, минута после) с теми же двумя последними цифрами. Syntony заводит заявку
   через 9–82 с после начала звонка (сверка 01.12.2026), бывает и по исходящему оператора;
3. у остальных — по исходящим ответственного менеджера на номер с теми же двумя цифрами — только
   в первый час после срока первого касания (днём — создание + 10 минут, ночью — 10:00 утра).
   Менеджер Syntony сопоставляется с внутренним номером станции по ФИО справочника «Касаний»
   (написания в Syntony и в портале расходятся: «Максуткызы» и «Махсұтқызы» — сравнение мягкое).
   Окно ограничено намеренно: самопроверка 14.12 на заявках с известным номером — верные звонки
   шли в первые 48 минут, а неверный (чужой клиент с теми же цифрами) — через 98: менеджер так и
   не позвонил настоящему клиенту, и совпал случайный звонок.
Номер берётся, только если кандидат РОВНО один: чужой разговор в разборе хуже, чем «нет данных».

Окно заявки — от создания (минус 2 минуты: заявку-звонок Syntony заводит после начала звонка) до
закрытия (плюс минута). Звонки — из «Касаний» (cdr_touches, станция отдела продаж), переписка — из
базы чатов Syntony (вебхуки и забор API, syntony_chats).
"""

from __future__ import annotations

import re
from datetime import timedelta
from difflib import SequenceMatcher

from .syntony import ALMATY

CREATING_BEFORE = timedelta(minutes=3)
MANAGER_CALL_GRACE = timedelta(minutes=60)
CREATING_AFTER = timedelta(minutes=1)
WINDOW_BEFORE = timedelta(minutes=2)
WINDOW_AFTER = timedelta(minutes=1)
MESSAGE_AFTER = timedelta(minutes=2)

TYPE_OUT = 'Исходящий'


def digits(value):
    return re.sub(r'\D', '', str(value or ''))


def norm10(phone):
    value = digits(phone)
    return value[-10:] if len(value) >= 10 else ''


def norm11(phone):
    value = norm10(phone)
    return ('7' + value) if value else ''


def mask_tail(masked):
    value = digits(masked)
    return value[-2:] if len(value) >= 2 else ''


def local_naive(moment):
    """TIMESTAMPTZ → стенные часы Алматы без пояса (как started_at «Касаний»)."""
    if moment is None:
        return None
    if moment.tzinfo is None:
        return moment
    return moment.astimezone(ALMATY).replace(tzinfo=None)


# ── Номер клиента ────────────────────────────────────────────────────────────

CONVERSATION_PHONE_SQL = """
SELECT contact_phone
  FROM syntony_chat_conversations
 WHERE lead_id = %s AND COALESCE(contact_phone, '') <> ''
 ORDER BY last_message_at DESC NULLS LAST
 LIMIT 5
"""

CREATING_CALL_SQL = """
SELECT DISTINCT phone
  FROM cdr_touches
 WHERE started_at BETWEEN %s AND %s AND right(phone, 2) = %s
"""

MANAGER_CALLS_SQL = """
SELECT DISTINCT phone
  FROM cdr_touches
 WHERE started_at BETWEEN %s AND %s AND right(phone, 2) = %s
   AND call_type = %s AND ext = ANY(%s)
"""


# Казахские буквы → русские: в Syntony и в портале одно ФИО пишут по-разному («Ақниет» и «Акниет»).
_KAZAKH = str.maketrans({'ә': 'а', 'ғ': 'г', 'қ': 'к', 'ң': 'н', 'ө': 'о', 'ұ': 'у', 'ү': 'у', 'һ': 'х',
                         'і': 'и', 'ё': 'е'})


def _name_words(name):
    text = str(name or '').lower().translate(_KAZAKH)
    return [word for word in re.split(r'[^\w]+', text) if len(word) > 1]


def names_match(a, b):
    """ФИО Syntony и справочника: одно слово совпало точно, второе похоже (≥ 0,8)."""
    left, right = _name_words(a), _name_words(b)
    if len(left) < 2 or len(right) < 2:
        return False
    exact = set(left) & set(right)
    if not exact:
        return False
    rest_l = [word for word in left if word not in exact]
    rest_r = [word for word in right if word not in exact]
    if not rest_l or not rest_r:
        return len(exact) >= 2
    return max(SequenceMatcher(None, x, y).ratio() for x in rest_l for y in rest_r) >= 0.8


def manager_exts(directory, manager_name, day_iso):
    """Внутренние номера станции, которые в этот день числились за менеджером."""
    out = []
    for ext, record in (directory or {}).items():
        periods = record.get('periods') or []
        best = periods[0] if periods else None
        for period in periods:
            if period.get('since') and day_iso >= str(period['since'])[:10]:
                best = period
        if best and names_match(best.get('name'), manager_name):
            out.append(str(ext))
    return out


def manager_window_end(created, closed, sla):
    """Докуда искать звонок ответственного: час после срока первого касания, не позже закрытия."""
    from . import rules
    return min(closed + WINDOW_AFTER, rules.touch_deadline(created, sla) + MANAGER_CALL_GRACE)


def resolve_phone(cursor, lead, directory=None, sla=None):
    """→ (номер 7XXXXXXXXXX | None, источник 'api'|'chat'|'call'|'manager_call' | None)."""
    if lead.get('phone'):
        return norm11(lead['phone']), lead.get('phone_source') or 'api'
    cursor.execute(CONVERSATION_PHONE_SQL, (lead['lead_id'],))
    phones = {norm11(row[0]) for row in cursor.fetchall() if norm11(row[0])}
    if len(phones) == 1:
        return phones.pop(), 'chat'
    tail = mask_tail(lead.get('phone_masked'))
    if len(tail) != 2:
        return None, None
    created = local_naive(lead['created_at'])
    closed = local_naive(lead['closed_at'])
    if lead.get('channel') == 'phone':
        cursor.execute(CREATING_CALL_SQL, (created - CREATING_BEFORE, created + CREATING_AFTER, tail))
        found = {norm11(row[0]) for row in cursor.fetchall() if norm11(row[0])}
        if len(found) == 1:
            return found.pop(), 'call'
    exts = manager_exts(directory, lead.get('assigned_name'), created.date().isoformat()) if directory else []
    if exts:
        from . import rules
        end = manager_window_end(created, closed, sla or rules.DEFAULT_SETTINGS['sla'])
        cursor.execute(MANAGER_CALLS_SQL, (created - WINDOW_BEFORE, end, tail, TYPE_OUT, exts))
        found = {norm11(row[0]) for row in cursor.fetchall() if norm11(row[0])}
        if len(found) == 1:
            return found.pop(), 'manager_call'
    return None, None


# ── Звонки ───────────────────────────────────────────────────────────────────

CALLS_SQL = """
SELECT linkedid, phone, started_at, answered_at, ext, call_type, result, talk_seconds,
       recording_url, hangup_side
  FROM cdr_touches
 WHERE phone = %s AND started_at BETWEEN %s AND %s
 ORDER BY started_at, linkedid
"""


def lead_calls(cursor, lead, phone, resolve_operator=None):
    """Звонки номера в окне заявки: [{linkedid, phone, started_at, direction, …}]."""
    created = local_naive(lead['created_at'])
    closed = local_naive(lead['closed_at'])
    cursor.execute(CALLS_SQL, (norm10(phone), created - WINDOW_BEFORE, closed + WINDOW_AFTER))
    out = []
    for row in cursor.fetchall():
        (linkedid, number, started, answered, ext, call_type, result, talk, recording, hangup) = row
        operator = None
        if resolve_operator and ext:
            operator = (resolve_operator(ext, started) or (None,))[0]
        out.append({
            'linkedid': str(linkedid), 'phone': str(number), 'started_at': started,
            'answered_at': answered, 'ext': str(ext or ''), 'call_type': call_type,
            'direction': 'out' if call_type == TYPE_OUT else 'in',
            'result': result, 'talk_seconds': int(talk or 0), 'recording_url': recording,
            'hangup_side': hangup, 'operator_name': operator,
        })
    return out


def call_needs_audio(call, short_seconds):
    """Звонок стоит расшифровывать: разговор не короче нормы и есть ссылка на СВОЮ запись."""
    from cdr import touches as cdr_touches
    if int(call.get('talk_seconds') or 0) < int(short_seconds):
        return False, 'short' if int(call.get('talk_seconds') or 0) > 0 else 'missed'
    url = call.get('recording_url')
    if not url:
        return False, 'no_record'
    if not cdr_touches.recording_belongs_to(url, call.get('ext'), call.get('phone'), call.get('linkedid')):
        # У части принятых входящих станция подставляет файл другого агента группы вызова —
        # чужой разговор или тишина (cdr/touches.recording_belongs_to).
        return False, 'no_record'
    return True, None


# ── Переписка ────────────────────────────────────────────────────────────────

MESSAGES_SQL = r"""
WITH dialogs AS (
    SELECT id, channel_name FROM syntony_chat_conversations WHERE lead_id = %(lead)s
    UNION
    SELECT id, channel_name FROM syntony_chat_conversations
     WHERE %(tail)s <> '' AND right(regexp_replace(contact_phone, '\D', '', 'g'), 9) = %(tail)s
)
SELECT m.id, m.conversation_id, m.direction, m.sender_type, m.author_name, m.content_type,
       m.text, m.media, m.created_at, m.delete_scope, m.status, d.channel_name
  FROM syntony_chat_messages m
  JOIN dialogs d ON d.id = m.conversation_id
 WHERE m.created_at BETWEEN %(since)s AND %(until)s
 ORDER BY m.created_at, m.id
"""


def message_who(direction, sender_type):
    """Сторона сообщения — то же правило, что у ленты чатов Syntony (syntony_chats/thread.py)."""
    direction = str(direction or '').lower()
    sender = str(sender_type or '').lower()
    if sender == 'system':
        return 'system'
    if direction == 'inbound' and sender in ('', 'contact'):
        return 'client'
    if direction == 'outbound' and sender == 'human':
        return 'manager'
    return 'ai'


def lead_messages(cursor, lead, phone):
    """Сообщения заявки: диалоги с её id и диалоги номера клиента, в окне заявки."""
    tail = norm10(phone)[-9:] if phone else ''
    since = lead['created_at'] - WINDOW_BEFORE
    until = lead['closed_at'] + MESSAGE_AFTER
    cursor.execute(MESSAGES_SQL, {'lead': lead['lead_id'], 'tail': tail, 'since': since, 'until': until})
    out = []
    for row in cursor.fetchall():
        (message_id, conversation_id, direction, sender_type, author, content_type, text, media,
         created, delete_scope, status, channel_name) = row
        if str(delete_scope or '').lower() == 'unsent':
            continue
        out.append({
            'id': str(message_id), 'conversation_id': conversation_id,
            'who': message_who(direction, sender_type), 'author': author,
            'content': str(content_type or 'text').lower(), 'text': text or '',
            'at': local_naive(created), 'channel': channel_name,
            'has_media': isinstance(media, dict) and bool(media),
        })
    return out


# ── Лента ────────────────────────────────────────────────────────────────────

def _iso(moment):
    return moment.strftime('%Y-%m-%dT%H:%M:%S') if moment else None


def build_timeline(calls, messages, call_rows=None, voices=None):
    """Звонки и сообщения по времени → лента для карточки и модели.

    call_rows — {linkedid: строка qa_nt_calls} (состояние записи и расшифровка), voices —
    {id сообщения: текст голосового}."""
    call_rows = call_rows or {}
    voices = voices or {}
    items = []
    for call in calls:
        stored = call_rows.get(call['linkedid']) or {}
        items.append({
            'kind': 'call', 'id': call['linkedid'], 'at': _iso(call['started_at']),
            'direction': call['direction'], 'result': call.get('result'),
            'talk_seconds': call.get('talk_seconds') or 0, 'ext': call.get('ext'),
            'operator': call.get('operator_name'), 'state': stored.get('state'),
            'transcript': stored.get('transcript') or [],
            'has_audio': bool(stored.get('audio_path')),
        })
    for message in messages:
        items.append({
            'kind': 'message', 'id': message['id'], 'at': _iso(message['at']),
            'who': message['who'], 'author': message.get('author'),
            'content': message.get('content'), 'text': message.get('text') or '',
            'voice_text': voices.get(message['id']),
        })
    items.sort(key=lambda item: (item['at'] or '', 0 if item['kind'] == 'call' else 1))
    number = 0
    for item in items:
        if item['kind'] == 'call':
            number += 1
            item['n'] = number
    return items


def facts_inputs(timeline):
    """Лента → входы rules.compute_facts (моменты — datetime)."""
    from datetime import datetime
    calls, messages = [], []
    for item in timeline or []:
        at = datetime.strptime(item['at'], '%Y-%m-%dT%H:%M:%S') if item.get('at') else None
        if at is None:
            continue
        if item['kind'] == 'call':
            calls.append({'id': item['id'], 'at': at, 'direction': item.get('direction'),
                          'talk_seconds': item.get('talk_seconds') or 0, 'result': item.get('result'),
                          'transcribed': bool(item.get('transcript'))})
        else:
            messages.append({'id': item['id'], 'at': at, 'who': item.get('who'),
                             'kind': item.get('content'),
                             'text': item.get('voice_text') or item.get('text') or ''})
    return calls, messages


def dedupe_by_phone(leads):
    """Дубли одного номера за сутки (БФТ 4.2): разбор — по последнему закрытию.

    leads — [{lead_id, phone, closed_at}] → {lead_id: id заявки, куда он сведён} для всех, кроме
    последней у своего номера. Заявки без номера не сводятся."""
    by_phone = {}
    for lead in leads:
        phone = norm11(lead.get('phone'))
        if phone:
            by_phone.setdefault(phone, []).append(lead)
    merged = {}
    for group in by_phone.values():
        if len(group) < 2:
            continue
        group = sorted(group, key=lambda item: (item['closed_at'], item['lead_id']))
        keeper = group[-1]['lead_id']
        for lead in group[:-1]:
            merged[lead['lead_id']] = keeper
    return merged

