# -*- coding: utf-8 -*-
"""Правила разбора нецелевых: вердикты, справочник причин, нормативы SLA и расчёт итога.

Чистая логика — без базы, сети и часов процесса: всё время приходит аргументами. Её сторожат
tests/test_ai_qa_nontarget_rules.py, фронт повторяет подписи в src/components/call_qa/nontarget/
ntRules.js (тест сверяет коды и порядок буквально).

Что решает код, а что — модель
-------------------------------
Факты из данных считает код: когда было первое касание и успело ли оно в норматив, сколько было
попыток дозвона, был ли контакт с клиентом вообще. Модели их отдают готовыми — пересчитывать
минуты по транскрипту ей незачем, а ошибиться она может. Модель решает то, что видно только из
разговора: выяснено ли направление, подтверждена ли причина словами клиента, предложена ли
альтернатива, нет ли запрещённых вопросов, — и фактическую причину по справочнику.

Итоговый вердикт — тоже код, по приоритету БФТ (раздел 7, «сверху вниз: если подходит несколько,
ставится верхний»): от модели берутся её ответы по пунктам, а не её мнение об итоге. Так один и тот
же набор ответов всегда даёт один и тот же статус, и правило можно проверить тестом.
"""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta

# ── Вердикты (БФТ, раздел 7) ─────────────────────────────────────────────────
# Порядок — приоритет: если подходит несколько, ставится верхний.
VERDICT_WRONG = 'wrong_nontarget'
VERDICT_NO_CONTACT = 'no_contact'
VERDICT_WRONG_REASON = 'wrong_reason'
VERDICT_SLA = 'sla_violation'
VERDICT_CONFIRMED = 'confirmed'
VERDICT_NO_DATA = 'no_data'

VERDICT_ORDER = (VERDICT_WRONG, VERDICT_NO_CONTACT, VERDICT_WRONG_REASON, VERDICT_SLA,
                 VERDICT_CONFIRMED, VERDICT_NO_DATA)

VERDICTS = {
    VERDICT_WRONG: {
        'emoji': '🔴', 'label': 'Ошибочно нецелевой', 'short': 'Ошибочно нецелевой', 'tone': 'red',
        'urgent': True, 'action': 'Вернуть в работу',
        'hint': 'Клиент целевой или потенциально целевой: подходит по требованиям, был интерес, '
                'не предложили альтернативу.',
    },
    VERDICT_NO_CONTACT: {
        'emoji': '🔴', 'label': 'Закрыт без контакта', 'short': 'Без контакта', 'tone': 'red',
        'urgent': True, 'action': 'Вернуть в работу и дозвониться',
        'hint': 'С клиентом не связались, а попыток меньше нормы — или не было вовсе.',
    },
    VERDICT_WRONG_REASON: {
        'emoji': '🟠', 'label': 'Неверная причина', 'short': 'Неверная причина', 'tone': 'orange',
        'urgent': False, 'action': 'Исправить причину в Syntony',
        'hint': 'Заявка действительно нецелевая, но причина в Syntony не та, что на самом деле.',
    },
    VERDICT_SLA: {
        'emoji': '🟡', 'label': 'Подтверждён с нарушением SLA', 'short': 'С нарушением SLA',
        'tone': 'yellow', 'urgent': False, 'action': 'Разобрать нарушения с менеджером',
        'hint': 'Причина верная, но нарушен хотя бы один пункт SLA: скорость, лишние вопросы и т. п.',
    },
    VERDICT_CONFIRMED: {
        'emoji': '🟢', 'label': 'Нецелевой подтверждён', 'short': 'Подтверждён', 'tone': 'green',
        'urgent': False, 'action': '',
        'hint': 'Причина верная, SLA соблюдён.',
    },
    VERDICT_NO_DATA: {
        'emoji': '⚪', 'label': 'Недостаточно данных', 'short': 'Нет данных', 'tone': 'gray',
        'urgent': False, 'action': 'Проверить вручную',
        'hint': 'Нет записи и переписки при наличии контакта или запись плохого качества — '
                'проверка вручную выборочно.',
    },
}

