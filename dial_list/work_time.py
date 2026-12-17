# -*- coding: utf-8 -*-
"""Время на обзвоне раздела «Удаленный КЦ» — расчёт (владелец, 17.12.2026: «рассчитать подробно время работы на удаленном
кц по обзвону подписания» и следом «сделай так что бы такой же отчет можно было выгрузить на сайте с возможностью выбора
отдела»). Книга — work_time_export.py, ручки — work_time/options и work_time/export (routes.py).

Считаем от ЗВОНКОВ, а не от статусов: телефон, оставленный без присмотра, стоит в «Исходе» сутками и перезапускается всю
ночь (ноябрь 2026: до 23:50 «Исхода» в день без единого звонка), и сумма статусов показала бы это работой.

    отработано   звонок — от «Позвонить» до конца в телефоне — и паузы рядом с ним, пока телефон в рабочем статусе
                 («Исход», «Активный»), но не больше PAUSE_MAX_SEC подряд. Граница — правило телефона удалённого КЦ
                 (service.IDLE_OFFLINE_DEFAULT_SEC, владелец 16.11.2026: 3 минуты без звонка — «Офлайн»), и она одна на
                 весь отчёт: дни до правила и после него сравнимы;
    остальное    между первым и последним звонком дня — отдельно: простой (рабочий статус без звонка дольше границы),
                 перерыв, тренинг, тех. причина, «Офлайн», «не на обзвоне» (в это время работал в Oktell — у СЗоВ две
                 программы — или телефон был закрыт).

Чьи звонки: база отдела раздела (подписание). Звонки того же человека по другим обзвонам («Активация», «Провайдер ЭДО»)
в отчёт не идут, но паузу рядом с ними забирают они, а не подписание.

Отдел человека — отдел его группы В ДЕНЬ ЗВОНКА (как «Детализация» главы «Регионов»); группы нет (СВ, админ) — отдел из
карточки. Поле «Отдел» из истории карточки для этого не годится: у вернувшегося из увольнения оно помнит прежний отдел.

Время внутри — целые секунды по Алматы от EPOCH: события телефона и Oktell лежат в базе местным временем без пояса, звонки
приводятся к нему же в запросе.
"""
import os
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timedelta

from test_numbers import keys as test_keys

from . import calls_export, service, signing

# Сколько дней за раз: квартал. Месяц — calls_export.MAX_DAYS — мал: первый же отчёт владельца был за ноябрь и декабрь.
# Двойник — WORK_TIME_MAX_DAYS в workTimeExport.js.
MAX_DAYS = 92
# Пауза рядом со звонком, которая ещё работа (см. выше).
PAUSE_MAX_SEC = service.IDLE_OFFLINE_DEFAULT_SEC
# Отказ АТС — не разговор: ждать дольше этого после нажатия нечего, даже если попытку закрыли позже.
FAILED_MAX_SEC = 120
DIAL_MIN_SEC = signing.SUCCESS_MIN_BILLSEC
NOT_REMOTE_CC = "Отчёт о времени есть только у обзвона подписания — в разделе «Удаленный КЦ»"

# События статусов старше этого чистит ночная уборка (db/core.py: STATUS_EVENTS_RETENTION_DAYS, та же переменная
# окружения): без них нет ни пауз, ни простоя, и время вышло бы заниженным — такие дни не отдаём.
RETENTION_ENV, RETENTION_DEFAULT_DAYS = "STATUS_EVENTS_RETENTION_DAYS", 120
# Статус на начало первого дня — от события до него; берём с запасом в STATUS_LOOKBACK_DAYS.
STATUS_LOOKBACK_DAYS = 2

EPOCH = datetime(2020, 1, 1)
DAY_SEC = 86400
# Звонок через полночь остаётся в дне, когда его начали: окно дня — сутки и ещё шесть часов.
WINDOW_SEC = 30 * 3600
# Операторов в одной пачке запросов: в памяти держим события только их (за два месяца у СЗоВ — сотни тысяч событий).
OPERATORS_CHUNK = 12

