# -*- coding: utf-8 -*-
"""Статусы ОП из iCORE Phone для партнёров — чистые правила: ни базы, ни Flask.

Что здесь решено:

* **Слово события → статус партнёра.** Телефон шлёт события русскими словами
  («готов», «исход», «тех причина»…); партнёру уходит код (`active`, `outbound`…),
  подпись — как на пилюле телефона и на «Табло ОП» — и состояние: работает, пауза,
  не работает. Незнакомое слово — не статус для партнёра (None): лучше промолчать,
  чем назвать «Активным» то, чего мы не знаем.
* **Фазы звонка не передаются** (владелец 09.12.2026 на вопрос о «Соединении» и
  «Разговоре»: «Нет, только статусы»). Во время звонка у человека остаётся статус,
  который он выбрал.
* **Событие — только при смене статуса.** После каждого звонка телефон снова
  присылает «Исход» или «Активный»; для партнёра это не смена. Сравнивается с
  прошлым статусом человека по времени событий, а не с тем, что уже отправлено:
  решение одно и то же, когда бы событие ни дошло.
* **Причина, если статус поставил не человек:** выброс в «Офлайн» за простой
  (телефон, ЯР и Поток), «нет связи с телефоном» и «связь восстановлена» (сервер,
  phone_liveness).
* **Время** — с поясом Алматы и миллисекундами: по нему партнёр отбрасывает
  опоздавшее событие.
"""

import re
from datetime import datetime

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

from oktell_guard import phone as icore_phone
from phone_liveness import rules as liveness_rules

ALMATY = ZoneInfo('Asia/Almaty') if ZoneInfo is not None else None

# Чьи статусы: отдел продаж — тот же код отдела, что у групп статусов телефона.
DEPARTMENT_CODE = icore_phone.PHONE_DEPARTMENT_CODE

EVENT_CHANGED = 'status.changed'
EVENT_PING = 'ping'
EVENTS = (EVENT_CHANGED,)

STATE_WORKING = 'working'
STATE_PAUSE = 'pause'
STATE_OFF = 'off'
STATES = (STATE_WORKING, STATE_PAUSE, STATE_OFF)

# Код партнёру, подпись (как на пилюле телефона) и состояние. Порядок — для справки в ping.
STATUSES = (
    ('active', 'Активный', STATE_WORKING),
    ('outbound', 'Исход', STATE_WORKING),
    ('autodial', 'Автодозвон', STATE_WORKING),
    ('break', 'Перерыв', STATE_PAUSE),
    ('tech_break', 'Технический перерыв', STATE_PAUSE),
    ('training', 'Тренинг', STATE_PAUSE),
    ('idle', 'Офлайн', STATE_OFF),
    ('offline', 'Не в сети', STATE_OFF),
)
CODES = tuple(item[0] for item in STATUSES)
_LABELS = {code: label for code, label, _state in STATUSES}
_STATES = {code: state for code, _label, state in STATUSES}

# Слово события телефона (как его хранит operator_status_events) → код партнёру.
# «перезвон» — прежнее слово «Исхода» у тех, кто без группы статусов (СВ с телефоном).
_BY_PHONE_KEY = {
    'готов': 'active',
    'исход': 'outbound',
    'перезвон': 'outbound',
    'автодозвон': 'autodial',
    'перерыв': 'break',
    'тех причина': 'tech_break',
    'тренинг': 'training',
    'офлайн': 'idle',
    'выключен': 'offline',
}
# «Тех причина» приезжает и как `tech.break`, и как `тех_причина` — тот же разнобой разбирают
# «Табло ОП» и отчёт активности (op_wallboard/activity.py, _TECH_FLAT).
TECH_FLAT_KEYS = frozenset({'техпричина', 'techbreak', 'statustechbreak', 'техническийперерыв',
                            'техпауза', 'техническаяпауза'})
# Фазы звонка поверх выбранного статуса: «Соединение» (набор) и «Разговор».
CALL_PHASE_KEYS = ('соединение', 'занят', 'занята')

# Событие рабочего места «Чатов ОП» в браузере (wazzup/shift.py, CLIENT_EVENT_PREFIX): те же
# слова, что у телефона, но это не iCORE Phone.
BROWSER_EVENT_PREFIX = 'wzws-'

