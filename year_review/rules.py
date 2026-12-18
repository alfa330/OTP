"""«Итоги года»: правила без базы — сезон, место среди коллег, серии смен и «кто вы в этом году».

Чистые функции; их сторожит tests/test_year_review.py. Тексты экранов живут на фронте
(src/components/year_review/yearReviewModel.js): сервер отдаёт числа и код образа, чтобы
формулировки правились в одном месте.
"""
import math
from collections import Counter
from datetime import date, timedelta

# Чужие итоги и настройки показа («Ивенты» → «Итоги года») — только суперадмины (владелец 15.12.2026: «к настройкам
# данного раздела доступы должны быть у суперадминов только»). Роль в базе бывает записана по-разному.
PREVIEW_ROLES = frozenset({'super_admin', 'superadmin', 'super-admin', 'super admin'})
FIRST_YEAR = 2024
# «Вы в топ-N%» — только когда сравнивать есть с кем и место почётное.
MIN_POPULATION = 10
SHOW_TOP_MAX = 50
# Образ — по самому сильному месту; «сильное» — не дальше этого процента.
STRONG_TOP = 25
# Пороги шума для показателей-отношений: темп по трём часам или средний звонок по пяти
# звонкам ничего не говорят.
MIN_HOURS_FOR_PACE = 20.0
MIN_CALLS_FOR_AVG = 50
MIN_QUALITY_EVALS = 5
MINUTES_PER_DAY = 24 * 60

# Порядок при равных местах: сначала то, о чём просил владелец, — время на связи. «Мастер переписки» — верификатор ОП
# по числу чатов (владелец 18.12.2026: у верификаторов в итогах не было их чатов).
ARCHETYPE_ORDER = ('voice', 'chat_master', 'sprinter', 'soul', 'marathon', 'quality', 'rookie', 'steady')
# Чат-менеджер: чаты, скорость ответа, оценки клиентов, смены. Супервайзер: команда, её работа, прослушка,
# разборы с операторами (ОС), качество команды (владелец 13.12.2026: «теперь для чат-менеджеров и супервайзеров»).
CHAT_ARCHETYPE_ORDER = ('chat_master', 'lightning', 'favorite', 'marathon', 'rookie', 'steady')
SV_ARCHETYPE_ORDER = ('captain', 'engine', 'listener', 'mentor', 'keeper', 'rookie', 'pillar')
SV_ROLES = frozenset({'sv', 'supervisor'})
CHAT_MODEL = 'chat_manager'
TEZ_MODEL = 'tez_op'
# Группы, где работают с чатами: чатники СЗоВ и верификаторы ОП. СВ, у которого все группы за год такие, получает
# итоги про чаты; остальные СВ — про звонки (владелец 13.12.2026).
CHAT_GROUP_MODELS = frozenset({'chat_manager', 'op_verificator'})
# Оценка клиентов в чатах — от стольких оценок за год; меньше — случайность, а не итог.
MIN_RATINGS = 20


def season_year(today):
    """Год, итоги которого открыты баннером: в декабре — текущий, в январе — прошлый; иначе None.
    То же правило — yearReviewSeason в yearReviewModel.js (тест сверяет)."""
    if today.month == 12:
        return today.year
    if today.month == 1:
        return today.year - 1
    return None


def default_year(today):
    """Год ручки без параметра: сезонный, а вне сезона — прошлый целый год."""
    return season_year(today) or (today.year - 1)


def parse_year(raw, today):
    """Год из запроса: пусто — по умолчанию; иначе целое от FIRST_YEAR до текущего. None — неверный."""
    if raw in (None, ''):
        return default_year(today)
    try:
        year = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return year if FIRST_YEAR <= year <= today.year else None


def year_bounds(year, today):
    """Период итогов: с 1 января по 31 декабря, но не дальше сегодняшнего дня."""
    return date(year, 1, 1), min(date(year, 12, 31), today)


def first_name(full_name):
    """Имя для обращения: в портале ФИО пишется «Фамилия Имя [Отчество]» — берём второе слово."""
    parts = str(full_name or '').split()
    if len(parts) >= 2:
        return parts[1]
    return parts[0] if parts else ''


def top_percent(value, population):
    """«Топ-N%»: доля коллег, у кого показатель не ниже вашего (вы — в их числе).

    None — сравнивать не с кем (меньше MIN_POPULATION коллег с ненулевым показателем)
    или нечем гордиться (свой показатель нулевой)."""
    values = [float(v) for v in population if v is not None and float(v) > 0]
    if value is None or float(value) <= 0 or len(values) < MIN_POPULATION:
        return None
    value = float(value)
    greater = sum(1 for v in values if v > value)
    return max(1, math.ceil(100.0 * (greater + 1) / len(values)))


