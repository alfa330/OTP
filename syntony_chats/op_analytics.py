"""«Аналитика» раздела «Чаты Syntony» — показатели менеджеров отдела продаж по переписке Syntony
(задача IC-3, 02.12.2026).

Владелец 02.12.2026: «в разделе чаты синтони, слева от кнопки доступ сделать кнопку аналитика, она
будет для ОП, сделать такие же метрики как и было до этого но с данными синтони, доступы пусть будут
как и были с аналитикой в чатах ОП». Задача IC-3 (Абдраман Зарина): к прежним показателям —
«Отработанные часы» из учёта рабочего времени и «Чаты/час» = диалоги / отработанные часы.

Показатели и их правила — «Аналитики» «Чатов ОП» (database.py: _WAZZUP_ANALYTICS_CTE), данные —
переписка Syntony в нашей базе (вебхук и сторож API, syntony_chats/sync.py):

* **Чьи чаты** — номера отдела продаж в Syntony: тот же список, что у «Табло ОП · Чат»
  (verifiers.channel_ids()), без номеров «Реестра тестовых номеров».
* **Чат** — собеседник на номере, как чат Wazzup — номер клиента на канале (ключ тот же, что у
  табло: contact_id диалога, без него — сам диалог). У водителя на номере бывает несколько
  диалогов Syntony (закрыли — следующее сообщение открывает новый); чат у них один.
* **Сообщения** — ответы сотрудника клиентам (sender_type human); не ушедшие («unsent») не в счёт,
  ответы ИИ Syntony — ничьи.
* **Диалоги** — «чат × день» (Алматы), где сотрудник писал: чат в два разных дня — дважды.
* **Время ответа** — на чат за период одно значение, засчитанное ответившему: от сообщения клиента
  до первого ответа сотрудника. В Wazzup ИИ не было; для него — решения владельца 26.11.2026 по
  «Табло ОП · Чат» (op_wallboard/chat.py, тот же автомат): ответ ИИ закрывает ожидание и никому не
  засчитан — первый ответ считается от следующего сообщения клиента; ИИ передал чат человеку —
  клиент ждёт человека с момента передачи, и «передаю оператору» ИИ ожидание уже не закрывает.
  Ответ сотрудника без имени (отправлен с телефона мимо Syntony) закрывает ожидание, но никому не
  засчитан — как эхо без автора в Wazzup. Служебные строки (звонки, напоминания) — не ответ и не
  начало разговора.
* **Человек** — по ФИО автора в Syntony, сопоставлением табло (bot_schedule2._op_chat_syntony_matcher)
  среди операторов ОП: сначала работающие, потом уволенные (их ответы за прошлые дни — тоже их).
  Не сопоставился — отдельная строка с именем из Syntony в группе «Без привязки».
* **Отработанные часы** — сумма Work time «Учёта часов» (daily_hours.work_time — в «Учёте часов» так
  и подписано: «Отработанные часы») за те же сутки периода. **Чаты/час** — диалоги ÷ часы; в итоге
  группы — только у тех, у кого часы есть: иначе диалоги человека без часов подняли бы итог.
* **Кто отвечал клиентам** (IC-374, владелец 14.12.2026: «доля обработанных чатов с ИИ» — «да
  добавь») — чаты номеров по тому, кто ответил клиенту: ИИ сам, ИИ и сотрудник, только сотрудник,
  ИИ передал без ответа, без ответа. Это про номера, а не про людей: чат, который ИИ закрыл сам,
  ничьей строки не имеет. Правила — у chat_kind ниже.

Период — сутки Алматы, обе границы включены. Переписка Syntony хранится 30 дней (sync.KEEP_DAYS) и
лежит в базе с запуска сторожа, а переписка ОП в ней — с дня перехода (verifiers.first_day(), 17.11;
раньше — Wazzup): раньше этих суток ни чатов, ни часов период не берёт, иначе часы без чатов
занизили бы «Чаты/час».

Модуль: чтение базы поверх готового курсора (load_*) и чистый расчёт (compute, summarize).
Ручка — bot_schedule2.py: /api/syntony/op_analytics; проверка — tests/test_syntony_op_analytics.py.
"""

import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, time as dtime, timedelta

from . import rules, szov, sync

