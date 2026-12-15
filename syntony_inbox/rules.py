"""Правила экрана «Чаты Syntony» (IC-358) — чистые функции: ни базы, ни Flask.

ВКЛАДКИ — КАК У ОПЕРАТОРА В SYNTONY (скриншот из постановки): «ИИ ведёт», «У оператора»,
«Вернули ИИ», «Ждут ответа», «Мои», «Коллеги», «Завершены» — и наша «Уведомления».
Своих определений Syntony не публикует; правила ниже выведены из снимка диалога (§4 API
истории: status, assignedTo, handoff, lastInboundAt) и сверены 04.12.2026 с живой сетью
агрегатами (без номеров и текстов):

    ИИ ведёт      открыт, не у сотрудника (ИИ или «никто»), ИИ не ждёт оператора
                  и не «вернули ИИ»
    У оператора   открыт, ведёт сотрудник
    Вернули ИИ    открыт, ведёт ИИ, а передача сотруднику уже была и закрыта (resolvedAt)
    Ждут ответа   открыт, и ответ должен человек: ИИ передал чат, а его ещё не взяли,
                  или чат у сотрудника и последнее сообщение — водителя
    Мои/Коллеги   «У оператора», разделённые по сотруднику: я или другие
    Завершены     закрыт сегодня (сутки Алматы)

«Открыт» — status active и последнее сообщение не старше WINDOW_HOURS: Syntony сама диалоги
не закрывает (26 тыс. «active» в сети, большинство молчит неделями), а «Чаты» оператора —
живые сутки. Замер 04.12.2026 18:45: открытых за сутки у ИИ и «никого» 783 против «ИИ ведёт
769» на снимке Syntony в 18:12.

Вкладки первой строки делят открытые чаты без пересечений, кроме «Ждут ответа»: чат
сотрудника, где водитель написал последним, — и «У оператора», и «Ждут ответа» (как и в
Syntony, где «Мои» и «Коллеги» — тоже части «У оператора»).
"""

import os
from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo('Asia/Almaty')

# Пилот: новый экран видят только эти учётки — владелец портала и СВ СЗоВ (владелец 04.12.2026),
# чат-менеджеры СЗоВ со статусами из iCORE: сначала двое (08.12.2026), затем ещё восемь (владелец
# 08.12.2026: «поставь новое обновление для чат менеджеров») — остальным «Чаты Syntony» —
# прежнее окно Syntony. SYNTONY_INBOX_USERS в окружении сервера — свой список id через запятую
# или «all» (всем, кому открыт раздел): чтобы расширить круг, не дожидаясь выкладки.
PILOT_USER_IDS = frozenset({448, 55, 37, 227, 388, 225, 159, 13, 170, 134, 184, 188})
ENV_USERS = 'SYNTONY_INBOX_USERS'

WINDOW_HOURS = 24

TAB_AI = 'ai'
TAB_OPERATOR = 'operator'
TAB_RETURNED = 'returned'
TAB_WAITING = 'waiting'
TAB_MINE = 'mine'
TAB_COLLEAGUES = 'colleagues'
TAB_CLOSED = 'closed'
TAB_NOTIFICATIONS = 'notifications'

# Порядок — как на экране Syntony: первая строка, вторая строка, потом наша вкладка.
CHAT_TABS = (TAB_AI, TAB_OPERATOR, TAB_RETURNED, TAB_WAITING, TAB_MINE, TAB_COLLEAGUES, TAB_CLOSED)
TABS = CHAT_TABS + (TAB_NOTIFICATIONS,)

LIST_LIMIT = 300
SEARCH_MAX_LENGTH = 100
THREAD_CAP = 3000
NOTIFICATIONS_LIMIT = 200

# ── Направления: ОП и чат-менеджеры СЗоВ ────────────────────────────────────
#
# Владелец 07.12.2026: «нужно сделать разделение ОП и чат менеджеров СЗоВ, чтобы сейчас
# отображались только чаты чат менеджеров СЗоВ» — у СВ СЗоВ. Сеть Syntony одна, а номера в
# ней — отделов: СЗоВ — номера табло СЗоВ (syntony_chats/szov.channel_ids(), 17 номеров), ОП —
# все остальные номера сети (номера верификаторов, OLX парков, новые). Чат принадлежит номеру,
# на который пишет водитель, — по нему и делим, а не по сотруднику: чат, который пока ведёт ИИ,
# тоже уже чей-то.
#
# Кому что видно: сотруднику отдела СЗоВ или ОП (свой отдел или отдел, которым он руководит) —
# только его чаты; супер-админу — оба, выбор — подменю пункта сайдбара; остальным, кого
# супер-админ сам добавил в список окна, — оба, как было до разделения.
DIRECTION_OP = 'op'
DIRECTION_SZOV = 'szov'
DIRECTIONS = (DIRECTION_OP, DIRECTION_SZOV)
DIRECTION_LABELS = {DIRECTION_OP: 'ОП', DIRECTION_SZOV: 'СЗоВ'}


