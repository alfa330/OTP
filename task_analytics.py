"""Сквозная аналитика задач — вкладка «Аналитика» раздела «Задачи» (IC-8, ТЗ §11–12).

Чистые функции: разбор запроса и расчёт показателей по уже отобранным задачам. Что
человеку видно, решает база (db/task_analytics.py берёт охват списка раздела), поэтому
счётчики и списки за ними — только по доступным задачам (§09, §16 сценарий 19).
Расчёт перенесён из ветки IC-8 (ic8-org) и переложен на нынешние доски: вместо
оргструктуры — отделы (users.department_id) и иерархия личных досок; статусов
«Отменена» и общей очереди на main нет — нет и их показателей.

Методика (§12):
- доля завершения — принятые / все задачи совокупности;
- выполнение в срок — сданные на проверку не позже срока / принятые со сроком,
  отдельно по первоначальному и по нынешнему сроку. Сравнивается время сдачи, а не
  приёмки: долгая приёмка исполнителю показатель не портит;
- открытая просрочка — просроченные / открытые со сроком; сданное на проверку
  просроченным не считается;
- время исполнения — сумма интервалов работы, включая доработку; ожидание проверки
  отдельно; полный цикл — от постановки до окончательной приёмки;
- приёмка с первого раза — принятые без единого возврата / все принятые;
- регулярные в срок — повторы, сданные в срок / повторы с наступившим сроком;
- трудоёмкость — факт из отчётов минус оценка, не время в статусе;
- нулевой знаменатель — «Нет данных» (value = None), а не 0 %.
Просрочка — признак, а не статус: в разбивке по статусам она не складывается.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta

# Режимы — как в ТЗ §11 (владелец 14.12.2026: «сделай доступы к аналитике как в тз»): свои задачи —
# у всех; «Мои подчинённые» — у руководителя; «Мои подразделения» — у главы отдела, у суперадмина — вся
# компания («Все подразделения»). Режима «все доступные доски» в ТЗ нет: «по умолчанию все доступные
# доски» там — про доски внутри режима, а не отдельная выборка.
MODES = ('assignee', 'author', 'subordinates', 'department')
BASES = ('created', 'due', 'completed', 'activity')
SUB_ROLES = ('assignee', 'author')
STATUS_KEYS = ('new', 'backlog', 'in_progress', 'on_review', 'done')
PRIORITIES = ('normal', 'urgent', 'critical')
# Открытая задача — не принятая. Исполнитель ещё работает: новая, в работе, возвращённая.
OPEN_STATUSES = ('assigned', 'in_progress', 'returned', 'completed')
WORKING_STATUSES = ('assigned', 'in_progress', 'returned')
MAX_ROWS = 20000
DRILL_LIMIT = 3000
MAX_FILTER_IDS = 300

MODE_LABELS = {
    'assignee': 'Я исполнитель',
    'author': 'Я постановщик',
    'subordinates': 'Мои подчинённые',
    'department': 'Мои подразделения',
}
COMPANY_LABEL = 'Все подразделения'
BASIS_LABELS = {
    'created': 'Дата постановки',
    'due': 'Срок',
    'completed': 'Дата завершения',
    'activity': 'Активность в периоде',
}
DIRECTION_LABELS = {
    'internal': 'Внутренние',
    'incoming': 'Входящие',
    'outgoing': 'Исходящие',
    'external': 'Внешние',
}
PERSONAL_BOARDS_KEY = 'personal'

# Подписи и единицы показателей — и для карточек экрана, и для листа Excel.
METRICS = (
    ('total', 'Всего задач', 'count'),
    ('new', 'Новые', 'count'),
    ('backlog', 'Бэклог', 'count'),
    ('in_progress', 'В работе', 'count'),
    ('on_review', 'На проверке', 'count'),
    ('done', 'Завершённые', 'count'),
    ('open', 'Открытые', 'count'),
    ('overdue', 'Просроченные', 'count'),
    ('done_on_time', 'Выполнены в срок', 'count'),
    ('done_late', 'Выполнены с просрочкой', 'count'),
    ('completion_rate', 'Доля завершения', 'percent'),
    ('on_time_rate', 'Выполнение в срок', 'percent'),
    ('on_time_initial_rate', 'В срок по первоначальному сроку', 'percent'),
    ('open_overdue_rate', 'Открытая просрочка', 'percent'),
    ('avg_work', 'Среднее время исполнения', 'minutes'),
    ('avg_cycle', 'Полный цикл', 'minutes'),
    ('avg_late', 'Средняя просрочка', 'minutes'),
    ('returns', 'Возвраты на доработку', 'count'),
    ('first_pass_rate', 'Приёмка с первого раза', 'percent'),
    ('postponed', 'Задачи с переносом срока', 'count'),
    ('postponements', 'Переносов срока всего', 'count'),
    ('no_deadline', 'Без срока', 'count'),
    ('awaiting_my_review', 'Ждут моей приёмки', 'count'),
    ('awaiting_review', 'Ждут приёмки постановщиком', 'count'),
    ('avg_review_wait', 'Ожидание проверки', 'minutes'),
    ('planned_effort', 'Плановая трудоёмкость', 'minutes'),
    ('actual_effort', 'Фактическая трудоёмкость', 'minutes'),
    ('effort_delta', 'Факт минус план', 'minutes'),
    ('regular_on_time_rate', 'Регулярные в срок', 'percent'),
)
METRIC_LABELS = {key: label for key, label, _unit in METRICS}
METRIC_UNITS = {key: unit for key, _label, unit in METRICS}


# ─── Запрос ────────────────────────────────────────────────────────────────

def _as_list(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [part for part in str(value).split(',')]


def normalize_ids(value, limit=MAX_FILTER_IDS, tokens=('none',)):
    """id через запятую → список чисел; tokens — словесные значения выбора («none»)."""
    result = []
    for part in _as_list(value):
        text = str(part).strip().lower()
        if text in tokens:
            if text not in result:
                result.append(text)
            continue
        try:
            number = int(text)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in result:
            result.append(number)
        if len(result) >= limit:
            break
    return result


def _choices(value, allowed):
    allowed_set = set(allowed)
    result = []
    for part in _as_list(value):
        item = str(part or '').strip().lower()
        if item in allowed_set and item not in result:
            result.append(item)
    return result


def parse_day(value):
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()[:10]
    for fmt in ('%Y-%m-%d', '%d.%m.%Y'):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def normalize_query(raw, tag_codes=()):
    """Запрос «Аналитики» → только понятные значения; непонятное отбрасывается молча."""
    raw = raw if isinstance(raw, dict) else {}
    mode = str(raw.get('mode') or 'all').strip().lower()
    basis = str(raw.get('basis') or 'created').strip().lower()
    sub_role = str(raw.get('sub_role') or 'assignee').strip().lower()
    try:
        subject_id = int(raw.get('subject_id') or 0) or None
    except (TypeError, ValueError):
        subject_id = None
    return {
        # Неизвестный режим — None: база выберет режим по умолчанию для смотрящего.
        'mode': mode if mode in MODES else None,
        'basis': basis if basis in BASES else 'created',
        'sub_role': sub_role if sub_role in SUB_ROLES else 'assignee',
        'subject_id': subject_id,
        'date_from': raw.get('date_from'),
        'date_to': raw.get('date_to'),
        # Доска: id, «personal» — все личные доски одной строкой, «none» — без проекта.
        'project_ids': normalize_ids(raw.get('project_ids'), tokens=('none', PERSONAL_BOARDS_KEY)),
        'department_ids': normalize_ids(raw.get('department_ids')),
        'person_ids': normalize_ids(raw.get('person_ids'), tokens=()),
        'statuses': _choices(raw.get('statuses'), STATUS_KEYS),
        'tags': _choices(raw.get('tags'), tag_codes),
        'priorities': _choices(raw.get('priorities'), PRIORITIES),
    }


# ─── Ход задачи по истории статусов ────────────────────────────────────────

def _minutes(delta):
    return max(0.0, delta.total_seconds() / 60.0)


def task_timeline(created_at, events, started_at=None, completed_at=None, status=None):
    """Интервалы работы и ожидания проверки по истории статусов.

    events — [(status_code, changed_at)] по времени. Работа идёт от «взял в работу»
    (и от возврата на доработку) до сдачи; ожидание проверки — от сдачи до приёмки
    или возврата. Сдали, не взяв в работу, — время работы неизвестно (None), а не 0.
    Старые задачи без истории считаются по started_at → completed_at.
    """
    work = 0.0
    had_work = False
    waits = []
    returns = 0
    accepted_at = None
    submitted_at = None
    work_since = None
    wait_since = None
    for code, at in events or ():
        if at is None:
            continue
        if code in ('in_progress', 'reopened', 'returned'):
            if wait_since is not None:
                waits.append(_minutes(at - wait_since))
                wait_since = None
            if code == 'returned':
                returns += 1
                accepted_at = None
            if work_since is None:
                work_since = at
        elif code == 'completed':
            if work_since is not None:
                work += _minutes(at - work_since)
                had_work = True
                work_since = None
            submitted_at = at
            wait_since = at
        elif code == 'accepted':
            if wait_since is not None:
                waits.append(_minutes(at - wait_since))
                wait_since = None
            if work_since is not None:
                work += _minutes(at - work_since)
                had_work = True
                work_since = None
            accepted_at = at
    if not events and started_at and completed_at and completed_at >= started_at:
        work = _minutes(completed_at - started_at)
        had_work = True
        submitted_at = completed_at
    if submitted_at is None and completed_at is not None and status in ('completed', 'accepted'):
        submitted_at = completed_at
    if accepted_at is None and status == 'accepted' and not events:
        accepted_at = completed_at
    cycle = _minutes(accepted_at - created_at) if (accepted_at and created_at and status == 'accepted') else None
    return {
        'work_minutes': work if had_work else None,
        'review_waits': waits,
        'open_wait_since': wait_since,
        'returns': returns,
        'accepted_at': accepted_at,
        'submitted_at': submitted_at,
        'cycle_minutes': cycle,
    }


# ─── Период и отбор по дате ────────────────────────────────────────────────

def period_bounds(date_from, date_to, today):
    """Период отчёта: по умолчанию — последние 30 дней по сегодня."""
    end = parse_day(date_to) or today
    start = parse_day(date_from) or (end - timedelta(days=29))
    if start > end:
        start, end = end, start
    return start, end


def previous_period(start, end):
    span = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    return prev_end - timedelta(days=span - 1), prev_end


def _day(value):
    if value is None:
        return None
    return value.date() if isinstance(value, datetime) else value


def in_period(task, start, end, basis):
    """Задача попадает в период по выбранной дате отбора (§12)."""
    def inside(value):
        day = _day(value)
        return day is not None and start <= day <= end
    if basis == 'due':
        return inside(task.get('due_at'))
    if basis == 'completed':
        if task.get('status') == 'accepted':
            return inside(task.get('accepted_at') or task.get('submitted_at'))
        return task.get('status') == 'completed' and inside(task.get('submitted_at'))
    if basis == 'activity':
        return inside(task.get('created_at')) or any(inside(value) for value in task.get('activity_dates') or ())
    return inside(task.get('created_at'))


# ─── Показатели ────────────────────────────────────────────────────────────

def _rate(numerator, denominator):
    if not denominator:
        return None
    return round(numerator * 100.0 / denominator, 1)


def _avg(values):
    values = [float(v) for v in values if v is not None]
    if not values:
        return None
    return round(sum(values) / len(values), 1)


def _metric(key, value, ids=None, numerator=None, denominator=None):
    item = {'key': key, 'label': METRIC_LABELS.get(key, key), 'unit': METRIC_UNITS.get(key, 'count'),
            'value': value}
    if ids is not None:
        item['ids'] = sorted(set(ids))[:DRILL_LIMIT]
    if denominator is not None:
        item['numerator'] = numerator
        item['denominator'] = denominator
    return item


def is_open(task):
    return task.get('status') in OPEN_STATUSES


def is_overdue(task, now):
    """Срок прошёл, а исполнитель ещё не сдал. Сданное на проверку не просрочено."""
    due = task.get('due_at')
    return bool(due and task.get('status') in WORKING_STATUSES and due < now)


def review_authority(task):
    """Кто принимает итог: поручитель, без него — постановщик (как _task_review_authority)."""
    return task.get('requested_by_id') or task.get('created_by')


def compute_metrics(tasks, now, viewer_id=None):
    """Показатели по набору задач (список словарей, см. db/task_analytics.py)."""
    ids = defaultdict(list)
    work, cycle, late, review = [], [], [], []
    planned = actual = 0
    planned_ids, actual_ids, delta_pairs = [], [], []
    postponements = 0
    regular_due = regular_on_time = 0
    on_time = on_time_den = 0
    on_time_initial = on_time_initial_den = 0
    first_pass = 0
    returns_total = 0
    working_with_due = 0
    for task in tasks:
        tid = task['id']
        status = task.get('status')
        due = task.get('due_at')
        submitted = task.get('submitted_at')
        ids['total'].append(tid)
        if status == 'assigned' and task.get('is_backlog'):
            ids['backlog'].append(tid)
        elif status == 'assigned':
            ids['new'].append(tid)
        elif status in ('in_progress', 'returned'):
            ids['in_progress'].append(tid)
        elif status == 'completed':
            ids['on_review'].append(tid)
            ids['awaiting_review'].append(tid)
            if viewer_id and review_authority(task) == viewer_id:
                ids['awaiting_my_review'].append(tid)
        elif status == 'accepted':
            ids['done'].append(tid)
        if is_open(task):
            ids['open'].append(tid)
        if status in WORKING_STATUSES and due:
            working_with_due += 1
        if is_overdue(task, now):
            ids['overdue'].append(tid)
            late.append(_minutes(now - due))
        if not due:
            ids['no_deadline'].append(tid)
        if status == 'accepted':
            if not task.get('returns'):
                first_pass += 1
            if due and submitted:
                on_time_den += 1
                if submitted <= due:
                    on_time += 1
                    ids['done_on_time'].append(tid)
                else:
                    ids['done_late'].append(tid)
                    late.append(_minutes(submitted - due))
            initial = task.get('initial_due_at')
            if initial and submitted:
                on_time_initial_den += 1
                if submitted <= initial:
                    on_time_initial += 1
            if task.get('cycle_minutes') is not None:
                cycle.append(task['cycle_minutes'])
        if task.get('work_minutes') is not None and status in ('completed', 'accepted'):
            work.append(task['work_minutes'])
        returns_total += int(task.get('returns') or 0)
        if task.get('returns'):
            ids['returns'].append(tid)
        review.extend(task.get('review_waits') or [])
        if task.get('open_wait_since') and status == 'completed':
            review.append(_minutes(now - task['open_wait_since']))
        count = int(task.get('postponements') or 0)
        if count:
            postponements += count
            ids['postponed'].append(tid)
        estimate = task.get('estimate_minutes')
        spent = task.get('spent_minutes')
        if estimate:
            planned += int(estimate)
            planned_ids.append(tid)
        if spent:
            actual += int(spent)
            actual_ids.append(tid)
        if estimate and spent:
            delta_pairs.append(int(spent) - int(estimate))
        if task.get('is_regular') and due and due < now:
            regular_due += 1
            ids['regular_due'].append(tid)
            if submitted and submitted <= due:
                regular_on_time += 1

    total = len(ids['total'])
    done = len(ids['done'])
    return [
        _metric('total', total, ids['total']),
        _metric('new', len(ids['new']), ids['new']),
        _metric('backlog', len(ids['backlog']), ids['backlog']),
        _metric('in_progress', len(ids['in_progress']), ids['in_progress']),
        _metric('on_review', len(ids['on_review']), ids['on_review']),
        _metric('done', done, ids['done']),
        _metric('open', len(ids['open']), ids['open']),
        _metric('overdue', len(ids['overdue']), ids['overdue']),
        _metric('done_on_time', len(ids['done_on_time']), ids['done_on_time']),
        _metric('done_late', len(ids['done_late']), ids['done_late']),
        _metric('completion_rate', _rate(done, total), ids['done'], done, total),
        _metric('on_time_rate', _rate(on_time, on_time_den), ids['done_on_time'], on_time, on_time_den),
        _metric('on_time_initial_rate', _rate(on_time_initial, on_time_initial_den), None,
                on_time_initial, on_time_initial_den),
        _metric('open_overdue_rate', _rate(len(ids['overdue']), working_with_due), ids['overdue'],
                len(ids['overdue']), working_with_due),
        _metric('avg_work', _avg(work)),
        _metric('avg_cycle', _avg(cycle), ids['done']),
        _metric('avg_late', _avg(late), ids['done_late'] + ids['overdue']),
        _metric('returns', returns_total, ids['returns']),
        _metric('first_pass_rate', _rate(first_pass, done), ids['done'], first_pass, done),
        _metric('postponed', len(ids['postponed']), ids['postponed']),
        _metric('postponements', postponements, ids['postponed']),
        _metric('no_deadline', len(ids['no_deadline']), ids['no_deadline']),
        _metric('awaiting_my_review', len(ids['awaiting_my_review']), ids['awaiting_my_review']),
        _metric('awaiting_review', len(ids['awaiting_review']), ids['awaiting_review']),
        _metric('avg_review_wait', _avg(review), ids['on_review']),
        _metric('planned_effort', planned if planned_ids else None, planned_ids),
        _metric('actual_effort', actual if actual_ids else None, actual_ids),
        _metric('effort_delta', sum(delta_pairs) if delta_pairs else None),
        _metric('regular_on_time_rate', _rate(regular_on_time, regular_due), ids['regular_due'],
                regular_on_time, regular_due),
    ]


def metrics_by_key(metrics):
    return {item['key']: item for item in metrics}


def compare(current, previous):
    """Сравнение периодов: значение прошлого такого же периода и разница — для карточек."""
    previous_by_key = metrics_by_key(previous)
    for item in current:
        before = previous_by_key.get(item['key'], {}).get('value')
        item['previous'] = before
        if item['value'] is not None and before is not None:
            item['delta'] = round(item['value'] - before, 1)
        else:
            item['delta'] = None
    return current


# ─── Динамика и разрезы ────────────────────────────────────────────────────

def bucket_size(start, end):
    span = (end - start).days + 1
    if span <= 31:
        return 'day'
    if span <= 190:
        return 'week'
    return 'month'


def bucket_key(day, size):
    if size == 'day':
        return day
    if size == 'week':
        return day - timedelta(days=day.weekday())
    return day.replace(day=1)


def bucket_starts(start, end, size):
    keys = []
    cursor = bucket_key(start, size)
    while cursor <= end:
        keys.append(cursor)
        if size == 'day':
            cursor += timedelta(days=1)
        elif size == 'week':
            cursor += timedelta(days=7)
        else:
            cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
    return keys


def dynamics(tasks, start, end, now):
    """Поставлено, завершено и просрочено (срок в корзине, сдано позже или не сдано)."""
    size = bucket_size(start, end)
    keys = bucket_starts(start, end, size)
    rows = {key: {'start': key.isoformat(), 'created': 0, 'done': 0, 'overdue': 0} for key in keys}

    def put(value, field):
        day = _day(value)
        if day is None or day < start or day > end:
            return
        key = bucket_key(day, size)
        if key in rows:
            rows[key][field] += 1

    for task in tasks:
        put(task.get('created_at'), 'created')
        if task.get('status') == 'accepted':
            put(task.get('accepted_at') or task.get('submitted_at'), 'done')
        due = task.get('due_at')
        if due and due < now:
            submitted = task.get('submitted_at')
            if not submitted or submitted > due:
                put(due, 'overdue')
    return {'bucket': size, 'rows': [rows[key] for key in keys]}


def _group_row(name, items, now):
    total = len(items)
    done = [t for t in items if t.get('status') == 'accepted']
    with_due = [t for t in done if t.get('due_at') and t.get('submitted_at')]
    on_time = sum(1 for t in with_due if t['submitted_at'] <= t['due_at'])
    return {
        'name': name,
        'total': total,
        'open': sum(1 for t in items if is_open(t)),
        'done': len(done),
        'overdue': sum(1 for t in items if is_overdue(t, now)),
        'returns': sum(int(t.get('returns') or 0) for t in items),
        'completion_rate': _rate(len(done), total),
        'on_time_rate': _rate(on_time, len(with_due)),
        'avg_work': _avg([t.get('work_minutes') for t in done]),
        'ids': sorted(t['id'] for t in items)[:DRILL_LIMIT],
    }


def _sorted_rows(rows):
    rows.sort(key=lambda r: (-r['total'], str(r['name'])))
    return rows


def board_group(task):
    """Ключ и подпись доски задачи. Личные доски — одной строкой: их десятки."""
    if task.get('board_type') == 'personal':
        return PERSONAL_BOARDS_KEY, 'Личные доски', None
    if not task.get('project_id'):
        return 'none', 'Без проекта', None
    code = task.get('project_code') or ''
    name = task.get('project_name') or 'Доска'
    return task['project_id'], (f'{code} · {name}' if code else name), code or None


def by_boards(tasks, now):
    groups = defaultdict(list)
    names = {}
    for task in tasks:
        key, label, code = board_group(task)
        groups[key].append(task)
        names[key] = (label, code)
    rows = []
    for key, items in groups.items():
        label, code = names[key]
        row = _group_row(label, items, now)
        row.update({'id': key, 'code': code})
        rows.append(row)
    return _sorted_rows(rows)


def task_people(task, role='assignee'):
    """Люди задачи в роли: исполнители — или постановщик с поручителем (role='author')."""
    if role == 'author':
        return {person for person in (task.get('created_by'), task.get('requested_by_id')) if person}
    return set(task.get('assignee_ids') or ())


def by_people(tasks, now, names, only=None, role='assignee'):
    """Сравнение сотрудников — по исполнителям (role='author' — по постановщикам). Соисполнитель
    учитывается у каждого, поэтому сумма строк может быть больше «Всего» (§12). only — зона
    смотрящего (ТЗ §03–04: персональная аналитика — своих людей): чужих строк нет."""
    groups = defaultdict(list)
    for task in tasks:
        for person_id in task_people(task, role):
            if only is not None and person_id not in only:
                continue
            groups[person_id].append(task)
    rows = []
    for person_id, items in groups.items():
        row = _group_row(names.get(person_id) or 'Сотрудник', items, now)
        row['id'] = person_id
        rows.append(row)
    return _sorted_rows(rows)


def task_departments(task, user_departments):
    """Отделы исполнителей задачи (нынешние — истории отделов на main нет)."""
    result = set()
    for person_id in task.get('assignee_ids') or ():
        department_id = user_departments.get(person_id)
        if department_id:
            result.add(department_id)
    return result


def by_departments(tasks, now, department_names, user_departments, only=None):
    """Сравнение отделов — по отделу исполнителя; у кого отдела нет — «Без отдела». only — отделы
    зоны смотрящего (ТЗ §04: подразделенческая аналитика — своих подразделений): чужих строк нет."""
    groups = defaultdict(list)
    for task in tasks:
        departments = task_departments(task, user_departments) or {'none'}
        for department_id in departments:
            if only is not None and department_id not in only:
                continue
            groups[department_id].append(task)
    rows = []
    for department_id, items in groups.items():
        name = 'Без отдела' if department_id == 'none' else (department_names.get(department_id) or 'Отдел')
        row = _group_row(name, items, now)
        row['id'] = department_id
        rows.append(row)
    return _sorted_rows(rows)


def classify_direction(task, departments, user_departments):
    """Внутренняя / входящая / исходящая / внешняя относительно набора отделов.

    Сторона постановщика — отдел постановщика или поручителя (попросил сотрудник отдела —
    задача тоже «от отдела»); сторона исполнителя — отдел любого из исполнителей. Внешняя —
    ни та, ни другая (задача доски отдела между людьми других отделов)."""
    departments = set(departments or ())
    if not departments:
        return None
    author_side = any(user_departments.get(person) in departments
                      for person in (task.get('created_by'), task.get('requested_by_id')) if person)
    assignee_side = bool(task_departments(task, user_departments) & departments)
    if author_side and assignee_side:
        return 'internal'
    if assignee_side:
        return 'incoming'
    if author_side:
        return 'outgoing'
    return 'external'


def by_direction(tasks, departments, user_departments, now):
    groups = defaultdict(list)
    for task in tasks:
        direction = classify_direction(task, departments, user_departments)
        if direction:
            groups[direction].append(task)
    rows = []
    for key in ('internal', 'incoming', 'outgoing', 'external'):
        row = _group_row(DIRECTION_LABELS[key], groups.get(key) or [], now)
        row['id'] = key
        rows.append(row)
    return rows


# ─── Фильтры поверх отобранного ────────────────────────────────────────────

def status_key(task):
    status = task.get('status')
    if status == 'assigned':
        return 'backlog' if task.get('is_backlog') else 'new'
    if status in ('in_progress', 'returned'):
        return 'in_progress'
    if status == 'completed':
        return 'on_review'
    if status == 'accepted':
        return 'done'
    return status


def matches_filters(task, query, user_departments):
    """Фильтры экрана: доска, отдел исполнителя, сотрудник, статус, тип, срочность."""
    project_ids = query.get('project_ids') or []
    if project_ids and board_group(task)[0] not in project_ids:
        return False
    department_ids = query.get('department_ids') or []
    if department_ids:
        departments = task_departments(task, user_departments) or {'none'}
        if not departments & set(department_ids):
            return False
    person_ids = query.get('person_ids') or []
    if person_ids:
        people = set(task.get('assignee_ids') or ()) | {task.get('created_by'), task.get('requested_by_id')}
        if not people & set(person_ids):
            return False
    if query.get('statuses') and status_key(task) not in query['statuses']:
        return False
    if query.get('tags') and task.get('tag') not in query['tags']:
        return False
    if query.get('priorities') and task.get('priority') not in query['priorities']:
        return False
    return True
