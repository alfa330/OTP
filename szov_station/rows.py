# -*- coding: utf-8 -*-
"""Строки отчётов линии СЗоВ из звонков станции — в форме строк Oktell.

Что чем считается (те же определения, что у строк Oktell — cdr/oktell_datasets.py):
  поступило   — дошли до очереди, приняты или нет; короткие сбросы ВХОДЯТ, как в Oktell;
  обслужено   — приняты оператором; SL — приняты с ожиданием в очереди не дольше порога;
  сброс в IVR — положили трубку на приветствии, до очереди не дошли;
  разговор    — звонок ЦЕЛИКОМ: приветствие, очередь и разговор. Так его ведёт отчёт Oktell, и по
                нему парки сверяют биллинг (#380); взять здесь чистый разговор значило бы уронить
                ATT парков в день переноса на полминуты. Чистый — в «Операторах», где он и был;
  оценок водителей станция не спрашивает — их колонки пустые.
Тестовые номера реестра не входят, как и во всех отчётах портала.

Все функции принимают готовый курсор и ничего не пишут.
"""

from collections import defaultdict
from datetime import datetime, timedelta

from cdr import staffing_queries, touches as touches_mod, zones
from op_wallboard import activity as activity_mod
from test_numbers import keys as test_keys

TABLE = zones.TABLES[zones.SZOV]
DEPARTMENT_CODE = 'szov'
GROUP_MODEL = 'operator'

IN_ANSWERED = touches_mod.TYPE_IN
IN_LOST = touches_mod.TYPE_IN_MISSED
IN_BEFORE_QUEUE = touches_mod.TYPE_IN_BEFORE_QUEUE
OUTBOUND = touches_mod.TYPE_OUT

# Рабочий день линии на станции: столько дошедших до очереди. Меньше — проба перед переносом, и
# отказ Oktell за следующие сутки ещё нельзя считать нормой. У линии ~1 350 звонков в сутки.
FIRST_DAY_MIN_CALLS = 200

_TYPES = {'answered': IN_ANSWERED, 'lost': IN_LOST, 'before': IN_BEFORE_QUEUE, 'out': OUTBOUND}
_WAIT = 'COALESCE(t.wait_seconds, 0)'
_WHOLE = 'GREATEST(COALESCE(t.dial_seconds, 0), COALESCE(t.talk_seconds, 0))'
_TALK = 'COALESCE(t.talk_measured_seconds, t.talk_seconds, 0)'
_IN_QUEUE = "t.queue <> ''"
_ARRIVED = 't.call_type IN (%(answered)s, %(lost)s) AND ' + _IN_QUEUE
_SERVED = 't.call_type = %(answered)s AND ' + _IN_QUEUE
_LOST = 't.call_type = %(lost)s AND ' + _IN_QUEUE
_MINUTES = ("(EXTRACT(HOUR FROM t.started_at)::int * 60 + EXTRACT(MINUTE FROM t.started_at)::int) "
            "BETWEEN %(minute_from)s AND %(minute_to)s")


def _not_test():
    return ' AND ' + test_keys.sql_not_test('t.phone', digits=True)


def ready(cursor):
    cursor.execute('SELECT to_regclass(%s) IS NOT NULL', ('public.' + TABLE,))
    row = cursor.fetchone()
    return bool(row and row[0])


def first_day(cursor):
    """Первый рабочий день линии на станции или None — перенос ещё не состоялся."""
    if not ready(cursor):
        return None
    cursor.execute('SELECT MIN(d.call_day) FROM (SELECT t.call_day FROM ' + TABLE + ' t WHERE '
                   + _ARRIVED + ' GROUP BY t.call_day HAVING COUNT(*) >= %(minimum)s) d',
                   dict(_TYPES, minimum=FIRST_DAY_MIN_CALLS))
    row = cursor.fetchone()
    return row[0] if row else None


# ── «Таксопарки», «Номера», «Группировка», почасовая отбивка, «Расчёт ресурсов» ─────────────────