LOCAL_TZ = szov.LOCAL_TZ
# Сколько суток Syntony хранится у нас (sync.KEEP_DAYS, окружение SYNTONY_CHATS_KEEP_DAYS).
KEEP_DAYS = sync.keep_days()

CLIENT = 'client'
HANDOFF = 'handoff'
AI = 'ai'
HUMAN = 'human'
# В одну и ту же миллисекунду: реплика клиента раньше ответа (ответ не бывает раньше вопроса),
# передача раньше «передаю оператору» ИИ — после передачи ИИ ожидание не закрывает.
_ORDER = {CLIENT: 0, HANDOFF: 1, AI: 2, HUMAN: 3}


@dataclass(frozen=True)
class Event:
    chat: tuple            # (канал, ключ чата)
    at: object             # момент с поясом
    kind: str              # CLIENT | HANDOFF | AI | HUMAN
    author: str = None     # ФИО автора ответа сотрудника в Syntony
    conversation: str = None
    id: str = ''


# Сообщения номеров ОП за окно. Нужны только чаты, где сотрудник писал (иначе ни диалога, ни
# засчитанного ответа), и только до его последнего ответа: позже ничего уже не засчитать —
# так в Python не едут чаты, которые целиком вёл ИИ, и хвосты переписки.
_EVENTS_SQL = """
    WITH msgs AS (
        SELECT m.id, m.conversation_id, c.channel_id,
               COALESCE(NULLIF(c.contact_id, ''), c.id) AS chat_key,
               CASE
                   WHEN m.direction = 'inbound' AND COALESCE(m.sender_type, '') IN ('', 'contact')
                       THEN 'client'
                   WHEN m.direction = 'outbound' AND m.sender_type = 'human'
                        AND m.delete_scope IS DISTINCT FROM 'unsent' THEN 'human'
                   WHEN m.direction = 'outbound' AND m.sender_type = 'ai'
                        AND m.delete_scope IS DISTINCT FROM 'unsent' THEN 'ai'
               END AS kind,
               m.author_name, m.created_at
          FROM syntony_chat_messages m
          JOIN syntony_chat_conversations c ON c.id = m.conversation_id
         WHERE m.created_at >= %(start)s AND m.created_at < %(end)s
           AND c.channel_id = ANY(%(channels)s)
           AND NOT {is_test}
    ),
    human_chats AS (
        SELECT channel_id, chat_key, max(created_at) AS last_human
          FROM msgs
         WHERE kind = 'human'
         GROUP BY channel_id, chat_key
    )
    SELECT m.channel_id, m.chat_key, m.conversation_id, m.kind, m.author_name, m.created_at, m.id
      FROM msgs m
      JOIN human_chats h ON h.channel_id = m.channel_id AND h.chat_key = m.chat_key
     WHERE m.kind IS NOT NULL AND m.created_at <= h.last_human
"""

# Передача человеку — снимок диалога помнит последнюю (handoff.requestedAt).
_HANDOFFS_SQL = """
    SELECT c.id, c.handoff ->> 'requestedAt'
      FROM syntony_chat_conversations c
     WHERE c.id = ANY(%(ids)s)
       AND c.handoff ->> 'requestedAt' IS NOT NULL
"""


def load_events(cursor, *, start, end, channels, is_test_sql=None):
    """События чатов номеров ОП за [start, end) (время с поясом) → [Event].

    is_test_sql(выражение номера) → SQL-условие «номер тестовый»; None — без проверки."""
    if not channels:
        return []
    is_test = is_test_sql('c.contact_phone') if is_test_sql else 'FALSE'
    cursor.execute(_EVENTS_SQL.format(is_test=is_test),
                   {'start': start, 'end': end, 'channels': sorted(channels)})
    events, conversations = [], {}
    for channel_id, chat_key, conversation_id, kind, author, created_at, message_id in cursor.fetchall():
        if created_at is None:
            continue
        chat = (channel_id, chat_key)
        events.append(Event(chat=chat, at=created_at, kind=kind, author=author or None,
                            conversation=conversation_id, id=str(message_id or '')))
        if conversation_id:
            conversations.setdefault(conversation_id, chat)
    if not conversations:
        return events
    cursor.execute(_HANDOFFS_SQL, {'ids': sorted(conversations)})
    for conversation_id, requested_at in cursor.fetchall():
        at = rules.parse_time(requested_at)
        if at is None or at < start or at >= end:
            continue
        events.append(Event(chat=conversations[conversation_id], at=at, kind=HANDOFF,
                            conversation=conversation_id, id='handoff-%s' % conversation_id))
    return events


