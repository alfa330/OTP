# -*- coding: utf-8 -*-
"""Автоматическая фиксация раздела «Дисциплина» (ТЗ IC-389, п. 2, 3, 7).

Две записи заводит система, а не СВ:

* «Опоздание к началу смены» — опоздание, подтверждённое в «Учете часов»
  (daily_hours.late_status = 'confirmed'). Штраф там же: 50 ₸ за минуту
  (daily_fines по late_fine_id). Опоздание есть опоздание — и минута в счёт.
* «Отсутствие на смене» — перерывы по статусам сверх положенного
  (catalog.allowed_break_minutes): одна запись на смену, смена через полночь —
  целиком, размер нарушения — минуты сверх положенного. Порога нет: минуты
  округляются вверх, как опоздания в «Учете часов».

Это сверка, а не события: каждые 30 минут (задача discipline_reminders) список
«что должно быть» сравнивается с записями системы. Новое заводится, уточнённое
(минуты, сумма) правится, пропавшее (опоздание сняли, статусы пересчитали, смену
поменяли) отменяется. Запись, которую отменил руководитель, система больше не
заводит. Получать что-то из iCore отдельно не нужно (п. 7): статусы, смены и
плановые перерывы уже лежат в базе портала (operator_status_segments,
work_shifts, shift_breaks), опоздания — в «Учете часов» (daily_hours).

Только отделы catalog.AUTO_DEPARTMENT_CODES (СЗоВ — заказчик ТЗ). И только с
момента первой сверки (AUTO_SWITCH): прошлых опозданий система задним числом не
заводит — иначе в день выкладки разом встали бы акты и особый контроль за два
месяца назад.
"""

import logging
from datetime import datetime, time, timedelta

from . import catalog, notify, queries, service

# Подтверждают опоздание и через неделю, и при закрытии месяца — сверка
# смотрит два месяца назад.
LATE_LOOKBACK_DAYS = 62
# Отсутствие считается по сменам, закончившимся за последние трое суток: статусы
# могут перезалить и поправить — запись пересчитается вместе с ними.
ABSENCE_LOOKBACK_DAYS = 3
# Смена закончилась час назад — последние статусы уже доехали.
ABSENCE_SETTLE = timedelta(hours=1)
# С какого момента система фиксирует сама (discipline_switches): ставит первая сверка.
AUTO_SWITCH = 'auto_records'
DEFAULT_FINE_RATE = catalog.FINE_RATE_PER_MINUTE

LATE_GONE_REASON = 'Опоздание снято в «Учете часов»'
ABSENCE_GONE_REASON = 'После пересчёта статусов перерывы уложились в положенное'
SHIFT_GONE_REASON = 'Смену изменили или убрали из графика'


def _clock(value):
    return value.strftime('%H:%M') if hasattr(value, 'strftime') else ''


def _money(value):
    amount = round(float(value or 0), 2)
    text = ('%.2f' % amount).rstrip('0').rstrip('.')
    whole, _, cents = text.partition('.')
    whole = '{:,}'.format(int(whole)).replace(',', ' ')
    return whole + (',' + cents if cents else '')


def _minutes_word(value):
    value = abs(int(value or 0))
    if value % 10 == 1 and value % 100 != 11:
        return 'минута'
    if 2 <= value % 10 <= 4 and not 12 <= value % 100 <= 14:
        return 'минуты'
    return 'минут'


def late_items(cursor, operator_ids, date_from, date_to, *, fine_rate=DEFAULT_FINE_RATE):
    """{(оператор, ключ): запись} — подтверждённые опоздания периода."""
    wanted = {}
    for row in queries.confirmed_lateness(cursor, operator_ids, date_from, date_to):
        day = row['day']
        minutes = int(row['late_minutes'] or 0)
        if minutes <= 0:
            continue
        amount = row.get('fine_amount')
        amount = round(float(amount), 2) if amount is not None else round(minutes * float(fine_rate), 2)
        start, end = row.get('shift_start'), row.get('shift_end')
        occurred_at = datetime.combine(day, start or time(0, 0))
        shift_label = '%s–%s' % (_clock(start), _clock(end)) if start and end else None
        description = 'Опоздание к началу смены%s — %d %s. Штраф %s ₸ (подтверждено в «Учете часов»).' % (
            ' %s' % shift_label if shift_label else '', minutes, _minutes_word(minutes), _money(amount))
        key = 'late:%s' % day.isoformat()
        wanted[(int(row['operator_id']), key)] = {
            'operator_id': int(row['operator_id']), 'source': catalog.AUTO_LATE, 'key': key,
            'occurred_at': occurred_at, 'shift_label': shift_label, 'minutes': minutes, 'amount': amount,
            'description': description,
        }
    return wanted