# Что делает телефон. OFF — «выключен», статуса нет или он незнаком: не работа.
OFF, WORKING, BREAK, TRAINING, TECH, OFFLINE = range(6)
# Ключи статусов (operator_status_events.status_key) → состояние. Рабочие — те же, что в «Учёте часов»
# (db/core.py: SCHEDULE_AUTO_WORK_STATUS_KEYS и соседи); равенство держит tests/test_dial_list_work_time.py.
WORK_KEYS = ("готов", "занят", "занята", "перезвон", "зарезервировано", "исход", "соединение", "автодозвон", "онлайн")
BREAK_KEYS = ("перерыв", "авто")
TRAINING_KEYS = ("тренинг",)
TECH_KEYS = ("тех причина",)
OFFLINE_KEYS = ("офлайн",)
# Работа в другой программе — Oktell у операторов, Chat2Desk и Syntony у чатников СЗоВ («закрытие чатов»).
OTHER_WORK_KEYS = WORK_KEYS + ("online", "holiday", "закрытие чатов")
# События-действия чатников («взятие чата») состояния не меняют.
_STATUS_ONLY_SQL = "COALESCE(event_kind, 'status') <> 'action'"

SUPERVISOR_ROLES = ("sv", "supervisor")


# ── период ──────────────────────────────────────────────────────────────────

def first_day(today=None):
    """С какого дня статусы телефона ещё лежат в базе целиком."""
    today = today or service._today()
    try:
        days = int(os.getenv(RETENTION_ENV) or RETENTION_DEFAULT_DAYS)
    except ValueError:
        days = RETENTION_DEFAULT_DAYS
    return today - timedelta(days=max(days, 30) - STATUS_LOOKBACK_DAYS - 1)


def parse_days(date_from, date_to, today=None):
    """Границы периода — как у «Детализации» (calls_export.parse_days), но до MAX_DAYS и не раньше first_day."""
    today = today or service._today()
    start, end = calls_export.parse_days(date_from, date_to, today=today, max_days=MAX_DAYS)
    floor = first_day(today)
    if start < floor:
        raise ValueError(f"Статусы телефонов за эти дни уже не хранятся — выберите период с {floor:%d.%m.%Y}")
    return start, end


# ── состояния во времени ────────────────────────────────────────────────────

def seconds(moment):
    """Местное время без пояса → секунда от EPOCH, в которой это случилось (статусы, смены)."""
    return int((moment - EPOCH).total_seconds())


def nearest_second(moment):
    """То же для границ звонка — до ближайшей секунды: отбрасывать доли у начала и конца значило бы сдвигать звонок."""
    return int(round((moment - EPOCH).total_seconds()))


def day_start(day):
    return seconds(datetime(day.year, day.month, day.day))


class Timeline:
    """Смены состояния одного источника по порядку: с секунды times[i] — codes[i]; до первой — OFF. В одну секунду
    действует последнее событие."""

    __slots__ = ("times", "codes")

    def __init__(self, changes=()):
        changes = list(changes)
        self.times = [at for at, _code in changes]
        self.codes = [code for _at, code in changes]

    def stop_at(self, moment):
        """Дальше moment состояние неизвестно («сейчас» у идущего дня) — не работа."""
        if self.times and self.times[-1] < moment:
            self.times.append(moment)
            self.codes.append(OFF)

    def runs(self, start, end):
        """Отрезки [(с, по, состояние)] подряд, ровно покрывающие [start, end)."""
        index = bisect_right(self.times, start)
        code = self.codes[index - 1] if index else OFF
        out, at = [], start
        while index < len(self.times) and self.times[index] < end:
            if self.times[index] > at:
                out.append((at, self.times[index], code))
                at = self.times[index]
            code = self.codes[index]
            index += 1
        if at < end:
            out.append((at, end, code))
        return out


def merged(intervals):
    """Отрезки без нахлёста, по порядку (две смены графика могут пересекаться)."""
    out = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def overlap(start, end, intervals):
    """Сколько секунд [start, end) попадает в непересекающиеся intervals."""
    return sum(max(0, min(end, b) - max(start, a)) for a, b in intervals)


# ── один день одного человека ───────────────────────────────────────────────

