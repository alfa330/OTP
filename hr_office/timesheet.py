# -*- coding: utf-8 -*-
"""Табель учёта рабочего времени для HR (ТЗ «iCore 4», п. 6–10).

Ячейка дня — по ТЗ п. 8: «Работает» → плановые часы дня, выходной/праздник → «В»,
периоды графика → «О» (отпуск), «А» (без содержания / приостановление), «Б»
(больничный). Б/С, поставленный не отделом кадров, ждёт бумажного оригинала заявления
(порядок HR, 03.12.2026): пока кадровик не отметит «Оригинал получен», день пустой и
помечен — ни «А», ни часов, — а закрыть месяц с такими днями нельзя. План считается здесь, а не берётся из кэша «Отметок» (разбор
10.11.2026: в кэше нет будущих дней и планового обеда):

  1. смены «Графиков работы» iCore — у кого они есть в месяце;
  2. график 2/2 — плановые дни из «Отметок» (Workpace/Clockster);
  3. иначе — календарь 5/2 (или 6/1) с праздниками РК.

Из «Отметок» берётся факт: минуты опоздания (под ячейкой, со знаком минус, как в
образце HR) и переработка (в комментарий). Окно дня показывает отметки дня — приход и
уход против плана, опоздание, переработку; в конце строки экрана — сколько было
опозданий и переработок за месяц и их минуты (владелец, 15.12.2026). Прошедшие дни — из кэша «Отметок»;
сегодняшний на экране и в выгрузке — как в самих «Отметках», на момент открытия
(решение владельца 14.12.2026), закрытие месяца — по вчерашний день. Ручная правка
HR главнее расчёта; закрытый месяц отдаётся из снимка и не пересчитывается.
"""

import json
import logging
import re
from collections import defaultdict
from datetime import date, datetime, timedelta


from . import defaults, queries, rules

logger = logging.getLogger(__name__)

# Сегодняшние отметки сервер помнит столько секунд: табель перечитывается целиком после
# каждой правки ячейки, и без памяти каждая правка ждала бы Workpace и Clockster (~5 с).
LIVE_TODAY_MEMO_SECONDS = 120
# Статус строки «Отметок» «Не отметился» (group_late.attendance.STATUS_ABSENT): смена по
# плану началась и прошёл порог GROUP_LATE_MISSING_IN_MINUTES, а прихода нет. Раньше этого
# сегодняшний день янтарной точкой не помечается — вечерняя смена утром ещё не опоздала.
ABSENT_STATUS = 'absent'


class TimesheetError(Exception):
    def __init__(self, message, status=400, code='HR_TIMESHEET_ERROR'):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def kz_holidays():
    try:
        from front_office_timesheet.data import kz_holidays as _holidays
        return _holidays()
    except Exception:  # noqa: BLE001
        logger.exception('Табель: справочник праздников недоступен')
        return set()


def _lunch_hours(span_hours):
    try:
        from group_late.helpers import lunch_seconds
        return lunch_seconds(span_hours * 3600) / 3600.0
    except Exception:  # noqa: BLE001
        return 1.0 if span_hours >= 5 else 0.0


def _round_hours(value):
    """До получаса: 7.98 → 8, 7.5 → 7.5."""
    return round(value * 2) / 2


def _hours_text(value):
    value = _round_hours(value)
    return str(int(value)) if float(value).is_integer() else str(value).replace('.', ',')


def _span_hours(start_time, end_time):
    start = datetime.combine(date.today(), start_time)
    end = datetime.combine(date.today(), end_time)
    if end <= start:
        end += timedelta(days=1)
    span = (end - start).total_seconds() / 3600.0
    return max(0.0, span - _lunch_hours(span))


def _parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None


def _local_tz():
    try:
        from group_late import config
        return config.TZ
    except Exception:  # noqa: BLE001
        from zoneinfo import ZoneInfo
        return ZoneInfo('Asia/Almaty')


def _moment(value):
    """Время строки «Отметок» в поясе компании: в кэше оно с поясом (+05:00), но срез строки
    показал бы UTC, будь там «Z»."""
    moment = _parse_dt(value)
    if moment is None:
        return None
    zone = _local_tz()
    return moment.astimezone(zone) if moment.tzinfo else moment.replace(tzinfo=zone)


