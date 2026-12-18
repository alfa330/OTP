# -*- coding: utf-8 -*-
"""Сложение строк Oktell и станции. Ни сети, ни базы."""

import os
from datetime import date

# Сутки, с которых линию СЗоВ ведёт FreePBX: в ночь на 18.12.2026 линии перевели, Oktell выключили (владелец:
# «Выключили октелл, переводи статы на pbx»). Другой день — SZOV_LINE_MOVED_ON=ГГГГ-ММ-ДД; 0 — линию вернули.
MOVED_ON = date(2026, 12, 18)
MOVED_ON_ENV = 'SZOV_LINE_MOVED_ON'

# Снимок «Детализации» — одно целое на оба источника: момент станции в секундах от этой точки и Id
# звонка Oktell. Отдельным полем его не передать: экран возвращает ровно одно число. Без звонков
# станции число равно Id Oktell, как было. Обе части вместе меньше 2^53 — столько JS держит точно.
SNAPSHOT_EPOCH_YEAR = 2026
_OKTELL_ID_SPAN = 10_000_000


def moved_on(environ=None):
    """Сутки переноса или None — линия в Oktell. Неразборчивое значение переменной — день из кода."""
    raw = str((os.environ if environ is None else environ).get(MOVED_ON_ENV) or '').strip()
    if raw == '0':
        return None
    try:
        return date.fromisoformat(raw) if raw else MOVED_ON
    except ValueError:
        return MOVED_ON


def oktell_optional(day_from, moved):
    """Можно ли обойтись без Oktell за период, начинающийся в day_from: с суток переноса — да. Звонки ночи
    переноса, которые принял Oktell, придут, если он ответит; нет — отчёт этих суток начинается со станции."""
    return moved is not None and day_from >= moved


def pack_snapshot(station_seconds, oktell_id):
    return int(station_seconds or 0) * _OKTELL_ID_SPAN + int(oktell_id or 0)


def unpack_snapshot(value):
    """(секунды станции|None, Id Oktell|None)."""
    if not value:
        return None, None
    station, oktell = divmod(int(value), _OKTELL_ID_SPAN)
    return station or None, oktell or None


def sum_rows(rows, keys, sums):
    """Строки с одинаковыми ключами — в одну. Нужна там, где читатель ждёт одну строку на час:
    в час переноса их две — от Oktell и от станции."""
    out = {}
    for row in rows or ():
        key = tuple(str(row.get(name)) for name in keys)
        target = out.get(key)
        if target is None:
            out[key] = dict(row)
            continue
        for name in sums:
            target[name] = float(target.get(name) or 0) + float(row.get(name) or 0)
    return list(out.values())


def stacked_page(page, per_page, station_total, oktell_total):
    """Какой источник показывает страницу: ('station'|'oktell', его страница, всего страниц).

    Страницы станции идут первыми — её звонки новее. Источники не смешиваются внутри страницы:
    последняя страница станции может быть короче, зато каждая страница — один запрос."""
    def pages(total):
        return (total + per_page - 1) // per_page if total else 0
    first = pages(station_total)
    total_pages = first + pages(oktell_total)
    if page <= first:
        return 'station', page, total_pages
    return 'oktell', page - first, total_pages


def add_hour(target, row):
    """Строка почасовой отбивки станции — к строке Oktell за тот же час."""
    for name in ('served', 'arrived', 'lost', 'greet_drop', 'served_sl'):
        target[name] = int(target.get(name) or 0) + int(row.get(name) or 0)
    for name in ('wait_served_seconds', 'talk_seconds'):
        target[name] = float(target.get(name) or 0) + float(row.get(name) or 0)
    return target


def merge_hours(oktell_rows, station_rows):
    """Почасовые строки двух источников по часу `hh`, по возрастанию."""
    by_hour = {}
    for row in list(oktell_rows or ()) + list(station_rows or ()):
        hour = int(row.get('hh') or 0)
        add_hour(by_hour.setdefault(hour, {'hh': hour}), row)
    return [by_hour[hour] for hour in sorted(by_hour)]


# ── прежний снимок «Линии» вместе со станцией ────────────────────────────────

_LINE_NOW = ('queue', 'queue_max_wait_seconds', 'talking_calls', 'operators_online', 'operators_talking',
             'operators_free', 'operators_on_break', 'operators_on_training', 'operators_on_tech',
             'operators_on_recall', 'operators_other')
# Статус телефона → ведро прежнего табло. «Исход» — работа, а не линия: у Oktell ей был «Перезвон».
_STATUS_BUCKETS = {'free': 'operators_free', 'autodial': 'operators_free', 'talking': 'operators_talking',
                   'hold': 'operators_talking',
                   'connecting': 'operators_talking', 'break': 'operators_on_break',
                   'training': 'operators_on_training', 'tech': 'operators_on_tech',
                   'outgoing': 'operators_on_recall'}
_PAUSES = {'break': 'Перерыв', 'training': 'Тренинг', 'tech': 'Тех.причина'}


def board_working(board, hours):
    """Работает ли линия на станции сегодня: был звонок или кто-то на линии."""
    if any(int(row.get('arrived') or 0) for row in hours or ()):
        return True
    now = (board or {}).get('now') or {}
    return bool(now.get('operators_online') or now.get('queue'))