# Кого сопоставлять: операторы и стажёры с направлением отдела продаж — те же, кого «Чаты ОП»
# предлагали в «Привязке» (list_wazzup_operator_candidates), но и уволенные: период — прошлое.
_PEOPLE_SQL = """
    SELECT u.id, u.name, COALESCE(u.status, ''), u.direction_id, d.name
      FROM users u
      JOIN directions d ON d.id = u.direction_id
     WHERE d.department_id = %s
       AND lower(COALESCE(u.role, '')) IN ('operator', 'trainee')
"""

_INACTIVE = ('fired', 'dismissal')


def load_people(cursor, department_id):
    """Операторы ОП → {id: {'name', 'working', 'direction_id', 'direction_name'}}."""
    cursor.execute(_PEOPLE_SQL, (int(department_id),))
    return {int(user_id): {'name': name or '', 'working': str(status).strip().lower() not in _INACTIVE,
                           'direction_id': direction_id, 'direction_name': direction_name}
            for user_id, name, status, direction_id, direction_name in cursor.fetchall()}


_HOURS_SQL = """
    SELECT operator_id, COALESCE(SUM(work_time), 0)
      FROM daily_hours
     WHERE operator_id = ANY(%s) AND day >= %s AND day <= %s
     GROUP BY operator_id
"""


def load_hours(cursor, user_ids, first_day, last_day):
    """Отработанные часы «Учёта часов» за сутки [first_day, last_day] → {id: часы}."""
    ids = sorted({int(value) for value in user_ids or ()})
    if not ids or first_day is None or last_day is None or last_day < first_day:
        return {}
    cursor.execute(_HOURS_SQL, (ids, first_day, last_day))
    return {int(user_id): float(hours or 0) for user_id, hours in cursor.fetchall()}


# ── Кто отвечал клиентам (IC-374) ────────────────────────────────────────────────────────────
#
# Единица — та же, что у «Диалогов»: чат (собеседник на номере) × сутки Алматы, но сутки, где писал
# клиент, — кто бы ему ни ответил: события выше берут только чаты с ответом сотрудника, а здесь нужны
# и те, что ИИ закрыл сам. Поэтому свой запрос, и счёт — в базе: за 30 дней на номерах ОП это сотни
# тысяч сообщений, а в Python едут тысячи строк «чат × сутки».

AI_ONLY = 'ai_only'                        # отвечал только ИИ, человеку не передавал
AI_AND_HUMAN = 'ai_and_human'              # ИИ и сотрудник (в том числе ИИ передал — сотрудник ответил)
HUMAN_ONLY = 'human_only'                  # только сотрудник: ИИ не отвечал и не передавал
HANDOFF_UNANSWERED = 'handoff_unanswered'  # ИИ передал человеку, а сотрудник в эти сутки не ответил
UNANSWERED = 'unanswered'                  # клиенту не ответил никто
AI_SHARE_KINDS = (AI_ONLY, AI_AND_HUMAN, HUMAN_ONLY, HANDOFF_UNANSWERED, UNANSWERED)

# Сутки — номером от начала окна, а не AT TIME ZONE базы: так они совпадают с сутками «Диалогов»
# (_local_day, пояс Python) при любой базе часовых поясов у Postgres. У Алматы нет перевода часов —
# в сутках ровно 86 400 секунд. Передачи — снимок диалога помнит последнюю (handoff.requestedAt),
# как и у времени ответа; к каким суткам она относится, решает Python.
_CHAT_DAYS_SQL = """
    SELECT c.channel_id,
           COALESCE(NULLIF(c.contact_id, ''), c.id),
           floor(extract(epoch FROM (m.created_at - %(start)s)) / 86400)::int,
           count(*) FILTER (WHERE m.direction = 'inbound' AND COALESCE(m.sender_type, '') IN ('', 'contact')),
           count(*) FILTER (WHERE m.direction = 'outbound' AND m.sender_type = 'ai'
                                  AND m.delete_scope IS DISTINCT FROM 'unsent'),
           count(*) FILTER (WHERE m.direction = 'outbound' AND m.sender_type = 'human'
                                  AND m.delete_scope IS DISTINCT FROM 'unsent'),
           array_agg(DISTINCT c.handoff ->> 'requestedAt')
               FILTER (WHERE c.handoff ->> 'requestedAt' IS NOT NULL)
      FROM syntony_chat_messages m
      JOIN syntony_chat_conversations c ON c.id = m.conversation_id
     WHERE m.created_at >= %(start)s AND m.created_at < %(end)s
       AND c.channel_id = ANY(%(channels)s)
       AND NOT {is_test}
     GROUP BY 1, 2, 3
"""