def shown_top(percent):
    """Место показываем, только если оно в лучшей половине."""
    return percent if percent is not None and percent <= SHOW_TOP_MAX else None


def longest_streak(days):
    """Самая длинная серия календарных дней подряд, в которые человек работал."""
    best = run = 0
    prev = None
    for day in sorted(set(days)):
        run = run + 1 if prev is not None and day - prev == timedelta(days=1) else 1
        best = max(best, run)
        prev = day
    return best


def favorite_weekday(days):
    """День недели, на который чаще всего выпадали смены (0 — понедельник); при равенстве — раньший."""
    counts = Counter(day.weekday() for day in days)
    if not counts:
        return None
    return min(counts, key=lambda weekday: (-counts[weekday], weekday))


def busiest_day(day_calls):
    """День с наибольшим числом звонков: (дата, звонки); при равенстве — более ранний; без звонков — None."""
    best = None
    for day, calls in day_calls:
        calls = int(calls or 0)
        if calls <= 0:
            continue
        if best is None or calls > best[1] or (calls == best[1] and day < best[0]):
            best = (day, calls)
    return best


def pace(calls, hours):
    """Звонков в час на линии; None — часов слишком мало, чтобы темп что-то значил."""
    if not calls or not hours or float(hours) < MIN_HOURS_FOR_PACE:
        return None
    return float(calls) / float(hours)


def avg_call_seconds(talk_minutes, calls):
    """Средняя длина разговора в секундах; None — звонков слишком мало."""
    if not talk_minutes or not calls or int(calls) < MIN_CALLS_FOR_AVG:
        return None
    return float(talk_minutes) * 60.0 / float(calls)


def review_kind(role, model):
    """Чьи итоги: супервайзера (по роли), чат-менеджера (группа с моделью чатов) или оператора линии."""
    if str(role or '').strip().lower() in SV_ROLES:
        return 'sv'
    if model == CHAT_MODEL:
        return 'chat'
    return 'operator'


def top_percent_low(value, population):
    """«Топ-N%», когда меньше — лучше (время ответа): доля коллег не хуже вас."""
    values = [float(v) for v in population if v is not None and float(v) > 0]
    if value is None or float(value) <= 0 or len(values) < MIN_POPULATION:
        return None
    value = float(value)
    better = sum(1 for v in values if v < value)
    return max(1, math.ceil(100.0 * (better + 1) / len(values)))


def pick_from(tops, order, hired_this_year, fallback):
    """«Кто вы в этом году»: образ по самому сильному месту среди коллег.

    tops — {код образа: «топ-N%» или None}. Сильное место (≤ STRONG_TOP) решает сразу;
    без него новичку года — «Новая звезда»; потом — лучшее место в первой половине;
    иначе — fallback (был на линии весь год — тоже итог)."""
    ranked = sorted(
        (percent, order.index(code), code)
        for code, percent in tops.items()
        if percent is not None and code in order
    )
    if ranked and ranked[0][0] <= STRONG_TOP:
        return {'code': ranked[0][2], 'top_percent': ranked[0][0]}
    if hired_this_year:
        return {'code': 'rookie', 'top_percent': None}
    if ranked and ranked[0][0] <= SHOW_TOP_MAX:
        return {'code': ranked[0][2], 'top_percent': ranked[0][0]}
    return {'code': fallback, 'top_percent': None}


def pick_archetype(tops, hired_this_year):
    """Образ оператора линии; без места — «Надёжное плечо»."""
    return pick_from(tops, ARCHETYPE_ORDER, hired_this_year, 'steady')


def _month_keys(year):
    return ['{:04d}-{:02d}'.format(year, month) for month in range(1, 13)]