URGENT_VERDICTS = tuple(code for code in VERDICT_ORDER if VERDICTS[code]['urgent'])


def verdict_label(code, short=False):
    info = VERDICTS.get(code)
    if not info:
        return ''
    return info['short'] if short else info['label']


# ── Чек-лист SLA (БФТ, раздел 6.1) ───────────────────────────────────────────
STATUS_MET = 'met'
STATUS_VIOLATED = 'violated'
STATUS_NA = 'na'
STATUS_NO_DATA = 'no_data'
STATUSES = (STATUS_MET, STATUS_VIOLATED, STATUS_NA, STATUS_NO_DATA)
STATUS_LABELS = {STATUS_MET: 'Выполнен', STATUS_VIOLATED: 'Нарушен', STATUS_NA: 'Не применимо',
                 STATUS_NO_DATA: 'Нет данных'}

# source: data — считает код по данным Syntony и станции; ai — модель по разговору;
# reason — сверка причины Syntony с фактической (её определяет модель).
CRITERIA = (
    {'code': 'first_touch', 'n': 1, 'source': 'data', 'label': 'Скорость первого касания',
     'violation': 'первое касание позже нормы'},
    {'code': 'attempts', 'n': 2, 'source': 'data', 'label': 'Попытки связи до закрытия без контакта',
     'violation': 'мало попыток дозвона'},
    {'code': 'profession', 'n': 3, 'source': 'ai', 'label': 'Выяснено направление: такси, курьер, аренда',
     'violation': 'не выяснено направление'},
    {'code': 'reason_confirmed', 'n': 4, 'source': 'ai', 'label': 'Причина подтверждена словами клиента',
     'violation': 'причина не подтверждена клиентом'},
    {'code': 'alternative', 'n': 5, 'source': 'ai', 'label': 'Предложена альтернатива',
     'violation': 'не предложена альтернатива'},
    {'code': 'no_extra_questions', 'n': 6, 'source': 'ai', 'label': 'Нет лишних вопросов',
     'violation': 'лишние вопросы'},
    {'code': 'documents', 'n': 7, 'source': 'ai', 'label': 'Запрошены документы у подходящего клиента',
     'violation': 'не запрошены документы'},
    {'code': 'reason_match', 'n': 8, 'source': 'reason', 'label': 'Причина в Syntony совпадает с фактической',
     'violation': 'причина в Syntony неверная'},
    {'code': 'communication', 'n': 9, 'source': 'ai', 'label': 'Вежливо, на языке клиента',
     'violation': 'тон или язык общения'},
    {'code': 'promotions', 'n': 10, 'source': 'ai', 'label': 'Акции рассказаны верно',
     'violation': 'акции не рассказаны или неверно'},
)
CRITERIA_BY_CODE = {item['code']: item for item in CRITERIA}
AI_CRITERIA = tuple(item['code'] for item in CRITERIA if item['source'] == 'ai')
# Нарушение любого из них при верной причине — 🟡. Пункт 8 (причина) ведёт к 🟠, а не к 🟡.
SLA_CODES = tuple(item['code'] for item in CRITERIA if item['code'] != 'reason_match')

# ── Справочник причин (БФТ, раздел 6.2) ──────────────────────────────────────
# Названия — СЛОВО В СЛОВО как в Syntony (lostReason): по ним сверяется пункт 8. «Неправильный
# номер» в Syntony живёт в группе «Недозвон», а в справочнике БФТ — в «Нецелевых»; «Не дошёл: не
# отвечает (цепочка пройдена)» в Syntony называется «Не прошёл барьер 4 звонков».
GROUP_REFUSAL = 'Отказ'
GROUP_NONTARGET = 'Нецелевой'
GROUP_EXTRA = 'Дополнительно'
REASON_GROUPS = (GROUP_NONTARGET, GROUP_REFUSAL, GROUP_EXTRA)