@dataclass(frozen=True)
class ChatDay:
    """Чат за сутки: сколько написал клиент, сколько ответили ИИ и сотрудники, была ли передача."""
    chat: tuple            # (канал, ключ чата)
    day: object            # сутки Алматы (date)
    client: int = 0
    ai: int = 0
    human: int = 0
    handoff: bool = False


def load_chat_days(cursor, *, start, end, channels, is_test_sql=None):
    """Чаты номеров за [start, end) по суткам → [ChatDay]. start — полночь Алматы (day_start)."""
    if not channels:
        return []
    is_test = is_test_sql('c.contact_phone') if is_test_sql else 'FALSE'
    cursor.execute(_CHAT_DAYS_SQL.format(is_test=is_test),
                   {'start': start, 'end': end, 'channels': sorted(channels)})
    first = _local_day(start)
    counts, handoffs = [], defaultdict(set)
    for channel_id, chat_key, index, client, ai, human, requested in cursor.fetchall():
        chat = (channel_id, chat_key)
        counts.append((chat, first + timedelta(days=int(index)), int(client or 0), int(ai or 0),
                       int(human or 0)))
        for value in requested or ():
            at = rules.parse_time(value)
            if at is not None and start <= at < end:
                handoffs[chat].add(_local_day(at))
    return [ChatDay(chat=chat, day=day, client=client, ai=ai, human=human, handoff=day in handoffs[chat])
            for chat, day, client, ai, human in counts]


def chat_kind(ai, human, handoff):
    """Кто ответил клиенту за сутки → один из AI_SHARE_KINDS.

    Ответ сотрудника решает: был он — «только сотрудник», а если рядом отвечал ИИ или ИИ передал чат —
    «ИИ и сотрудник». Без сотрудника передача — «передан без ответа» (клиент ждёт человека), иначе
    отвечал только ИИ — или никто. Ответ сотрудника без имени (с телефона мимо Syntony) — тоже ответ."""
    if human:
        return AI_AND_HUMAN if (ai or handoff) else HUMAN_ONLY
    if handoff:
        return HANDOFF_UNANSWERED
    return AI_ONLY if ai else UNANSWERED


def ai_share(chat_days):
    """[ChatDay] → поле ответа aiShare: чаты, где писал клиент, по видам и ответы ИИ и людей в них.

    Чат без реплики клиента в эти сутки (рассылка, ответ на вчерашнее) не в счёт: вопрос — кто
    отвечал клиентам. Сутки складываются: сумма по дням равна периоду."""
    counts = dict.fromkeys(AI_SHARE_KINDS, 0)
    ai_replies = human_replies = 0
    for row in chat_days or ():
        if not row.client:
            continue
        counts[chat_kind(row.ai, row.human, row.handoff)] += 1
        ai_replies += row.ai
        human_replies += row.human
    return {
        'chats': sum(counts.values()),
        'aiOnly': counts[AI_ONLY],
        'aiAndHuman': counts[AI_AND_HUMAN],
        'humanOnly': counts[HUMAN_ONLY],
        'handoffUnanswered': counts[HANDOFF_UNANSWERED],
        'unanswered': counts[UNANSWERED],
        'aiReplies': ai_replies,
        'humanReplies': human_replies,
    }


def make_resolver(people, matcher):
    """ФИО автора Syntony → id оператора ОП или None.

    matcher({id: ФИО}) → resolve(имя) — сопоставление табло. Сначала среди работающих: тёзка из
    уволенных не должен делать имя неоднозначным; не нашёлся — среди всех, включая уволенных."""
    working = matcher({user_id: p['name'] for user_id, p in people.items() if p['working']})
    everyone = matcher({user_id: p['name'] for user_id, p in people.items()})

    def resolve(author):
        if not author:
            return None
        found = working(author)
        return found if found is not None else everyone(author)
    return resolve


# ── Расчёт ─────────────────────────────────────────────────────────────────────────────────