def _clock(rows, key, pick):
    """«ЧЧ:ММ» самого раннего (pick=min) или позднего (max) значения поля среди строк дня: у дня из
    двух строк приход — первый, уход — последний."""
    moments = [moment for moment in (_moment(row.get(key)) for row in rows) if moment]
    return pick(moments).strftime('%H:%M') if moments else None


# ── Состав ──────────────────────────────────────────────────────────────────

def roster(people, project, start, end, user_ids=None):
    """Люди табеля: проект (поле человека, иначе по отделу), принят не позже конца
    месяца, уволен не раньше начала. Уволенный без даты увольнения не попадает."""
    wanted = set(int(value) for value in user_ids or ()) or None
    out = []
    for person in people:
        if wanted is not None and person['user_id'] not in wanted:
            continue
        if wanted is None and person['project_value'] != project:
            continue
        hired = person.get('hire_date')
        if hired and hired > end:
            continue
        dismissed = person.get('dismissal_from')
        fired = person.get('status') in ('fired', 'dismissal')
        if fired and (not dismissed or dismissed < start):
            continue
        if dismissed and dismissed < start:
            continue
        out.append(person)
    return out


# ── Факт из «Отметок» ───────────────────────────────────────────────────────

def match_rows_to_people(db, roster_ids, everyone, rows, cards, links):
    """{(user_id, день): [строки «Отметок»]} — правило сшивки то же, что у «Отметок» и
    табеля фронт-офисов: ручная привязка, затем ФИО (полное, «Фамилия Имя», опечатка).

    Кандидаты — ВСЯ компания, а не только люди проекта (разбор 10.11.2026): иначе тёзке из
    другого отдела не с кем столкнуться, ключ ФИО не гасится, и чужие опоздания достаются
    нашему человеку. Владельцы карточек берутся только из состава табеля."""
    from front_office_timesheet.data import match_cards
    candidates = [{'user_id': person['user_id'], 'name': person['name'],
                   'active': person.get('status') not in ('fired', 'dismissal')} for person in everyone]
    owners = match_cards(candidates, cards, rows, links, name_keys=db._glb_name_keys,
                         resolve=db._glb_resolve_entry, index_put=db._glb_index_put)
    owners = {ext: user_id for ext, user_id in owners.items() if user_id in roster_ids}
    by_person = defaultdict(list)
    for row in rows:
        owner = owners.get(str(row.get('employee_id') or ''))
        if owner is None:
            continue
        day = rules.parse_day(row.get('date'))
        if day:
            by_person[(owner, day)].append(row)
    return by_person, set(owners.values())


def day_fact(rows):
    """Строки одного человека за день → опоздание, переработка, есть ли отметки, план."""
    if not rows:
        return None
    late = max(int(row.get('late_minutes') or 0) for row in rows)
    over = max(int(row.get('overwork_minutes') or 0) for row in rows)
    present = any(row.get('fact_in') or row.get('fact_out') for row in rows)
    absent = any(row.get('status') == ABSENT_STATUS for row in rows)
    planned = [row for row in rows if row.get('plan_in') and row.get('plan_out')]
    plan_hours = None
    if planned:
        row = planned[0]
        if row.get('plan_mode') == 'hours' and row.get('hours_norm'):
            plan_hours = float(row['hours_norm'])
        else:
            start, end = _parse_dt(row.get('plan_in')), _parse_dt(row.get('plan_out'))
            if start and end and end > start:
                span = (end - start).total_seconds() / 3600.0
                plan_hours = max(0.0, span - _lunch_hours(span))
    elif any(row.get('plan_mode') == 'hours' and row.get('hours_norm') for row in rows):
        plan_hours = float(next(row['hours_norm'] for row in rows if row.get('hours_norm')))
    norm = next((float(row['hours_norm']) for row in rows
                 if row.get('plan_mode') == 'hours' and row.get('hours_norm')), None)
    return {'late': late, 'over': over, 'present': present, 'absent': absent, 'planned': plan_hours is not None,
            'plan_hours': plan_hours,
            # Для окна дня: смена по плану, приход и уход (у почасовика вместо смены — норма часов).
            'plan_in': _clock(rows, 'plan_in', min), 'plan_out': _clock(rows, 'plan_out', max),
            'in': _clock(rows, 'fact_in', min), 'out': _clock(rows, 'fact_out', max), 'norm': norm}