DEFAULT_REASONS = (
    (GROUP_NONTARGET, 'Нецелевой: Вопрос для техподдержки',
     'действующий водитель или курьер с вопросом в поддержку, а не новый кандидат'),
    (GROUP_NONTARGET, 'Нецелевой: Не оставлял заявку', 'клиент говорит, что заявку не оставлял'),
    (GROUP_NONTARGET, 'Нецелевой: Не работает с Яндекс', 'клиент не хочет или не может работать с Яндекс Про'),
    (GROUP_NONTARGET, 'Нецелевой: Нет 18 лет', 'клиенту нет 18 лет'),
    (GROUP_NONTARGET, 'Нецелевой: Нет авто', 'у клиента нет машины, и аренда ему не подходит или не нужна'),
    (GROUP_NONTARGET, 'Нецелевой: Пассажир', 'это пассажир (хотел заказать поездку), а не водитель'),
    (GROUP_NONTARGET, 'Нецелевой: Третье лицо', 'на связи не сам кандидат, а другой человек'),
    (GROUP_NONTARGET, 'Недозвон: Неправильный номер', 'номер не принадлежит кандидату или не существует'),
    (GROUP_REFUSAL, 'Отказ: Высокая комиссия', 'клиента не устраивает комиссия'),
    (GROUP_REFUSAL, 'Отказ: Консультация получена', 'клиент получил ответ на вопрос и работать пока не собирается'),
    (GROUP_REFUSAL, 'Отказ: Нас нет в данном городе', 'в городе клиента нет ни этого парка, ни другого парка сети'),
    (GROUP_REFUSAL, 'Отказ: Не устраивает акция', 'клиента не устраивают условия акции'),
    (GROUP_REFUSAL, 'Отказ: Нет необходимых данных', 'у клиента нет нужных для регистрации документов или данных'),
    (GROUP_REFUSAL, 'Отказ: Работает с ДТ', 'клиент уже работает с другим таксопарком'),
    (GROUP_REFUSAL, 'Отказ: Не подходит под условия аренды', 'клиент не проходит по условиям аренды авто'),
    (GROUP_REFUSAL, 'Отказ: Отказ клиента (аренда)', 'клиент сам отказался от аренды'),
    (GROUP_EXTRA, 'Не прошёл барьер 4 звонков', 'не дозвонились: цепочка звонков пройдена, клиент не ответил'),
    (GROUP_EXTRA, 'Дубль: дубль заявки/тест', 'повтор уже открытой заявки или тестовая заявка'),
    (GROUP_EXTRA, 'Дубль: уже зарегистрирован в парке', 'клиент уже зарегистрирован в парке'),
    (GROUP_EXTRA, 'Отправлен в офис(аренда)', 'клиента по аренде направили в офис'),
)

# Категория Syntony, которую разбор берёт всегда (БФТ 4.2: «статус «Нецелевой» и все
# подстатусы-причины»), и причины сверх неё по умолчанию.
NONTARGET_CATEGORY = 'non_target'
DEFAULT_EXTRA_REASONS = ('Недозвон: Неправильный номер',)
UNKNOWN_REASON = 'unknown'


def reason_key(value):
    """Причина → ключ сравнения: регистр, ё/е, пробелы вокруг двоеточия и скобок не различаются
    («Отправлен в офис(аренда)» и «Отправлен в офис (аренда)» — одна причина)."""
    text = str(value or '').strip().lower().replace('ё', 'е')
    text = re.sub(r'\s*([:()/])\s*', r'\1', text)
    return re.sub(r'\s+', ' ', text)


def reason_group(name, reasons=None):
    """Группа причины по справочнику; незнакомая — по префиксу Syntony («Отказ: …»)."""
    key = reason_key(name)
    for group, reason, _hint in (reasons or DEFAULT_REASONS):
        if reason_key(reason) == key:
            return group
    prefix = key.split(':', 1)[0] if ':' in key else ''
    if prefix == 'отказ':
        return GROUP_REFUSAL
    if prefix in ('нецелевой', 'недозвон'):
        return GROUP_NONTARGET
    return GROUP_EXTRA


def is_in_scope(status_category, reason, extra_reasons):
    """Попадает ли закрытая заявка в разбор: вся категория «Нецелевой» + причины из настроек."""
    if str(status_category or '').strip().lower() == NONTARGET_CATEGORY:
        return True
    key = reason_key(reason)
    return bool(key) and any(reason_key(extra) == key for extra in (extra_reasons or ()))