def directions_for(role, department_codes=()):
    """Направления, открытые человеку, в порядке DIRECTIONS (первое — по умолчанию)."""
    if str(role or '').strip().lower() == 'super_admin':
        return DIRECTIONS
    codes = {str(code or '').strip().lower() for code in department_codes or ()}
    own = tuple(direction for direction in DIRECTIONS if direction in codes)
    return own or DIRECTIONS


def clean_direction(value, allowed):
    """Направление из запроса, если оно открыто человеку; иначе — первое открытое."""
    value = str(value or '').strip().lower()
    allowed = tuple(allowed or DIRECTIONS)
    return value if value in allowed else allowed[0]


def direction_of(channel_id, szov_channels):
    """Чей чат — по номеру (каналу), на который пишет водитель."""
    return DIRECTION_SZOV if str(channel_id or '') in szov_channels else DIRECTION_OP


def channel_scope(direction, szov_channels):
    """Отбор чатов направления для SQL: ('only' | 'except', [id каналов СЗоВ])."""
    ids = sorted(str(item) for item in szov_channels)
    return ('only', ids) if direction == DIRECTION_SZOV else ('except', ids)

KIND_USER = 'user'
KIND_AI = 'ai'

# Причины закрытия диалога (closedReason): значения, увиденные в сети 04.12.2026.
# Незнакомая причина показывается как пришла — новые значения добавляются в рамках версии 1.
CLOSED_REASONS = {
    'resolved': 'вопрос решён',
    'driver_timeout': 'водитель не ответил',
    'no_response': 'без ответа',
    'auto_silence': 'закрыт по тишине',
    'spam': 'спам',
}

# Причина передачи оператору (handoff.reason). Пример из документа Syntony — complaint; остальные
# коды и подписи — из словаря её кабинета, раздел «Уведомления» (сверено 15.12.2026).
HANDOFF_REASONS = {
    'low_confidence': 'ИИ не уверен в ответе',
    'non_standard_request': 'нестандартное обращение',
    'crm_action_required': 'нужно действие в системе',
    'finance_question': 'вопрос по деньгам',
    'explicit_request': 'просит оператора',
    'repeated_misunderstanding': 'ИИ не понимает водителя',
    'verifier_failed_after_escalation': 'ответ ИИ дважды не прошёл проверку',
    'followup_exhausted': 'водитель не ответил на напоминания',
    'emotional_crisis': 'водитель в тяжёлом состоянии',
    'legal': 'юридический вопрос',
    'unspecified': '',
    'complaint': 'жалоба',
    'operator_request': 'просит оператора',
    'human_request': 'просит оператора',
    'unknown_answer': 'ИИ не знает ответа',
    'no_answer': 'ИИ не знает ответа',
    'sensitive': 'деликатный вопрос',
    'payment': 'оплата',
    'technical': 'техническая проблема',
}

# Коды отказа доставки WhatsApp (Meta), которые чаще всего видят операторы. Остальные —
# текстом провайдера как есть: он приходит «в том виде, в каком пришёл» (§9.3).
DELIVERY_ERRORS = {
    '131047': 'Прошло больше 24 часов с последнего сообщения водителя — WhatsApp пропускает только шаблон',
    '131026': 'Сообщение не доставлено: номер недоступен в WhatsApp или у водителя старое приложение',
    '131049': 'WhatsApp не доставил сообщение, чтобы не надоедать водителю',
    '131051': 'Такой вид сообщения WhatsApp не поддерживает',
    '131052': 'Не удалось скачать вложение водителя',
    '131053': 'Не удалось загрузить вложение',
    '470': 'Прошло больше 24 часов с последнего сообщения водителя — WhatsApp пропускает только шаблон',
}