def _hour_line_rows(cursor, day_from, day_to, minute_from, minute_to, sl_seconds):
    if not ready(cursor):
        return []
    cursor.execute(
        'SELECT t.call_day, EXTRACT(HOUR FROM t.started_at)::int, t.queue, t.line_number,'
        '       COUNT(*) FILTER (WHERE ' + _ARRIVED + '),'
        '       COUNT(*) FILTER (WHERE ' + _SERVED + '),'
        '       COUNT(*) FILTER (WHERE ' + _SERVED + ' AND ' + _WAIT + ' <= %(sl)s),'
        '       COUNT(*) FILTER (WHERE t.call_type = %(before)s),'
        '       COALESCE(SUM(' + _WHOLE + ') FILTER (WHERE ' + _SERVED + '), 0),'
        '       COALESCE(SUM(' + _WAIT + ') FILTER (WHERE ' + _SERVED + '), 0),'
        '       COALESCE(SUM(' + _WAIT + ') FILTER (WHERE ' + _LOST + '), 0),'
        '       COALESCE(SUM(' + _WHOLE + ') FILTER (WHERE ' + _LOST + '), 0),'
        '       COALESCE(SUM(' + _WHOLE + ') FILTER (WHERE t.call_type = %(before)s), 0)'
        '  FROM ' + TABLE + ' t'
        ' WHERE t.call_day BETWEEN %(day_from)s AND %(day_to)s'
        '   AND t.call_type IN (%(answered)s, %(lost)s, %(before)s)'
        '   AND ' + _MINUTES + _not_test() + ' GROUP BY 1, 2, 3, 4',
        dict(_TYPES, sl=int(sl_seconds), day_from=day_from, day_to=day_to,
             minute_from=int(minute_from), minute_to=int(minute_to)))
    names = ('day', 'hour', 'queue', 'line_number', 'arrived', 'served', 'served_sl', 'greet_drop',
             'whole_ok', 'wait_ok', 'wait_lost', 'whole_lost', 'whole_greet')
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def billing_rows(cursor, day_from, day_to, minute_from, minute_to, sl_seconds, group_by='park'):
    """Строки «Биллинга»: день × таксопарк [× линия] или день × час."""
    out = []
    for row in _hour_line_rows(cursor, day_from, day_to, minute_from, minute_to, sl_seconds):
        line, park = zones.szov_line(row)
        if group_by != 'hour' and not park:
            continue        # ни очереди, ни знакомой линии: парку не принадлежит, как у Oktell
        out.append({
            'report_date': row['day'].isoformat(),
            'taxi_park': '' if group_by == 'hour' else park,
            'line_number': line if group_by == 'line' else '',
            'report_hour': int(row['hour']) if group_by == 'hour' else None,
            'arrived': int(row['arrived']), 'served': int(row['served']),
            'served_sl': int(row['served_sl']), 'greet_drop': int(row['greet_drop']),
            'talk_seconds': int(row['whole_ok']), 'wait_ok_seconds': int(row['wait_ok']),
            'wait_lost_seconds': int(row['wait_lost']),
            'total_seconds': int(row['whole_ok']) + int(row['whole_lost']),
            'rating_sum': 0, 'rating_count': 0,
        })
    return out


def hourly_rows(cursor, day, sl_seconds, hour_to=None):
    """Почасовая таблица отбивки: те же поля, что у набора wallboard_hourly."""
    out = defaultdict(lambda: defaultdict(int))
    for row in _hour_line_rows(cursor, day, day, 0, 1439, sl_seconds):
        hour = int(row['hour'])
        if hour_to is not None and hour > int(hour_to):
            continue
        item = out[hour]
        for name in ('served', 'arrived', 'served_sl', 'greet_drop'):
            item[name] += int(row[name])
        item['lost'] += int(row['arrived']) - int(row['served'])
        item['wait_served_seconds'] += int(row['wait_ok'])
        item['talk_seconds'] += int(row['whole_ok'])
    return [dict(out[hour], hh=hour) for hour in sorted(out)]