class Call:
    """Звонок обзвона: границы, по базе ли отчёта (ours), набирала ли АТС (dialed), разговор и засчитан ли дозвон."""

    __slots__ = ("start", "end", "ours", "dialed", "answered", "talk", "counted")

    def __init__(self, start, end, ours=True, dialed=True, answered=False, talk=0, counted=False):
        self.start, self.end, self.ours, self.dialed = start, max(start, end), ours, dialed
        self.answered, self.talk, self.counted = answered, talk, counted


def _after_call(runs, start, short):
    """До какой секунды пауза после звонка — работа: рабочий статус подряд, не дольше PAUSE_MAX_SEC. short — до
    следующего звонка меньше границы: тогда и «выключен» — перезапуск телефона посреди работы, а не уход."""
    limit, end = start + PAUSE_MAX_SEC, start
    for a, b, code in runs:
        if a >= limit or not (code == WORKING or (short and code == OFF)):
            break
        end = min(b, limit)
    return end


def _before_call(runs, floor):
    """С какой секунды телефон в рабочем статусе подряд до самого звонка (не раньше floor); None — не в рабочем."""
    start = None
    for a, b, code in reversed(runs):
        if code != WORKING or b <= floor:
            break
        start = max(a, floor)
    return start


SPENT = ("work", "in_calls", "talk", "idle", "break", "training", "tech", "offline", "away", "outside_shift")
COUNTS = ("calls", "answered", "dials")
_SPENT_BY_CODE = {BREAK: "break", TRAINING: "training", TECH: "tech", OFFLINE: "offline"}


def day_time(midnight, calls, phone, other, shifts):
    """Время дня по звонкам → {SPENT: секунды, COUNTS: штуки, start, end}; None — по базе отчёта не набрали ни разу.

    midnight — начало дня (секунды), calls — все звонки человека за день по порядку начала, и по чужим базам, phone —
    Timeline телефона, other — Timeline другой программы (WORKING — работает в ней), shifts — смены графика без
    нахлёста."""
    if not any(c.ours and c.dialed for c in calls):
        return None
    edge = midnight + WINDOW_SEC
    bounds = []  # звонки без нахлёста: следующий начался — прежний кончился
    for index, call in enumerate(calls):
        end = min(call.end, edge, calls[index + 1].start if index + 1 < len(calls) else edge)
        bounds.append((call.start, max(call.start, end)))
    spent = dict.fromkeys(SPENT + COUNTS, 0)
    work = []
    for call, (start, end) in zip(calls, bounds):
        if not call.ours:
            continue
        work.append((start, end))
        spent["in_calls"] += end - start if call.dialed else 0
        spent["talk"] += call.talk
        spent["calls"] += call.dialed
        spent["answered"] += call.answered
        spent["dials"] += call.counted
    day_shifts = [(a, b) for a, b in shifts if b > midnight and a < edge]
    has_shift = overlap(midnight, midnight + DAY_SEC, day_shifts) > 0

    for index in range(-1, len(calls)):
        before = calls[index] if index >= 0 else None
        after = calls[index + 1] if index + 1 < len(calls) else None
        gap_start = bounds[index][1] if before else midnight
        gap_end = bounds[index + 1][0] if after else edge
        if gap_end <= gap_start or not ((before and before.ours) or (after and after.ours)):
            continue
        runs = phone.runs(gap_start, gap_end)
        rest_start, rest_end = gap_start, gap_end
        if before:
            rest_start = _after_call(runs, gap_start, short=after is not None and gap_end - gap_start <= PAUSE_MAX_SEC)
            if before.ours:
                work.append((gap_start, rest_start))
        if after and after.ours and gap_end > rest_start:
            ready = _before_call(runs, rest_start)
            # Тот же отрезок, что уже посчитан после прошлого звонка, второй раз границу не получает.
            if ready is not None and (ready > rest_start or before is None):
                rest_end = max(ready, gap_end - PAUSE_MAX_SEC)
                work.append((rest_end, gap_end))
        if not (before and after and before.ours and after.ours):
            continue
        for a, b, code in runs:
            a, b = max(a, rest_start), min(b, rest_end)
            if a >= b:
                continue
            busy = [(x, y) for x, y, state in other.runs(a, b) if state == WORKING]
            free = (b - a) - sum(y - x for x, y in busy)
            if code == WORKING:
                # Простой — только внутри смены: вечером между двумя сменами телефон стоял, а не человек.
                idle = free
                if has_shift:
                    idle = overlap(a, b, day_shifts) - sum(overlap(x, y, day_shifts) for x, y in busy)
                spent["idle"] += idle
            elif code in _SPENT_BY_CODE:
                spent[_SPENT_BY_CODE[code]] += free

    work = [(a, b) for a, b in work if b > a] or [bounds[0]]
    spent["work"] = sum(b - a for a, b in work)
    spent["outside_shift"] = spent["work"] - sum(overlap(a, b, day_shifts) for a, b in work)
    spent["start"], spent["end"] = min(a for a, _b in work), max(b for _a, b in work)
    # «Не на обзвоне» — всё, что осталось от первого до последнего: Oktell, закрытый телефон, чужой обзвон.
    spent["away"] = (spent["end"] - spent["start"]) - sum(
        spent[key] for key in ("work", "idle", "break", "training", "tech", "offline"))
    return spent