def enabled_for(user_id, environ=None):
    """Включён ли новый экран этой учётке (пилот). Право на сам раздел проверяется отдельно."""
    environ = os.environ if environ is None else environ
    raw = str(environ.get(ENV_USERS) or '').strip().lower()
    if raw in ('all', '*'):
        return True
    try:
        user = int(user_id)
    except (TypeError, ValueError):
        return False
    if raw:
        ids = set()
        for part in raw.replace(';', ',').replace(' ', ',').split(','):
            if part.strip().isdigit():
                ids.add(int(part.strip()))
        return user in ids
    return user in PILOT_USER_IDS


def is_tab(value):
    return value in TABS


def clean_tab(value, default=TAB_AI):
    text = str(value or '').strip().lower()
    return text if text in TABS else default


def clean_search(value):
    """Строка поиска: без управляющих символов, до SEARCH_MAX_LENGTH знаков; '' — поиска нет."""
    text = ''.join(ch if ch.isprintable() else ' ' for ch in str(value or ''))
    return ' '.join(text.split())[:SEARCH_MAX_LENGTH]


def search_digits(value):
    """Цифры строки поиска — для поиска по номеру. Меньше 4 цифр номером не считается."""
    digits = ''.join(ch for ch in str(value or '') if ch.isdigit())
    return digits if len(digits) >= 4 else ''


def like_pattern(value):
    """Подстрока для ILIKE: % и _ в тексте человека — обычные символы, а не шаблон."""
    escaped = str(value).replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return '%' + escaped + '%'


def window_bounds(now):
    """(начало «живых суток» для открытых, начало сегодняшних суток Алматы для «Завершённых»)."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(LOCAL_TZ)
    day_start = datetime.combine(local.date(), dtime(0, 0), tzinfo=LOCAL_TZ)
    return now - timedelta(hours=WINDOW_HOURS), day_start


def parse_time(value):
    """ISO из JSON Syntony (handoff) → aware datetime или None."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value or '').strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def local_iso(moment):
    """aware datetime → стенные часы Алматы без пояса (как вся лента чатов портала)."""
    if moment is None:
        return None
    if isinstance(moment, str):
        moment = parse_time(moment)
        if moment is None:
            return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(LOCAL_TZ).replace(tzinfo=None).isoformat(timespec='seconds')


def handoff_state(handoff):
    """'open' — ИИ передал и сотрудник ещё не взял, 'resolved' — передача закрыта, None — не было."""
    if not isinstance(handoff, dict) or not handoff.get('requestedAt'):
        return None
    return 'resolved' if handoff.get('resolvedAt') else 'open'


def chat_tabs(chat, me_ids=()):
    """Во каких вкладках открытый или закрытый чат — то же правило, что SQL в queries.py.

    chat — {'status', 'assigned_kind', 'assigned_user_id', 'handoff', 'last_message_at',
    'last_inbound_at', 'closed_at'} (время — aware datetime). Окно времени здесь не
    проверяется: его отбирает запрос. Нужна для тестов и для карточки чата."""
    status = str(chat.get('status') or '').lower()
    if status == 'closed':
        return {TAB_CLOSED}
    if status != 'active':
        return set()
    kind = str(chat.get('assigned_kind') or '').lower()
    handoff = handoff_state(chat.get('handoff'))
    tabs = set()
    if kind == KIND_USER:
        tabs.add(TAB_OPERATOR)
        mine = str(chat.get('assigned_user_id') or '') in {str(item) for item in me_ids}
        tabs.add(TAB_MINE if mine else TAB_COLLEAGUES)
        last, inbound = chat.get('last_message_at'), chat.get('last_inbound_at')
        if inbound is not None and last is not None and inbound >= last:
            tabs.add(TAB_WAITING)
        return tabs
    if handoff == 'open':
        return {TAB_WAITING}
    if kind == KIND_AI and handoff == 'resolved':
        return {TAB_RETURNED}
    return {TAB_AI}


def closed_reason_label(reason):
    text = str(reason or '').strip()
    if not text:
        return ''
    return CLOSED_REASONS.get(text.lower(), text)


def handoff_reason_label(reason):
    text = str(reason or '').strip()
    if not text:
        return ''
    return HANDOFF_REASONS.get(text.lower(), text.replace('_', ' '))


def delivery_error_text(code, message):
    """Ошибка доставки → строка для оператора: знакомый код — нашими словами, иначе как есть."""
    code_text = str(code or '').strip()
    known = DELIVERY_ERRORS.get(code_text)
    if known:
        return known
    message_text = ' '.join(str(message or '').split())[:300]
    if message_text and code_text:
        return '%s (код %s)' % (message_text, code_text)
    if message_text:
        return message_text
    if code_text:
        return 'Сообщение не доставлено (код %s)' % code_text
    return 'Сообщение не доставлено'