def resource_rows(cursor, day_from, day_to):
    """Почасовые строки «Расчёта ресурсов»: те же поля, что у набора resource_hourly."""
    out = defaultdict(lambda: defaultdict(int))
    for row in _hour_line_rows(cursor, day_from, day_to, 0, 1439, 0):
        item = out[(row['day'].isoformat(), int(row['hour']))]
        item['received_calls'] += int(row['arrived'])
        item['accepted_calls'] += int(row['served'])
        item['talk_time_seconds'] += int(row['whole_ok'])
        item['success_wait_seconds'] += int(row['wait_ok'])
        item['total_time_seconds'] += int(row['whole_ok']) + int(row['whole_lost'])
        item['greeting_abandoned'] += int(row['greet_drop'])
        item['greeting_time_seconds'] += int(row['whole_greet'])
        item['queue_abandoned'] += int(row['arrived']) - int(row['served'])
        item['queue_wait_seconds'] += int(row['whole_lost'])
        item['lost_lenqueue_seconds'] += int(row['wait_lost'])
    return [dict(item, report_date=day, hour=hour) for (day, hour), item in sorted(out.items())]


# ── «Детализация» ─────────────────────────────────────────────────────────────────────────────

_EPOCH = datetime(2026, 1, 1)


def _detail_where(with_snapshot):
    return (' FROM ' + TABLE + ' t WHERE t.call_day BETWEEN %(day_from)s AND %(day_to)s'
            '   AND (t.call_type = %(before)s OR ' + _ARRIVED + ')'
            '   AND ' + _MINUTES + _not_test()
            + (' AND t.started_at <= %(snapshot)s' if with_snapshot else ''))


def _detail_row(row, index):
    started_at, queue, line_number, phone, call_type, whole = row
    line, park = zones.szov_line({'queue': queue, 'line_number': line_number})
    return {'id': index, 'occurred_at': started_at.strftime('%Y-%m-%d %H:%M:%S'), 'park': park,
            'line': line, 'driver_number': phone or '',
            'ivr_drop': 1 if call_type == IN_BEFORE_QUEUE else 0,
            'queue_drop': 1 if call_type == IN_LOST else 0,
            'talk_seconds': int(whole or 0) if call_type == IN_ANSWERED else 0}


def detail_count(cursor, day_from, day_to, minute_from, minute_to, snapshot_seconds=None):
    """(звонков, момент снимка в секундах от начала 2026 года|None)."""
    if not ready(cursor):
        return 0, None
    params = dict(_TYPES, day_from=day_from, day_to=day_to, minute_from=int(minute_from),
                  minute_to=int(minute_to))
    if snapshot_seconds:
        params['snapshot'] = _EPOCH + timedelta(seconds=int(snapshot_seconds))
    cursor.execute('SELECT COUNT(*), MAX(t.started_at)' + _detail_where(bool(snapshot_seconds)), params)
    total, latest = cursor.fetchone()
    moment = snapshot_seconds or (int((latest - _EPOCH).total_seconds()) if latest else None)
    return int(total or 0), moment


def detail_rows(cursor, day_from, day_to, minute_from, minute_to, page=None, per_page=None,
                snapshot_seconds=None):
    """Строки «Детализации», свежие сверху; без page — весь период (выгрузка)."""
    if not ready(cursor):
        return []
    params = dict(_TYPES, day_from=day_from, day_to=day_to, minute_from=int(minute_from),
                  minute_to=int(minute_to))
    if snapshot_seconds:
        params['snapshot'] = _EPOCH + timedelta(seconds=int(snapshot_seconds))
    sql = ('SELECT t.started_at, t.queue, t.line_number, t.phone, t.call_type, ' + _WHOLE
           + _detail_where(bool(snapshot_seconds)) + ' ORDER BY t.started_at DESC, t.linkedid DESC')
    offset = 0
    if page is not None:
        offset = (max(1, int(page)) - 1) * int(per_page)
        params.update(limit=int(per_page), offset=offset)
        sql += ' LIMIT %(limit)s OFFSET %(offset)s'
    cursor.execute(sql, params)
    return [_detail_row(row, offset + index + 1) for index, row in enumerate(cursor.fetchall())]