# ── Настройки (БФТ, разделы 9–10: «меняются без участия разработки») ──────────
DEFAULT_SETTINGS = {
    'sla': {
        # Скорость первого касания в рабочее время, минуты.
        'first_touch_minutes': 10,
        # Рабочее время отдела продаж: заявка вне него — «ночная».
        'work_start': '09:00',
        'work_end': '21:00',
        # Ночную заявку надо коснуться до этого часа (БФТ: «до 10:00 — для ночных заявок»).
        'night_deadline': '10:00',
        # Норма попыток дозвона, если лид закрыт без контакта.
        'min_attempts': 4,
        # Звонок короче — «недозвон / сброс», без расшифровки.
        'short_call_seconds': 10,
    },
    # Причины сверх категории «Нецелевой», которые тоже разбираются.
    'extra_reasons': list(DEFAULT_EXTRA_REASONS),
    # Справочник фактических причин: [{group, name, hint}].
    'reasons': [{'group': g, 'name': n, 'hint': h} for g, n, h in DEFAULT_REASONS],
    # Регламент для ИИ: альтернативы, запрещённые вопросы, акции — свободным текстом.
    'guidance': (
        'Альтернативы: нет своего авто — предложить аренду авто (аренда есть в Алматы); другой город — '
        'предложить парк сети в этом городе; не подходит такси — предложить работу курьером.\n'
        'Запрещено спрашивать стаж вождения.\n'
        'Если клиент подходит (есть права и интерес), менеджер должен запросить документы для регистрации.\n'
        'Акции: менеджер рассказывает водителю действующие акции парка; если акций в разговоре не было, '
        'а клиент целевой — это нарушение.'
    ),
    'notify': {
        'chat_id': None,          # Telegram-чат «Контроль нецелевых» (бот должен в нём быть)
        'chat_title': None,
        'summary': True,          # ежедневная сводка
        'urgent': True,           # срочные по 🔴 с кнопками
        'send_time': '10:00',
        'react_until': '14:00',   # до какого часа ОП реагирует на 🔴
        'weekend_hold': False,    # сводки за субботу и воскресенье — в понедельник
    },
    'syntony_note': {
        'enabled': False,         # комментарий с итогом в переписку Syntony
        'user_id': None,          # учётка iCORE, связанная с сотрудником Syntony
    },
    'enabled': True,              # ежедневный проход по расписанию
    # Сколько дней хранить расшифровки и ленту общения (НФТ БФТ: «аудио и транскрипты — 90 дней»).
    # Вердикт, чек-лист и цифры остаются — по ним считаются недели и месяцы.
    'retention_days': 90,
}

_TIME_RE = re.compile(r'^([01]?\d|2[0-3]):([0-5]\d)$')


def _clock(value, fallback):
    match = _TIME_RE.match(str(value or '').strip())
    if not match:
        return fallback
    return '%02d:%02d' % (int(match.group(1)), int(match.group(2)))


def _int_in(value, low, high, fallback):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return number if low <= number <= high else fallback


def _text(value, limit):
    return str(value or '').strip()[:limit]


