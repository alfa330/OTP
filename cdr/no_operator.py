# -*- coding: utf-8 -*-
"""Почему у входящего касания нет оператора — колонка «Почему без оператора» рядом с «ФИО».

Владелец 09.12.2026: «некоторые пропущенные звонки в выгрузке отображаются без линии и без
получателя» — и выбрал «подписать причину». Разбор 02–09.12.2026 по журналу очередей станции:
у всех 729 входящих без оператора станция никому не звонила, получателя нет не в выгрузке,
а в самом звонке:
  * 663 «не дошёл до очереди» — клиент положил трубку на приветствии (у iTaxi оно 30 с, до
    очереди не дослушивают 39 %); у двух линий на станции нет входящего маршрута вовсе —
    станция отвечает «номер не обслуживается» и кладёт трубку сама;
  * 66 «Сброс без разговора» — клиент ждал в очереди, где позвать было некого.
Пустая ячейка читалась как сбой выгрузки, поэтому причина пишется словами.

Свободному оператору очередь звонит через 0–1 с после входа (468 из 470 звонков «Клиент
сбросил» за ту же неделю). Поэтому «некого было звать» — только от NOBODY_FREE_MIN_WAIT секунд
ожидания: кто ушёл раньше, просто не дал очереди позвонить, и про свободных это ничего не
говорит.

Причина считается при чтении, а не хранится: правило поменяется — поменяется у всей истории
сразу, без перечитки суток мостом.

Модуль чистый: ни сети, ни базы.
"""

from collections import Counter

from cdr import lines as lines_mod, touches as touches_mod

# Ожидание в очереди (с), начиная с которого «очередь никому не позвонила» значит «звать было
# некого». Свободному звон начинается на 0–1-й секунде; запас в секунду — на округление
# станции (ожидание она пишет целыми секундами).
NOBODY_FREE_MIN_WAIT = 3

# Линия «не доводит до очереди»: за окно справочника линий (cdr/routes.py,
# LINE_PARKS_WINDOW_DAYS) с неё было столько входящих, и ни один не дошёл до очереди. Порог —
# чтобы не осудить линию по одному звонку, брошенному на приветствии: на 7078931501 таких 90 за
# 60 дней, на 7470939682 — 4.
DEAD_LINE_MIN_CALLS = 3

GREETING = 'Положил трубку на приветствии'
LEFT_AT_ONCE = 'Положил трубку сразу после входа в очередь'
NOBODY_FREE = 'Некого было звать — свободных операторов не было'
NOBODY_CALLED = 'Очередь никому не звонила'
DEAD_LINE = 'Линия не доводит до очереди — проверить маршрут на станции'


def seconds_text(value):
    """Секунды → «9 с» или «1:05» — так же, как ожидание на экране (touchMeta.js:seconds)."""
    total = max(0, int(value or 0))
    if total < 60:
        return '%d с' % total
    return '%d:%02d' % (total // 60, total % 60)


def _int_or_none(value):
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def dead_lines(rows, min_calls=DEAD_LINE_MIN_CALLS):
    """Номера, с которых входящие до очереди не доходят.

    rows — [(номер, очередь или '' — звонок до очереди не дошёл, сколько входящих)], те же
    строки, что у lines.line_queues (queries.line_queue_rows). Мёртвая — линия, у которой за
    окно было не меньше min_calls входящих и ни одного с очередью."""
    calls = Counter()
    reached = set()
    for number, queue, count in rows or []:
        number = str(number or '')
        if not number:
            continue
        calls[number] += int(count or 0)
        if lines_mod.first_queue(queue):
            reached.add(number)
    return frozenset(number for number, total in calls.items()
                     if number not in reached and total >= min_calls)


def reason(touch, dead=frozenset()):
    """Почему у входящего касания нет оператора — строка, или '' (оператор есть, звонок
    исходящий или принятый).

    dead — номера линий, с которых входящие до очереди не доходят (dead_lines)."""
    call_type = touch.get('call_type')
    # Сброс до 5 с (IC-377) — тот же непринятый, только раздел называет его своим типом
    # (queries.CALL_TYPE_SQL): причина «без оператора» у него та же.
    if touch.get('ext') or call_type not in (touches_mod.TYPE_IN_MISSED,
                                             touches_mod.TYPE_IN_SHORT_DROP,
                                             touches_mod.TYPE_IN_BEFORE_QUEUE):
        return ''
    if call_type == touches_mod.TYPE_IN_BEFORE_QUEUE:
        # Свою очередь станция назвала — значит, путь до очереди у линии есть, и клиент просто
        # не дослушал приветствие (у 3001 оно 30 с).
        if not lines_mod.first_queue(touch.get('queue')) \
                and str(touch.get('line_number') or '') in dead:
            return DEAD_LINE
        listened = _int_or_none(touch.get('ivr_seconds'))
        if listened is None:
            listened = _int_or_none(touch.get('dial_seconds'))
        return GREETING if listened is None else '%s, %s' % (GREETING, seconds_text(listened))
    wait = _int_or_none(touch.get('wait_seconds'))
    if wait is None:
        # Журнала очередей у звонка нет (сутки до 21.09.2026 или обрыв журнала): что звонить
        # было некому, сказать нельзя — только что очередь никому не звонила (по CDR).
        return NOBODY_CALLED
    if wait < NOBODY_FREE_MIN_WAIT:
        return '%s, %s' % (LEFT_AT_ONCE, seconds_text(wait))
    return '%s, ждал %s' % (NOBODY_FREE, seconds_text(wait))