def compose(*, person, year, start, end, months, days, quality, population, calls_since=None, pace_hours=None,
            chat_days=None, chats_since=None):
    """Собирает итоги одного человека.

    person     — {'id', 'name', 'department', 'hire_date'};
    months     — [(«ГГГГ-ММ», часы разговора, звонки, часы на линии)] из work_hours;
    days       — [(дата, звонки, часы)] — рабочие дни из daily_hours;
    quality    — {'count', 'avg'} или None — оценки за год из журнала;
    population — показатели всех, у кого были звонки за год: {'talk', 'calls', 'days',
                 'pace', 'avg_call', 'quality', 'chats'} — каждый {id: значение} ('chats' — верификаторы года);
    calls_since — первый день, с которого известны звонки (ОП — «Касания» с 01.10.2026), или None — весь год;
    pace_hours  — часы на линии за тот же период, что звонки (темп ОП), или None — часы года;
    chat_days   — {дата: чатов} верификатора ОП (queries.load_verifier_chats); день с чатами — тоже смена;
    chats_since — первый день, с которого чаты известны (с 01.09.2026), или None — весь год.
    """
    person_id = int(person['id'])
    by_month = {key: {'month': key, 'calls': 0, 'talk_minutes': 0} for key in _month_keys(year)}
    talk_hours = calls = line_hours = 0.0
    for month, month_talk, month_calls, month_hours in months:
        if month not in by_month:
            continue
        month_talk = float(month_talk or 0)
        month_calls = int(month_calls or 0)
        by_month[month]['calls'] = month_calls
        by_month[month]['talk_minutes'] = int(round(month_talk * 60))
        talk_hours += month_talk
        calls += month_calls
        line_hours += float(month_hours or 0)
    talk_minutes = int(round(talk_hours * 60))
    calls = int(calls)

    chat_days = {day: int(count) for day, count in (chat_days or {}).items()
                 if start <= day <= end and int(count or 0) > 0}
    worked = [day for day, day_calls, day_hours in days if (day_calls or 0) > 0 or (day_hours or 0) > 0]
    # Верификатор отвечал в чатах, а часов в этот день могло и не быть: такой день — тоже смена.
    worked = sorted(set(worked) | set(chat_days))
    shift_days = len(worked)
    # Звонков за смену — по сменам того же периода, что звонки (у ОП — с calls_since, а не за год).
    call_days = len({day for day in worked if calls_since is None or day >= calls_since})
    peak = busiest_day((day, day_calls) for day, day_calls, _ in days)
    chats_total = sum(chat_days.values())
    chat_shift_days = len({day for day in worked if chats_since is None or day >= chats_since})
    chat_peak = busiest_day(sorted(chat_days.items()))
    # Ни одной смены раньше первых суток чатов — часы верификаторов тоже пишутся только с осени: смены — «с …», а не
    # «за год».
    shifts_since = chats_since if chats_since and chats_total and worked and worked[0] >= chats_since else None

    month_list = [by_month[key] for key in _month_keys(year)]
    best = max(month_list, key=lambda item: (item['calls'], item['talk_minutes']))
    best_month = best if (best['calls'] > 0 or best['talk_minutes'] > 0) else None

    own_pace = pace(calls, line_hours if pace_hours is None else pace_hours)
    own_avg = avg_call_seconds(talk_minutes, calls)
    has_quality = bool(quality) and int(quality.get('count') or 0) >= MIN_QUALITY_EVALS

    tops = {
        'voice': top_percent(talk_minutes, population.get('talk', {}).values()),
        'sprinter': top_percent(own_pace, population.get('pace', {}).values()),
        'soul': top_percent(own_avg, population.get('avg_call', {}).values()),
        'marathon': top_percent(shift_days, population.get('days', {}).values()),
        'quality': top_percent(quality.get('avg'), population.get('quality', {}).values()) if has_quality else None,
        'chat_master': top_percent(chats_total, population.get('chats', {}).values()),
    }
    calls_top = top_percent(calls, population.get('calls', {}).values())

    hire_date = person.get('hire_date')
    hired_this_year = bool(hire_date) and hire_date.year == year

    # Смены без звонков — тоже итоги: верификаторы ОП работают в чатах, звонков у них нет. 14.12.2026 их итоги были
    # без чатов; 18.12.2026 владелец о верификаторе: «не все данные … проверь по сообщениям» — чаты добавлены.
    has_data = talk_minutes > 0 or calls > 0 or shift_days > 0 or chats_total > 0
    since = calls_since.isoformat() if calls_since else None
    review = {
        'kind': 'operator',
        'year': year,
        'period': {'from': start.isoformat(), 'to': end.isoformat()},
        'person': {
            'id': person_id,
            'name': person.get('name') or '',
            'first_name': first_name(person.get('name')),
            'department': person.get('department') or '',
            'hire_date': hire_date.isoformat() if hire_date else None,
        },
        'has_data': has_data,
        'colleagues': len([v for v in population.get('talk', {}).values() if v]),
        'talk': {
            'minutes': talk_minutes,
            'continuous_days': round(talk_minutes / MINUTES_PER_DAY, 1),
            'top_percent': shown_top(tops['voice']),
            'avg_call_seconds': int(round(own_avg)) if own_avg is not None else None,
            'since': since,
        },
        'calls': {
            'total': calls,
            'since': since,
            'per_shift': int(round(calls / call_days)) if call_days and calls else None,
            'per_hour': round(own_pace, 1) if own_pace is not None else None,
            'top_percent': shown_top(calls_top),
            'busiest_day': {'date': peak[0].isoformat(), 'calls': int(peak[1])} if peak else None,
        },
        'chats': {
            'total': chats_total,
            'since': chats_since.isoformat() if chats_since and chats_total else None,
            'per_shift': int(round(chats_total / chat_shift_days)) if chat_shift_days and chats_total else None,
            'top_percent': shown_top(tops['chat_master']),
            'busiest_day': {'date': chat_peak[0].isoformat(), 'chats': int(chat_peak[1])} if chat_peak else None,
        },
        'shifts': {
            'days': shift_days,
            'hours': int(round(line_hours)),
            'longest_streak': longest_streak(worked),
            'favorite_weekday': favorite_weekday(worked),
            'top_percent': shown_top(tops['marathon']),
            'since': shifts_since.isoformat() if shifts_since else None,
        },
        'months': month_list,
        'best_month': best_month,
        'quality': {
            'count': int(quality['count']),
            'avg': round(float(quality['avg']), 1),
            'top_percent': shown_top(tops['quality']),
        } if has_quality else None,
        'archetype': pick_archetype(tops, hired_this_year) if has_data else None,
    }
    return review


