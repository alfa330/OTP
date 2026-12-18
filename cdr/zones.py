# -*- coding: utf-8 -*-
"""Чей звонок станции — отдела продаж или СЗоВ.

С переносом СЗоВ с Oktell (декабрь 2026) на одной FreePBX живут два отдела. Мост приносит все
звонки станции одним потоком, а разделы ОП («Касания», «Табло ОП», «Биллинг» «Основы», робот
пропущенных, выборки на оценку) читают `cdr_touches` и отдела не спрашивают: полсотни запросов
писались, когда другого отдела на станции не было. Поэтому звонки делятся на входе в портал —
звонки СЗоВ ложатся в свою таблицу `cdr_touches_szov`, и ни один запрос ОП их не видит.
Забыть условие в одном из полусотни мест здесь нельзя: условия нет.

Чем СЗоВ отличается на станции (настройки FreePBX на 17.12.2026):
  * очереди 3101–3127 — по одной на линию таксопарка, у ОП 3000–3077, 4001, 7000–7002;
  * внутренние номера 939–1024 (новые идут дальше), у ОП 3xx, 906–938, 5xxx и 6xxx;
  * 27 линий — те же номера, что принимал Oktell.

Правило звонка: решает очередь — куда звонок пришёл, тот отдел им и занимался. Без очереди
(исходящий, сброс на приветствии) — номер оператора, затем линия. Звонок, прошедший очереди
обоих отделов (перевод), — того, чей оператор его взял.

Модуль чистый: ни сети, ни базы.
"""

import os
import re

OP = 'op'
SZOV = 'szov'
ZONES = (OP, SZOV)
DEPARTMENT_SZOV = 'szov'        # departments.code

TABLES = {OP: 'cdr_touches', SZOV: 'cdr_touches_szov'}

# Очередь станции → (линия, таксопарк). Парк — в том написании, в каком его ведёт Oktell
# (Call_Systems_hst.taxi_park): строки «Биллинга» до и после переноса складываются по этому ключу,
# и другое написание дало бы один парк двумя строками. Подписи — у «Биллинга» (…_PARK_LABELS).
SZOV_LINES = {
    '3101': ('7470951111', 'Amanat'),
    '3102': ('7470939729', 'Dongelek'),
    '3103': ('7005556100', 'Global'),
    '3104': ('7470540094', 'iPartner'),
    '3105': ('7075050880', 'iTaxi'),
    '3106': ('7085872762', 'iTaxi'),
    '3107': ('7003838240', 'iTaxiVip'),
    '3108': ('7001222322', 'Jana'),
    '3109': ('7078544502', 'Jana'),
    '3110': ('7470958988', 'Qazaq'),
    '3111': ('7007442288', 'Бизнес партнер'),
    '3112': ('7470942010', 'Бизнес партнер'),
    '3113': ('7771442288', 'Бизнес партнер'),
    '3114': ('7470947777', 'Департамент'),
    '3115': ('7009214222', 'Ноль Такси'),
    '3116': ('7082675487', 'Ноль Такси'),
    '3117': ('7072147584', 'Regions'),
    '3118': ('7001551198', 'Салам Такси'),
    '3119': ('7005554222', 'Стабильный'),
    '3120': ('7074777639', 'Taxi24'),
    '3121': ('7004568543', 'Tenge_taxi'),
    '3122': ('7001587070', 'Halyk'),
    '3123': ('7003330402', 'Честный'),
    '3124': ('7001110702', 'Честный'),
    '3125': ('7001110200', 'Честный'),
    '3126': ('7003332000', 'Достойный'),
    '3127': ('7080881541', 'Hokage'),
}
PARK_BY_LINE = {line: park for line, park in SZOV_LINES.values()}
# Префикс набора СЗоВ → линия (исходящие маршруты oktell_* станции). У линии 7082675487 («Ноль
# такси 2») исходящего маршрута на 17.12.2026 нет, у «Бизнес Партнер Фин» общий с 7007442288.
SZOV_DIAL_PREFIXES = {
    '9914': '7470939729', '9913': '7470958988', '8543': '7004568543', '8240': '7003838240',
    '9912': '7470947777', '9911': '7074777639', '7584': '7072147584', '9910': '7001587070',
    '9909': '7005556100', '4502': '7078544502', '4223': '7009214222', '9908': '7005554222',
    '9907': '7085872762', '2322': '7001222322', '2288': '7007442288', '9906': '7470942010',
    '2000': '7003332000', '1541': '7080881541', '1198': '7001551198', '9905': '7470951111',
    '9904': '7075050880', '9903': '7001110702', '9902': '7003330402', '0200': '7001110200',
    '9901': '7470540094',
}