# ── запросы ─────────────────────────────────────────────────────────────────

_PERIOD_SQL = """t.requested_at >= (%(date_from)s::date)::timestamp AT TIME ZONE 'Asia/Almaty'
          AND t.requested_at < (%(date_to)s::date + 1)::timestamp AT TIME ZONE 'Asia/Almaty'"""

# Кто и в какие дни набирал базу отдела и в каком отделе он был в этот день. День, где АТС отклонила все звонки, — не
# день обзвона. Отчёт главы по своей группе (group_ids) — только дни, когда человек состоял в ней (calls_export).
_PEOPLE_SQL = """
    WITH worked AS (
        SELECT t.operator_id, (t.requested_at AT TIME ZONE 'Asia/Almaty')::date AS day
        FROM dial_list_attempts t
        JOIN dial_list_assignments a ON a.id = t.assignment_id
        JOIN dial_list_leads l ON l.id = a.lead_id
        WHERE l.department_id = %(department_id)s AND t.state <> 'failed'
          AND """ + _PERIOD_SQL + """
          AND """ + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL + """{groups}
        GROUP BY 1, 2
    )
    SELECT w.operator_id, w.day, COALESCE(u.name, ''), LOWER(COALESCE(u.role, '')), d.id, COALESCE(d.name, '')
    FROM worked w
    JOIN users u ON u.id = w.operator_id
    LEFT JOIN LATERAL (
        SELECT g.department_id
        FROM group_operator_memberships gm
        JOIN groups g ON g.id = gm.group_id
        WHERE gm.operator_id = w.operator_id AND gm.start_date <= w.day
          AND (gm.end_date IS NULL OR gm.end_date >= w.day)
        ORDER BY gm.start_date DESC, gm.id DESC
        LIMIT 1
    ) home ON TRUE
    LEFT JOIN departments d ON d.id = COALESCE(home.department_id, u.department_id)
    ORDER BY w.operator_id, w.day
"""

# Звонки этих людей за период — по всем обзвонам (границы пауз), засчитанность и разговор — у звонков базы отчёта.
_CALLS_SQL = """
    SELECT t.operator_id, t.requested_at AT TIME ZONE 'Asia/Almaty', t.phone_ended_at AT TIME ZONE 'Asia/Almaty',
           t.finished_at AT TIME ZONE 'Asia/Almaty', t.state, t.disposition, t.billsec, t.waitsec, t.cancelled,
           t.auto_hangup, t.talk_detected, (l.department_id = %(department_id)s),
           CASE WHEN l.department_id = %(department_id)s THEN COALESCE((""" + service.DIALOG_PAID_SQL + """), FALSE)
                ELSE FALSE END
    FROM dial_list_attempts t
    JOIN dial_list_assignments a ON a.id = t.assignment_id
    JOIN dial_list_leads l ON l.id = a.lead_id
    WHERE t.operator_id = ANY(%(operators)s)
      AND """ + _PERIOD_SQL + """
      AND """ + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL + """
    ORDER BY t.operator_id, t.requested_at, t.id
"""