def preview_text(text, content_type, delete_scope=None):
    """Последнее сообщение чата одной строкой для списка."""
    scope = str(delete_scope or '').lower()
    if scope == 'contact':
        return 'Водитель удалил сообщение'
    if scope == 'everyone':
        return 'Сообщение удалено'
    body = ' '.join(str(text or '').split())
    if body:
        return body[:160]
    kind = str(content_type or '').lower()
    return {
        'image': 'Фото', 'sticker': 'Стикер', 'audio': 'Голосовое сообщение', 'video': 'Видео',
        'document': 'Файл', 'location': 'Геопозиция', 'call': 'Звонок',
    }.get(kind, '')


def display_name(name, phone, external_id=None):
    """Имя собеседника: как у Syntony, иначе номер, иначе внешний id канала."""
    for value in (name, phone, external_id):
        text = ' '.join(str(value or '').split())
        if text:
            return text[:120]
    return 'Без имени'


def name_tokens(value):
    """Слова ФИО для сверки «я в Syntony»: строчными, ё→е, казахские буквы — русскими."""
    from wazzup.names import normalize_name
    return [part for part in normalize_name(value).split() if part]


def same_person(syntony_name, icore_name):
    """ФИО Syntony («Имя Фамилия», бывает с отчеством) — это человек iCORE?

    Слова Syntony все есть в ФИО iCORE, и их хотя бы два: «Мерей» одна совпала бы со многими."""
    theirs, ours = name_tokens(syntony_name), set(name_tokens(icore_name))
    return len(theirs) >= 2 and all(token in ours for token in theirs)


def notification_from_handoff(row):
    """Строка «ИИ передал чат» для вкладки «Уведомления». None — передачи нет."""
    handoff = row.get('handoff')
    if not isinstance(handoff, dict):
        return None
    requested = parse_time(handoff.get('requestedAt'))
    if requested is None:
        return None
    resolved = parse_time(handoff.get('resolvedAt'))
    summary = ' '.join(str(handoff.get('summary') or '').split())[:600]
    return {
        'id': 'handoff:%s:%s' % (row['id'], requested.isoformat()),
        'kind': 'handoff',
        'at': local_iso(requested),
        'at_utc': requested,
        'conversation_id': row['id'],
        'name': display_name(row.get('contact_name'), row.get('contact_phone'), row.get('contact_external_id')),
        'park': row.get('park_name') or '',
        'reason': handoff_reason_label(handoff.get('reason')),
        'summary': summary,
        'taken': bool(resolved),
        'taken_at': local_iso(resolved),
        'operator': row.get('assigned_user_name') or '' if str(row.get('assigned_kind') or '') == KIND_USER else '',
    }


def notification_from_error(row):
    """Строка «Сообщение не доставлено» для вкладки «Уведомления»."""
    at = row.get('at')
    return {
        'id': 'error:%s' % row['message_id'],
        'kind': 'error',
        'at': local_iso(at),
        'at_utc': at,
        'conversation_id': row['conversation_id'],
        'message_id': row['message_id'],
        'name': display_name(row.get('contact_name'), row.get('contact_phone'), row.get('contact_external_id')),
        'park': row.get('park_name') or '',
        'reason': delivery_error_text(row.get('error_code'), row.get('error_message')),
        'summary': preview_text(row.get('text'), row.get('content_type')),
        'author': row.get('author_name') or ('ИИ-агент' if str(row.get('sender_type') or '') == 'ai' else ''),
    }


def merge_notifications(handoffs, errors, since, limit=NOTIFICATIONS_LIMIT):
    """Передачи и ошибки за окно → один список, новые сверху. Время для сортировки — at_utc;
    наружу оно не уходит (у фронта своё — at, стенные часы Алматы)."""
    items = [item for item in list(handoffs) + list(errors)
             if item and item.get('at_utc') is not None and item['at_utc'] >= since]
    items.sort(key=lambda item: (item['at_utc'], item['id']), reverse=True)
    out = []
    for item in items[:limit]:
        clean = dict(item)
        clean.pop('at_utc', None)
        out.append(clean)
    return out


def count_after(items, seen):
    """Сколько уведомлений новее отметки «просмотрено» (aware datetime или None — все)."""
    if seen is None:
        return len(items)
    return sum(1 for item in items if item.get('at_utc') is not None and item['at_utc'] > seen)
