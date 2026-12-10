"""SQL HR-процесса поверх готового курсора: транзакцию держит service.py."""

import json
from datetime import date, datetime
from decimal import Decimal

from . import rules

# ─── Общее ───────────────────────────────────────────────────────────────────


def _all(cursor):
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _one(cursor):
    row = cursor.fetchone()
    if row is None:
        return None
    columns = [column[0] for column in cursor.description]
    return dict(zip(columns, row))


def _ids(values):
    result = set()
    for value in values or ():
        try:
            if value:
                result.add(int(value))
        except (TypeError, ValueError):
            continue
    return sorted(result)


def plain(value):
    """Значение для JSON-ответа: даты строкой, суммы числом."""
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [plain(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat(timespec='seconds')
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def user_names(cursor, ids):
    ids = _ids(ids)
    if not ids:
        return {}
    cursor.execute("SELECT id, name FROM users WHERE id = ANY(%s)", (ids,))
    return {int(user_id): name or '' for user_id, name in cursor.fetchall()}


def working_user_ids(cursor, ids):
    ids = _ids(ids)
    if not ids:
        return set()
    cursor.execute("SELECT id FROM users WHERE id = ANY(%s) AND COALESCE(status, 'working') NOT IN ('fired', 'dismissal')",
                   (ids,))
    return {int(row[0]) for row in cursor.fetchall()}


def people(cursor):
    """Работающие сотрудники для выбора согласующего, наблюдателей, руководителя."""
    cursor.execute("""
        SELECT u.id, u.name, d.name AS department_name
          FROM users u LEFT JOIN departments d ON d.id = u.department_id
         WHERE COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')
         ORDER BY u.name
    """)
    return _all(cursor)


def departments(cursor):
    cursor.execute("""
        SELECT d.id, d.code, d.name, d.head_user_id, h.name AS head_name
          FROM departments d LEFT JOIN users h ON h.id = d.head_user_id
         WHERE COALESCE(d.is_active, TRUE)
         ORDER BY d.name
    """)
    return _all(cursor)


def department_head(cursor, department_id):
    if not department_id:
        return None
    cursor.execute("SELECT head_user_id FROM departments WHERE id = %s", (int(department_id),))
    row = cursor.fetchone()
    return int(row[0]) if row and row[0] else None


def hr_user_ids(cursor):
    """Кому мониторинг ЗП и тревоги процесса: отдел HR (глава и сотрудники) и выдача «Руководитель
    рекрутинга» воронки. Суперадминов сюда не берём — им раздел открыт, но поручения не им."""
    cursor.execute("""
        SELECT u.id FROM users u
          LEFT JOIN departments d ON d.id = u.department_id
         WHERE COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')
           AND (lower(COALESCE(d.code, '')) = 'hr'
                OR u.id IN (SELECT head_user_id FROM departments WHERE lower(code) = 'hr' AND head_user_id IS NOT NULL)
                OR u.id IN (SELECT user_id FROM hiring_people WHERE kind = 'lead' AND is_active))
    """)
    return sorted({int(row[0]) for row in cursor.fetchall()})


def pilot_user_ids(cursor, ids):
    """Из этих людей — те, кому вкладка «Заявки» открыта в пилоте: суперадмины и HR (отдел HR, его глава,
    выдача «Руководитель рекрутинга» воронки). То же правило, что access.is_hr."""
    ids = _ids(ids)
    if not ids:
        return []
    cursor.execute("""
        SELECT u.id FROM users u
          LEFT JOIN departments d ON d.id = u.department_id
         WHERE u.id = ANY(%s) AND COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')
           AND (lower(COALESCE(u.role, '')) = 'super_admin'
                OR lower(COALESCE(d.code, '')) = 'hr'
                OR u.id IN (SELECT head_user_id FROM departments WHERE lower(code) = 'hr' AND head_user_id IS NOT NULL)
                OR u.id IN (SELECT user_id FROM hiring_people WHERE kind = 'lead' AND is_active))
    """, (ids,))
    return sorted({int(row[0]) for row in cursor.fetchall()})


def hrd_user_id(cursor):
    """HRD — глава отдела HR (ТЗ: «HRD добавляется в наблюдатели автоматически»)."""
    cursor.execute("""
        SELECT d.head_user_id FROM departments d JOIN users u ON u.id = d.head_user_id
         WHERE lower(d.code) = 'hr' AND COALESCE(d.is_active, TRUE)
           AND COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')
         ORDER BY d.id LIMIT 1
    """)
    row = cursor.fetchone()
    return int(row[0]) if row and row[0] else None


def companies(cursor):
    """Компании — справочник раздела «Кадры» (hr_companies): один на портал."""
    cursor.execute("SELECT to_regclass('hr_companies')")
    if cursor.fetchone()[0] is None:
        return []
    cursor.execute("SELECT id, name FROM hr_companies WHERE is_active ORDER BY name")
    return _all(cursor)


# ─── Настройки и маршрут ─────────────────────────────────────────────────────

SETTING_KEYS = ('sla_days', 'monitoring_days', 'default_approver_id', 'individual_approver_id', 'approval_days',
                'monitoring_hr_id')


def load_settings(cursor):
    cursor.execute("SELECT key, value FROM hrp_settings WHERE key = ANY(%s)", (list(SETTING_KEYS),))
    values = {key: value for key, value in cursor.fetchall()}
    sla = values.get('sla_days') if isinstance(values.get('sla_days'), dict) else {}
    return {
        'sla_days': {staff_type: rules.sla_days_for(staff_type, sla) for staff_type in rules.STAFF_TYPES},
        'monitoring_days': _positive(values.get('monitoring_days'), rules.DEFAULT_MONITORING_DAYS),
        'default_approver_id': _positive(values.get('default_approver_id'), None),
        'individual_approver_id': _positive(values.get('individual_approver_id'), None),
        # Срок решения согласующего (ТЗ 6) и ответственный за мониторинг ЗП по умолчанию (ТЗ 3.3; пусто — HRD).
        'approval_days': _positive(values.get('approval_days'), rules.DEFAULT_APPROVAL_DAYS),
        'monitoring_hr_id': _positive(values.get('monitoring_hr_id'), None),
    }


def _positive(value, fallback):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return number if number > 0 else fallback


def save_setting(cursor, key, value, by, now):
    cursor.execute("""
        INSERT INTO hrp_settings (key, value, updated_by, updated_at) VALUES (%s, %s::jsonb, %s, %s)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by,
                                        updated_at = EXCLUDED.updated_at
    """, (key, json.dumps(plain(value)), by, now))


def routes(cursor):
    cursor.execute("SELECT department_id, approver_id FROM hrp_routes")
    return {int(department_id): (int(approver_id) if approver_id else None) for department_id, approver_id in cursor.fetchall()}


def save_route(cursor, department_id, approver_id, by, now):
    if approver_id:
        cursor.execute("""
            INSERT INTO hrp_routes (department_id, approver_id, updated_by, updated_at) VALUES (%s, %s, %s, %s)
            ON CONFLICT (department_id) DO UPDATE SET approver_id = EXCLUDED.approver_id,
                                                      updated_by = EXCLUDED.updated_by, updated_at = EXCLUDED.updated_at
        """, (int(department_id), int(approver_id), by, now))
    else:
        cursor.execute("DELETE FROM hrp_routes WHERE department_id = %s", (int(department_id),))


def approver_for(settings, route_map, request, step):
    """Согласующий шага заявки по маршруту: «Согласование роста» — согласующий отдела, иначе по
    умолчанию (учредитель); «Индивидуальные условия» — согласующий из настроек, иначе по умолчанию."""
    default = settings.get('default_approver_id')
    if step == rules.STEP_DEPARTMENT:
        department_id = request.get('department_id')
        return (route_map.get(int(department_id)) if department_id else None) or default
    if step == rules.STEP_INDIVIDUAL:
        return settings.get('individual_approver_id') or default
    return None


def is_request_participant(cursor, user_id):
    """Человеку есть что делать или смотреть в заявках: согласующий (маршрут, настройки), автор или руководитель
    заявки, наблюдатель, решавший. Им открывается вкладка «Заявки» и после пилота — даже без ролей воронки. Закрытые
    и отменённые заявки тоже считаются: колокол об отмене или закрытии ведёт в заявку, и она должна открыться
    (то же правило, что access.can_view)."""
    if is_any_approver(cursor, user_id):
        return True
    user_id = int(user_id)
    cursor.execute("""
        SELECT 1 FROM hrp_requests
         WHERE %s = ANY(observer_ids) OR %s = ANY(participant_ids) OR created_by = %s OR manager_id = %s
         LIMIT 1
    """, (user_id, user_id, user_id, user_id))
    return cursor.fetchone() is not None


def add_audit(cursor, entity, entity_id, kind, actor_id, actor_name, payload, now):
    """Запись журнала справочников (ТЗ 8.2): строка не правится и не удаляется (триггер базы)."""
    cursor.execute("""
        INSERT INTO hrp_audit (entity, entity_id, kind, actor_id, actor_name, payload, created_at)
        VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)
    """, (entity, entity_id, kind, actor_id, (actor_name or '')[:200] or None, json.dumps(plain(payload or {})), now))


def pending_approvals(cursor):
    """Заявки на шаге согласующего — после смены маршрута новому согласующему нужен колокол."""
    cursor.execute("""
        SELECT q.id, q.department_id, q.approval_step, q.status, q.reason, q.staff_type, q.individual_conditions,
               q.same_conditions, v.name AS vacancy_name, d.name AS department_name
          FROM hrp_requests q
          LEFT JOIN hiring_vacancies v ON v.id = q.vacancy_id
          LEFT JOIN departments d ON d.id = q.department_id
         WHERE q.status = 'approval' AND q.approval_step IN ('department', 'individual')
    """)
    return _all(cursor)


def approval_overdue(cursor, cutoff):
    """Шаг согласующего начался раньше cutoff (сегодня минус срок решения), а о затянувшемся шаге ещё не сообщали.
    Начало шага — step_at; у заявок, отправленных до этого столбца, — приложенный мониторинг или отправка."""
    cursor.execute("""
        SELECT q.id FROM hrp_requests q
         WHERE q.status = 'approval' AND q.approval_step IN ('department', 'individual') AND q.step_notified_at IS NULL
           AND COALESCE(q.step_at, q.monitoring_done_at, q.submitted_at) < %s
         ORDER BY q.id
    """, (cutoff,))
    return [int(row[0]) for row in cursor.fetchall()]


def hr_people(cursor):
    """Сотрудники HR с именами — кого можно назначить ответственным за мониторинг ЗП (то же правило, что hr_user_ids)."""
    ids = hr_user_ids(cursor)
    names = user_names(cursor, ids)
    return sorted(({'id': user_id, 'name': names.get(user_id, '')} for user_id in ids), key=lambda row: row['name'])


def monitoring_overdue(cursor, today):
    """Мониторинг ЗП, у которого прошёл срок, а HR ещё не напоминали."""
    cursor.execute("""
        SELECT q.id FROM hrp_requests q
         WHERE q.status = 'approval' AND q.approval_step = 'monitoring' AND q.monitoring_due < %s
           AND q.monitoring_notified_at IS NULL
         ORDER BY q.id
    """, (today,))
    return [int(row[0]) for row in cursor.fetchall()]


def is_any_approver(cursor, user_id):
    """Стоит ли человек согласующим где-нибудь: в маршруте или в настройках."""
    settings = load_settings(cursor)
    if int(user_id) in {settings.get('default_approver_id'), settings.get('individual_approver_id')}:
        return True
    cursor.execute("SELECT 1 FROM hrp_routes WHERE approver_id = %s LIMIT 1", (int(user_id),))
    return cursor.fetchone() is not None


# ─── Должности (вакансии воронки) ────────────────────────────────────────────

POSITION_COLUMNS = ('staff_type', 'salary', 'salary_min', 'salary_max', 'motivation', 'contract_type', 'schedule',
                    'work_format', 'probation', 'probation_days', 'portrait', 'selection')


def positions(cursor, active_only=False, department_ids=None):
    """Должности. department_ids — только этих отделов и общие (без отдела): главе отдела оклады и мотивация
    чужих отделов не нужны."""
    where, params = [], []
    if active_only:
        where.append("v.is_active")
    if department_ids is not None:
        where.append("(v.department_id IS NULL OR v.department_id = ANY(%s))")
        params.append(_ids(department_ids))
    cursor.execute("""
        SELECT v.id, v.name, v.department_id, d.name AS department_name, v.is_active, v.office_interview,
               """ + ', '.join('v.%s' % column for column in POSITION_COLUMNS) + """
          FROM hiring_vacancies v LEFT JOIN departments d ON d.id = v.department_id
    """ + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY v.position, v.id", params)
    return _all(cursor)


def position(cursor, vacancy_id):
    if not vacancy_id:
        return None
    cursor.execute("""
        SELECT v.id, v.name, v.department_id, d.name AS department_name, v.is_active,
               """ + ', '.join('v.%s' % c for c in POSITION_COLUMNS) + """
          FROM hiring_vacancies v LEFT JOIN departments d ON d.id = v.department_id WHERE v.id = %s
    """, (int(vacancy_id),))
    return _one(cursor)


def update_position(cursor, vacancy_id, fields, now):
    pairs = []
    values = []
    for key in POSITION_COLUMNS + ('name', 'department_id', 'is_active'):
        if key not in fields:
            continue
        value = fields[key]
        if key in ('portrait', 'selection'):
            pairs.append('%s = %%s::jsonb' % key)
            values.append(json.dumps(plain(value or {})))
        else:
            pairs.append('%s = %%s' % key)
            values.append(value)
    if not pairs:
        return 0
    pairs.append('updated_at = %s')
    values.append(now)
    cursor.execute("UPDATE hiring_vacancies SET %s WHERE id = %%s" % ', '.join(pairs), values + [int(vacancy_id)])
    return cursor.rowcount


def create_position(cursor, fields, by, now):
    cursor.execute("""
        INSERT INTO hiring_vacancies (name, department_id, office_interview, position, created_by, created_at, updated_at)
        VALUES (%s, %s, TRUE, COALESCE((SELECT MAX(position) + 1 FROM hiring_vacancies), 0), %s, %s, %s) RETURNING id
    """, (fields['name'], fields.get('department_id'), by, now, now))
    vacancy_id = int(cursor.fetchone()[0])
    update_position(cursor, vacancy_id, {key: fields.get(key) for key in POSITION_COLUMNS}, now)
    return vacancy_id


# ─── Справочники ТЗ 3.1: договоры, чек-листы, сроки и причины увольнения ─────

def contract_types(cursor):
    """Типы договоров (и выключенные — чтобы старые заявки показывали название, а не код)."""
    cursor.execute("""
        SELECT code, short_name AS short, name, is_active FROM hrp_contract_types ORDER BY position, code
    """)
    return _all(cursor)


def save_contract_type(cursor, fields, by, now):
    cursor.execute("""
        INSERT INTO hrp_contract_types (code, short_name, name, is_active, position, updated_by, updated_at)
        VALUES (%s, %s, %s, %s, COALESCE((SELECT MAX(position) + 1 FROM hrp_contract_types), 0), %s, %s)
        ON CONFLICT (code) DO UPDATE SET short_name = EXCLUDED.short_name, name = EXCLUDED.name,
                                         is_active = EXCLUDED.is_active, updated_by = EXCLUDED.updated_by,
                                         updated_at = EXCLUDED.updated_at
    """, (fields['code'], fields['short_name'], fields['name'], fields['is_active'], by, now))


def position_checklists(cursor, vacancy_ids):
    """{vacancy_id: {событие: [пункты]}} — ролевые чек-листы должностей."""
    ids = _ids(vacancy_ids)
    if not ids:
        return {}
    cursor.execute("""
        SELECT c.vacancy_id, c.event, c.department_id, d.name AS department_name, c.text, c.offset_days, c.required
          FROM hrp_position_checklists c LEFT JOIN departments d ON d.id = c.department_id
         WHERE c.vacancy_id = ANY(%s) ORDER BY c.vacancy_id, c.event, c.position, c.id
    """, (ids,))
    result = {}
    for row in _all(cursor):
        events = result.setdefault(int(row.pop('vacancy_id')), {code: [] for code in rules.CHECKLIST_EVENT_CODES})
        events.setdefault(row.pop('event'), []).append(row)
    return result


def replace_position_checklists(cursor, vacancy_id, checklists):
    cursor.execute("DELETE FROM hrp_position_checklists WHERE vacancy_id = %s", (int(vacancy_id),))
    for event, items in (checklists or {}).items():
        for position, item in enumerate(items):
            cursor.execute("""
                INSERT INTO hrp_position_checklists (vacancy_id, event, department_id, text, offset_days, required, position)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (int(vacancy_id), event, item.get('department_id'), item['text'], item['offset_days'], item['required'],
                  position))


def offboarding_steps(cursor):
    cursor.execute("""
        SELECT s.id, s.title, s.executor, s.department_id, d.name AS department_name, s.executor_label, s.offset_days,
               s.contract_types, s.required, s.is_active
          FROM hrp_offboarding_steps s LEFT JOIN departments d ON d.id = s.department_id
         ORDER BY s.position, s.id
    """)
    return _all(cursor)


def offboarding_step(cursor, step_id):
    cursor.execute("SELECT id, title, executor, department_id, executor_label, offset_days, contract_types, required, "
                   "is_active FROM hrp_offboarding_steps WHERE id = %s", (int(step_id),))
    return _one(cursor)


def save_offboarding_step(cursor, step_id, fields, by, now):
    values = (fields['title'], fields['executor'], fields['department_id'], fields['executor_label'], fields['offset_days'],
              list(fields['contract_types']), fields['required'], fields['is_active'], by, now)
    if step_id:
        cursor.execute("""
            UPDATE hrp_offboarding_steps SET title = %s, executor = %s, department_id = %s, executor_label = %s,
                   offset_days = %s, contract_types = %s, required = %s, is_active = %s, updated_by = %s, updated_at = %s
             WHERE id = %s
        """, values + (int(step_id),))
        return int(step_id)
    cursor.execute("""
        INSERT INTO hrp_offboarding_steps (title, executor, department_id, executor_label, offset_days, contract_types,
                                           required, is_active, updated_by, updated_at, position)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE((SELECT MAX(position) + 1 FROM hrp_offboarding_steps), 0))
        RETURNING id
    """, values)
    return int(cursor.fetchone()[0])


def dismissal_reasons(cursor):
    cursor.execute("SELECT id, code, name, initiator, is_active FROM hrp_dismissal_reasons ORDER BY position, id")
    return _all(cursor)


def dismissal_reason(cursor, reason_id):
    cursor.execute("SELECT id, code, name, initiator, is_active FROM hrp_dismissal_reasons WHERE id = %s", (int(reason_id),))
    return _one(cursor)


def save_dismissal_reason(cursor, reason_id, fields, by, now):
    if reason_id:
        cursor.execute("""
            UPDATE hrp_dismissal_reasons SET name = %s, initiator = %s, is_active = %s, updated_by = %s, updated_at = %s
             WHERE id = %s
        """, (fields['name'], fields['initiator'], fields['is_active'], by, now, int(reason_id)))
        return int(reason_id)
    cursor.execute("""
        INSERT INTO hrp_dismissal_reasons (name, initiator, is_active, updated_by, updated_at, position)
        VALUES (%s, %s, %s, %s, %s, COALESCE((SELECT MAX(position) + 1 FROM hrp_dismissal_reasons), 0)) RETURNING id
    """, (fields['name'], fields['initiator'], fields['is_active'], by, now))
    return int(cursor.fetchone()[0])


# ─── Заявки ──────────────────────────────────────────────────────────────────

REQUEST_COLUMNS = (
    'reason', 'status', 'approval_step', 'staff_type', 'company_id', 'department_id', 'vacancy_id', 'city',
    'subdivision', 'manager_id', 'fte_count', 'desired_start', 'contract_type', 'salary', 'salary_min', 'salary_max',
    'variable_part', 'motivation', 'schedule', 'work_format', 'work_address', 'probation', 'probation_days',
    'probation_terms', 'benefits', 'individual_conditions', 'portrait', 'selection', 'observer_ids',
    'replaced_user_id', 'replaced_until', 'search_before_leave', 'same_conditions', 'source_kind', 'source_id',
    'monitoring_hr_id', 'monitoring_due', 'monitoring_min', 'monitoring_max', 'monitoring_comment',
    'monitoring_file_id', 'monitoring_done_at', 'step_approvers', 'sla_days', 'plan_date', 'plan_month', 'plan_id',
    'updated_at', 'submitted_at', 'approved_at', 'in_work_at', 'closed_at', 'cancelled_at', 'cancelled_by',
    'cancel_reason', 'cancelled_from', 'returned_at', 'returned_by', 'returned_comment', 'participant_ids',
    'monitoring_notified_at', 'step_at', 'step_notified_at',
)
_JSON_COLUMNS = ('portrait', 'selection', 'step_approvers')

_REQUEST_SELECT = """
    SELECT q.*, d.name AS department_name, v.name AS vacancy_name, m.name AS manager_name,
           a.name AS created_by_name, c.name AS company_name,
           p.month AS plan_month_value, p.recruiter_id AS plan_recruiter_id, r.name AS plan_recruiter_name,
           p.status AS plan_status, rb.name AS returned_by_name
      FROM hrp_requests q
      LEFT JOIN departments d ON d.id = q.department_id
      LEFT JOIN hiring_vacancies v ON v.id = q.vacancy_id
      LEFT JOIN users m ON m.id = q.manager_id
      LEFT JOIN users a ON a.id = q.created_by
      LEFT JOIN hr_companies c ON c.id = q.company_id
      LEFT JOIN hiring_plans p ON p.id = q.plan_id
      LEFT JOIN users r ON r.id = p.recruiter_id
      LEFT JOIN users rb ON rb.id = q.returned_by
"""


def _company_join_ready(cursor):
    cursor.execute("SELECT to_regclass('hr_companies')")
    return cursor.fetchone()[0] is not None


def _request_sql(cursor):
    if _company_join_ready(cursor):
        return _REQUEST_SELECT
    return _REQUEST_SELECT.replace("c.name AS company_name", "NULL::text AS company_name").replace(
        "LEFT JOIN hr_companies c ON c.id = q.company_id", "")


def get_request(cursor, request_id, for_update=False):
    if for_update:
        cursor.execute("SELECT id FROM hrp_requests WHERE id = %s FOR UPDATE", (int(request_id),))
        if cursor.fetchone() is None:
            return None
    cursor.execute(_request_sql(cursor) + " WHERE q.id = %s", (int(request_id),))
    return _one(cursor)


def insert_request(cursor, fields, by, now):
    columns = ['created_by', 'created_at', 'updated_at']
    values = [int(by), now, now]
    for key in REQUEST_COLUMNS:
        if key in fields and key != 'updated_at':
            columns.append(key)
            values.append(json.dumps(plain(fields[key] or {})) if key in _JSON_COLUMNS else fields[key])
    placeholders = ', '.join('%s::jsonb' if column in _JSON_COLUMNS else '%s' for column in columns)
    cursor.execute("INSERT INTO hrp_requests (%s) VALUES (%s) RETURNING id" % (', '.join(columns), placeholders), values)
    return int(cursor.fetchone()[0])


def update_request(cursor, request_id, fields):
    pairs = []
    values = []
    for key in REQUEST_COLUMNS:
        if key not in fields:
            continue
        if key in _JSON_COLUMNS:
            pairs.append('%s = %%s::jsonb' % key)
            values.append(json.dumps(plain(fields[key] or {})))
        else:
            pairs.append('%s = %%s' % key)
            values.append(fields[key])
    if not pairs:
        return 0
    cursor.execute("UPDATE hrp_requests SET %s WHERE id = %%s" % ', '.join(pairs), values + [int(request_id)])
    return cursor.rowcount


def _scope(ctx_scope):
    """WHERE для списка заявок по охвату зрителя (то же правило, что access.can_view)."""
    if ctx_scope.get('all'):
        return 'TRUE', []
    user_id = int(ctx_scope['user_id'])
    parts = ["q.created_by = %s", "q.manager_id = %s", "%s = ANY(q.observer_ids)", "%s = ANY(q.participant_ids)",
             "EXISTS (SELECT 1 FROM jsonb_each_text(q.step_approvers) e WHERE e.value = %s)",
             "q.current_approver_id = %s"]
    params = [user_id, user_id, user_id, user_id, str(user_id), user_id]
    headed = _ids(ctx_scope.get('headed_ids'))
    if headed:
        parts.append("q.department_id = ANY(%s)")
        params.append(headed)
    if ctx_scope.get('recruiter'):
        parts.append("q.status = ANY(%s)")
        params.append(list(rules.PLANNED_REQUEST_STATUSES))
    return '(' + ' OR '.join(parts) + ')', params


def list_requests(cursor, settings, ctx_scope, *, status_group=None, department_id=None, search=None, limit=200):
    """Заявки для вкладки: текущий согласующий считается здесь же (маршрут отдела, настройки), чтобы
    «Ждут вас» и охват согласующего совпадали с правилом карточки."""
    default = settings.get('default_approver_id')
    individual = settings.get('individual_approver_id') or default
    scope_sql, scope_params = _scope(ctx_scope)
    where = [scope_sql]
    params = list(scope_params)
    if department_id:
        where.append("q.department_id = %s")
        params.append(int(department_id))
    if search:
        where.append("(v.name ILIKE %s OR d.name ILIKE %s OR m.name ILIKE %s OR q.id::text = %s)")
        pattern = '%' + str(search).strip() + '%'
        params.extend([pattern, pattern, pattern, str(search).strip()])
    if status_group:
        where.append("q.status = ANY(%s)")
        params.append(list(status_group))
    company_join = _company_join_ready(cursor)
    cursor.execute("""
        WITH base AS (
            SELECT q.*,
                   CASE WHEN q.status = 'approval' AND q.approval_step = 'department'
                             THEN COALESCE((SELECT r.approver_id FROM hrp_routes r WHERE r.department_id = q.department_id), %s)
                        WHEN q.status = 'approval' AND q.approval_step = 'individual' THEN %s
                   END AS current_approver_id
              FROM hrp_requests q
        )
        SELECT q.id, q.reason, q.status, q.approval_step, q.staff_type, q.department_id, d.name AS department_name,
               q.vacancy_id, v.name AS vacancy_name, q.city, q.fte_count, q.manager_id, m.name AS manager_name,
               q.created_by, q.created_at, q.submitted_at, q.approved_at, q.plan_date, q.plan_id, q.observer_ids,
               q.individual_conditions, q.current_approver_id, q.step_approvers, q.desired_start, q.updated_at,
               q.replaced_user_id, q.monitoring_hr_id, q.returned_at, q.participant_ids, """ + ("c.name" if company_join else "NULL::text") + """ AS company_name,
               p.recruiter_id AS plan_recruiter_id, ru.name AS plan_recruiter_name
          FROM base q
          LEFT JOIN departments d ON d.id = q.department_id
          LEFT JOIN hiring_vacancies v ON v.id = q.vacancy_id
          LEFT JOIN users m ON m.id = q.manager_id
          """ + ("LEFT JOIN hr_companies c ON c.id = q.company_id" if company_join else "") + """
          LEFT JOIN hiring_plans p ON p.id = q.plan_id
          LEFT JOIN users ru ON ru.id = p.recruiter_id
         WHERE """ + ' AND '.join(where) + """
         ORDER BY q.updated_at DESC, q.id DESC
         LIMIT %s
    """, [default, individual] + params + [int(limit)])
    return _all(cursor)


def add_event(cursor, request_id, kind, actor_id, actor_name, now, comment=None, payload=None):
    cursor.execute("""
        INSERT INTO hrp_request_events (request_id, kind, actor_id, actor_name, comment, payload, created_at)
        VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s) RETURNING id
    """, (int(request_id), kind, actor_id, (actor_name or '')[:200] or None, comment,
          json.dumps(plain(payload or {})), now))
    return int(cursor.fetchone()[0])


def events(cursor, request_id):
    cursor.execute("""
        SELECT id, kind, actor_id, actor_name, comment, payload, created_at
          FROM hrp_request_events WHERE request_id = %s ORDER BY id
    """, (int(request_id),))
    return _all(cursor)


# ─── Штатные единицы ─────────────────────────────────────────────────────────

def create_fte(cursor, request, count, status, now):
    ids = []
    for _ in range(int(count or 0)):
        cursor.execute("""
            INSERT INTO hrp_fte (request_id, vacancy_id, department_id, company_id, city, status, created_at, status_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
        """, (request['id'], request.get('vacancy_id'), request.get('department_id'), request.get('company_id'),
              request.get('city'), status, now, now))
        ids.append(int(cursor.fetchone()[0]))
    return ids


def fte_of_request(cursor, request_id):
    cursor.execute("""
        SELECT f.id, f.status, f.employee_user_id, u.name AS employee_name, f.status_at
          FROM hrp_fte f LEFT JOIN users u ON u.id = f.employee_user_id
         WHERE f.request_id = %s ORDER BY f.id
    """, (int(request_id),))
    return _all(cursor)


# ─── Файлы ───────────────────────────────────────────────────────────────────

def add_file(cursor, request_id, kind, blob_path, file_name, content_type, size_bytes, by, now):
    cursor.execute("""
        INSERT INTO hrp_files (request_id, kind, blob_path, file_name, content_type, size_bytes, uploaded_by, uploaded_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
    """, (int(request_id), kind, blob_path, file_name[:255], content_type, size_bytes, by, now))
    return int(cursor.fetchone()[0])


def get_file(cursor, file_id):
    cursor.execute("""
        SELECT id, request_id, kind, blob_path, file_name, content_type, size_bytes, uploaded_by, uploaded_at
          FROM hrp_files WHERE id = %s
    """, (int(file_id),))
    return _one(cursor)


# ─── План найма (месячная задача, hiring_plans) ─────────────────────────────

def plan_for_key(cursor, month, vacancy_id, department_id, by, now):
    """ФТ-6: месячная задача по ключу «должность + отдел + месяц» — найти или завести. Замок на ключ до
    конца транзакции: две заявки, утверждённые разом, не заведут две задачи. Если по ключу уже есть
    несколько планов (заведены руками до очереди 1), берётся первый — не отменённый."""
    cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",
                   ('hiring_plan:%s:%s:%s' % (month.isoformat(), vacancy_id, department_id),))
    # Живая задача месяца — та же; закрытую или отменённую задачу ИЗ ЗАЯВОК (не перенесённую) — открываем заново:
    # на ключ «должность + отдел + месяц» задача одна (ТЗ 3.4). Перенесённая — история прошлого месяца, в неё не
    # кладём; ручную задачу, которую HR отменил, не оживляем — заявке заводится своя.
    cursor.execute("""
        SELECT id, recruiter_id, status, plan_fte, planned_date FROM hiring_plans p
         WHERE month = %s AND vacancy_id = %s AND department_id = %s AND carried_to IS NULL
           AND (COALESCE(status, 'open') IN ('open', 'selection', 'offer', 'paused')
                OR EXISTS (SELECT 1 FROM hiring_plan_items i WHERE i.plan_id = p.id))
         ORDER BY (COALESCE(status, 'open') IN ('open', 'selection', 'offer', 'paused')) DESC, id
         LIMIT 1 FOR UPDATE
    """, (month, int(vacancy_id), int(department_id)))
    row = _one(cursor)
    if row and (row.get('status') or 'open') in ('closed', 'cancelled'):
        # Срок и отметка «о просрочке сообщили» были у прежних заявок: новая начинает задачу со своего срока.
        cursor.execute("""
            UPDATE hiring_plans SET status = 'open', status_reason = NULL, status_at = %s, updated_at = %s,
                                    planned_date = NULL, sla_notified_at = NULL
             WHERE id = %s
        """, (now, now, int(row['id'])))
        row.update(status='open', planned_date=None)
    if row:
        return row, False
    cursor.execute("""
        INSERT INTO hiring_plans (month, vacancy_id, department_id, plan_fte, status, status_at, created_by,
                                  created_at, updated_at)
        VALUES (%s, %s, %s, 0, 'open', %s, %s, %s, %s)
        RETURNING id, recruiter_id, status, plan_fte, planned_date
    """, (month, int(vacancy_id), int(department_id), now, by, now, now))
    return _one(cursor), True


def add_plan_item(cursor, plan_id, request_id, kind, fte, due_date, now, from_plan_id=None):
    """Строка плана и план задачи: FTE прибавляются, срок закрытия — самая ранняя плановая дата (ТЗ 3.4)."""
    cursor.execute("""
        INSERT INTO hiring_plan_items (plan_id, request_id, kind, fte, from_plan_id, due_date, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id
    """, (int(plan_id), request_id, kind, fte, from_plan_id, due_date, now))
    item_id = int(cursor.fetchone()[0])
    cursor.execute("""
        UPDATE hiring_plans
           SET plan_fte = plan_fte + %s,
               planned_date = CASE WHEN %s::date IS NULL THEN planned_date
                                   WHEN planned_date IS NULL OR %s::date < planned_date THEN %s::date
                                   ELSE planned_date END,
               updated_at = %s
         WHERE id = %s
    """, (fte, due_date, due_date, due_date, now, int(plan_id)))
    return item_id


def cancel_plan_items(cursor, request_id, now, keep=0):
    """Отменённая заявка уходит из ЖИВОЙ месячной задачи: её строки гаснут, план уменьшается, срок задачи
    пересчитывается по оставшимся строкам. Закрытые и перенесённые месяцы — история, их не трогаем.
    keep — сколько FTE заявки в этой задаче уже закрыл факт найма: они остаются в плане (человек вышел), иначе его
    найм достался бы другой заявке, а занятая штатная единица осталась бы и у этой."""
    cursor.execute("""
        SELECT i.id, i.plan_id, i.fte FROM hiring_plan_items i JOIN hiring_plans p ON p.id = i.plan_id
         WHERE i.request_id = %s AND i.cancelled_at IS NULL
           AND p.carried_to IS NULL AND COALESCE(p.status, 'open') <> 'closed'
         ORDER BY i.id
    """, (int(request_id),))
    rows = cursor.fetchall()
    left = max(float(keep or 0), 0.0)
    plans = []
    for item_id, plan_id, fte in rows:
        fte = float(fte or 0)
        stay = min(fte, left)
        left -= stay
        if stay > 0:
            cursor.execute("UPDATE hiring_plan_items SET fte = %s WHERE id = %s", (stay, int(item_id)))
        else:
            cursor.execute("UPDATE hiring_plan_items SET cancelled_at = %s WHERE id = %s", (now, int(item_id)))
        if fte - stay > 0:
            cursor.execute("UPDATE hiring_plans SET plan_fte = GREATEST(plan_fte - %s, 0), updated_at = %s WHERE id = %s",
                           (fte - stay, now, int(plan_id)))
        if plan_id not in plans:
            plans.append(plan_id)
    for plan_id in plans:
        recompute_plan(cursor, plan_id, now)
    return len(rows)


def recompute_plan(cursor, plan_id, now):
    """Срок месячной задачи из заявок — самая ранняя дата строк ДЕЙСТВУЮЩИХ заявок (и строк без заявки): срок
    выполненной или отменённой заявки задачу больше не держит. Срок сдвинулся позже — отметка «о просрочке
    сообщили» снимается: о новом сроке скажем, когда пройдёт и он. Действующих строк нет и план пуст — задача
    «Отменена» с причиной: искать людей больше не под что."""
    cursor.execute("""
        SELECT MIN(COALESCE(i.due_date, q.plan_date)), COUNT(*)
          FROM hiring_plan_items i LEFT JOIN hrp_requests q ON q.id = i.request_id
         WHERE i.plan_id = %s AND i.cancelled_at IS NULL
           AND (i.request_id IS NULL OR q.status IN ('approved', 'in_work'))
    """, (int(plan_id),))
    due, alive = cursor.fetchone()
    if alive:
        cursor.execute("""
            UPDATE hiring_plans
               SET sla_notified_at = CASE WHEN %s::date > planned_date THEN NULL ELSE sla_notified_at END,
                   planned_date = COALESCE(%s::date, planned_date), updated_at = %s
             WHERE id = %s
        """, (due, due, now, int(plan_id)))
        return
    cursor.execute("""
        UPDATE hiring_plans SET status = 'cancelled', status_reason = 'Все заявки задачи отменены', status_at = %s,
                                updated_at = %s
         WHERE id = %s AND plan_fte <= 0 AND COALESCE(status, 'open') IN ('open', 'selection', 'offer', 'paused')
    """, (now, now, int(plan_id)))


def lock_plan_requests(cursor, plan_id):
    """Замки на заявки задачи — РАНЬШЕ замка самой задачи. Решение и отмена заявки берут заявку, потом задачу;
    ночные задачи и смена статуса задачи — в том же порядке, иначе взаимная блокировка (алерт PostgresDeadlocks)."""
    cursor.execute("SELECT id FROM hrp_requests WHERE plan_id = %s ORDER BY id FOR UPDATE", (int(plan_id),))
    return [int(row[0]) for row in cursor.fetchall()]


def request_items_fte(cursor, plan_id):
    """FTE живых строк задачи, привязанных к заявкам: ниже этого план задачи руками не опускают."""
    cursor.execute("""
        SELECT COALESCE(SUM(fte), 0) FROM hiring_plan_items
         WHERE plan_id = %s AND cancelled_at IS NULL AND request_id IS NOT NULL
    """, (int(plan_id),))
    return float(cursor.fetchone()[0] or 0)


def plan_has_items(cursor, plan_id):
    """Были ли у задачи строки из заявок — хоть когда-то (и отменённые): такую задачу руками не удаляют."""
    cursor.execute("SELECT 1 FROM hiring_plan_items WHERE plan_id = %s LIMIT 1", (int(plan_id),))
    return cursor.fetchone() is not None


def request_plan_items(cursor, plan_id):
    """{request_id: FTE} живых строк задачи по заявкам и FTE строк без заявки."""
    cursor.execute("""
        SELECT request_id, SUM(fte) FROM hiring_plan_items
         WHERE plan_id = %s AND cancelled_at IS NULL GROUP BY request_id
    """, (int(plan_id),))
    per_request, loose = {}, 0.0
    for request_id, fte in cursor.fetchall():
        if request_id:
            per_request[int(request_id)] = float(fte or 0)
        else:
            loose += float(fte or 0)
    return per_request, loose


def live_request_plan(cursor, month, vacancy_id, department_id):
    """Задача из заявок на ключ «должность + отдел + месяц» (не отменённая и не перенесённая) — её id или None."""
    cursor.execute("""
        SELECT p.id FROM hiring_plans p
         WHERE p.month = %s AND p.vacancy_id = %s AND p.department_id = %s AND p.carried_to IS NULL
           AND COALESCE(p.status, 'open') <> 'cancelled'
           AND EXISTS (SELECT 1 FROM hiring_plan_items i WHERE i.plan_id = p.id AND i.cancelled_at IS NULL)
         ORDER BY p.id LIMIT 1
    """, (month, int(vacancy_id), int(department_id)))
    row = cursor.fetchone()
    return int(row[0]) if row else None


def occupy_fte(cursor, request_id, target, now):
    """Занятые штатные единицы заявки — до target: факт найма задачи, распределённый на заявку. Идемпотентно:
    уже занятые второй раз не считаются."""
    cursor.execute("SELECT COUNT(*) FROM hrp_fte WHERE request_id = %s AND status = 'occupied'", (int(request_id),))
    more = int(target or 0) - int(cursor.fetchone()[0] or 0)
    if more <= 0:
        return 0
    cursor.execute("""
        UPDATE hrp_fte SET status = 'occupied', status_at = %s
         WHERE id IN (SELECT id FROM hrp_fte WHERE request_id = %s AND status IN ('planned', 'open') ORDER BY id LIMIT %s)
    """, (now, int(request_id), more))
    return cursor.rowcount


def set_fte_status_for_request(cursor, request_id, status, now, only_statuses=None):
    where = ["request_id = %s"]
    params = [status, now, int(request_id)]
    if only_statuses:
        where.append("status = ANY(%s)")
        params.append(list(only_statuses))
    cursor.execute("UPDATE hrp_fte SET status = %s, status_at = %s WHERE " + ' AND '.join(where), params)
    return cursor.rowcount


# ─── Закрытие без нового кандидата (ФТ-47) ───────────────────────────────────

def employees_search(cursor, words, *, working_only, limit=rules.EMPLOYEE_SEARCH_LIMIT):
    """Сотрудники «по первым буквам ФИО»: каждое слово запроса — начало какого-нибудь слова имени (ё = е). Внутренний
    ресурс — только работающие; бывший сотрудник — любые (уволенного могли уже вернуть в штат)."""
    if not words:
        return []
    where = ["u.name IS NOT NULL"]
    params = []
    for word in words:
        # Знаки шаблона LIKE в запросе — буквально: «%а» не должно искать «содержит а», «__» — кого угодно.
        word = word.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        where.append("(replace(lower(u.name), 'ё', 'е') LIKE %s ESCAPE '\\' "
                     "OR replace(lower(u.name), 'ё', 'е') LIKE %s ESCAPE '\\')")
        params.extend([word + '%', '% ' + word + '%'])
    if working_only:
        where.append("COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')")
    cursor.execute("""
        SELECT u.id, u.name, d.name AS department_name,
               COALESCE(u.status, 'working') IN ('fired', 'dismissal') AS fired
          FROM users u LEFT JOIN departments d ON d.id = u.department_id
         WHERE """ + ' AND '.join(where) + """
         ORDER BY (COALESCE(u.status, 'working') IN ('fired', 'dismissal')), u.name
         LIMIT %s
    """, params + [int(limit)])
    return _all(cursor)


def employee(cursor, user_id):
    cursor.execute("""
        SELECT u.id, u.name, COALESCE(u.status, 'working') IN ('fired', 'dismissal') AS fired
          FROM users u WHERE u.id = %s
    """, (int(user_id),))
    return _one(cursor)


def take_open_fte(cursor, request_id, employee_id, now):
    """Свободная штатная единица заявки — «Занята» этим сотрудником. None — свободных нет."""
    cursor.execute("""
        UPDATE hrp_fte SET status = 'occupied', employee_user_id = %s, status_at = %s
         WHERE id = (SELECT id FROM hrp_fte WHERE request_id = %s AND status IN ('planned', 'open')
                      ORDER BY id LIMIT 1)
        RETURNING id
    """, (int(employee_id), now, int(request_id)))
    row = cursor.fetchone()
    return int(row[0]) if row else None


def free_fte(cursor, fte_id, employee_id, now):
    """Отменили закрытие сотрудником — его штатная единица снова «Открыта»."""
    cursor.execute("""
        UPDATE hrp_fte SET status = 'open', employee_user_id = NULL, status_at = %s
         WHERE id = %s AND status = 'occupied' AND employee_user_id = %s
    """, (now, int(fte_id), int(employee_id)))
    return cursor.rowcount


def add_internal_closure(cursor, request_id, plan_id, fte_id, variant, employee_id, comment, by, now):
    cursor.execute("""
        INSERT INTO hrp_internal_closures (request_id, plan_id, fte_id, variant, employee_user_id, comment, created_by,
                                           created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
    """, (int(request_id), plan_id, fte_id, variant, int(employee_id), comment, int(by), now))
    return int(cursor.fetchone()[0])


def internal_closure(cursor, closure_id, for_update=False):
    cursor.execute("""
        SELECT id, request_id, plan_id, fte_id, variant, employee_user_id, cancelled_at
          FROM hrp_internal_closures WHERE id = %s""" + (" FOR UPDATE" if for_update else ""), (int(closure_id),))
    return _one(cursor)


def cancel_internal_closure(cursor, closure_id, by, reason, now):
    cursor.execute("""
        UPDATE hrp_internal_closures SET cancelled_at = %s, cancelled_by = %s, cancel_reason = %s
         WHERE id = %s AND cancelled_at IS NULL
    """, (now, int(by), reason, int(closure_id)))
    return cursor.rowcount


def request_closures(cursor, request_id):
    """Закрытия заявки без нового кандидата — для карточки (и отменённые: история)."""
    cursor.execute("""
        SELECT c.id, c.variant, c.employee_user_id, e.name AS employee_name, c.comment, c.plan_id, c.created_at,
               a.name AS created_by_name, c.cancelled_at, c.cancel_reason
          FROM hrp_internal_closures c
          LEFT JOIN users e ON e.id = c.employee_user_id
          LEFT JOIN users a ON a.id = c.created_by
         WHERE c.request_id = %s ORDER BY c.id
    """, (int(request_id),))
    return _all(cursor)


def employee_closes_active(cursor, plan_id, employee_id):
    """Сотрудник уже закрыл место: в этой месячной задаче (любой её заявки) или в другой действующей заявке."""
    cursor.execute("""
        SELECT 1 FROM hrp_internal_closures c JOIN hrp_requests q ON q.id = c.request_id
         WHERE c.employee_user_id = %s AND c.cancelled_at IS NULL
           AND (c.plan_id = %s OR q.status IN ('approved', 'in_work'))
         LIMIT 1
    """, (int(employee_id), plan_id))
    return cursor.fetchone() is not None


def internal_closures_by_request(cursor, plan_id):
    """{request_id: сколько FTE заявки закрыто сотрудниками в этой задаче} — засчитываются своей заявке первыми."""
    cursor.execute("""
        SELECT request_id, COUNT(*) FROM hrp_internal_closures
         WHERE plan_id = %s AND cancelled_at IS NULL GROUP BY request_id
    """, (int(plan_id),))
    return {int(request_id): int(count) for request_id, count in cursor.fetchall()}


def plan(cursor, plan_id, for_update=False):
    cursor.execute("""
        SELECT p.id, p.month, p.vacancy_id, v.name AS vacancy_name, p.department_id, d.name AS department_name,
               p.recruiter_id, r.name AS recruiter_name, p.plan_fte, p.planned_date, p.comment, p.status,
               p.status_reason, p.status_at, p.carried_to, p.sla_notified_at
          FROM hiring_plans p
          LEFT JOIN hiring_vacancies v ON v.id = p.vacancy_id
          LEFT JOIN departments d ON d.id = p.department_id
          LEFT JOIN users r ON r.id = p.recruiter_id
         WHERE p.id = %s""" + (" FOR UPDATE OF p" if for_update else ""), (int(plan_id),))
    return _one(cursor)


def plan_items(cursor, plan_ids):
    """{plan_id: [строки плана]} — структура месячной задачи."""
    ids = _ids(plan_ids)
    if not ids:
        return {}
    cursor.execute("""
        SELECT i.id, i.plan_id, i.request_id, i.kind, i.fte, i.from_plan_id, i.created_at
          FROM hiring_plan_items i WHERE i.plan_id = ANY(%s) AND i.cancelled_at IS NULL ORDER BY i.id
    """, (ids,))
    result = {}
    for row in _all(cursor):
        result.setdefault(int(row['plan_id']), []).append(row)
    return result


def plan_requests(cursor, plan_id, active_only=False):
    """Заявки месячной задачи. active_only — только действующие («Утверждена», «В работе»): фоновые задачи и смена
    статуса задачи не пишут в журнал отменённых и закрытых заявок."""
    cursor.execute("""
        SELECT q.id, q.status, q.reason, q.fte_count, q.plan_date, q.department_id, d.name AS department_name,
               v.name AS vacancy_name, m.name AS manager_name, q.created_by, q.manager_id, q.observer_ids
          FROM hrp_requests q
          LEFT JOIN departments d ON d.id = q.department_id
          LEFT JOIN hiring_vacancies v ON v.id = q.vacancy_id
          LEFT JOIN users m ON m.id = q.manager_id
         WHERE q.plan_id = %s""" + (" AND q.status IN ('approved', 'in_work')" if active_only else "") + """
         ORDER BY q.plan_date NULLS LAST, q.id
    """, (int(plan_id),))
    return _all(cursor)


def set_plan_status(cursor, plan_id, status, reason, by, now):
    cursor.execute("""
        UPDATE hiring_plans SET status = %s, status_reason = %s, status_at = %s, status_by = %s, updated_at = %s
         WHERE id = %s
    """, (status, reason, now, by, now, int(plan_id)))
    return cursor.rowcount


def approved_requests_of_plan(cursor, plan_id):
    cursor.execute("SELECT id FROM hrp_requests WHERE plan_id = %s AND status = 'approved' ORDER BY id FOR UPDATE",
                   (int(plan_id),))
    return [int(row[0]) for row in cursor.fetchall()]


def plan_fact(cursor, plan_row):
    """Факт месячной задачи: найм из воронки (plan_hires) и FTE, закрытые внутренним ресурсом или бывшим сотрудником
    (ФТ-47: «закрытая так FTE засчитывается в факт месячной задачи»)."""
    return plan_hires(cursor, plan_row) + sum(internal_closures_by_request(cursor, plan_row['id']).values())


def plan_hires(cursor, plan_row):
    """Найм из воронки — то же правило, что у рабочего стола воронки (hiring/routes.py: desk):
    кандидаты «Отработал 7 дней» месяца по вакансии, отделу и (если назначен) рекрутеру плана."""
    month = plan_row['month']
    start = datetime(month.year, month.month, 1)
    nxt = rules.next_month(month)
    end = datetime(nxt.year, nxt.month, 1)
    where = ["c.stage = 'hired'", "c.hired_at >= %s", "c.hired_at < %s"]
    params = [start, end]
    if plan_row.get('vacancy_id'):
        where.append("c.vacancy_id = %s")
        params.append(int(plan_row['vacancy_id']))
    if plan_row.get('department_id'):
        where.append("COALESCE(v.department_id, g.department_id) = %s")
        params.append(int(plan_row['department_id']))
    if plan_row.get('recruiter_id'):
        where.append("c.recruiter_id = %s")
        params.append(int(plan_row['recruiter_id']))
    cursor.execute("""
        SELECT COUNT(*) FROM hiring_cards c
          LEFT JOIN hiring_vacancies v ON v.id = c.vacancy_id
          LEFT JOIN hiring_groups g ON g.id = c.group_id
         WHERE """ + ' AND '.join(where), params)
    return int(cursor.fetchone()[0] or 0)


def active_request_plans(cursor):
    """Живые месячные задачи из заявок — каждую ночь сверяются с фактом: выполненная закрывается сразу."""
    cursor.execute("""
        SELECT p.id FROM hiring_plans p
         WHERE p.carried_to IS NULL AND COALESCE(p.status, 'open') IN ('open', 'selection', 'offer')
           AND EXISTS (SELECT 1 FROM hiring_plan_items i WHERE i.plan_id = p.id AND i.cancelled_at IS NULL)
         ORDER BY p.id
    """)
    return [int(row[0]) for row in cursor.fetchall()]


def plans_to_carry(cursor, before_month):
    """ФТ-7: месячные задачи из заявок, у которых месяц прошёл, остаток не перенесён и задача не отменена."""
    cursor.execute("""
        SELECT p.id FROM hiring_plans p
         WHERE p.month < %s AND p.carried_to IS NULL
           AND COALESCE(p.status, 'open') IN ('open', 'selection', 'offer')
           AND EXISTS (SELECT 1 FROM hiring_plan_items i WHERE i.plan_id = p.id)
         ORDER BY p.month, p.id
    """, (before_month,))
    return [int(row[0]) for row in cursor.fetchall()]


def plans_sla_overdue(cursor, today):
    """А-4: просроченные месячные задачи из заявок, о которых ещё не сообщали."""
    cursor.execute("""
        SELECT p.id FROM hiring_plans p
         WHERE p.planned_date < %s AND p.sla_notified_at IS NULL AND p.carried_to IS NULL
           AND COALESCE(p.status, 'open') IN ('open', 'selection', 'offer')
           AND EXISTS (SELECT 1 FROM hiring_plan_items i WHERE i.plan_id = p.id)
         ORDER BY p.id
    """, (today,))
    return [int(row[0]) for row in cursor.fetchall()]


def mark_plan_sla_notified(cursor, plan_id, now):
    cursor.execute("UPDATE hiring_plans SET sla_notified_at = %s WHERE id = %s", (now, int(plan_id)))


def set_plan_carried(cursor, plan_id, to_plan_id, by, now):
    cursor.execute("""
        UPDATE hiring_plans SET carried_to = %s, status = 'closed', status_reason = 'Остаток перенесён',
                                status_at = %s, status_by = %s, updated_at = %s
         WHERE id = %s
    """, (int(to_plan_id), now, by, now, int(plan_id)))


def plans_summary(cursor, plan_ids):
    """Статус и структура для строк плана найма (настройки воронки, рабочий стол)."""
    ids = _ids(plan_ids)
    if not ids:
        return {}
    items = plan_items(cursor, ids)
    cursor.execute("""
        SELECT p.id, p.status, p.status_reason, p.carried_to,
               (SELECT COUNT(*) FROM hrp_requests q WHERE q.plan_id = p.id) AS requests,
               (SELECT COUNT(*) FROM hrp_internal_closures c WHERE c.plan_id = p.id AND c.cancelled_at IS NULL)
                   AS internal_closed
          FROM hiring_plans p WHERE p.id = ANY(%s)
    """, (ids,))
    result = {}
    for row in _all(cursor):
        numbers = rules.monthly_numbers(items.get(int(row['id']), []))
        result[int(row['id'])] = {
            'status': row['status'] or rules.M_OPEN,
            'status_reason': row['status_reason'],
            'carried_to': row['carried_to'],
            'requests': int(row['requests'] or 0),
            'structure': numbers['structure'],
            'from_requests': bool(items.get(int(row['id']))),
            # ФТ-47: FTE, закрытые сотрудниками, — в факте задачи (рабочий стол прибавляет их к найму из воронки).
            'internal_closed': int(row['internal_closed'] or 0),
        }
    return result


# ─── Подзадачи месячной задачи (ФТ-8) ────────────────────────────────────────

_SUBTASK_SELECT = """
    SELECT s.id, s.plan_id, s.kind, s.title, s.assignee_id, a.name AS assignee_name, s.due_date, s.status, s.done_at,
           d.name AS done_by_name, s.created_by, s.created_at, s.overdue_notified_at
      FROM hrp_plan_subtasks s
      LEFT JOIN users a ON a.id = s.assignee_id
      LEFT JOIN users d ON d.id = s.done_by
"""


def plan_subtasks(cursor, plan_id):
    cursor.execute(_SUBTASK_SELECT + " WHERE s.plan_id = %s ORDER BY s.id", (int(plan_id),))
    return _all(cursor)


def plan_subtask(cursor, subtask_id, for_update=False):
    if for_update:
        cursor.execute("SELECT id FROM hrp_plan_subtasks WHERE id = %s FOR UPDATE", (int(subtask_id),))
        if cursor.fetchone() is None:
            return None
    cursor.execute(_SUBTASK_SELECT + " WHERE s.id = %s", (int(subtask_id),))
    return _one(cursor)


def count_subtasks(cursor, plan_id):
    cursor.execute("SELECT COUNT(*) FROM hrp_plan_subtasks WHERE plan_id = %s", (int(plan_id),))
    return int(cursor.fetchone()[0])


def add_subtask(cursor, plan_id, fields, by, now):
    cursor.execute("""
        INSERT INTO hrp_plan_subtasks (plan_id, kind, title, assignee_id, due_date, status, created_by, created_at,
                                       updated_at)
        VALUES (%s, %s, %s, %s, %s, 'open', %s, %s, %s) RETURNING id
    """, (int(plan_id), fields['kind'], fields['title'], fields.get('assignee_id'), fields.get('due_date'), int(by),
          now, now))
    return int(cursor.fetchone()[0])


def update_subtask(cursor, subtask_id, fields):
    allowed = ('title', 'assignee_id', 'due_date', 'status', 'done_at', 'done_by', 'updated_at', 'overdue_notified_at')
    pairs = [('%s = %%s' % key, fields[key]) for key in allowed if key in fields]
    if not pairs:
        return 0
    cursor.execute("UPDATE hrp_plan_subtasks SET %s WHERE id = %%s" % ', '.join(pair for pair, _value in pairs),
                   [value for _pair, value in pairs] + [int(subtask_id)])
    return cursor.rowcount


def subtask_people(cursor, recruiter_id=None):
    """Кому поручают подзадачи месячной задачи: её рекрутеру и сотрудникам HR — у них задача открывается (рабочий стол,
    «Настройки → План найма»). Чужой рекрутер свою подзадачу в чужой задаче не нашёл бы."""
    ids = hr_user_ids(cursor) + ([int(recruiter_id)] if recruiter_id else [])
    cursor.execute("""
        SELECT u.id, u.name FROM users u
         WHERE u.id = ANY(%s) AND COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')
         ORDER BY u.name
    """, (ids,))
    return _all(cursor)


def is_plan_subtask_assignee(cursor, plan_id, user_id):
    cursor.execute("SELECT 1 FROM hrp_plan_subtasks WHERE plan_id = %s AND assignee_id = %s AND status <> 'cancelled' LIMIT 1",
                   (int(plan_id), int(user_id)))
    return cursor.fetchone() is not None


def move_open_subtasks(cursor, from_plan_id, to_plan_id, now):
    """Перенос остатка (ФТ-7): открытые подзадачи — в задачу следующего месяца вместе с ним."""
    cursor.execute("""
        UPDATE hrp_plan_subtasks SET plan_id = %s, updated_at = %s WHERE plan_id = %s AND status = 'open'
    """, (int(to_plan_id), now, int(from_plan_id)))
    return cursor.rowcount


def reassign_open_subtasks(cursor, plan_id, from_user_id, to_user_id, now):
    """Сменили рекрутера задачи — его открытые подзадачи переходят новому (прежний задачу больше не откроет)."""
    cursor.execute("""
        UPDATE hrp_plan_subtasks SET assignee_id = %s, overdue_notified_at = NULL, updated_at = %s
         WHERE plan_id = %s AND assignee_id = %s AND status = 'open'
    """, (int(to_user_id), now, int(plan_id), int(from_user_id)))
    return cursor.rowcount


def subtasks_overdue(cursor, today):
    """Открытые подзадачи с прошедшим сроком, о которых исполнителю ещё не напоминали (ТЗ 6)."""
    cursor.execute("""
        SELECT s.id FROM hrp_plan_subtasks s
         WHERE s.status = 'open' AND s.due_date < %s AND s.overdue_notified_at IS NULL AND s.assignee_id IS NOT NULL
         ORDER BY s.id
    """, (today,))
    return [int(row[0]) for row in cursor.fetchall()]


# ─── Колокол (hiring_notifications) ──────────────────────────────────────────

def push(cursor, user_ids, kind, title, body, request_id, now, tone='default', dedupe_key=None):
    """Строка колокола воронки со ссылкой на заявку (sources.py: hiring → target «request:<id>»)."""
    created = 0
    for user_id in _ids(user_ids):
        cursor.execute("""
            INSERT INTO hiring_notifications (user_id, card_id, request_id, kind, title, body, tone, dedupe_key, created_at)
            VALUES (%s, NULL, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (user_id, dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING
        """, (user_id, request_id, kind, str(title or '')[:200], body, 'warning' if tone == 'warning' else 'default',
              dedupe_key, now))
        created += cursor.rowcount
    return created


def mark_request_seen(cursor, user_id, request_id, now):
    cursor.execute("""
        UPDATE hiring_notifications SET read_at = %s WHERE user_id = %s AND request_id = %s AND read_at IS NULL
    """, (now, int(user_id), int(request_id)))
    return cursor.rowcount


def telegram_chats(cursor, ids):
    ids = _ids(ids)
    if not ids:
        return {}
    cursor.execute("SELECT id, telegram_id FROM users WHERE id = ANY(%s) AND telegram_id IS NOT NULL", (ids,))
    return {int(user_id): int(chat_id) for user_id, chat_id in cursor.fetchall()}