def initials(full_name):
    """Буквы для кружка коллеги: имя и фамилия («Арманова Айгерим» → «АА»), одно слово — одна буква."""
    parts = str(full_name or '').split()
    if len(parts) >= 2:
        return (parts[1][:1] + parts[0][:1]).upper()
    return (parts[0][:1] if parts else '?').upper()


def _person_block(person):
    hire_date = person.get('hire_date')
    return {
        'id': int(person['id']),
        'name': person.get('name') or '',
        'first_name': first_name(person.get('name')),
        'department': person.get('department') or '',
        'hire_date': hire_date.isoformat() if hire_date else None,
    }


def _hired_in(person, year):
    hire_date = person.get('hire_date')
    return bool(hire_date) and hire_date.year == year


def _shifts_block(worked, line_hours, days_top):
    worked = sorted(set(worked))
    return {
        'days': len(worked),
        'hours': int(round(line_hours)),
        'longest_streak': longest_streak(worked),
        'favorite_weekday': favorite_weekday(worked),
        'top_percent': shown_top(days_top),
    }


def chat_rating(rows):
    """Средняя оценка клиентов, как в «Учёте часов»: взвешенно (сумма/количество по дням), дни без счётчика —
    сохранённой средней с весом 1. rows — [(score_sum, score_count, avg_score)]. → (средняя или None, оценок)."""
    total = 0.0
    count = 0
    for score_sum, score_count, avg_score in rows:
        if score_count and int(score_count) > 0 and score_sum is not None:
            total += float(score_sum)
            count += int(score_count)
        elif avg_score is not None:
            total += float(avg_score)
            count += 1
    return (total / count if count else None), count