@dataclass
class Person:
    """Показатели одной строки: сотрудник ОП ('u', id) или несопоставленный автор ('a', ФИО)."""
    key: tuple
    messages: int = 0
    dialogs: set = field(default_factory=set)
    last_at: object = None
    author: str = None
    author_at: object = None
    responses: list = field(default_factory=list)


def _local_day(moment):
    return moment.astimezone(LOCAL_TZ).date()


def compute(events, resolve):
    """События → {ключ: Person}.

    Ключ — ('u', id сотрудника) или ('a', ФИО из Syntony): строки сливаются по человеку, а не по
    написанию имени. Ответ без имени автора никому не засчитан и строкой не становится."""
    people = {}
    keys = {}

    def key_of(author):
        if not author:
            return None
        if author not in keys:
            user_id = resolve(author)
            keys[author] = ('u', int(user_id)) if user_id is not None else ('a', author)
        return keys[author]

    def person(key):
        if key not in people:
            people[key] = Person(key=key)
        return people[key]

    by_chat = defaultdict(list)
    for event in events or ():
        if event.at is not None and event.kind in _ORDER:
            by_chat[event.chat].append(event)
    for chat, items in by_chat.items():
        items.sort(key=lambda event: (event.at, _ORDER[event.kind], event.id or ''))
        pending = None          # с какого момента клиент ждёт ответа сотрудника
        awaiting_human = False  # ИИ передал чат человеку: ответы ИИ ожидание не закрывают
        conversation = None
        answered = False        # первый ответ чата за период уже засчитан
        for event in items:
            if event.conversation is not None and event.conversation != conversation:
                # Новый диалог того же водителя: передача жила в прошлом, этот ИИ ведёт заново.
                if conversation is not None:
                    awaiting_human = False
                conversation = event.conversation
            if event.kind == CLIENT:
                if pending is None:
                    pending = event.at
                continue
            if event.kind == HANDOFF:
                awaiting_human = True
                pending = event.at
                continue
            if event.kind == AI:
                if not awaiting_human:
                    pending = None
                continue
            awaiting_human = False
            key = key_of(event.author)
            if key is not None:
                row = person(key)
                row.messages += 1
                row.dialogs.add((chat, _local_day(event.at)))
                if row.last_at is None or event.at > row.last_at:
                    row.last_at = event.at
                if row.author_at is None or event.at >= row.author_at:
                    row.author, row.author_at = event.author, event.at
            if pending is not None:
                if not answered:
                    answered = True
                    if key is not None:
                        person(key).responses.append(max(0.0, (event.at - pending).total_seconds()))
                pending = None
    return people


def response_stats(values):
    """(число, среднее, медиана) — медиана как percentile_cont(0.5) у «Чатов ОП»."""
    values = list(values or ())
    if not values:
        return 0, None, None
    return len(values), float(statistics.fmean(values)), float(statistics.median(values))


def chats_per_hour(dialogs, hours):
    return (float(dialogs) / float(hours)) if hours and hours > 0 else None


def summarize(rows):
    """Итог набора строк: rows — [{'dialogs', 'messages', 'responses', 'hours'}] (hours None —
    часов нет). Чаты/час — по тем, у кого часы есть."""
    responses = [value for row in rows for value in row['responses']]
    answered, average, median = response_stats(responses)
    # Часы — у сопоставленных (у них «Учёт часов» есть, хоть и ноль); у «без привязки» — нет вовсе.
    known = [row['hours'] for row in rows if row.get('hours') is not None]
    with_hours = [row for row in rows if row.get('hours')]
    hours = sum(known) if known else None
    return {
        'managers': len(rows),
        'chats': sum(row['dialogs'] for row in rows),
        'messages': sum(row['messages'] for row in rows),
        'answered_chats': answered,
        'avg_response_secs': average,
        'median_response_secs': median,
        'worked_hours': hours,
        'chats_per_hour': chats_per_hour(sum(row['dialogs'] for row in with_hours),
                                         sum(row['hours'] for row in with_hours)),
    }