def empty_line_snapshot(sl_seconds):
    """Прежний снимок без Oktell: нули, к которым прибавится станция."""
    now = {name: 0 for name in _LINE_NOW}
    now.update(break_list=[], recall_list=[])
    return {'oktell_now': None, 'source': 'station', 'sl_threshold_seconds': sl_seconds, 'now': now,
            'today': {'total': 0, 'arrived': 0, 'served': 0, 'lost': 0, 'greet_drop': 0, 'served_sl': 0,
                      'ar_ratio': None, 'sl_ratio': None, 'avg_wait_seconds': None, 'asa_seconds': None,
                      'max_wait_seconds': None, 'avg_talk_seconds': None},
            'diagnostics': {'unmatched_oktell_names': []}}


def overlay_line_snapshot(payload, board, hours):
    """Прежний снимок + линия на станции. Люди и звонки складываются: человек и звонок в одну
    минуту находятся в одном месте."""
    out = dict(payload)
    now, today = dict(out.get('now') or {}), dict(out.get('today') or {})
    block = (board or {}).get('now') or {}
    now['queue'] = int(now.get('queue') or 0) + int(block.get('queue') or 0)
    now['queue_max_wait_seconds'] = max(int(now.get('queue_max_wait_seconds') or 0),
                                        int(block.get('queue_max_wait_seconds') or 0))
    pauses = list(now.get('break_list') or ())
    for row in (board or {}).get('operators') or ():
        if not row.get('in_roster'):
            continue
        status = (row.get('live') or {}).get('status_key') or row.get('status_key')
        bucket = _STATUS_BUCKETS.get(status)
        if not bucket:
            continue
        now[bucket] = int(now.get(bucket) or 0) + 1
        if status in ('talking', 'hold'):
            now['talking_calls'] = int(now.get('talking_calls') or 0) + 1
        if status in _PAUSES:
            pauses.append({'operator_id': row.get('id'), 'name': row.get('name') or '', 'reason': _PAUSES[status],
                           'reason_key': status, 'since': str(row.get('status_at') or '')[:19].replace('T', ' '),
                           'seconds': int(row.get('status_seconds') or 0)})
    now['operators_online'] = int(now.get('operators_free') or 0) + int(now.get('operators_talking') or 0)
    now['break_list'] = sorted(pauses, key=lambda item: -int(item.get('seconds') or 0))

    def total(name):
        return sum(float(row.get(name) or 0) for row in hours or ())
    was_arrived, was_served = int(today.get('arrived') or 0), int(today.get('served') or 0)
    arrived, served = int(total('arrived')), int(total('served'))
    wait_served = float(today.get('asa_seconds') or 0) * was_served + total('wait_served_seconds')
    talk = float(today.get('avg_talk_seconds') or 0) * was_served + total('talk_seconds')
    today['arrived'], today['served'] = was_arrived + arrived, was_served + served
    for name in ('lost', 'greet_drop', 'served_sl'):
        today[name] = int(today.get(name) or 0) + int(total(name))
    today['total'] = today['arrived'] + today['greet_drop']
    today['ar_ratio'] = today['lost'] / today['arrived'] if today['arrived'] else None
    today['sl_ratio'] = today['served_sl'] / today['arrived'] if today['arrived'] else None
    if today['served']:
        today['asa_seconds'] = int(wait_served / today['served'])
        today['avg_talk_seconds'] = talk / today['served']
    out['now'], out['today'], out['station'] = now, today, True
    return out


def extend_board(payload, oktell):
    """Итоги суток на табло вместе со звонками, которые до переноса принял Oktell.

    oktell — {'totals': {...}, 'hours': [...]}: числа снимка Oktell за те же сутки. Измерено
    ожидание у всех принятых с обеих сторон, поэтому SL — просто «в срок / дошедшие»."""
    totals = (oktell or {}).get('totals') or {}
    arrived = int(totals.get('arrived') or 0)
    if arrived <= 0:
        return payload
    out = dict(payload)
    block = dict(out.get('totals') or {})
    served, lost = int(totals.get('served') or 0), int(totals.get('lost') or 0)
    station_served = int(block.get('answered') or 0)
    talk = float(block.get('avg_talk_seconds') or 0) * station_served + float(totals.get('talk_seconds') or 0)
    wait = float(block.get('wait_seconds') or 0) + float(totals.get('wait_served_seconds') or 0)
    block['arrived'] = int(block.get('arrived') or 0) + arrived
    block['answered'] = station_served + served
    block['missed'] = int(block.get('missed') or 0) + lost
    block['served_sl'] = int(block.get('served_sl') or 0) + int(totals.get('served_sl') or 0)
    block['greet_drop'] = int(block.get('greet_drop') or 0) + int(totals.get('greet_drop') or 0)
    block['wait_seconds'] = int(wait)
    block['wait_measured'] = int(block.get('wait_measured') or 0) + served
    block['ar'] = block['missed'] / block['arrived']
    block['sl'] = block['served_sl'] / block['arrived']
    if block['answered']:
        block['avg_talk_seconds'] = int(talk / block['answered'])
        block['avg_wait_seconds'] = int(wait / block['answered'])
    out['totals'] = block
    hours = {int(row.get('hh') or 0): row for row in (oktell or {}).get('hours') or ()}
    if hours:
        out['hourly'] = [dict(item, arrived=int(item.get('arrived') or 0) + int(extra.get('arrived') or 0),
                              answered=int(item.get('answered') or 0) + int(extra.get('served') or 0),
                              missed=int(item.get('missed') or 0) + int(extra.get('lost') or 0))
                         for item in out.get('hourly') or ()
                         for extra in (hours.get(int(item.get('hour') or 0)) or {},)]
    out['oktell_part'] = {'arrived': arrived, 'answered': served, 'missed': lost}
    return out