# Смены состояния: повторы того же состояния («занят» ↔ «перезвон» — оба работа) схлопывает база — в двадцать раз меньше
# строк. live — события самого телефона (client_event_id), остальное — выгрузки Oktell, Chat2Desk и Syntony.
_STATES_SQL = """
    SELECT operator_id, event_at, code
    FROM (
        SELECT e.*, LAG(e.code) OVER (PARTITION BY e.operator_id ORDER BY e.event_at, e.id) AS previous
        FROM (
            SELECT id, operator_id, event_at, {code} AS code
            FROM operator_status_events
            WHERE operator_id = ANY(%(operators)s)
              AND event_at >= %(status_from)s::date AND event_at < %(status_to)s::date
              AND (client_event_id IS NOT NULL) = {live}
              AND """ + _STATUS_ONLY_SQL + """
        ) e
    ) s
    WHERE previous IS DISTINCT FROM code
    ORDER BY operator_id, event_at, id
"""
_KEY_SQL = "LOWER(TRIM(status_key))"
_PHONE_CODE_SQL = (f"CASE WHEN {_KEY_SQL} = ANY(%(work)s) THEN {WORKING} WHEN {_KEY_SQL} = ANY(%(break)s) THEN {BREAK}"
                   f" WHEN {_KEY_SQL} = ANY(%(training)s) THEN {TRAINING} WHEN {_KEY_SQL} = ANY(%(tech)s) THEN {TECH}"
                   f" WHEN {_KEY_SQL} = ANY(%(offline)s) THEN {OFFLINE} ELSE {OFF} END")
_OTHER_CODE_SQL = f"CASE WHEN {_KEY_SQL} = ANY(%(other)s) THEN {WORKING} ELSE {OFF} END"
PHONE_SQL = _STATES_SQL.format(code=_PHONE_CODE_SQL, live="TRUE")
OTHER_SQL = _STATES_SQL.format(code=_OTHER_CODE_SQL, live="FALSE")

_SHIFTS_SQL = """
    SELECT operator_id, shift_date, start_time, end_time
    FROM work_shifts
    WHERE operator_id = ANY(%(operators)s) AND shift_date BETWEEN %(date_from)s::date - 1 AND %(date_to)s::date
"""


def people_sql(group_ids=None):
    return _PEOPLE_SQL.format(groups=calls_export.GROUP_FILTER_SQL if group_ids is not None else "")


class Person:
    """Человек в одном отделе: перевели посреди периода — две строки отчёта, по своим дням в каждой."""

    __slots__ = ("operator_id", "name", "role", "department_id", "department", "days")

    def __init__(self, operator_id, name, role, department_id, department):
        self.operator_id, self.name, self.role = operator_id, name, role
        self.department_id, self.department = department_id, department
        self.days = []


def fetch_people(cursor, department_id, day_from, day_to, group_ids=None):
    """Кто обзванивал базу отдела за период — [Person]; group_ids — только люди этих групп (пусто — никого)."""
    params = {"department_id": int(department_id), "date_from": day_from.isoformat(), "date_to": day_to.isoformat()}
    if group_ids is not None:
        params["group_ids"] = [int(g) for g in group_ids]
    cursor.execute(people_sql(group_ids), params)
    people = {}
    for operator_id, day, name, role, home_id, home in cursor.fetchall():
        key = (int(operator_id), home_id)
        if key not in people:
            people[key] = Person(int(operator_id), name.strip(), role, home_id, home.strip())
        people[key].days.append(day)
    return list(people.values())


def options(people):
    """Отделы и сотрудники для выбора в панели: [{id, name, operators: [{id, name}]}], по названию и по имени."""
    departments = {}
    for person in people:
        entry = departments.setdefault(person.department_id, {
            "id": person.department_id, "name": person.department or "Без отдела", "operators": []})
        entry["operators"].append({"id": person.operator_id, "name": person.name})
    for entry in departments.values():
        entry["operators"].sort(key=lambda o: (o["name"].lower(), o["id"]))
    return sorted(departments.values(), key=lambda d: (d["id"] is None, d["name"].lower()))


