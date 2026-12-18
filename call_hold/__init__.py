# -*- coding: utf-8 -*-
"""Удержание звонка в iCORE Phone — для табло: «На удержании» вместо «В разговоре».

Повторная проверка СЗоВ 18.12.2026: «Удержание у супервайзера. В табло статус оператора показывается как «в разговоре»,
и не видно, что звонок на удержании». Удержание знает только телефон: станция видит разговор, а клиент в это время
слушает музыку. Телефон 3.22.84+ шлёт POST /api/operator/call_hold {"held": true|false}, когда ставит звонок на
удержание и снимает с него (и false, если звонок кончился на удержании).

Это НЕ статус оператора: в operator_status_events не пишется, и учёт часов, отчёты, журнал статусов, перевод звонка его
не видят. Видят только табло ОП и СЗоВ: их чтение живых статусов обёрнуто `overlay`.

Удержание показывается, только пока последний статус телефона — «занят» и удержание поставлено не раньше этого «занят».
Телефон, упавший с клиентом на удержании, не оставит человека «на удержании» в следующем разговоре: новый разговор —
новое «занят», позже прежнего удержания.

    schema.py  icore_phone_call_holds: одна строка на сотрудника (держит ли звонок сейчас и с какого момента)
    store.py   запись и чтение
"""
from datetime import datetime

HOLD_KEY = 'удержание'
TALKING_KEY = 'занят'


def _moment(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value or '').strip()[:19]
    if len(text) != 19:
        return None
    try:
        return datetime.strptime(text.replace(' ', 'T'), '%Y-%m-%dT%H:%M:%S')
    except ValueError:
        return None


def overlay(statuses, holds, now):
    """Живые статусы с удержанием.

    statuses — {id: {'status_key', 'event_at', 'seconds'}} (db.get_operator_live_statuses); holds — {id: момент
    постановки на удержание, местное время}; now — сейчас, местное время без пояса. Человеку «занят», который держит
    звонок, поставленный на удержание не раньше этого «занят», — ключ «удержание», момент и секунды удержания.
    Остальные — как есть. Исходный словарь не меняется."""
    out = dict(statuses or {})
    for operator_id, since in (holds or {}).items():
        live = out.get(operator_id)
        if not live or str(live.get('status_key') or '').strip().lower() != TALKING_KEY:
            continue
        held_at, talking_at = _moment(since), _moment(live.get('event_at'))
        if held_at is None or (talking_at is not None and held_at < talking_at):
            continue
        out[operator_id] = dict(live, status_key=HOLD_KEY, event_at=held_at.isoformat(),
                                seconds=int(max(0, (now - held_at).total_seconds())) if now else live.get('seconds'))
    return out


__all__ = ['HOLD_KEY', 'TALKING_KEY', 'overlay']
