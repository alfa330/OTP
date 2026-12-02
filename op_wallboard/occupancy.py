# -*- coding: utf-8 -*-
"""ОСС (occupancy, занятость) сотрудника — столбец списка «Сотрудники» на «Табло ОП».

Определение — то же, что у «ОСС» «Отчёта по входу» (`cdr/inbound_staffing.py`), и отрезки
берутся той же функцией (`inbound_staffing.online_intervals`), иначе одна величина на двух
экранах значила бы разное:

    ОСС = время в разговоре и в наборе номера ÷ всё время на линии

«На линии» — рабочий статус телефона («Активный» у Основы, «Исход» и «Автодозвон» у ЯР и
Потока) вместе с наборами и разговорами внутри него; перерыв, технический перерыв, тренинг,
«Офлайн» и выход из телефона — нет. Статусы — живые события iCORE Phone; нарезка и чистка —
движок «Активности операторов» (`activity.split_shifts`): время, когда компьютер засыпал и
просыпался сам, а телефон без человека возвращал прежний статус, на линии не считается.

История — с 00:00 прошлых суток, ровно как у отчёта (`cdr/routes.py::_inbound_staffing`), а не
окно времени входа (16 ч): движок сшивает смены жадно и меряет потолок смены от её первого
события, поэтому от начала истории зависит, сошьётся ли вечер со следующим утром, — с окном
16 ч табло теряло до 8 ч на линии против отчёта (разбор 02.12.2026). `operator_occupancy` сам
обрезает историю по этой границе: сколько бы ни прочитал снимок, счёт один.

Стена отличается от отчёта только «сейчас»:

  * сутки календарные — с 00:00 до момента снимка, как и счётчики звонков в той же строке;
    у ночника после полуночи считается только сегодняшнее;
  * идущий статус засчитывается до «сейчас». Отрезок движка кончается последним событием
    телефона, а человек в «Активном» с 10:05 в 10:30 уже полчаса ждёт звонка: без хвоста ОСС
    на стене завышалась бы у каждого, кто сейчас ждёт, и прыгала бы к 100 % на каждом звонке.
    Хвост тянется, пока смена не кончилась по правилам движка (`activity.shift_finished`):
    выход из телефона, или тишина после рабочего статуса дольше 8 ч (после паузы — 4 ч).
    Отчёту за прошедшие сутки хвост не нужен: там смена уже закончилась.

Чего хвост не знает — и чип статуса на табло не знает тоже: телефон, который сам вернул статус
после сна компьютера, считается на линии, пока не пришлёт следующий «выключен» (тогда движок
выбросит этот кусок задним числом, и ОСС пересчитается); потерянный выход тянет «Активный», а
потерянный конец разговора — «В разговоре» до тех же 8 ч.

Пусто (None), а не ноль, когда на линии сегодня не было ни секунды: ноль значил бы «был на
линии и ничего не делал».

Модуль чистый: ни базы, ни Flask.
"""

from collections import defaultdict
from datetime import datetime, timedelta

from cdr import inbound_staffing as staffing_mod
from op_wallboard import activity as activity_mod

_DAY = timedelta(days=1)
# С какого времени до полуночи нужна история: с начала прошлых суток, как у отчёта.
LOOKBACK_HOURS = 24


def _line_kind(key):
    """Вид статуса так же, как его видит `activity.pieces`: рабочий статус («Активный», «Исход»,
    «Автодозвон») — ожидание звонка, остальное — как есть."""
    kind, base = activity_mod.classify(key)
    return activity_mod.KIND_WAIT if base is not None else kind


def live_tail(events, call_moments, now):
    """(начало, конец, занят) — идущий статус от последнего события телефона до `now`, или None.

    Последнее событие — после той же чистки, что у нарезки смен (`activity.drop_unattended`):
    статус, который никто не подтвердил четыре часа, хотя человек потом появился, хвоста не
    даёт. Хвоста нет и у статуса не на линии (перерыв, офлайн, выход), и у смены, которую уже
    ничто не продлит. Чего чистка не видит, сказано в докстринге модуля."""
    cleaned = activity_mod.drop_unattended(events, call_moments)
    if not cleaned:
        return None
    last_at, last_key = cleaned[-1]
    if last_at >= now or activity_mod.shift_finished([cleaned[-1]], now):
        return None
    kind = _line_kind(last_key)
    if kind not in staffing_mod.ON_LINE_KINDS:
        return None
    return (last_at, now, kind in staffing_mod.BUSY_KINDS)


def operator_occupancy(events, call_moments, day, now):
    """(на линии, занят) — секунды сотрудника за сутки `day` с 00:00 до `now`.

    events — [(время, ключ статуса)] живых событий его телефона не позже чем с 00:00 прошлых
    суток (иначе ночная смена нарезалась бы с полуночи); что раньше — отрезается здесь же, чтобы
    счёт не зависел от окна чтения. call_moments — отсортированные начала его звонков на станции
    (`activity.human_call_moments`): по ним видно, что у телефона был человек."""
    start = datetime.combine(day, datetime.min.time())
    end = min(now, start + _DAY)
    floor = start - timedelta(hours=LOOKBACK_HOURS)
    events = [(at, key) for at, key in events or ()
              if (activity_mod.parse_moment(at) or floor) >= floor]
    if end <= start or not events:
        return 0, 0
    intervals = staffing_mod.online_intervals(events, call_moments)
    tail = live_tail(events, call_moments, end)
    if tail is not None:
        intervals.append(tail)
    return (staffing_mod.overlap_seconds(intervals, start, end),
            staffing_mod.overlap_seconds(intervals, start, end, busy_only=True))


def call_moments_by_ext(touches):
    """{внутренний номер: начала звонков человека} по касаниям суток."""
    by_ext = defaultdict(list)
    for touch in touches or ():
        ext = str(touch.get('ext') or '')
        if ext:
            by_ext[ext].append(touch)
    return {ext: activity_mod.human_call_moments(items) for ext, items in by_ext.items()}


def attach(rows, events_by_operator, touches, day, now):
    """`online_seconds`, `busy_seconds` и `occ` (0…1 или None) строкам списка людей.

    events_by_operator — {operator_id: [(время, ключ)]} (`snapshot.events_by_operator`);
    touches — касания суток: по внутреннему номеру строки из них берутся звонки человека.
    Строка без событий телефона (и «Нет в составе») — нули и пустой ОСС."""
    moments = call_moments_by_ext(touches)
    for row in rows:
        events = (events_by_operator or {}).get(row.get('id')) if row.get('id') is not None else None
        online, busy = operator_occupancy(events, moments.get(str(row.get('ext') or '')) or [],
                                          day, now) if events else (0, 0)
        row['online_seconds'] = online
        row['busy_seconds'] = busy
        row['occ'] = (busy / online) if online else None
    return rows