def normalize_settings(doc):
    """Настройки из базы или запроса → полный документ: незнакомое отброшено, кривое — по умолчанию.

    Возвращает новый словарь; DEFAULT_SETTINGS не трогает."""
    doc = doc if isinstance(doc, dict) else {}
    defaults = DEFAULT_SETTINGS
    sla_in = doc.get('sla') if isinstance(doc.get('sla'), dict) else {}
    dsla = defaults['sla']
    sla = {
        'first_touch_minutes': _int_in(sla_in.get('first_touch_minutes'), 1, 240, dsla['first_touch_minutes']),
        'work_start': _clock(sla_in.get('work_start'), dsla['work_start']),
        'work_end': _clock(sla_in.get('work_end'), dsla['work_end']),
        'night_deadline': _clock(sla_in.get('night_deadline'), dsla['night_deadline']),
        'min_attempts': _int_in(sla_in.get('min_attempts'), 1, 20, dsla['min_attempts']),
        'short_call_seconds': _int_in(sla_in.get('short_call_seconds'), 0, 120, dsla['short_call_seconds']),
    }
    if sla['work_start'] >= sla['work_end']:
        sla['work_start'], sla['work_end'] = dsla['work_start'], dsla['work_end']

    reasons = []
    seen = set()
    raw_reasons = doc.get('reasons') if isinstance(doc.get('reasons'), list) else None
    for item in (raw_reasons if raw_reasons is not None else defaults['reasons']):
        if not isinstance(item, dict):
            continue
        name = _text(item.get('name'), 120)
        key = reason_key(name)
        if not name or key in seen:
            continue
        seen.add(key)
        group = item.get('group') if item.get('group') in REASON_GROUPS else reason_group(name)
        reasons.append({'group': group, 'name': name, 'hint': _text(item.get('hint'), 300)})
    if not reasons:
        reasons = [dict(item) for item in defaults['reasons']]

    extra_in = doc.get('extra_reasons') if isinstance(doc.get('extra_reasons'), list) else None
    extra = []
    for name in (extra_in if extra_in is not None else defaults['extra_reasons']):
        name = _text(name, 120)
        if name and reason_key(name) not in {reason_key(x) for x in extra}:
            extra.append(name)

    notify_in = doc.get('notify') if isinstance(doc.get('notify'), dict) else {}
    dnotify = defaults['notify']
    chat_id = notify_in.get('chat_id')
    try:
        chat_id = int(chat_id) if chat_id not in (None, '') else None
    except (TypeError, ValueError):
        chat_id = None
    notify = {
        'chat_id': chat_id,
        'chat_title': _text(notify_in.get('chat_title'), 200) or None,
        'summary': bool(notify_in.get('summary', dnotify['summary'])),
        'urgent': bool(notify_in.get('urgent', dnotify['urgent'])),
        'send_time': _clock(notify_in.get('send_time'), dnotify['send_time']),
        'react_until': _clock(notify_in.get('react_until'), dnotify['react_until']),
        'weekend_hold': bool(notify_in.get('weekend_hold', dnotify['weekend_hold'])),
    }
    note_in = doc.get('syntony_note') if isinstance(doc.get('syntony_note'), dict) else {}
    note_user = note_in.get('user_id')
    try:
        note_user = int(note_user) if note_user not in (None, '') else None
    except (TypeError, ValueError):
        note_user = None
    guidance = doc.get('guidance')
    return {
        'sla': sla,
        'extra_reasons': extra,
        'reasons': reasons,
        'guidance': _text(guidance if guidance is not None else defaults['guidance'], 4000),
        'notify': notify,
        'syntony_note': {'enabled': bool(note_in.get('enabled', False)) and note_user is not None,
                         'user_id': note_user},
        'enabled': bool(doc.get('enabled', defaults['enabled'])),
        'retention_days': _int_in(doc.get('retention_days'), 7, 3650, defaults['retention_days']),
    }


def _hhmm(value):
    hours, minutes = str(value).split(':')
    return time(int(hours), int(minutes))


# ── Факты заявки ─────────────────────────────────────────────────────────────
# Все моменты — стенные часы Алматы без пояса (как в «Касаниях»): сравниваются между собой.

def touch_deadline(created, sla):
    """Крайний срок первого касания: в рабочее время — создание + N минут, ночью — до часа
    `night_deadline` (до начала рабочего дня — тем же утром, после конца — следующим)."""
    start, end = _hhmm(sla['work_start']), _hhmm(sla['work_end'])
    moment = created.time()
    if start <= moment < end:
        return created + timedelta(minutes=int(sla['first_touch_minutes']))
    night = _hhmm(sla['night_deadline'])
    day = created.date() if moment < start else created.date() + timedelta(days=1)
    return datetime.combine(day, night)


def _client_replied(messages):
    """Клиент ответил в переписке: его сообщение после любого нашего (менеджера или ИИ-агента).

    Первое сообщение заявки из рекламы — заготовка («Хочу работать в такси»), и само по себе
    контактом не считается: клиента ещё никто не спрашивал."""
    ours_seen = False
    for message in messages:
        who = message.get('who')
        if who in ('manager', 'ai'):
            ours_seen = True
        elif who == 'client' and ours_seen:
            return True
    return False