# Очереди 3128–3199 пока не заведены: новая линия СЗоВ получит номер отсюда и попадёт в свой
# отдел сразу, а не в «Касания» ОП до правки кода.
_SZOV_QUEUE = re.compile(r'^31\d{2}$')
_QUEUE = re.compile(r'^\d{4}$')
SZOV_EXT_FIRST, SZOV_EXT_LAST = 939, 1999
# Номер вне диапазона, если станция выдаст такой оператору СЗоВ: через запятую.
EXTRA_EXTS_ENV = 'SZOV_STATION_EXTRA_EXTS'


def dial_lines(line_labels=None):
    """[{code, number, title}] — коды набора линий СЗоВ для iCORE Phone, по коду.

    Повторная проверка 18.12.2026, «Исходящий номер»: «Оператор видит только префикс и номер клиента, название парка не
    видит». Оператор звонит «9914*номер», и по коду не узнать, с какого парка позвонил. Телефон по этому списку пишет
    вместо кода линию. Подпись — как у «Биллинга» (line_labels: {номер: подпись}), её нет — парк линии."""
    labels = line_labels or {}
    return [{'code': code, 'number': number, 'title': labels.get(number) or PARK_BY_LINE.get(number) or number}
            for code, number in sorted(SZOV_DIAL_PREFIXES.items())]


def _extra_exts():
    raw = os.environ.get(EXTRA_EXTS_ENV) or ''
    return {part.strip() for part in raw.split(',') if part.strip().isdigit()}


def is_szov_queue(queue):
    return bool(_SZOV_QUEUE.match(str(queue or '').strip()))


def is_szov_ext(ext):
    """Внутренний номер СЗоВ на станции. Диапазоном, а не по карточкам портала: до переноса в
    `users.sip_number` СЗоВ лежал логин Oktell (6616, 6678…), а на станции это номера ОП."""
    text = str(ext or '').strip()
    if not text.isdigit():
        return False
    return SZOV_EXT_FIRST <= int(text) <= SZOV_EXT_LAST or text in _extra_exts()


def queue_zone(queue):
    """Отдел очереди; не очередь — None."""
    text = str(queue or '').strip()
    if not _QUEUE.match(text):
        return None
    return SZOV if is_szov_queue(text) else OP


def _decide(queues, ext, line):
    zones = {zone for zone in (queue_zone(queue) for queue in queues) if zone}
    if len(zones) == 1:
        return zones.pop()
    if zones:
        return SZOV if is_szov_ext(ext) else OP
    if is_szov_ext(ext) or line in PARK_BY_LINE:
        return SZOV
    return OP


def zone_of(touch):
    """Отдел касания (поля cdr_touches)."""
    return _decide(str(touch.get('queue') or '').split(','), touch.get('ext'),
                   str(touch.get('line_number') or '')[-10:])


def zone_of_live(call):
    """Отдел идущего звонка (поля pbx_calls): очередь, оператор или тот, кому звонит, линия."""
    ringing = call.get('ringing') or ()
    if isinstance(ringing, str):
        ringing = ringing.split(',')
    ext = call.get('ext') or next((item for item in ringing if is_szov_ext(item)), '')
    line = ''.join(ch for ch in str(call.get('did') or '') if ch.isdigit())[-10:]
    if line not in PARK_BY_LINE:
        line = SZOV_DIAL_PREFIXES.get(str(call.get('dial_prefix') or '').strip('*'), '')
    return _decide([call.get('queue')], ext, line)


def split(touches):
    """{отдел: его касания} — оба отдела в ответе всегда, даже пустые."""
    out = {zone: [] for zone in ZONES}
    for touch in touches or ():
        out[zone_of(touch)].append(touch)
    return out


def szov_line(touch):
    """(линия, парк) звонка СЗоВ: по очереди, без неё — по номеру; незнакомое — как есть."""
    for queue in str(touch.get('queue') or '').split(','):
        if queue.strip() in SZOV_LINES:
            return SZOV_LINES[queue.strip()]
    line = str(touch.get('line_number') or '')[-10:]
    return line, PARK_BY_LINE.get(line, '')


__all__ = ['OP', 'SZOV', 'ZONES', 'DEPARTMENT_SZOV', 'TABLES', 'SZOV_LINES', 'PARK_BY_LINE', 'SZOV_DIAL_PREFIXES',
           'is_szov_queue', 'is_szov_ext', 'queue_zone', 'zone_of', 'zone_of_live', 'split',
           'szov_line']