REASON_IDLE = 'idle_timeout'
REASON_NO_CONNECTION = 'no_connection'
REASON_RESTORED = 'connection_restored'
REASONS = (REASON_IDLE, REASON_NO_CONNECTION, REASON_RESTORED)


def normalize_key(value):
    """Тот же вид слова, что у Database._normalize_import_status_key."""
    return ' '.join(str(value or '').strip().lower().split())


def code_of(status_key):
    """Код статуса партнёру или None: фаза звонка, пусто или незнакомое слово."""
    key = normalize_key(status_key)
    if not key or key in CALL_PHASE_KEYS:
        return None
    code = _BY_PHONE_KEY.get(key)
    if code:
        return code
    if re.sub(r'[\s._-]+', '', key) in TECH_FLAT_KEYS:
        return 'tech_break'
    return None


def phone_keys(code):
    """Слова телефона, которые дают этот код (без разнобоя «тех причины» — он в TECH_FLAT_KEYS)."""
    return frozenset(key for key, value in _BY_PHONE_KEY.items() if value == code)


def label_of(code):
    return _LABELS.get(code, '')


def state_of(code):
    return _STATES.get(code, '')


def reason_of(status_key, state_note):
    """Почему статус сменился не рукой человека; None — сменил сам человек (или руководитель
    удалённо: телефон применяет команду обычным выбором статуса)."""
    note = str(state_note or '').strip()
    if icore_phone.is_kick_event(status_key, state_note):
        return REASON_IDLE
    if note == liveness_rules.RESTORE_NOTE:
        return REASON_RESTORED
    if note == liveness_rules.CLOSE_NOTE and normalize_key(status_key) == liveness_rules.OFF_KEY:
        return REASON_NO_CONNECTION
    return None


def changed(code, previous_code):
    """Уходит ли событие партнёру: статус партнёра есть и он не тот же, что был до него."""
    return code is not None and code != previous_code


def local_naive(moment):
    """Момент так, как его хранят события статусов: наивное время Алматы."""
    if isinstance(moment, str):
        moment = datetime.fromisoformat(moment.strip())
    if not isinstance(moment, datetime):
        raise ValueError('момент события — datetime или ISO 8601')
    if moment.tzinfo is not None:
        moment = moment.astimezone(ALMATY).replace(tzinfo=None)
    return moment


def moment_iso(moment):
    """ISO 8601 с поясом Алматы и миллисекундами: 2026-12-09T15:15:03.000+05:00."""
    if moment is None:
        return None
    return local_naive(moment).replace(tzinfo=ALMATY).isoformat(timespec='milliseconds')


def operator_document(person, group=None):
    """Кто: id учётки iCORE (у Syntony — partnerUserId), ФИО, почта, группа ОП."""
    group = group if group in icore_phone.STATUS_GROUP_LABELS else None
    email = str(person.get('email') or '').strip().lower() or None
    return {
        'id': int(person['id']),
        'name': str(person.get('name') or '').strip(),
        'email': email,
        'group': group,
        'group_label': icore_phone.STATUS_GROUP_LABELS.get(group) if group else None,
    }


def status_document(person, code, at, *, reason=None, group=None):
    """Строка списка текущих статусов и основа события."""
    return {
        'operator': operator_document(person, group),
        'status': code,
        'status_label': label_of(code),
        'state': state_of(code),
        'at': moment_iso(at),
        'reason': reason if reason in REASONS else None,
    }


def event_document(person, code, at, *, reason=None, group=None, previous_code=None, previous_at=None):
    """data события status.changed: статус и тот, что был до него (None — раньше событий не было)."""
    document = status_document(person, code, at, reason=reason, group=group)
    document['previous'] = None
    if previous_code is not None:
        document['previous'] = {'status': previous_code, 'status_label': label_of(previous_code),
                                'at': moment_iso(previous_at)}
    return document


def catalog():
    """Справочник статусов для ping: код, подпись, состояние."""
    return [{'status': code, 'status_label': label, 'state': state} for code, label, state in STATUSES]