def compose_chat(*, person, year, start, end, chat_days, work_days, line_hours, population, messages_by_day=None):
    """Итоги чат-менеджера.

    chat_days  — [(дата, чаты, score_sum, score_count, avg_score, время ответа, с)] из chat_manager_daily_metrics;
    work_days  — [(дата, звонки, часы)] из daily_hours — смены считаются и по ним, и по дням с чатами;
    line_hours — часы на линии за год (work_hours);
    population — {'chats', 'response', 'rating', 'days'}: {id: значение} по всем чат-менеджерам года;
    messages_by_day — {дата: сообщений в его чатах} (queries.load_chat_messages): данные есть не за весь год
    (архив Chat2Desk — с осени 2026, Syntony — с его запуска), поэтому в ответе и «с какого дня».
    Время ответа за год — среднее дневных средних (так его считает «Учёт часов»)."""
    by_month = {key: {'month': key, 'chats': 0} for key in _month_keys(year)}
    chats = 0
    responses = []
    for day, day_chats, _score_sum, _score_count, _avg, response in chat_days:
        day_chats = int(day_chats or 0)
        chats += day_chats
        key = day.strftime('%Y-%m')
        if key in by_month:
            by_month[key]['chats'] += day_chats
        if response is not None:
            responses.append(float(response))
    rating, rating_count = chat_rating((row[2], row[3], row[4]) for row in chat_days)
    response = sum(responses) / len(responses) if responses else None
    worked = [day for day, day_chats, *_ in chat_days if (day_chats or 0) > 0]
    worked += [day for day, day_calls, day_hours in work_days if (day_calls or 0) > 0 or (day_hours or 0) > 0]
    shift_days = len(set(worked))
    peak = busiest_day((day, day_chats) for day, day_chats, *_ in chat_days)
    month_list = [by_month[key] for key in _month_keys(year)]
    best = max(month_list, key=lambda item: item['chats'])
    has_rating = rating is not None and rating_count >= MIN_RATINGS
    tops = {
        'chat_master': top_percent(chats, population.get('chats', {}).values()),
        'lightning': top_percent_low(response, population.get('response', {}).values()),
        'favorite': top_percent(rating, population.get('rating', {}).values()) if has_rating else None,
        'marathon': top_percent(shift_days, population.get('days', {}).values()),
    }
    has_data = chats > 0
    messages = None
    message_days = {day: count for day, count in (messages_by_day or {}).items() if count}
    if message_days:
        since = min(message_days)
        total = sum(message_days.values())
        covered_chats = sum(int(row[1] or 0) for row in chat_days if row[0] >= since)
        messages = {
            'total': int(total),
            'since': since.isoformat(),
            'per_chat': int(round(total / covered_chats)) if covered_chats else None,
            'busiest_day': max(message_days.items(), key=lambda item: (item[1], -item[0].toordinal()))[0].isoformat(),
        }
    return {
        'kind': 'chat',
        'year': year,
        'period': {'from': start.isoformat(), 'to': end.isoformat()},
        'person': _person_block(person),
        'has_data': has_data,
        'colleagues': len([v for v in population.get('chats', {}).values() if v]),
        'chats': {
            'total': chats,
            'per_shift': int(round(chats / shift_days)) if shift_days and chats else None,
            'top_percent': shown_top(tops['chat_master']),
            'busiest_day': {'date': peak[0].isoformat(), 'chats': int(peak[1])} if peak else None,
        },
        'response': {
            'avg_seconds': int(round(response)) if response is not None else None,
            'top_percent': shown_top(tops['lightning']),
        } if response is not None else None,
        'messages': messages,
        'rating': {
            'avg': round(rating, 2),
            'count': rating_count,
            'scale': 5 if rating <= 5 else 100,
            'top_percent': shown_top(tops['favorite']),
        } if has_rating else None,
        'shifts': _shifts_block(worked, line_hours, tops['marathon']),
        'months': month_list,
        'best_month': best if best['chats'] > 0 else None,
        'archetype': pick_from(tops, CHAT_ARCHETYPE_ORDER, _hired_in(person, year), 'steady') if has_data else None,
    }


def sv_population_values(population, metric, sv_kind):
    """Значения коллег-СВ для места: обращения команды — только среди СВ того же вида (звонки со звонками,
    чаты с чатами), оценки — у каждого СВ своего вида (оценка есть оценка), остальное — по всем."""
    kinds = population.get('kinds', {})
    if metric == 'contacts':
        source = population.get('contacts_chats' if sv_kind == 'chats' else 'contacts_calls', {})
        return [value for sv, value in source.items() if kinds.get(sv, 'calls') == sv_kind]
    if metric == 'evaluations':
        calls, chats = population.get('evaluations_calls', {}), population.get('evaluations_chats', {})
        return [(chats if kinds.get(sv, 'calls') == 'chats' else calls).get(sv, 0) for sv in set(calls) | set(chats)]
    return list(population.get(metric, {}).values())