def compute_facts(*, created, closed, calls, messages, sla, searched=True):
    """Факты заявки по звонкам и переписке.

    calls — [{id, at, direction: in|out, talk_seconds, result, transcribed}]: звонки номера клиента
    в окне заявки; messages — [{id, at, who: client|manager|ai|system, kind, text}]. searched=False —
    номер клиента не нашёлся, и звонков искать было не по чему: «звонков нет» тогда значит «не
    знаем», а не «не звонили».
    """
    short = int(sla['short_call_seconds'])
    calls = sorted(calls or [], key=lambda item: item['at'])
    messages = sorted(messages or [], key=lambda item: item['at'])
    outbound = [c for c in calls if c.get('direction') == 'out']
    talks = [c for c in calls if int(c.get('talk_seconds') or 0) >= short]
    answered_in = [c for c in calls if c.get('direction') == 'in' and int(c.get('talk_seconds') or 0) > 0]
    manager_messages = [m for m in messages if m.get('who') == 'manager']
    touches = ([c['at'] for c in outbound] + [c['at'] for c in answered_in]
               + [m['at'] for m in manager_messages])
    first_touch = min(touches) if touches else None
    deadline = touch_deadline(created, sla)
    first_touch_minutes = None
    if first_touch is not None:
        first_touch_minutes = max(0.0, (first_touch - created).total_seconds() / 60.0)
    client_messages = [m for m in messages if m.get('who') == 'client']
    contact = bool(talks) or _client_replied(messages)
    dialogue = bool([c for c in talks if c.get('transcribed')]) or bool(
        [m for m in messages if m.get('who') in ('client', 'manager') and (m.get('text') or m.get('kind') == 'audio')])
    return {
        'created': created,
        'closed': closed,
        'lifetime_minutes': max(0.0, (closed - created).total_seconds() / 60.0) if closed and created else None,
        'calls': len(calls),
        'attempts': len(outbound),
        'talks': len(talks),
        'talk_seconds': sum(int(c.get('talk_seconds') or 0) for c in calls),
        'short_calls': len([c for c in calls if 0 < int(c.get('talk_seconds') or 0) < short]),
        'missed_calls': len([c for c in calls if int(c.get('talk_seconds') or 0) == 0]),
        'messages': len(messages),
        'client_messages': len(client_messages),
        'manager_messages': len(manager_messages),
        'first_touch': first_touch,
        'first_touch_minutes': first_touch_minutes,
        'touch_deadline': deadline,
        'touch_in_time': first_touch is not None and first_touch <= deadline,
        'night': not (_hhmm(sla['work_start']) <= created.time() < _hhmm(sla['work_end'])),
        'contact': contact,
        'dialogue': dialogue,
        'searched': bool(searched),
    }