# Что из факта дня уходит в ячейку для окна дня. Пустое не пишется: ячеек в месяце сотни, а снимок
# закрытого табеля хранится целиком.
DAY_FACT_KEYS = ('plan_in', 'plan_out', 'in', 'out', 'norm', 'late', 'over')


def cell_fact(fact):
    """Отметки дня для окна ячейки — как их записали «Отметки», без правок HR (правку окно
    показывает отдельно): план, приход и уход, опоздание и переработка."""
    details = {key: fact[key] for key in DAY_FACT_KEYS if fact.get(key)}
    return details or None


# ── План ────────────────────────────────────────────────────────────────────

def person_plan(person, days, holidays, shift_rows, day_offs, facts, fact_until, periods=()):
    """{день: часы} — плановые рабочие дни человека в месяце и источник плана.

    Сверка с образцом HR за октябрь 2026: у неполного дня (4–5 ч), у личных выходных
    посреди недели и у почасовика («Специалист СБ», по 2 ч в разные дни) календарь
    5/2 по 8 ч расходился с табелем HR. Поэтому прошедшие дни человека, у которого в
    «Отметках» есть плановые смены, берутся из них; календарь — для будущих дней."""
    pattern = rules.clean_schedule(person.get('schedule_pattern'))
    day_hours = rules.number_or_none(person.get('day_hours'))
    if shift_rows:
        plan = {}
        for shift_date, start_time, end_time in shift_rows:
            hours = day_hours if day_hours else _span_hours(start_time, end_time)
            plan[shift_date] = max(plan.get(shift_date, 0.0), hours)
        for day in day_offs:
            plan.pop(day, None)
        return plan, 'icore', pattern or ''
    tracked = any(fact['planned'] for fact in facts.values())
    hired = person.get('hire_date')
    dismissals = dismissal_starts(person, periods)

    def excused(day):
        # Отпуск и до приема/после увольнения смен в «Отметках» нет, а «план дней»
        # у HR — норма месяца (образец: принятая 12.10 — план 21). Такие дни — по календарю.
        return _period_on(periods, day) in rules.EXCUSED_PERIODS or not_employed(day, hired, dismissals)

    plan = {}
    from_otmetki = set()
    if tracked:
        for day in days:
            if day > fact_until or excused(day):
                continue
            from_otmetki.add(day)
            fact = facts.get(day)
            if fact and fact['planned']:
                plan[day] = day_hours or fact['plan_hours'] or rules.default_day_hours(pattern)
    calendar_pattern = pattern or '5/2'
    hours = day_hours or rules.default_day_hours(calendar_pattern)
    for day in days:
        if day in from_otmetki:
            continue
        if rules.calendar_workday(day, calendar_pattern, holidays):
            plan[day] = hours
    return plan, ('otmetki' if tracked else 'calendar'), (pattern or ('' if tracked else '5/2'))


def dismissal_starts(person, periods):
    """Начала увольнений, которые табель учитывает. Закрытый период (человека вернули) —
    всегда; открытый — только у уволенного: у работающего он остался по ошибке (на проде у
    действующего СВ с весны висит открытое «Увольнение»), и пустой табель был бы неправдой."""
    fired = person.get('status') in ('fired', 'dismissal')
    return [(start, end) for code, start, end, *_ in periods or ()
            if code == 'dismissal' and (end is not None or fired)]


def not_employed(day, hired, dismissals):
    """День вне работы: до приема или ПОСЛЕ даты увольнения. Сама дата увольнения — последний
    рабочий день (так в проекте: смена за этот день законна)."""
    if hired and day < hired:
        return True
    return any(start < day and (end is None or day <= end) for start, end in dismissals)


def _period_at(periods, day):
    """Период графика на день (позже начавшийся главнее) — кортеж целиком или None."""
    found = None
    for period in periods or ():
        start, end = period[1], period[2]
        if start <= day and (end is None or end >= day):
            if found is None or start >= found[1]:
                found = period
    return found


def _period_on(periods, day):
    found = _period_at(periods, day)
    return found[0] if found else None


