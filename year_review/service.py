"""«Итоги года»: сборка ответа — вид итогов, выборки человека, показатели коллег (с кэшем) и правила.

Вид (rules.review_kind): супервайзер — по роли; чат-менеджер — по модели группы, в которой человек дольше всего
был за год (без групп — по данным: чаты есть, звонков нет); остальные — оператор линии. Показатели коллег нужны
для «вы в топ-N%» и образа; они одни на всех и за день меняются мало, поэтому считаются раз в
POPULATION_TTL_SECONDS на процесс и вид, а не на каждого открывшего истории.

Кому показываются (владелец 14.12.2026) — audience.py; показ сезона включает админ, он же скрывает людям
(availability, load_audience). У ОП звонки — из «Касаний» (queries.load_touch_table), а не из «Учёта часов»; чаты
верификаторов ОП — из «Воронки ОП» и «Учёта часов» (queries.load_verifier_chats, владелец 18.12.2026).
"""
import logging
import threading
import time
from datetime import datetime, timedelta
from datetime import time as day_time

from . import audience, queries, rules

log = logging.getLogger(__name__)

POPULATION_TTL_SECONDS = 15 * 60
_ALMATY_OFFSET = timedelta(hours=5)
_cache = {}
_cache_lock = threading.Lock()


class YearReviewError(Exception):
    def __init__(self, message, code, status=400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


def today_almaty():
    """Сегодня по Алматы — сдвигом, как в secret_santa/queries.py: с 01.03.2024 у Казахстана одна
    зона без перевода часов, а tzdata на контейнере может не быть."""
    return (datetime.utcnow() + _ALMATY_OFFSET).date()


def reset_cache():
    with _cache_lock:
        _cache.clear()


def _quality_by_operator(quality_loader, start, end):
    """{id: {'count', 'avg'}} — оценки за период из журнала (последние версии, без тестовых номеров).
    Журнал недоступен — итоги показываются без экрана оценок, а не падают."""
    if quality_loader is None:
        return {}
    try:
        data = quality_loader(datetime.combine(start, day_time.min), datetime.combine(end, day_time.max))
    except Exception:  # noqa: BLE001
        log.exception('year_review: не удалось прочитать оценки за %s — %s', start, end)
        return {}
    result = {}
    for operator_id, item in ((data or {}).get('operators') or {}).items():
        avg = (item or {}).get('avg_score')
        if avg is None:
            continue
        result[int(operator_id)] = {'count': int(item.get('count') or 0), 'avg': float(avg)}
    return result


def team_quality(members, quality):
    """Средняя оценка команды за год: по операторам, взвешенно по числу их оценок. None — оценок нет."""
    total = 0.0
    count = 0
    for operator_id in members:
        item = quality.get(int(operator_id))
        if item and item['count'] > 0:
            total += item['avg'] * item['count']
            count += item['count']
    return {'count': count, 'avg': total / count} if count else None


def _cached(key, clock):
    with _cache_lock:
        hit = _cache.get(key)
        if hit and clock() - hit[0] < POPULATION_TTL_SECONDS:
            return hit[1]
    return None


def _remember(key, value, clock):
    with _cache_lock:
        if len(_cache) > 12:
            _cache.clear()
        _cache[key] = (clock(), value)


def _operator_population(raw, quality):
    talk, calls, hours = raw['talk'], raw['calls'], raw['hours']
    raw['pace'] = {op: rules.pace(calls.get(op), hours.get(op)) for op in talk}
    raw['avg_call'] = {op: rules.avg_call_seconds(talk.get(op), calls.get(op)) for op in talk}
    raw['quality_raw'] = quality
    raw['quality'] = {op: item['avg'] for op, item in quality.items() if item['count'] >= rules.MIN_QUALITY_EVALS}
    return raw


def _chat_population(raw):
    raw['rating'] = {op: value for op, value in raw['rating'].items()
                     if raw['rating_count'].get(op, 0) >= rules.MIN_RATINGS}
    return raw


def _sv_population(raw, quality):
    raw['quality_raw'] = quality
    raw['team_quality'] = {}
    for sv_id, members in raw['members'].items():
        value = team_quality(members, quality)
        if value and value['count'] >= rules.MIN_QUALITY_EVALS:
            raw['team_quality'][sv_id] = value['avg']
    return raw


def audience_entry(cursor, person_id, today):
    """Человек по правилу аудитории (audience.build_audience) или None — итоги ему не положены."""
    users, memberships, heads = queries.load_audience_inputs(cursor, today, audience.AUDIENCE_DEPARTMENTS, [person_id])
    people = audience.build_audience(users, memberships, heads)
    return people[0] if people else None


def _show_state(db, year):
    """(показ включён, скрытые, включённые вручную) сезона. Таблиц нет (схема не развернулась) — показ выключен, а не
    ошибка."""
    try:
        with db._get_cursor() as cursor:
            enabled, hidden = queries.load_show_state(cursor, year)
            included = queries.load_included(cursor, year)
        return enabled, hidden, included
    except Exception:  # noqa: BLE001
        log.exception('year_review: не удалось прочитать показ сезона %s', year)
        return False, set(), set()


def _manual_entries(cursor, today, user_ids):
    """Строки списка для включённых вручную (audience.manual_entry) — с причиной, почему правило их не берёт."""
    if not user_ids:
        return []
    people = queries.load_people(cursor, user_ids=user_ids, limit=len(user_ids) + 1)
    memberships, headed = queries.load_explain_inputs(cursor, today, [person['id'] for person in people])
    return [audience.manual_entry(person, memberships.get(person['id'], []),
                                  audience.explain(person, memberships.get(person['id'], []),
                                                   headed.get(person['id'], [])) or '')
            for person in people]


def availability(db, person_id, today):
    """(человек по правилу или включённый вручную, или None; причина отказа или None — показывать).

    Причины: 'season' — сезон закрыт, 'audience' — не по правилу и не включён вручную, 'disabled' — показ сезона не
    включён, 'hidden' — админ скрыл итоги этому человеку."""
    season = rules.season_year(today)
    if season is None:
        return None, 'season'
    with db._get_cursor() as cursor:
        entry = audience_entry(cursor, person_id, today)
    enabled, hidden, included = _show_state(db, season)
    if entry is None and int(person_id) in included:
        with db._get_cursor() as cursor:
            manual = _manual_entries(cursor, today, [int(person_id)])
        entry = manual[0] if manual else None
    if entry is None:
        return None, 'audience'
    if not enabled:
        return entry, 'disabled'
    if int(person_id) in hidden:
        return entry, 'hidden'
    return entry, None


def load_audience(db, today):
    """Список «Кому показываются» сезона (или года по умолчанию вне сезона): по правилу и включённые вручную."""
    year = rules.season_year(today) or rules.default_year(today)
    with db._get_cursor() as cursor:
        users, memberships, heads = queries.load_audience_inputs(cursor, today, audience.AUDIENCE_DEPARTMENTS)
    people = audience.build_audience(users, memberships, heads)
    enabled, hidden, included = _show_state(db, year)
    for person in people:
        person['hidden'] = person['id'] in hidden
        person['manual'] = False
    in_rule = {person['id'] for person in people}
    extra = sorted(included - in_rule)
    if extra:
        with db._get_cursor() as cursor:
            for person in _manual_entries(cursor, today, extra):
                person['hidden'] = person['id'] in hidden
                people.append(person)
    return {'year': year, 'enabled': enabled, 'people': people, 'counts': audience.summarize(people, hidden)}


def lookup(db, today, query, limit=20):
    """Поиск во вкладке: люди НЕ из правила по части ФИО — с причиной и отметкой «включён вручную»."""
    text = queries.normalize_name(query)
    if len(text) < 2:
        return []
    year = rules.season_year(today) or rules.default_year(today)
    with db._get_cursor() as cursor:
        found = queries.load_people(cursor, name_query=text, limit=limit * 3)
        if not found:
            return []
        ids = [person['id'] for person in found]
        users, memberships, heads = queries.load_audience_inputs(cursor, today, audience.AUDIENCE_DEPARTMENTS, ids)
        in_rule = {person['id'] for person in audience.build_audience(users, memberships, heads)}
        rest = [person for person in found if person['id'] not in in_rule]
        any_groups, headed = queries.load_explain_inputs(cursor, today, [person['id'] for person in rest])
    _enabled, _hidden, included = _show_state(db, year)
    out = []
    for person in rest[:limit]:
        groups = any_groups.get(person['id'], [])
        reason = audience.explain(person, groups, headed.get(person['id'], [])) or ''
        entry = audience.manual_entry(person, groups, reason)
        entry['department_label'] = audience.short_department(person.get('department_name')) or entry['department_label']
        entry['included'] = person['id'] in included
        entry['fired'] = str(person.get('status') or '').strip().lower() in audience.FIRED_STATUSES
        out.append(entry)
    return out


def set_person_show(db, today, person_id, show, actor_id):
    """Переключатель у человека: по правилу — скрыть/вернуть (year_review_hidden), не по правилу — включить вручную или
    убрать (year_review_included). Отвечает, что записано."""
    year = rules.season_year(today) or rules.default_year(today)
    with db._get_cursor() as cursor:
        in_rule = audience_entry(cursor, person_id, today) is not None
        if in_rule:
            queries.save_hidden(cursor, year, person_id, not show, actor_id)
            queries.save_included(cursor, year, person_id, False, actor_id)
        else:
            queries.save_included(cursor, year, person_id, show, actor_id)
            queries.save_hidden(cursor, year, person_id, False, actor_id)
    return {'year': year, 'id': int(person_id), 'show': bool(show), 'in_rule': in_rule,
            'hidden': in_rule and not show, 'included': (not in_rule) and bool(show)}


def _touches(cursor, start, end, clock):
    """«Касания» периода (queries.load_touch_table) — раз в POPULATION_TTL_SECONDS: один разрез на всех."""
    key = ('touches', start.isoformat(), end.isoformat())
    hit = _cached(key, clock)
    if hit is None:
        hit = queries.load_touch_table(cursor, start, end)
        _remember(key, hit, clock)
    return hit


def verifier_syntony_from():
    """С какого дня чаты верификаторов ОП — Syntony («Учёт часов»), а не Wazzup («Воронка ОП»): та же граница, что у
    табло ОП «Чат» и у записи чатов в «Учёт часов» (op_verifier_chats_job). None — Syntony у верификаторов не включён
    (откат на Wazzup): все сутки — Wazzup."""
    try:
        from syntony_chats import verifiers
        return verifiers.first_day() if verifiers.source_enabled() else None
    except Exception:  # noqa: BLE001
        log.exception('year_review: не удалось узнать день перехода верификаторов в Syntony')
        return None


def _verifier_chats(cursor, start, end, clock):
    """(первые сутки, с которых чаты есть в портале, {id: {дата: чатов}}) — чаты верификаторов ОП за период
    (queries.load_verifier_chats), раз в POPULATION_TTL_SECONDS: один разрез на всех, как «Касания»."""
    syntony_from = verifier_syntony_from()
    key = ('verifier_chats', start.isoformat(), end.isoformat(), syntony_from.isoformat() if syntony_from else None)
    hit = _cached(key, clock)
    if hit is None:
        hit = (queries.load_verifier_chats_start(cursor, syntony_from),
               queries.load_verifier_chats(cursor, start, end, syntony_from))
        _remember(key, hit, clock)
    return hit


def data_since(first_day, start, hire_date):
    """«С какого дня» показатель, который портал знает не за весь год: первые сутки данных, если они позже начала
    периода, а человека наняли раньше них (нанятому позже подпись не нужна — его данные все); иначе None."""
    if first_day and first_day > start and not (hire_date and hire_date >= first_day):
        return first_day
    return None


def _touch_months(per_day):
    """{«ГГГГ-ММ»: (часы разговора, звонки)} из дней «Касаний»."""
    months = {}
    for day, (calls, seconds) in per_day.items():
        key = day.strftime('%Y-%m')
        talk, total = months.get(key, (0.0, 0))
        months[key] = (talk + seconds / 3600.0, total + calls)
    return months


def _op_months(months, per_day):
    """Месяцы оператора ОП: разговор и звонки — из «Касаний», часы на линии — из «Учёта часов»."""
    touch = _touch_months(per_day)
    hours = {month: line_hours for month, _talk, _calls, line_hours in months}
    out = []
    for month in sorted(set(hours) | set(touch)):
        talk, calls = touch.get(month, (0.0, 0))
        out.append((month, talk, calls, hours.get(month, 0.0)))
    return out


def _op_days(days, per_day):
    """Дни оператора ОП: звонки — из «Касаний», часы — из daily_hours."""
    hours = {day: day_hours for day, _calls, day_hours in days}
    return [(day, per_day.get(day, (0, 0))[0], hours.get(day, 0.0)) for day in sorted(set(hours) | set(per_day))]


def _op_population(cursor, today, start, end, touch_first, touches, verifier_chats=None):
    """Коллеги оператора ОП — операторы ОП по правилу аудитории: звонки и разговор — из «Касаний», темп — по часам
    того же периода, смены — дни с часами, звонками или чатами за год. Чаты — все верификаторы года
    (queries.load_verifier_chats): «топ по чатам» — среди тех, кто отвечал в чатах ОП, а не среди звонящих."""
    verifier_chats = verifier_chats or {}
    users, memberships, heads = queries.load_audience_inputs(cursor, today, audience.AUDIENCE_DEPARTMENTS)
    people = [person for person in audience.build_audience(users, memberships, heads)
              if person['role'] == 'operator' and person['department'] == 'op']
    talk, calls = {}, {}
    for person in people:
        per_day = touches.get(queries.normalize_name(person['name']), {})
        total = sum(item[0] for item in per_day.values())
        if total:
            calls[person['id']] = total
            talk[person['id']] = int(round(sum(item[1] for item in per_day.values()) / 60))
    active = {person['id'] for person in people if person['id'] in talk or verifier_chats.get(person['id'])}
    hours = queries.load_hours_by_operator(cursor, list(talk), touch_first or start, end)
    work_days = queries.load_work_days(cursor, sorted(active), start, end)
    days = {}
    for person in people:
        if person['id'] in active:
            touched = set(touches.get(queries.normalize_name(person['name']), {}))
            chatted = set(verifier_chats.get(person['id'], {}))
            days[person['id']] = len(touched | work_days.get(person['id'], set()) | chatted)
    chats = {operator_id: sum(per_day.values()) for operator_id, per_day in verifier_chats.items() if per_day}
    return {'talk': talk, 'calls': calls, 'hours': {op: hours.get(op, 0.0) for op in talk}, 'days': days,
            'chats': chats}


def _op_team(members, intervals, touches):
    """Команда СВ ОП по «Касаниям»: (дни [(дата, часы разговора, звонки, 0)], участники с минутами и звонками).
    Звонок оператора идёт в команду, только если в тот день он был в группе, пока её вёл этот СВ."""
    by_day = {}
    out = []
    for operator_id, name, _minutes, _calls, chats, current in members:
        spans = intervals.get(int(operator_id), [])
        seconds = calls = 0
        for day, (day_calls, day_seconds) in touches.get(queries.normalize_name(name), {}).items():
            if not any(since <= day <= until for since, until in spans):
                continue
            calls += day_calls
            seconds += day_seconds
            slot = by_day.setdefault(day, [0.0, 0])
            slot[0] += day_seconds / 3600.0
            slot[1] += day_calls
        out.append((operator_id, name, int(round(seconds / 60)), calls, chats, current))
    return sorted((day, talk, calls, 0) for day, (talk, calls) in by_day.items()), out


def build_review(db, *, person_id, year, today, quality_loader=None, clock=time.monotonic, department=None):
    """Итоги человека за год (rules.compose / compose_chat / compose_sv). YearReviewError(404) — человека нет.

    department — отдел по правилу аудитории ('szov' | 'op' | None): у ОП звонки из «Касаний»."""
    start, end = rules.year_bounds(year, today)
    person_id = int(person_id)
    op_mode = department == 'op'
    touch_first, touches = None, {}
    with db._get_cursor() as cursor:
        person = queries.load_person(cursor, person_id)
        if not person:
            raise YearReviewError('Сотрудник не найден', 'YEAR_REVIEW_NOT_FOUND', 404)
        headed = queries.load_headed_departments(cursor, person_id, audience.AUDIENCE_DEPARTMENTS)
    if headed:
        return _build_head_review(db, person=person, headed=headed, year=year, start=start, end=end, today=today,
                                  quality_loader=quality_loader, clock=clock)
    with db._get_cursor() as cursor:
        model = None
        if person['role'] in rules.SV_ROLES:
            kind = 'sv'
        else:
            model = queries.load_operator_model(cursor, person_id, start, end)
            kind = rules.review_kind(person['role'], model)
        months = queries.load_months(cursor, person_id, year) if kind != 'sv' else []
        chat_days = queries.load_chat_days(cursor, person_id, start, end) if kind != 'sv' else []
        if kind == 'operator' and model is None and sum(row[1] for row in chat_days) > 0 \
                and not any(calls for _month, _talk, calls, _hours in months):
            kind = 'chat'  # без групп: чаты есть, звонков нет
        op_calls = op_mode and kind in ('operator', 'sv')
        if op_calls:
            touch_first, touches = _touches(cursor, start, end, clock)
        # Чаты верификатора (владелец 18.12.2026): у оператора ОП или у того, кто дольше всего был верификатором.
        verifier_first, verifier_chats = None, {}
        if kind == 'operator' and (op_mode or model == queries.VERIFIER_MODEL):
            verifier_first, verifier_chats = _verifier_chats(cursor, start, end, clock)
        key = (kind + ('_op' if op_calls else ''), year, end.isoformat())
        population = _cached(key, clock)
        raw = None
        data = {}
        if kind == 'operator':
            data['days'] = queries.load_days(cursor, person_id, start, end)
            if population is None:
                raw = (_op_population(cursor, today, start, end, touch_first, touches, verifier_chats) if op_calls
                       else queries.load_population(cursor, year, start, end))
        elif kind == 'chat':
            data['work_days'] = queries.load_days(cursor, person_id, start, end)
            data['messages'] = queries.load_chat_messages(cursor, person_id, person.get('name'), start, end)
            if population is None:
                raw = queries.load_chat_population(cursor, start, end)
        else:
            data['sv_kind'] = queries.load_sv_kind(cursor, person_id, start, end, rules.CHAT_GROUP_MODELS)
            if data['sv_kind'] == 'chats':
                data['team_chat'] = queries.load_team_chat_stats(cursor, person_id, start, end)
                data['team_messages'] = queries.load_team_messages(cursor, person_id, start, end)
            data['team_days'] = queries.load_team_days(cursor, person_id, start, end)
            data['members'] = queries.load_team_members(cursor, person_id, start, end)
            if op_calls and data['sv_kind'] == 'calls':
                intervals = queries.load_team_intervals(cursor, person_id, start, end)
                data['team_days'], data['members'] = _op_team(data['members'], intervals, touches)
            data['evaluations'] = queries.load_evaluations_by(cursor, person_id, start, end)
            data['feedbacks'] = queries.load_feedbacks_by(cursor, person_id, start, end)
            if population is None:
                raw = queries.load_sv_population(cursor, start, end, rules.CHAT_GROUP_MODELS)
        if op_calls and kind == 'operator':
            touch_hours = queries.load_hours_by_operator(cursor, [person_id], touch_first or start, end)
    if population is None:
        # Журнал читается своим курсором — уже после выхода из нашего.
        if kind == 'operator':
            population = _operator_population(raw, _quality_by_operator(quality_loader, start, end))
        elif kind == 'chat':
            population = _chat_population(raw)
        else:
            population = _sv_population(raw, _quality_by_operator(quality_loader, start, end))
        _remember(key, population, clock)

    # «С какого дня» звонки ОП: «Касания» есть не за весь год. Нанятому позже — не нужно: его звонки все.
    hire_date = person.get('hire_date')
    since = data_since(touch_first, start, hire_date) if op_calls else None
    if kind == 'operator':
        days = data['days']
        pace_hours = None
        if op_calls:
            per_day = touches.get(queries.normalize_name(person.get('name')), {})
            months = _op_months(months, per_day)
            days = _op_days(days, per_day)
            pace_hours = touch_hours.get(person_id, 0.0)
        own_chats = verifier_chats.get(person_id, {})
        return rules.compose(
            person=person, year=year, start=start, end=end, months=months, days=days,
            quality=population['quality_raw'].get(person_id), population=population,
            calls_since=since, pace_hours=pace_hours,
            chat_days=own_chats, chats_since=data_since(verifier_first, start, hire_date) if own_chats else None,
        )
    if kind == 'chat':
        return rules.compose_chat(
            person=person, year=year, start=start, end=end, chat_days=chat_days, work_days=data['work_days'],
            line_hours=sum(hours for _month, _talk, _calls, hours in months), population=population,
            messages_by_day=data['messages'],
        )
    member_ids = [member[0] for member in data['members']]
    return rules.compose_sv(
        person=person, year=year, start=start, end=end, team_days=data['team_days'], members=data['members'],
        evaluations=data['evaluations'], feedbacks=data['feedbacks'],
        team_quality=team_quality(member_ids, population['quality_raw']), population=population,
        sv_kind=data['sv_kind'], team_chat=data.get('team_chat'), team_messages=data.get('team_messages'),
        team_since=since if data['sv_kind'] == 'calls' else None,
    )


def _with_verifier_chats(rows, people, verifier_chats):
    """Дни и люди отдела ОП вместе с чатами верификаторов (queries.load_verifier_chats): чаты дня — к дню отдела, чаты
    человека — к его строке. Сутки чатов — те, когда человек был в группе верификаторов, а это группа ОП, — работа
    отдела. rows — [(дата, разговор, звонки, чаты, часы, смены)], people — [(id, ФИО, найм, сейчас, минуты, звонки,
    чаты)]; в счёт — только люди отдела."""
    in_department = {int(item[0]) for item in people}
    by_day = {}
    for operator_id, per_day in (verifier_chats or {}).items():
        if int(operator_id) not in in_department:
            continue
        for day, count in per_day.items():
            by_day[day] = by_day.get(day, 0) + int(count or 0)
    out_rows = [(day, talk, calls, int(chats or 0) + by_day.pop(day, 0), hours, shifts)
                for day, talk, calls, chats, hours, shifts in rows]
    out_rows += [(day, 0.0, 0, count, 0.0, 0) for day, count in sorted(by_day.items())]
    out_people = [(op_id, name, hire, current, minutes, calls,
                   int(chats or 0) + sum((verifier_chats or {}).get(op_id, {}).values()))
                  for op_id, name, hire, current, minutes, calls, chats in people]
    return out_rows, out_people


def _merge_days(target, rows):
    """Дни отдела складываются по дате: [(дата, разговор, звонки, чаты, часы, смены)]."""
    for day, talk, calls, chats, hours, shifts in rows:
        slot = target.setdefault(day, [0.0, 0, 0, 0.0, 0])
        slot[0] += float(talk or 0)
        slot[1] += int(calls or 0)
        slot[2] += int(chats or 0)
        slot[3] += float(hours or 0)
        slot[4] += int(shifts or 0)


def _build_head_review(db, *, person, headed, year, start, end, today, quality_loader, clock):
    """Итоги руководителя СЗоВ или ОП (rules.compose_head): отдел целиком за год. У ОП звонки и разговор — из «Касаний»
    за дни, когда оператор был в группах отдела (как у СВ ОП), чаты — ещё и чаты верификаторов (с 01.09.2026)."""
    codes = [item['code'] for item in headed]
    days = {}
    operators = {}
    supervisors = {}
    touch_first = None
    verifier_first = None
    with db._get_cursor() as cursor:
        for code in codes:
            rows = queries.load_department_days(cursor, [code], start, end)
            people, svs = queries.load_department_people(cursor, [code], start, end, today)
            if code == 'op':
                touch_first, touches = _touches(cursor, start, end, clock)
                intervals = queries.load_department_intervals(cursor, [code], start, end)
                members = [(op_id, name, minutes, calls, chats, current)
                           for op_id, name, _hire, current, minutes, calls, chats in people]
                touch_days, members = _op_team(members, intervals, touches)
                by_touch = {day: (talk, calls) for day, talk, calls, _chats in touch_days}
                merged = []
                for day, _talk, _calls, chats, hours, shifts in rows:
                    talk, calls = by_touch.pop(day, (0.0, 0))
                    merged.append((day, talk, calls, chats, hours, shifts))
                merged += [(day, talk, calls, 0, 0.0, 0) for day, (talk, calls) in by_touch.items()]
                rows = merged
                touched = {member[0]: member for member in members}
                people = [(op_id, name, hire, current, touched[op_id][2], touched[op_id][3], chats)
                          for op_id, name, hire, current, _minutes, _calls, chats in people]
                verifier_first, verifier_chats = _verifier_chats(cursor, start, end, clock)
                rows, people = _with_verifier_chats(rows, people, verifier_chats)
            _merge_days(days, rows)
            for item in people:
                if item[0] in operators:
                    old = operators[item[0]]
                    operators[item[0]] = (item[0], item[1], item[2], old[3] or item[3], old[4] + item[4], old[5] + item[5],
                                          old[6] + item[6])
                else:
                    operators[item[0]] = item
            for sv_id, name, current in svs:
                supervisors[sv_id] = (sv_id, name, supervisors.get(sv_id, (0, '', False))[2] or current)
        chat_stats = queries.load_department_chat_stats(cursor, codes, start, end)
        operator_ids = list(operators)
        feedbacks = queries.load_department_feedbacks(cursor, operator_ids, start, end)
        teams = queries.load_supervisor_teams(cursor, list(supervisors), start, end)
    quality_map = _quality_by_operator(quality_loader, start, end)
    department_quality = team_quality(operator_ids, quality_map)
    best_team = None
    for sv_id, members in teams.items():
        value = team_quality(members, quality_map)
        if not value or value['count'] < rules.MIN_QUALITY_EVALS * 4:
            continue
        if best_team is None or value['avg'] > best_team['avg']:
            name = supervisors.get(sv_id, (sv_id, '', False))[1]
            best_team = {'name': name, 'first_name': rules.first_name(name), 'avg': round(value['avg'], 1),
                         'count': value['count']}
    since = touch_first if codes == ['op'] and touch_first and touch_first > start else None
    chats_since = verifier_first if codes == ['op'] and verifier_first and verifier_first > start else None
    return rules.compose_head(
        person=person, year=year, start=start, end=end, departments=headed,
        days=sorted((day, *values) for day, values in days.items()), operators=list(operators.values()),
        supervisors=list(supervisors.values()), quality=department_quality, chat_stats=chat_stats, feedbacks=feedbacks,
        best_team=best_team, calls_since=since, chats_since=chats_since,
    )