def _fmt_minutes(value):
    if value is None:
        return ''
    minutes = int(round(value))
    if minutes < 60:
        return '%d мин' % minutes
    hours, rest = divmod(minutes, 60)
    if hours < 48:
        return ('%d ч %d мин' % (hours, rest)) if rest else ('%d ч' % hours)
    return '%d дн' % (hours // 24)


def data_criteria(facts, sla):
    """Пункты 1 и 2 чек-листа — по данным, без модели."""
    out = {}
    if facts['first_touch'] is None and not facts.get('searched', True):
        out['first_touch'] = {'status': STATUS_NO_DATA,
                              'evidence': 'Номер клиента не нашёлся — звонки по заявке не найти'}
    elif facts['first_touch'] is None:
        out['first_touch'] = {'status': STATUS_VIOLATED, 'evidence': 'Касания не было: ни звонка, ни сообщения менеджера'}
    else:
        norm = ('до %s' % sla['night_deadline']) if facts['night'] else ('%d мин' % int(sla['first_touch_minutes']))
        when = facts['first_touch'].strftime('%H:%M')
        evidence = 'Первое касание через %s (в %s), норма — %s' % (
            _fmt_minutes(facts['first_touch_minutes']) or '0 мин', when, norm)
        out['first_touch'] = {'status': STATUS_MET if facts['touch_in_time'] else STATUS_VIOLATED,
                              'evidence': evidence}
    if facts['contact']:
        out['attempts'] = {'status': STATUS_NA, 'evidence': 'С клиентом связались'}
    elif not facts.get('searched', True):
        out['attempts'] = {'status': STATUS_NO_DATA,
                           'evidence': 'Номер клиента не нашёлся — попытки дозвона не посчитать'}
    else:
        need = int(sla['min_attempts'])
        status = STATUS_MET if facts['attempts'] >= need else STATUS_VIOLATED
        out['attempts'] = {'status': status,
                           'evidence': 'Попыток дозвона: %d из %d по норме' % (facts['attempts'], need)}
    return out


def reason_criterion(syntony_reason, actual_reason, reasons=None):
    """Пункт 8: причина Syntony против фактической (её определяет модель)."""
    if not actual_reason or reason_key(actual_reason) == UNKNOWN_REASON:
        return {'status': STATUS_NO_DATA, 'evidence': 'Фактическую причину по разговору определить нельзя'}
    if reason_key(actual_reason) == reason_key(syntony_reason):
        return {'status': STATUS_MET, 'evidence': 'Фактическая причина та же: %s' % actual_reason}
    return {'status': STATUS_VIOLATED,
            'evidence': 'В Syntony «%s», а по разговору — «%s»' % (syntony_reason or '—', actual_reason)}


def known_reason(value, reasons):
    """Причина модели → точное название из справочника или 'unknown'."""
    key = reason_key(value)
    for item in reasons or ():
        name = item['name'] if isinstance(item, dict) else item[1]
        if reason_key(name) == key:
            return name
    return UNKNOWN_REASON


def assemble_checklist(facts, ai, syntony_reason, sla, reasons):
    """Все 10 пунктов в порядке БФТ: [{code, n, label, status, evidence}]."""
    by_code = data_criteria(facts, sla)
    ai_items = {}
    if isinstance(ai, dict):
        for item in ai.get('criteria') or []:
            if isinstance(item, dict) and item.get('code') in AI_CRITERIA:
                status = item.get('status') if item.get('status') in STATUSES else STATUS_NO_DATA
                ai_items[item['code']] = {'status': status,
                                          'evidence': _text(item.get('evidence'), 600)}
    for code in AI_CRITERIA:
        by_code[code] = ai_items.get(code) or {'status': STATUS_NO_DATA,
                                               'evidence': '' if ai else 'Разговора нет — ИИ не проверял'}
    actual = known_reason(ai.get('actual_reason'), reasons) if isinstance(ai, dict) else UNKNOWN_REASON
    by_code['reason_match'] = reason_criterion(syntony_reason, actual, reasons)
    return [dict(code=item['code'], n=item['n'], label=item['label'], **by_code[item['code']])
            for item in CRITERIA]


def decide_verdict(facts, ai, checklist, sla):
    """Итог по приоритету БФТ (раздел 7) — сверху вниз, первый подходящий."""
    status = {item['code']: item['status'] for item in checklist}
    if isinstance(ai, dict) and ai.get('client_is_target') == 'yes':
        return VERDICT_WRONG
    # «Без контакта» — только когда звонки было по чему искать: ненайденный номер — это «нет
    # данных», а не обвинение менеджера в том, что он не звонил.
    if not facts['contact'] and facts.get('searched', True) and facts['attempts'] < int(sla['min_attempts']):
        return VERDICT_NO_CONTACT
    if not isinstance(ai, dict) or not ai.get('data_sufficient'):
        return VERDICT_NO_DATA
    if status.get('reason_match') == STATUS_VIOLATED:
        return VERDICT_WRONG_REASON
    # 🟡 и 🟢 по БФТ — «причина верная». Если фактическую причину назвать нельзя, подтверждать
    # нечего: заявка уходит на ручную проверку, а не в «подтверждённые» (живой случай 13.12 —
    # «Нет 18 лет» без единого слова клиента о возрасте).
    if status.get('reason_match') != STATUS_MET:
        return VERDICT_NO_DATA
    if any(status.get(code) == STATUS_VIOLATED for code in SLA_CODES):
        return VERDICT_SLA
    return VERDICT_CONFIRMED


def violations(checklist):
    """Нарушенные пункты чек-листа — короткими словами для сводки и карточки."""
    return [CRITERIA_BY_CODE[item['code']]['violation'] for item in checklist
            if item.get('status') == STATUS_VIOLATED and item.get('code') in CRITERIA_BY_CODE]


# ── Поля заявки, которых нет в Syntony отдельными полями ────────────────────
DIRECTION_TAXI = 'taxi'
DIRECTION_COURIER = 'courier'
DIRECTION_RENT = 'rent'
DIRECTION_LABELS = {DIRECTION_TAXI: 'Такси', DIRECTION_COURIER: 'Курьер', DIRECTION_RENT: 'Аренда авто'}

_RENT_MARKS = ('arenda', 'аренд', 'rent')
_COURIER_MARKS = ('kurer', 'kuryer', 'courier', 'курьер', 'dostav', 'доставк', 'delivery')


def lead_direction(*texts):
    """Направление заявки по тегам, кампании и форме: аренда, курьер, иначе такси."""
    blob = ' '.join(str(text or '') for text in texts).lower()
    if any(mark in blob for mark in _RENT_MARKS):
        return DIRECTION_RENT
    if any(mark in blob for mark in _COURIER_MARKS):
        return DIRECTION_COURIER
    return DIRECTION_TAXI


# Город — из меток кампании и формы: отдельного поля у заявки Syntony нет.
CITIES = (
    ('Алматы', ('алматы', 'almaty', 'алмата')),
    ('Астана', ('астана', 'astana', 'нур-султан')),
    ('Шымкент', ('шымкент', 'shymkent', 'chimkent')),
    ('Караганда', ('караганд', 'karagand')),
    ('Актобе', ('актобе', 'aktobe')),
    ('Атырау', ('атырау', 'atyrau')),
    ('Актау', ('актау', 'aktau')),
    ('Павлодар', ('павлодар', 'pavlodar')),
    ('Костанай', ('костанай', 'kostanay', 'kostanai')),
    ('Кызылорда', ('кызылорд', 'kyzylorda')),
    ('Тараз', ('тараз', 'taraz')),
    ('Уральск', ('уральск', 'oral', 'uralsk')),
    ('Усть-Каменогорск', ('усть-каменогорск', 'oskemen', 'ust-kamenogorsk', 'оскемен')),
    ('Семей', ('семей', 'semey')),
    ('Талдыкорган', ('талдыкорган', 'taldykorgan')),
    ('Туркестан', ('туркестан', 'turkestan')),
    ('Петропавловск', ('петропавловск', 'petropavl')),
    ('Кокшетау', ('кокшетау', 'kokshetau')),
)


def lead_city(*texts):
    blob = ' '.join(str(text or '') for text in texts).lower()
    for name, marks in CITIES:
        if any(re.search(r'(?<![a-zа-я])' + re.escape(mark), blob) for mark in marks):
            return name
    return None


# ── Защита данных в отбивках (БФТ 8.4) ───────────────────────────────────────

def mask_phone(phone=None, masked=None):
    """+7 7** *** 12 34 — из полного номера; из маски Syntony видны только две последние цифры."""
    digits = re.sub(r'\D', '', str(phone or ''))
    if len(digits) == 10:
        digits = '7' + digits
    if len(digits) == 11 and digits[0] in '78':
        return '+7 %s** *** %s %s' % (digits[1], digits[7:9], digits[9:11])
    tail = re.sub(r'\D', '', str(masked or ''))[-2:]
    return '+7 *** *** ** %s' % tail if len(tail) == 2 else ''


def first_name(full_name):
    """ФИО → только имя: в Syntony чаще «Фамилия Имя», но бывает одно слово."""
    parts = [part for part in str(full_name or '').split() if part]
    if not parts:
        return ''
    return parts[1] if len(parts) >= 2 else parts[0]