def original_info(period, employment_type, names=None, requests=None):
    """Сведения об оригинале заявления для окна ячейки: что за период, кто поставил, по какой
    заявке, получен ли оригинал и кем."""
    code, start, end, original = period[0], period[1], period[2], period[3]
    names = names or {}
    received_at = original.get('received_at')
    created_at = original.get('created_at')
    return {
        'id': original['period_id'],
        'wait': code == rules.ORIGINAL_WAIT,
        'label': rules.status_label('bs', employment_type),
        'start': start.isoformat(),
        'end': end.isoformat() if end else None,
        'by': names.get(original.get('created_by')) or '',
        'at': created_at.isoformat() if hasattr(created_at, 'isoformat') else created_at,
        'request_id': (requests or {}).get(original['period_id']),
        'received_by': (names.get(original.get('received_by')) or '') if received_at else '',
        'received_at': received_at.isoformat() if hasattr(received_at, 'isoformat') else received_at,
    }


def build_person_row(person, days, *, holidays, until, fact_until, plan, plan_source, pattern, periods, facts,
                     edits, note, editor_names=None, original_names=None, original_requests=None, live_day=None):
    hired = person.get('hire_date')
    dismissals = dismissal_starts(person, periods)
    kind = rules.clean_employment_type(person.get('contract_employment_type') or person.get('employment_type'))
    originals = {}
    cells = []
    # Переработка каждого дня — как она идёт в итог: по «Отметкам» или «+N» HR под ячейкой.
    day_over = []
    for day in days:
        cell = {'v': '', 'm': None, 'cv': '', 'cm': None, 'edited': False, 'no_marks': False}
        over = 0
        employed = not not_employed(day, hired, dismissals)
        if not employed:
            # Выгрузка пишет поверх таких дней «Прием дд/мм/гггг» / «Увольнение …» — как табель HR.
            cell['out'] = 'hire' if hired and day < hired else 'dismissal'
        if employed and day <= until:
            found = _period_at(periods, day)
            period = found[0] if found else None
            fact = facts.get(day)
            if period == 'dismissal':
                period = None   # день увольнения — последний рабочий
            if found and len(found) > 3 and found[3]:
                info = originals.get(found[3]['period_id'])
                if info is None:
                    info = original_info(found, kind, original_names, original_requests)
                    originals[info['id']] = info
                cell['original'] = {'id': info['id'], 'wait': info['wait']}
            if period == rules.ORIGINAL_WAIT:
                # Оригинала заявления ещё нет: ни «А», ни часов — кадровик решит, получив бумагу.
                cell['cv'] = ''
            elif period in rules.PERIOD_CODES:
                cell['cv'] = rules.PERIOD_CODES[period]
            elif day in plan:
                cell['cv'] = _hours_text(plan[day])
                if fact and day <= fact_until:
                    if fact['late'] > 0:
                        cell['cm'] = -int(fact['late'])
                    # Сегодня день ещё идёт: «нет отметок» — только когда «Отметки» уже
                    # считают человека не отметившимся (смена началась, порог прошёл).
                    if not fact['present'] and (day != live_day or fact.get('absent')):
                        cell['no_marks'] = True
                elif day <= fact_until and day != live_day and person.get('has_card'):
                    cell['no_marks'] = True
            else:
                cell['cv'] = rules.CODE_DAY_OFF
            if fact and day <= fact_until:
                details = cell_fact(fact)
                if details:
                    cell['fact'] = details
                if fact['over'] > 0 and period not in rules.EXCUSED_PERIODS:
                    over = int(fact['over'])
        edit = edits.get(day)
        cell['v'] = cell['cv']
        cell['m'] = cell['cm']
        if edit and (edit.get('value') is not None or edit.get('minutes') is not None):
            # Кто и когда правил — видно в окне ячейки, полный след — в журнале табеля.
            cell['edited_by'] = (editor_names or {}).get(edit.get('edited_by')) or ''
            at = edit.get('edited_at')
            cell['edited_at'] = at.isoformat() if hasattr(at, 'isoformat') else at
        if edit:
            if edit.get('value') is not None:
                cell['v'] = edit['value']
                cell['edited'] = True
            if edit.get('minutes') is not None:
                minutes = edit['minutes']
                cell['m'] = int(minutes) if str(minutes).lstrip('+-').isdigit() else minutes
                cell['edited'] = True
                if isinstance(cell['m'], int) and cell['m'] > 0:
                    # «+40» под ячейкой — переработка дня по HR (так подсказывает поле окна), главнее расчёта.
                    over = cell['m']
        day_over.append(over)
        cells.append(cell)

    numbers = [rules.number_or_none(cell['v']) for cell in cells]
    # Опоздание дня — то, что стоит под ячейкой со знаком минус, с правками HR: пустая правка снимает
    # опоздание по уважительной причине, и в итог оно не идёт.
    late = [-cell['m'] for cell in cells if isinstance(cell['m'], int) and cell['m'] < 0]
    over_total = sum(day_over)
    plan_days = len(plan)
    plan_hours = sum(plan.values())
    auto_parts = []
    if hired and days[0] <= hired <= days[-1]:
        auto_parts.append(f'Прием {rules.date_dots(hired)}')
    for start, _end in dismissals:
        if days[0] <= start <= days[-1]:
            auto_parts.append(f'Увольнение {rules.date_dots(start)}')
    events = '; '.join(auto_parts)
    if over_total:
        auto_parts.append(f'Переработка {over_total} мин')
    return {
        'user_id': person['user_id'],
        'name': person['name'],
        'job_title': person.get('job_title_value') or '',
        'contract_label': person.get('contract_label') or '',
        'group': person.get('group_value') or '',
        'schedule': pattern,
        'plan_source': plan_source,
        'plan_days': plan_days,
        'plan_hours': _round_hours(plan_hours),
        'cells': cells,
        'totals': {
            'shifts': sum(1 for value in numbers if value is not None and value > 0),
            'hours': _round_hours(sum(value for value in numbers if value is not None)),
            'absences': sum(1 for cell in cells if cell['v'] in rules.ABSENCE_CODES),
            'minutes': sum(cell['m'] for cell in cells if isinstance(cell['m'], int)),
            # Конец строки на экране: сколько раз опоздал и переработал за месяц и сколько минут.
            'late_days': len(late),
            'late_minutes': sum(late),
            'over_days': sum(1 for minutes in day_over if minutes > 0),
            'over_minutes': over_total,
        },
        'overwork': over_total,
        'hired_on': hired.isoformat() if hired and days[0] <= hired <= days[-1] else None,
        'dismissed_on': next((start.isoformat() for start, _end in dismissals if days[0] <= start <= days[-1]), None),
        'note': note if note is not None else '',
        'note_auto': '; '.join(auto_parts),
        # Тот же комментарий без «Переработка N мин»: на экране у переработки своя колонка, а в файле
        # и печати HR она по-прежнему в комментарии.
        'note_events': events,
        'active': person.get('status') not in ('fired', 'dismissal'),
        'originals': list(originals.values()),
    }