# ── «Операторы» и «Звонки» «Учёта часов» ───────────────────────────────────────────────────────

def people(cursor):
    """{id: {'name', 'ext'}} — сотрудники СЗоВ с номером станции, работающие и уволенные: отчёт
    за прошлый месяц обязан назвать и ушедшего. До переноса в карточках лежали логины Oktell, а
    на станции это номера ОП, поэтому берутся только номера диапазона СЗоВ."""
    cursor.execute("""
        SELECT u.id, u.name, TRIM(u.sip_number)
          FROM users u JOIN departments d ON d.id = u.department_id
         WHERE LOWER(COALESCE(d.code, '')) = %s AND COALESCE(TRIM(u.sip_number), '') <> ''
         ORDER BY (COALESCE(u.status, '') IN ('fired', 'dismissal')), u.id
    """, (DEPARTMENT_CODE,))
    return {int(row[0]): {'name': row[1] or '', 'ext': str(row[2])} for row in cursor.fetchall()
            if zones.is_szov_ext(row[2])}


def _by_ext(found):
    """{номер: id}: номер уволенного отдают новому, и работающий идёт первым (см. people)."""
    out = {}
    for operator_id, item in found.items():
        out.setdefault(item['ext'], operator_id)
    return out


def call_counts(cursor, day_from, day_to):
    """{(id, 'ГГГГ-ММ-ДД'): звонков с разговором} — входящих и исходящих, как считал Oktell."""
    if not ready(cursor):
        return {}
    by_ext = _by_ext(people(cursor))
    if not by_ext:
        return {}
    cursor.execute('SELECT t.ext, t.call_day, COUNT(*) FROM ' + TABLE + ' t'
                   ' WHERE t.call_day BETWEEN %(day_from)s AND %(day_to)s'
                   '   AND t.call_type IN (%(answered)s, %(out)s) AND t.talk_seconds > 0'
                   '   AND t.ext = ANY(%(exts)s)' + _not_test() + ' GROUP BY 1, 2',
                   dict(_TYPES, day_from=day_from, day_to=day_to, exts=sorted(by_ext)))
    return {(by_ext[str(ext)], day.isoformat()): int(count) for ext, day, count in cursor.fetchall()}


def covered_days(cursor, day_from, day_to):
    if not ready(cursor):
        return []
    cursor.execute('SELECT DISTINCT t.call_day FROM ' + TABLE + ' t WHERE t.call_day BETWEEN %s AND %s',
                   (day_from, day_to))
    return sorted(row[0] for row in cursor.fetchall())


_STATE_KEYS = {
    activity_mod.KIND_TALK: 'talk',
    activity_mod.KIND_DIAL: 'dial_wait_out_seconds',
    activity_mod.KIND_WAIT: 'wait_seconds',
    activity_mod.KIND_BREAK: 'pause_seconds',
    activity_mod.KIND_TECH: 'pause_seconds',
    activity_mod.KIND_TRAINING: 'pause_seconds',
}