def compose_sv(*, person, year, start, end, team_days, members, evaluations, feedbacks, team_quality, population,
               sv_kind='calls', team_chat=None, team_messages=None, team_since=None):
    """Итоги супервайзера.

    sv_kind      — 'chats': все его группы за год — чатники и верификаторы (модели CHAT_GROUP_MODELS), итоги
                   только про чаты; 'calls' — остальные СВ, итоги про звонки, чатов нет (владелец 13.12.2026);
    team_days    — [(дата, часы разговора, звонки, чаты)] его команды: операторы, которые в этот день были в
                   группе, где он в этот день был СВ;
    members      — [(id, ФИО, минуты, звонки, чаты, в команде сейчас)] — все, кто был в его группах за год;
    evaluations  — queries.load_evaluations_by: звонки и чаты отдельно, время прослушки, сообщения оценённых чатов;
    feedbacks    — {'count', 'minutes'} — разборы с операторами (ОС);
    team_quality — {'count', 'avg'} или None — оценки его команды в журнале за год;
    team_chat    — {'rating', 'rating_count', 'response'} чатов команды (только для 'chats');
    team_messages — {дата: сообщений} в чатах команды (только для 'chats');
    population   — queries.load_sv_population: показатели всех СВ и вид каждого;
    team_since   — первый день звонков команды ОП («Касания» с 01.10.2026) или None — весь год."""
    chats_mode = sv_kind == 'chats'
    by_month = {key: {'month': key, 'calls': 0, 'talk_minutes': 0, 'chats': 0} for key in _month_keys(year)}
    talk_hours = 0.0
    calls = chats = 0
    for day, day_talk, day_calls, day_chats in team_days:
        key = day.strftime('%Y-%m')
        talk_hours += float(day_talk or 0)
        calls += int(day_calls or 0)
        chats += int(day_chats or 0)
        if key in by_month:
            by_month[key]['calls'] += int(day_calls or 0)
            by_month[key]['chats'] += int(day_chats or 0)
            by_month[key]['talk_minutes'] += int(round(float(day_talk or 0) * 60))
    minutes = int(round(talk_hours * 60))
    size = len({int(member[0]) for member in members})
    current = len({int(member[0]) for member in members if member[5]})
    month_list = [
        {'month': item['month'], 'chats': item['chats']} if chats_mode
        else {'month': item['month'], 'calls': item['calls'], 'talk_minutes': item['talk_minutes']}
        for item in (by_month[key] for key in _month_keys(year))
    ]
    value_of = (lambda item: item['chats']) if chats_mode else (lambda item: (item['calls'], item['talk_minutes']))
    best = max(month_list, key=value_of)
    best_month = best if (best['chats'] if chats_mode else best['calls']) > 0 else None

    star = None
    if chats_mode:
        ranked = sorted((m for m in members if (m[4] or 0) > 0), key=lambda m: (-(m[4] or 0), str(m[1])))
        if ranked:
            star = {'name': ranked[0][1] or '', 'first_name': first_name(ranked[0][1]), 'metric': 'chats', 'value': int(ranked[0][4])}
    else:
        ranked = sorted((m for m in members if (m[2] or 0) > 0 or (m[3] or 0) > 0),
                        key=lambda m: (-(m[2] or 0), -(m[3] or 0), str(m[1])))
        if ranked:
            top = ranked[0]
            metric, value = ('minutes', int(top[2])) if (top[2] or 0) > 0 else ('calls', int(top[3]))
            star = {'name': top[1] or '', 'first_name': first_name(top[1]), 'metric': metric, 'value': value}

    evaluations = evaluations or {}
    eval_count = int(evaluations.get('chats') or 0) if chats_mode else int(evaluations.get('calls', evaluations.get('count')) or 0)
    eval_avg = evaluations.get('avg_chats') if chats_mode else evaluations.get('avg_calls', evaluations.get('avg'))
    feedback_count = int((feedbacks or {}).get('count') or 0)
    has_quality = bool(team_quality) and int(team_quality.get('count') or 0) >= MIN_QUALITY_EVALS
    contacts = chats if chats_mode else calls
    tops = {
        'captain': top_percent(size, sv_population_values(population, 'team_size', sv_kind)),
        'engine': top_percent(contacts, sv_population_values(population, 'contacts', sv_kind)),
        'listener': top_percent(eval_count, sv_population_values(population, 'evaluations', sv_kind)),
        'mentor': top_percent(feedback_count, sv_population_values(population, 'feedbacks', sv_kind)),
        'keeper': top_percent(team_quality.get('avg'), sv_population_values(population, 'team_quality', sv_kind)) if has_quality else None,
    }

    team = {
        'size': size,
        'current': current,
        'top_percent': shown_top(tops['captain']),
        'contacts_top_percent': shown_top(tops['engine']),
        'initials': [initials(m[1]) for m in sorted(members, key=lambda m: str(m[1]))][:48],
    }
    if chats_mode:
        team['chats'] = chats
        message_days = {day: count for day, count in (team_messages or {}).items() if count}
        team['messages'] = {'total': int(sum(message_days.values())), 'since': min(message_days).isoformat()} if message_days else None
        rating = (team_chat or {}).get('rating')
        rating_count = int((team_chat or {}).get('rating_count') or 0)
        team['rating'] = ({'avg': round(float(rating), 2), 'count': rating_count, 'scale': 5 if rating <= 5 else 100}
                          if rating is not None and rating_count >= MIN_RATINGS else None)
        response = (team_chat or {}).get('response')
        team['response_seconds'] = int(round(float(response))) if response is not None else None
    else:
        team['minutes'] = minutes
        team['continuous_days'] = round(minutes / MINUTES_PER_DAY, 1)
        team['calls'] = calls
        team['since'] = team_since.isoformat() if team_since else None

    evaluation_block = None
    if eval_count:
        evaluation_block = {
            'count': eval_count,
            'avg': round(float(eval_avg), 1) if eval_avg is not None else None,
            'top_percent': shown_top(tops['listener']),
        }
        if chats_mode:
            evaluation_block['chat_messages'] = int(evaluations.get('chat_messages') or 0)
        else:
            evaluation_block.update({
                'listened_minutes': int(round(float(evaluations.get('listened_seconds') or 0) / 60)),
                # Длительность известна не у всех оценённых звонков (ручная запись без ссылки на звонок):
                # «полная» — у 80 % и больше, иначе на экране «не меньше».
                'listened_complete': int(evaluations.get('linked_calls') or 0) >= 0.8 * eval_count,
                'longest_minutes': int(round(float(evaluations['longest_seconds']) / 60)) if evaluations.get('longest_seconds') else None,
            })

    has_data = size > 0 or eval_count > 0 or feedback_count > 0
    return {
        'kind': 'sv',
        'sv_kind': sv_kind,
        'year': year,
        'period': {'from': start.isoformat(), 'to': end.isoformat()},
        'person': _person_block(person),
        'has_data': has_data,
        'colleagues': len([v for v in population.get('team_size', {}).values() if v]),
        'team': team,
        'evaluations': evaluation_block,
        'feedbacks': {
            'count': feedback_count,
            'minutes': int(round(float(feedbacks.get('minutes') or 0))),
            'top_percent': shown_top(tops['mentor']),
        } if feedback_count else None,
        'team_quality': {
            'count': int(team_quality['count']),
            'avg': round(float(team_quality['avg']), 1),
            'top_percent': shown_top(tops['keeper']),
        } if has_quality else None,
        'star': star,
        'months': month_list,
        'best_month': best_month,
        'archetype': pick_from(tops, SV_ARCHETYPE_ORDER, _hired_in(person, year), 'pillar') if has_data else None,
    }