OVERWORK_NOTE = re.compile(r'Переработка \d+ мин')


def fill_day_totals(model):
    """Снимок табеля, закрытого раньше итогов опозданий и переработок (15.12.2026): итоги считаются
    по самому снимку — опоздания по минутам под ячейками, переработка — итог месяца из снимка (по дням
    её там нет, число дней неизвестно). В базе снимок не меняется."""
    for group in model.get('groups') or ():
        for person in group.get('people') or ():
            totals = person.setdefault('totals', {})
            if 'late_days' not in totals:
                late = [-cell['m'] for cell in person.get('cells') or ()
                        if isinstance(cell.get('m'), int) and not isinstance(cell.get('m'), bool) and cell['m'] < 0]
                totals.update(late_days=len(late), late_minutes=sum(late), over_days=None,
                              over_minutes=int(person.get('overwork') or 0))
            if 'note_events' not in person:
                parts = str(person.get('note_auto') or '').split('; ')
                person['note_events'] = '; '.join(part for part in parts if part and not OVERWORK_NOTE.fullmatch(part))
    return model


def unresolved_originals(model):
    """Имена тех, у кого в табеле есть дни Б/С без оригинала заявления и без ручного значения HR:
    такой табель в бухгалтерию не уходит."""
    names = []
    for group in model.get('groups') or ():
        for person in group.get('people') or ():
            if any((cell.get('original') or {}).get('wait') and cell.get('v') in ('', None)
                   for cell in person.get('cells') or ()):
                names.append(person.get('name') or '')
    return names