def chosen(people, home_department_id=None, operator_ids=None):
    """Отбор панели: отдел и сотрудники (пусто — все)."""
    wanted = {int(x) for x in (operator_ids or [])}
    return [p for p in people
            if (home_department_id is None or p.department_id == int(home_department_id))
            and (not wanted or p.operator_id in wanted)]


def _call(row):
    (_operator, requested_at, phone_ended_at, finished_at, state, disposition, billsec, waitsec, cancelled, auto_hangup,
     talk_detected, ours, paid) = row
    result = service.attempt_outcome(state or "", disposition or "", billsec, auto_hangup or "", talk_detected,
                                     cancelled=bool(cancelled))
    start = nearest_second(requested_at)
    if phone_ended_at is not None:
        end = nearest_second(phone_ended_at)
    elif state == "failed":
        end = min(nearest_second(finished_at) if finished_at else start, start + FAILED_MAX_SEC)
    else:
        # Телефон конца не прислал: по АТС — сколько ждали и говорили, но не позже, чем попытку закрыли.
        end = start + int(billsec or 0) + int(waitsec or 0)
        end = min(end, nearest_second(finished_at)) if finished_at else end
    answered = result == "answered"
    talk = int(billsec or 0) if answered else 0
    return Call(start, end, ours=bool(ours), dialed=state != "failed", answered=bool(ours) and answered,
                talk=talk if ours else 0, counted=bool(paid) and calls_export.counted_dial(result, talk))


def fetch_operators(cursor, department_id, operator_ids, day_from, day_to, now=None):
    """Сырьё дней: {оператор: (звонки по дням, телефон, другая программа, смены)}. now — местное «сейчас»: дальше него
    статус телефона не тянем."""
    operators = sorted({int(x) for x in operator_ids})
    params = {
        "department_id": int(department_id), "operators": operators,
        "date_from": day_from.isoformat(), "date_to": day_to.isoformat(),
        "status_from": (day_from - timedelta(days=STATUS_LOOKBACK_DAYS)).isoformat(),
        "status_to": (day_to + timedelta(days=2)).isoformat(),
        "work": list(WORK_KEYS), "break": list(BREAK_KEYS), "training": list(TRAINING_KEYS), "tech": list(TECH_KEYS),
        "offline": list(OFFLINE_KEYS), "other": list(OTHER_WORK_KEYS),
    }
    calls = {op: defaultdict(list) for op in operators}
    cursor.execute(_CALLS_SQL, params)
    for row in cursor:
        calls[row[0]][row[1].date()].append(_call(row))
    states = []
    for sql in (PHONE_SQL, OTHER_SQL):
        changes = defaultdict(list)
        cursor.execute(sql, params)
        for operator_id, event_at, code in cursor:
            changes[operator_id].append((seconds(event_at), int(code)))
        states.append(changes)
    shifts = defaultdict(list)
    cursor.execute(_SHIFTS_SQL, params)
    for operator_id, day, start_time, end_time in cursor:
        start, end = datetime.combine(day, start_time), datetime.combine(day, end_time)
        shifts[operator_id].append((seconds(start), seconds(end if end > start else end + timedelta(days=1))))
    out = {}
    for op in operators:
        phone, other = (Timeline(changes.get(op, ())) for changes in states)
        if now is not None:
            phone.stop_at(seconds(now))
            other.stop_at(seconds(now))
        out[op] = (calls[op], phone, other, merged(shifts.get(op, ())))
    return out


def person_days(person, raw):
    """Строки «Детализации» одного человека: день, смены словами и время дня (day_time)."""
    calls, phone, other, shifts = raw
    for day in sorted(person.days):
        midnight = day_start(day)
        spent = day_time(midnight, calls.get(day, ()), phone, other, shifts)
        if spent is None:
            continue
        starts = [(a, b) for a, b in shifts if midnight <= a < midnight + DAY_SEC]
        yield {"person": person, "day": day, "shifts": [(a - midnight, b - midnight) for a, b in starts],
               **spent, "start": spent["start"] - midnight, "end": spent["end"] - midnight}


def local_now():
    """Сейчас по Алматы, без пояса."""
    return datetime.now(service.PERIOD_TZ).replace(tzinfo=None)