def report(rows, people, hours, *, group_key, group_label, direction_groups):
    """Ответ ручки: (строки, итог, группы) — поля «Аналитики» «Чатов ОП» (/api/wazzup/analytics)
    и новые workedHours / chatsPerHour.

    rows — compute(); people — load_people(); hours — load_hours(). group_key, group_label,
    direction_groups — правила групп «Чатов ОП» (bot_schedule2: _wazzup_group_key, …): группы те же,
    в том же порядке, названные — всегда, даже пустые."""
    items, by_direction = [], defaultdict(list)
    for key, row in rows.items():
        user = people.get(key[1]) if key[0] == 'u' else None
        # У сопоставленного часы есть всегда (нет строк в «Учёте часов» — ноль); у «без привязки» — нет.
        worked = float((hours or {}).get(key[1], 0.0)) if user else None
        answered, average, median = response_stats(row.responses)
        direction_id = user['direction_id'] if user else None
        direction_name = user['direction_name'] if user else None
        dialogs = len(row.dialogs)
        by_direction[direction_id].append({'direction_name': direction_name, 'dialogs': dialogs,
                                           'messages': row.messages, 'responses': row.responses,
                                           'hours': worked})
        items.append({
            'key': ('u:%s' % key[1]) if user else ('a:%s' % key[1]),
            'userId': key[1] if user else None,
            'name': user['name'] if user else key[1],
            'authorName': row.author,
            'linked': user is not None,
            'directionId': direction_id,
            'directionName': direction_name,
            'group': group_key(direction_id),
            'groupLabel': group_label(direction_id, direction_name),
            'dialogs': dialogs,
            'messages': row.messages,
            'answeredChats': answered,
            'avgResponseSecs': average,
            'medianResponseSecs': median,
            'lastMessageAt': row.last_at.astimezone(LOCAL_TZ).isoformat() if row.last_at else None,
            'workedHours': worked,
            'chatsPerHour': chats_per_hour(dialogs, worked),
        })
    items.sort(key=lambda item: (-item['dialogs'], -item['messages'], item['name']))

    directions = []
    for direction_id, direction_rows in by_direction.items():
        totals = summarize(direction_rows)
        totals.update(direction_id=direction_id, direction_name=direction_rows[0]['direction_name'])
        directions.append(totals)
    groups = direction_groups(directions)
    by_id = {row['direction_id']: row for row in directions}
    for group in groups:
        row = by_id.get(group['directionId']) or {}
        group['workedHours'] = row.get('worked_hours')
        group['chatsPerHour'] = row.get('chats_per_hour')

    total = summarize([row for direction_rows in by_direction.values() for row in direction_rows])
    summary = {'chats': total['chats'], 'messages': total['messages'],
               'answeredChats': total['answered_chats'],
               'avgResponseSecs': total['avg_response_secs'],
               'medianResponseSecs': total['median_response_secs'],
               'managers': total['managers'],
               'workedHours': total['worked_hours'],
               'chatsPerHour': total['chats_per_hour']}
    return items, summary, groups


# ── Период ─────────────────────────────────────────────────────────────────────────────────

def day_start(day):
    return datetime.combine(day, dtime(0, 0), tzinfo=LOCAL_TZ)


def first_covered_day(earliest):
    """Первые полные сутки данных Syntony (сторож начинает с полуночи, через 30 дней чистит
    старое) по самому раннему сообщению в базе, или None — данных нет."""
    if earliest is None:
        return None
    day = _local_day(earliest)
    state = {'earliest': earliest}
    return day if szov.coverage_gap(state, day_start(day)) is None else day + timedelta(days=1)


def data_start(earliest, not_before=None):
    """С каких суток есть данные: первые полные сутки в базе, но не раньше not_before — дня, с
    которого переписка ОП в Syntony (verifiers.first_day(): раньше она была в Wazzup)."""
    covered = first_covered_day(earliest)
    if covered is None:
        return None
    return max(covered, not_before) if not_before else covered


def period(date_from, date_to, *, today, earliest, not_before=None):
    """Сутки периода (обе включены) → (первые, последние, начало, конец, обрезан ли слева).

    Без начала — с первых суток данных (data_start); без конца — по сегодня. Начало раньше данных
    подтягивается к ним (часы без чатов занизили бы «Чаты/час»). None — данных нет вовсе
    или период целиком раньше них."""
    covered = data_start(earliest, not_before)
    if covered is None:
        return None
    first = date_from or covered
    last = min(date_to or today, today)
    clamped = first < covered
    first = max(first, covered)
    if last < first:
        return None
    return first, last, day_start(first), day_start(last + timedelta(days=1)), clamped