def _contract_label(person, companies_by_id, company_index):
    kind = rules.clean_employment_type(person.get('contract_employment_type') or person.get('employment_type'))
    company = companies_by_id.get(person.get('contract_company_id'))
    if not company and person.get('company_name'):
        company = company_index.get(rules.company_key(person.get('company_name')))
    company_text = rules.company_display_name(company) if company else ' '.join(
        str(person.get('company_name') or '').split())
    parts = [rules.EMPLOYMENT_SHORT.get(kind, ''), company_text]
    return ' '.join(part for part in parts if part)


def read_facts(db, start, until, today, live_today=False):
    """Строки «Отметок» для табеля и по какой день показывать по ним факт.

    Прошедшие дни — из кэша «Отметок». live_today (экран и выгрузка, не закрытие) —
    ещё и сегодняшний: живьём, как в самих «Отметках», с памятью LIVE_TODAY_MEMO_SECONDS.
    Не ответили Workpace или Clockster — сегодняшний день как раньше, без отметок: иначе
    у тех, чей план берётся из «Отметок», он стал бы выходным."""
    yesterday_edge = min(until, today - timedelta(days=1))
    live_day = today if live_today and start <= today <= until else None
    fact_until = today if live_day else yesterday_edge
    result = {'rows': [], 'pending': [], 'ok': True, 'fact_until': fact_until, 'live_day': live_day,
              'live_failed': False}
    if fact_until < start:
        return result
    try:
        from group_late import attendance_cache
        payload = attendance_cache.rows_for(
            db, start, fact_until, live_memo_seconds=LIVE_TODAY_MEMO_SECONDS if live_day else None)
    except Exception:  # noqa: BLE001 — табель собирается, но закрыть его так нельзя
        logger.exception('Табель: строки «Отметок» не прочитались')
        return {**result, 'ok': False, 'fact_until': yesterday_edge, 'live_day': None}
    rows = payload.get('rows') or []
    if live_day and not payload.get('live_ok', True):
        rows = [row for row in rows if rules.parse_day(row.get('date')) != live_day]
        result.update(fact_until=yesterday_edge, live_day=None, live_failed=True)
    result.update(rows=rows, pending=list(payload.get('pending_days') or []))
    return result