def operator_rows(cursor, day_from, day_to, minute_from, minute_to, now):
    """(звонки, состояния) разреза «Операторы» в форме строк Oktell.

    Состояния — статусы iCORE Phone суток, когда у человека были звонки НА СТАНЦИИ: тот же телефон
    сотрудники СЗоВ держат на обзвоне через Binotel, и его «Исход» к занятости линии не относится."""
    if not ready(cursor):
        return [], []
    found = people(cursor)
    by_ext = _by_ext(found)
    if not by_ext:
        return [], []
    cursor.execute(
        'SELECT t.call_day, t.ext,'
        '       COUNT(*) FILTER (WHERE ' + _SERVED + '),'
        '       COALESCE(SUM(' + _TALK + ') FILTER (WHERE ' + _SERVED + '), 0),'
        '       COALESCE(SUM(' + _WHOLE + ') FILTER (WHERE ' + _SERVED + '), 0),'
        '       COUNT(*) FILTER (WHERE t.call_type = %(out)s AND t.talk_seconds > 0),'
        '       COALESCE(SUM(t.talk_seconds) FILTER (WHERE t.call_type = %(out)s AND t.talk_seconds > 0), 0),'
        '       COALESCE(SUM(' + _WHOLE + ') FILTER (WHERE t.call_type = %(out)s AND t.talk_seconds > 0), 0)'
        '  FROM ' + TABLE + ' t'
        ' WHERE t.call_day BETWEEN %(day_from)s AND %(day_to)s AND t.ext = ANY(%(exts)s)'
        '   AND t.call_type IN (%(answered)s, %(out)s) AND ' + _MINUTES + _not_test()
        + ' GROUP BY 1, 2',
        dict(_TYPES, day_from=day_from, day_to=day_to, exts=sorted(by_ext),
             minute_from=int(minute_from), minute_to=int(minute_to)))
    calls, talks = [], {}
    for day, ext, served_in, talk_in, whole_in, served_out, talk_out, whole_out in cursor.fetchall():
        operator_id = by_ext[str(ext)]
        talks[(day, operator_id)] = (int(talk_in), int(talk_out))
        calls.append({'report_date': day.isoformat(), 'operator_name': found[operator_id]['name'],
                      'served_in': int(served_in), 'served_out': int(served_out),
                      'call_in_seconds': int(talk_in), 'call_out_seconds': int(talk_out),
                      'handle_in_seconds': int(whole_in), 'handle_out_seconds': int(whole_out)})
    if not talks:
        return calls, []
    ids = sorted({operator_id for _day, operator_id in talks})
    since = datetime.combine(day_from, datetime.min.time()) - timedelta(days=1)
    until = min(datetime.combine(day_to, datetime.min.time()) + timedelta(days=2), now + timedelta(minutes=1))
    events = staffing_queries.phone_events(cursor, ids, since, until)
    states = defaultdict(lambda: defaultdict(int))
    for operator_id in ids:
        for shift in activity_mod.split_shifts(events.get(operator_id) or (), ()):
            for kind, _base, start, end, _seconds in activity_mod.pieces(shift, 'osnova'):
                key = _STATE_KEYS.get(kind)
                if not key:
                    continue
                day = start.date()
                while day <= end.date():
                    if (day, operator_id) in talks:
                        midnight = datetime.combine(day, datetime.min.time())
                        low = max(start, midnight + timedelta(minutes=int(minute_from)))
                        high = min(end, midnight + timedelta(minutes=int(minute_to) + 1))
                        if high > low:
                            states[(day, operator_id)][key] += int((high - low).total_seconds())
                    day += timedelta(days=1)
    rows = []
    for (day, operator_id), item in states.items():
        talk_in, talk_out = talks[(day, operator_id)]
        talk = int(item.get('talk') or 0)
        share = talk_in / (talk_in + talk_out) if talk_in + talk_out else 1.0
        rows.append({'report_date': day.isoformat(), 'operator_name': found[operator_id]['name'],
                     'talk_in_seconds': int(round(talk * share)),
                     'talk_out_seconds': talk - int(round(talk * share)),
                     'dial_wait_out_seconds': int(item.get('dial_wait_out_seconds') or 0),
                     'wait_seconds': int(item.get('wait_seconds') or 0),
                     'pause_seconds': int(item.get('pause_seconds') or 0)})
    return calls, rows


__all__ = ['TABLE', 'FIRST_DAY_MIN_CALLS', 'ready', 'first_day', 'billing_rows', 'hourly_rows',
           'resource_rows', 'detail_count', 'detail_rows', 'people', 'call_counts', 'covered_days',
           'operator_rows']