# ── Руководитель отдела (владелец 15.12.2026: «такие же итоги для руководителя сзов и оп … отдельно для Ару и Абдраман
# Зарины»; вариант А — только надёжные данные). Сравнивать не с кем — руководителей двое, поэтому образ по своим числам:
# качество отдела, приток новичков, иначе — «Капитан отдела». ─────────────────────────────────────────────────────────
HEAD_QUALITY_MIN_EVALS = 100
HEAD_QUALITY_AVG = 90.0
HEAD_GROWTH_MIN = 5
HEAD_GROWTH_SHARE = 0.25
DEPARTMENT_SHORT = {'szov': 'СЗоВ', 'op': 'ОП'}


def pick_head_archetype(people, newcomers, quality):
    if quality and int(quality.get('count') or 0) >= HEAD_QUALITY_MIN_EVALS and float(quality.get('avg') or 0) >= HEAD_QUALITY_AVG:
        return 'dept_quality'
    if newcomers >= HEAD_GROWTH_MIN and people and newcomers / people >= HEAD_GROWTH_SHARE:
        return 'dept_growth'
    return 'dept_captain'


def compose_head(*, person, year, start, end, departments, days, operators, supervisors, quality, chat_stats, feedbacks,
                 best_team=None, calls_since=None, chats_since=None):
    """Итоги руководителя: отдел целиком.

    departments — [{'code', 'name'}] отделов, которыми он руководит (СЗоВ, ОП);
    days        — [(дата, часы разговора, звонки, чаты, часы на линии, смены)] отдела;
    operators   — [(id, ФИО, дата найма, в отделе сейчас, минуты, звонки, чаты)];
    supervisors — [(id, ФИО, сейчас)];
    quality     — {'count', 'avg'} оценок операторов отдела в журнале или None;
    chat_stats  — {'rating', 'rating_count', 'response'} чатов отдела;
    feedbacks   — {'count', 'minutes'} разборов с операторами отдела;
    best_team   — {'name', 'avg', 'count'} — СВ с лучшей оценкой команды или None;
    calls_since — с какого дня известны звонки (ОП — «Касания» с 01.10.2026) или None;
    chats_since — с какого дня известны чаты (ОП — чаты верификаторов с 01.09.2026) или None."""
    by_month = {key: {'month': key, 'calls': 0, 'chats': 0, 'talk_minutes': 0} for key in _month_keys(year)}
    talk_hours = line_hours = 0.0
    calls = chats = shifts = 0
    best_day = None
    for day, day_talk, day_calls, day_chats, day_hours, day_shifts in days:
        talk_hours += float(day_talk or 0)
        calls += int(day_calls or 0)
        chats += int(day_chats or 0)
        line_hours += float(day_hours or 0)
        shifts += int(day_shifts or 0)
        contacts = int(day_calls or 0) + int(day_chats or 0)
        if contacts and (best_day is None or contacts > best_day[1] or (contacts == best_day[1] and day < best_day[0])):
            best_day = (day, contacts, int(day_calls or 0), int(day_chats or 0))
        key = day.strftime('%Y-%m')
        if key in by_month:
            by_month[key]['calls'] += int(day_calls or 0)
            by_month[key]['chats'] += int(day_chats or 0)
            by_month[key]['talk_minutes'] += int(round(float(day_talk or 0) * 60))
    minutes = int(round(talk_hours * 60))
    month_list = [by_month[key] for key in _month_keys(year)]
    best = max(month_list, key=lambda item: (item['calls'] + item['chats'], item['talk_minutes']))
    best_month = best if best['calls'] + best['chats'] > 0 and not calls_since else None

    people = len(operators)
    current = len([item for item in operators if item[3]])
    newcomers = len([item for item in operators if item[2] and item[2].year == year])

    star = None
    ranked = sorted((item for item in operators if (item[4] or 0) > 0 or (item[5] or 0) > 0),
                    key=lambda item: (-(item[4] or 0), -(item[5] or 0), str(item[1])))
    if ranked:
        top = ranked[0]
        metric, value = ('minutes', int(top[4])) if (top[4] or 0) > 0 else ('calls', int(top[5]))
        star = {'name': top[1] or '', 'first_name': first_name(top[1]), 'metric': metric, 'value': value}
    chat_star = None
    chatters = sorted((item for item in operators if (item[6] or 0) > 0), key=lambda item: (-(item[6] or 0), str(item[1])))
    if chatters:
        chat_star = {'name': chatters[0][1] or '', 'first_name': first_name(chatters[0][1]), 'metric': 'chats',
                     'value': int(chatters[0][6])}

    chat_stats = chat_stats or {}
    rating = chat_stats.get('rating')
    rating_count = int(chat_stats.get('rating_count') or 0)
    has_quality = bool(quality) and int(quality.get('count') or 0) >= MIN_QUALITY_EVALS
    feedback_count = int((feedbacks or {}).get('count') or 0)
    labels = [DEPARTMENT_SHORT.get(item['code'], item['name']) for item in departments]
    since = calls_since.isoformat() if calls_since else None
    has_data = people > 0 or minutes > 0 or calls > 0 or chats > 0
    quality_block = {'count': int(quality['count']), 'avg': round(float(quality['avg']), 1)} if has_quality else None
    return {
        'kind': 'head',
        'year': year,
        'period': {'from': start.isoformat(), 'to': end.isoformat()},
        'person': _person_block(person),
        'has_data': has_data,
        'departments': [{'code': item['code'], 'label': label} for item, label in zip(departments, labels)],
        'department_label': ' и '.join(labels),
        'team': {
            'people': people,
            'current': current,
            'newcomers': newcomers,
            'supervisors': len(supervisors),
            'initials': [initials(item[1]) for item in sorted(operators, key=lambda item: str(item[1]))][:48],
        },
        'talk': {'minutes': minutes, 'continuous_days': round(minutes / MINUTES_PER_DAY, 1), 'since': since},
        'calls': {'total': calls, 'since': since},
        'chats': {
            'total': chats,
            'since': chats_since.isoformat() if chats_since else None,
            'rating': ({'avg': round(float(rating), 2), 'count': rating_count, 'scale': 5 if rating <= 5 else 100}
                       if rating is not None and rating_count >= MIN_RATINGS else None),
            'response_seconds': int(round(float(chat_stats['response']))) if chat_stats.get('response') is not None else None,
        } if chats > 0 else None,
        'hours': {'total': int(round(line_hours)), 'shifts': shifts},
        'busiest_day': {'date': best_day[0].isoformat(), 'contacts': best_day[1], 'calls': best_day[2],
                        'chats': best_day[3]} if best_day else None,
        'months': month_list,
        'best_month': best_month,
        'quality': quality_block,
        'feedbacks': {'count': feedback_count, 'minutes': int(round(float((feedbacks or {}).get('minutes') or 0)))}
        if feedback_count else None,
        'star': star,
        'chat_star': chat_star if chat_star and (not star or chat_star['name'] != star['name']) else None,
        'best_team': best_team,
        'archetype': {'code': pick_head_archetype(people, newcomers, quality_block), 'top_percent': None} if has_data else None,
    }