def collect(db, *, month, project, until=None, user_ids=None, today=None, with_facts=True, live_today=False):
    bounds = rules.parse_month(month)
    if not bounds:
        raise TimesheetError('Месяц нужен в виде ГГГГ-ММ', code='HR_TIMESHEET_BAD_MONTH')
    start, end = bounds
    today = today or date.today()
    until = until or end
    if until < start or until > end:
        raise TimesheetError('Дата «по» должна быть внутри месяца', code='HR_TIMESHEET_BAD_UNTIL')
    if project not in rules.PROJECTS and not user_ids:
        raise TimesheetError('Выберите проект', code='HR_TIMESHEET_BAD_PROJECT')
    fact_until = min(until, today - timedelta(days=1))
    live_day = None
    days = rules.month_days(start, end)
    holidays = kz_holidays()

    with db._get_cursor() as cursor:
        everyone = queries.list_people(cursor, include_fired=True)
        people = roster(everyone, project, start, end, user_ids)
        ids = [person['user_id'] for person in people]
        companies = queries.list_companies(cursor)
        default_rules = queries.list_default_rules(cursor)
        periods = queries.status_periods(cursor, ids, start, end)
        shift_rows = queries.shifts(cursor, ids, start, end)
        day_offs = queries.days_off(cursor, ids, start, end)
        edits = queries.timesheet_edits(cursor, ids, start, end)
        notes = queries.timesheet_notes(cursor, ids, start)
        cards = queries.roster_cards(cursor)
        links = queries.manual_links(cursor)
        editor_names = queries.user_names(cursor, {edit.get('edited_by') for edit in edits.values()})
        # Б/С, которым нужен оригинал заявления: кто поставил и отметил, номер заявки — для окна ячейки.
        originals = [period[3] for rows in periods.values() for period in rows if len(period) > 3]
        original_names = queries.user_names(cursor, {value for original in originals
                                                     for value in (original['created_by'], original['received_by'])})
        original_requests = queries.leave_request_numbers(cursor, [original['period_id'] for original in originals])
    # Сбор дней «Отметок» ходит в Workpace/Clockster и бывает долгим — без открытого курсора:
    # иначе слот пула занят на всё время сборки (так же устроен табель фронт-офисов).
    rows, pending, facts_ok, live_failed = [], [], True, False
    if with_facts and ids:
        facts_read = read_facts(db, start, until, today, live_today=live_today)
        rows, pending, facts_ok = facts_read['rows'], facts_read['pending'], facts_read['ok']
        fact_until, live_day, live_failed = facts_read['fact_until'], facts_read['live_day'], facts_read['live_failed']
    roster_ids = set(ids)
    facts_by_key, with_card = (match_rows_to_people(db, roster_ids, everyone, rows, cards, links)
                               if rows else ({}, set()))

    companies_by_id = {company['id']: company for company in companies}
    company_index = queries.company_index(companies)
    shifts_by_person = defaultdict(list)
    for operator_id, shift_date, start_time, end_time in shift_rows:
        shifts_by_person[int(operator_id)].append((shift_date, start_time, end_time))
    offs_by_person = defaultdict(set)
    for operator_id, day in day_offs:
        offs_by_person[operator_id].add(day)

    groups = defaultdict(list)
    for person in people:
        user_id = person['user_id']
        person['has_card'] = user_id in with_card
        person['job_title_value'] = (person.get('contract_job_title') or person.get('job_title')
                                     or defaults.job_title_for(default_rules, person))
        person['contract_label'] = _contract_label(person, companies_by_id, company_index)
        person['group_value'] = person.get('timesheet_group') or person.get('department_name') or 'Без отдела'
        facts = {}
        for day in days:
            fact = day_fact(facts_by_key.get((user_id, day)))
            if fact:
                facts[day] = fact
        plan, source, pattern = person_plan(person, days, holidays, shifts_by_person.get(user_id),
                                            offs_by_person.get(user_id, set()), facts, fact_until,
                                            periods.get(user_id, ()))
        person_edits = {day: edit for (uid, day), edit in edits.items() if uid == user_id}
        row = build_person_row(person, days, holidays=holidays, until=until, fact_until=fact_until, plan=plan,
                               plan_source=source, pattern=pattern, periods=periods.get(user_id, ()),
                               facts=facts, edits=person_edits, note=notes.get(user_id), editor_names=editor_names,
                               original_names=original_names, original_requests=original_requests,
                               live_day=live_day)
        groups[person['group_value']].append(row)

    ordered = []
    for name in sorted(groups, key=lambda value: (value == 'Без отдела', value.casefold())):
        people_rows = sorted(groups[name], key=lambda row: row['name'].casefold())
        ordered.append({'name': name, 'people': people_rows})
    return {
        'month': month,
        'title': rules.month_title(start),
        'project': project if not user_ids else (project or ''),
        'until': until.isoformat(),
        'fact_until': fact_until.isoformat() if fact_until >= start else None,
        'days': [{'date': day.isoformat(), 'day': day.day, 'weekday': rules.WEEKDAYS_UPPER[day.weekday()],
                  'weekend': day.weekday() >= 5, 'holiday': day in holidays} for day in days],
        'groups': ordered,
        'pending_days': pending,
        'facts_ok': facts_ok,
        # Сегодняшние отметки сейчас не прочитались — день показан без них (экран говорит об этом).
        'live_failed': live_failed,
        'closed': None,
    }


def model_json(model):
    return json.dumps(model, ensure_ascii=False, default=str)


# ── Excel по образцу HR ─────────────────────────────────────────────────────

def workbook(model):
    """Табель в Excel один в один с листом « 2026» «Приложения 2 - Табель» HR — см. hr_office/sheets.py."""
    from . import sheets
    return sheets.timesheet_workbook(model)


def file_name(model):
    project = (model.get('project') or 'выбранные').replace('/', ' ')
    return f"Табель {project} {model.get('title') or ''}.xlsx".replace('  ', ' ')