def _shift_bounds(shift):
    start = datetime.combine(shift['shift_date'], shift['start_time'])
    end = datetime.combine(shift['shift_date'], shift['end_time'])
    if end <= start:
        end += timedelta(days=1)
    return start, end


def _overlap_seconds(intervals, start, end):
    """Сумма пересечения интервалов (сливаются) с [start, end), секунд."""
    clipped = sorted((max(a, start), min(b, end)) for a, b in intervals if min(b, end) > max(a, start))
    total, current_start, current_end = 0.0, None, None
    for a, b in clipped:
        if current_end is None or a > current_end:
            if current_end is not None:
                total += (current_end - current_start).total_seconds()
            current_start, current_end = a, b
        else:
            current_end = max(current_end, b)
    if current_end is not None:
        total += (current_end - current_start).total_seconds()
    return total


def absence_items(cursor, operator_ids, *, window_start, settle_until, break_keys_for):
    """Смены, закончившиеся в [window_start, settle_until], где перерывов по статусам
    больше положенного. Возвращает (wanted, examined, loaded, (date_from, date_to)):
    examined — ключи смен, которые посчитаны; loaded — ключи всех смен периода
    загрузки (запись без своей смены среди них — смену поменяли или убрали).
    break_keys_for(cursor, [операторы]) → {оператор: ключи статусов перерыва}."""
    date_from = (window_start - timedelta(days=1)).date()
    date_to = settle_until.date()
    shifts = queries.shifts_with_planned_breaks(cursor, operator_ids, date_from, date_to)
    with_shifts = sorted({int(s['operator_id']) for s in shifts})
    found = break_keys_for(cursor, with_shifts) if with_shifts else {}
    keys_by_operator = {operator_id: {str(k).strip().lower() for k in (found.get(operator_id) or ())}
                        for operator_id in with_shifts}
    all_keys = set().union(*keys_by_operator.values()) if keys_by_operator else set()
    bounds = [_shift_bounds(s) for s in shifts]
    segments = {}
    if bounds and all_keys:
        rows = queries.status_segments(cursor, list(keys_by_operator), min(b[0] for b in bounds),
                                       max(b[1] for b in bounds), all_keys)
        for row in rows:
            segments.setdefault(int(row['operator_id']), []).append(row)
    wanted, examined, loaded = {}, set(), set()
    for shift, (start, end) in zip(shifts, bounds):
        operator_id = int(shift['operator_id'])
        key = 'absence:%s %s' % (shift['shift_date'].isoformat(), _clock(shift['start_time']))
        loaded.add((operator_id, key))
        if end > settle_until or end < window_start:
            continue
        examined.add((operator_id, key))
        shift_minutes = int((end - start).total_seconds() // 60)
        allowed = catalog.allowed_break_minutes(shift_minutes, shift.get('planned_minutes'))
        if allowed is None:
            continue
        keys = keys_by_operator.get(operator_id) or set()
        intervals = [(row['start_at'], row['end_at']) for row in segments.get(operator_id, ())
                     if row['status_key'] in keys]
        break_seconds = _overlap_seconds(intervals, start, end)
        excess = break_seconds - allowed * 60
        if excess <= 0:
            continue
        minutes = int((excess + 59) // 60)
        taken = int((break_seconds + 59) // 60)
        shift_label = '%s–%s' % (_clock(start), _clock(end))
        wanted[(operator_id, key)] = {
            'operator_id': operator_id, 'source': catalog.AUTO_ABSENCE, 'key': key, 'occurred_at': start,
            'shift_label': shift_label, 'minutes': minutes, 'amount': None,
            'description': 'Перерывы на смене %s по статусам — %d %s при положенных %d: сверх положенного '
                           '%d %s.' % (shift_label, taken, _minutes_word(taken), allowed, minutes,
                                       _minutes_word(minutes)),
        }
    return wanted, examined, loaded, (date_from, date_to)


def _key_day(key):
    try:
        return datetime.strptime(str(key).split(':', 1)[1][:10], '%Y-%m-%d').date()
    except (IndexError, ValueError):
        return None


def _isolated(cursor, outbox, totals, action):
    """Одна запись — своя точка сохранения: сбой на одном человеке не откатывает
    остальных, а его уведомления не уходят (копятся отдельно до успеха)."""
    local = notify.Outbox()
    cursor.execute('SAVEPOINT discipline_auto_item')
    try:
        changed = action(local)
    except Exception:  # noqa: BLE001
        cursor.execute('ROLLBACK TO SAVEPOINT discipline_auto_item')
        totals['failed'] += 1
        logging.exception('Дисциплина: автоматическая запись не сохранилась')
        return False
    cursor.execute('RELEASE SAVEPOINT discipline_auto_item')
    if outbox is not None:
        outbox.messages.extend(local.messages)
    return changed


def _reconcile(cursor, *, type_row, profiles, wanted, existing, in_scope, now, today, base_url, outbox, totals):
    by_key = {}
    for row in existing:
        by_key.setdefault((int(row['operator_id']), row['auto_key']), []).append(row)
    for pair, item in sorted(wanted.items(), key=lambda kv: (kv[1]['occurred_at'], kv[0])):
        rows = by_key.get(pair, [])
        live = next((row for row in rows if row['cancelled_at'] is None), None)
        if live:
            if _isolated(cursor, outbox, totals,
                         lambda _local, live=live, item=item: service.update_auto_record(cursor, live, item, now=now)):
                totals['updated'] += 1
            continue
        # Отменил человек — его решение: заново не заводим.
        if any(row['cancelled_at'] is not None and row['cancelled_by'] is not None for row in rows):
            continue
        profile = profiles.get(pair[0])
        if not profile or profile.get('department_id') is None:
            continue
        if _isolated(cursor, outbox, totals, lambda local, item=item, profile=profile: bool(
                service.create_auto_record(cursor, item, type_row, profile, now=now, today=today,
                                           base_url=base_url, outbox=local))):
            totals['created'] += 1
    for pair, rows in sorted(by_key.items()):
        if pair in wanted:
            continue
        reason = in_scope(pair)
        if not reason:
            continue
        for row in rows:
            if row['cancelled_at'] is None and _isolated(
                    cursor, outbox, totals, lambda local, row=row, reason=reason: service.cancel_auto_record(
                        cursor, row, reason, now=now, base_url=base_url, outbox=local) or True):
                totals['cancelled'] += 1


def run(cursor, *, now, today, break_keys_for, base_url=None, outbox=None, fine_rate=DEFAULT_FINE_RATE):
    """Сверка записей системы по всем отделам с автоматической фиксацией.
    break_keys_for(cursor, [операторы]) → {оператор: ключи статусов перерыва} (те
    же, что у «Учета часов»: по модели расчёта). Возвращает счётчики."""
    totals = {'created': 0, 'updated': 0, 'cancelled': 0, 'failed': 0}
    departments = queries.auto_departments(cursor)
    if not departments:
        return totals
    since = queries.switch_since(cursor, AUTO_SWITCH)
    if since is None:
        queries.set_switch(cursor, AUTO_SWITCH, since=now)
        since = now
    for department in departments:
        department_id = department['id']
        queries.ensure_department_defaults(cursor, department_id)
        service.apply_ic389_warning_step(cursor, department_id, now=now)
        types = {}
        for row in queries.list_types(cursor, [department_id]):
            if row.get('auto_source') and row['auto_source'] not in types:
                types[row['auto_source']] = row
        operator_ids = queries.department_operator_ids(cursor, department_id)
        if not operator_ids or not types:
            continue
        profiles = queries.operator_profiles(cursor, operator_ids, today)

        late_type = types.get(catalog.AUTO_LATE)
        if late_type:
            date_from = max(today - timedelta(days=LATE_LOOKBACK_DAYS), since.date())
            wanted = late_items(cursor, operator_ids, date_from, today, fine_rate=fine_rate)
            existing = queries.auto_records(cursor, catalog.AUTO_LATE, operator_ids,
                                            datetime.combine(date_from, time(0, 0)),
                                            datetime.combine(today + timedelta(days=1), time(0, 0)))

            def late_scope(pair, date_from=date_from):
                day = _key_day(pair[1])
                return LATE_GONE_REASON if day and date_from <= day <= today else None

            _reconcile(cursor, type_row=late_type, profiles=profiles, wanted=wanted, existing=existing,
                       in_scope=late_scope, now=now, today=today,
                       base_url=base_url, outbox=outbox, totals=totals)

        absence_type = types.get(catalog.AUTO_ABSENCE)
        if absence_type:
            wanted, examined, loaded, (date_from, date_to) = absence_items(
                cursor, operator_ids, window_start=max(now - timedelta(days=ABSENCE_LOOKBACK_DAYS), since),
                settle_until=now - ABSENCE_SETTLE, break_keys_for=break_keys_for)
            existing = queries.auto_records(cursor, catalog.AUTO_ABSENCE, operator_ids,
                                            datetime.combine(date_from, time(0, 0)),
                                            datetime.combine(date_to + timedelta(days=1), time(0, 0)))

            def absence_scope(pair, examined=examined, loaded=loaded):
                if pair in examined:
                    return ABSENCE_GONE_REASON
                if pair not in loaded:
                    return SHIFT_GONE_REASON
                return None

            _reconcile(cursor, type_row=absence_type, profiles=profiles, wanted=wanted, existing=existing,
                       in_scope=absence_scope, now=now, today=today,
                       base_url=base_url, outbox=outbox, totals=totals)
    return totals
