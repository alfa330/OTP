# -*- coding: utf-8 -*-
"""SQL вкладки «Нелинейные вакансии» (hiring/nonlinear.py). Время в таблицах — наивное время Алматы.

Функции принимают готовый курсор и не коммитят: транзакцией управляет сервис (nl_service.py).
"""

import json

from . import nonlinear as nl

# Поля вакансии, которые пишет форма (остальные — статус, закрытие, связь с hh — пишут свои операции).
VACANCY_FIELDS = (
    'title', 'company_id', 'city', 'department_id', 'category', 'kind', 'headcount', 'manager_id', 'recruiter_id',
    'replaced_user_id', 'replaced_name', 'leave_reason', 'leave_note', 'left_at', 'ceo_approved', 'opened_at',
    'plan_days', 'probation_months', 'description', 'portrait', 'requirements', 'posting_url',
)
VACANCY_WRITABLE = VACANCY_FIELDS + ('status', 'closed_at', 'close_comment', 'hh_vacancy_id', 'hh_vacancy_name',
                                     'hh_linked_at', 'updated_at')
# Прежние отклики вакансии hh: счёт мостом и решение «перенести / не переносить» — пишут свои операции.
BACKLOG_FIELDS = ('hh_backlog_task_id', 'hh_backlog_since', 'hh_backlog_count', 'hh_backlog_at', 'hh_backlog_error',
                  'hh_backfill_at', 'hh_backfill_by', 'hh_backfill_skipped_at', 'hh_backfill_done_at')
VACANCY_WRITABLE = VACANCY_WRITABLE + BACKLOG_FIELDS
CANDIDATE_WRITABLE = (
    'full_name', 'phone', 'phone_key', 'email', 'city', 'source', 'source_note', 'resume_url', 'file_path', 'file_name',
    'file_type', 'file_size', 'received_at', 'stage', 'phone_at', 'hr_at', 'recommended_at', 'offer_at', 'offer_answer',
    'offer_answer_at', 'start_date', 'probation_end', 'probation_result', 'probation_at', 'rejected_at', 'reject_side',
    'reject_reason', 'reject_note', 'reject_stage', 'comment', 'seen_at', 'updated_at',
)


def _all(cursor):
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _one(cursor):
    row = cursor.fetchone()
    if row is None:
        return None
    columns = [column[0] for column in cursor.description]
    return dict(zip(columns, row))


def _table_exists(cursor, name):
    cursor.execute("SELECT to_regclass(%s) IS NOT NULL", (name,))
    return bool(cursor.fetchone()[0])


# ─── Доступ ──────────────────────────────────────────────────────────────────

def has_access(cursor, user_id):
    cursor.execute("SELECT 1 FROM hiring_nl_people WHERE user_id = %s", (int(user_id),))
    return cursor.fetchone() is not None


def access_people(cursor):
    """Кому открыта вкладка — с отделом и тем, кто открыл."""
    cursor.execute("""
        SELECT p.user_id, u.name, u.status, d.name AS department_name, p.granted_at, g.name AS granted_by_name
          FROM hiring_nl_people p
          JOIN users u ON u.id = p.user_id
          LEFT JOIN departments d ON d.id = u.department_id
          LEFT JOIN users g ON g.id = p.granted_by
         ORDER BY u.name
    """)
    return _all(cursor)


def grant(cursor, user_id, by, now):
    cursor.execute("""
        INSERT INTO hiring_nl_people (user_id, granted_by, granted_at) VALUES (%s, %s, %s)
        ON CONFLICT (user_id) DO NOTHING
    """, (int(user_id), by, now))
    return cursor.rowcount == 1


def revoke(cursor, user_id):
    cursor.execute("DELETE FROM hiring_nl_people WHERE user_id = %s", (int(user_id),))
    return cursor.rowcount == 1


def hrd_user_ids(cursor):
    """HRD — глава отдела HR (код hr): открывает вкладку другим вместе с суперадминами."""
    cursor.execute("""
        SELECT DISTINCT d.head_user_id FROM departments d
         WHERE lower(COALESCE(d.code, '')) = 'hr' AND d.head_user_id IS NOT NULL AND COALESCE(d.is_active, TRUE)
    """)
    return [int(row[0]) for row in cursor.fetchall()]


def working_user(cursor, user_id):
    cursor.execute("""
        SELECT u.id, u.name FROM users u WHERE u.id = %s AND COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')
    """, (int(user_id),))
    return _one(cursor)


# ─── Справочники формы ───────────────────────────────────────────────────────

def companies(cursor):
    """Компании — справочник раздела «Кадры» (hr_companies), как в «Заявках»; нет его — поле не показывается."""
    if not _table_exists(cursor, 'hr_companies'):
        return []
    cursor.execute("SELECT id, name FROM hr_companies WHERE is_active ORDER BY name")
    return _all(cursor)


def default_plan_days(cursor):
    """«Плановое кол-во дней» новой вакансии — SLA нелинейного персонала из справочника «Заявок» (его правит HR), без
    него — 30 дней."""
    if not _table_exists(cursor, 'hrp_settings'):
        return nl.DEFAULT_PLAN_DAYS
    cursor.execute("SELECT value FROM hrp_settings WHERE key = 'sla_days'")
    row = cursor.fetchone()
    value = row[0] if row else None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = None
    try:
        days = int((value or {}).get('nonlinear'))
    except (TypeError, ValueError, AttributeError):
        days = 0
    return days if 0 < days <= nl.MAX_PLAN_DAYS else nl.DEFAULT_PLAN_DAYS


def people(cursor, *, fired_since=None):
    """Сотрудники для выбора руководителя, ответственного и заменяемого: работающие и — если известна дата увольнения
    — уволенные позже fired_since (заменяют чаще всего того, кто уже ушёл). Дата увольнения — как в отчёте по
    сотрудникам: период «Увольнение» в графике, иначе смена статуса в истории."""
    cursor.execute("""
        SELECT u.id, u.name, d.name AS department_name, FALSE AS fired, NULL::date AS left_at
          FROM users u LEFT JOIN departments d ON d.id = u.department_id
         WHERE COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')
         ORDER BY u.name
         LIMIT 3000
    """)
    rows = _all(cursor)
    if fired_since is None or not _table_exists(cursor, 'user_history'):
        return rows
    periods = _table_exists(cursor, 'operator_schedule_status_periods')
    cursor.execute("""
        SELECT * FROM (
            SELECT u.id, u.name, d.name AS department_name, TRUE AS fired,
                   """ + ("COALESCE(dp.start_date, dh.changed_at::date)" if periods else "dh.changed_at::date") + """ AS left_at
              FROM users u
              LEFT JOIN departments d ON d.id = u.department_id
              LEFT JOIN LATERAL (
                  SELECT uh.changed_at FROM user_history uh
                   WHERE uh.user_id = u.id AND uh.field_changed = 'status'
                     AND lower(trim(COALESCE(uh.new_value, ''))) IN ('fired', 'dismissal')
                   ORDER BY uh.changed_at DESC, uh.id DESC LIMIT 1
              ) dh ON TRUE
              """ + ("""LEFT JOIN LATERAL (
                  SELECT p.start_date FROM operator_schedule_status_periods p
                   WHERE p.operator_id = u.id AND p.status_code = 'dismissal'
                   ORDER BY COALESCE(p.end_date, DATE '9999-12-31') DESC, p.start_date DESC, p.id DESC LIMIT 1
              ) dp ON TRUE""" if periods else "") + """
             WHERE COALESCE(u.status, 'working') IN ('fired', 'dismissal')
        ) fired
         WHERE left_at >= %s
         ORDER BY name
         LIMIT 3000
    """, (fired_since,))
    return rows + _all(cursor)


def access_candidates(cursor, ids):
    """Ответственным за вакансию можно поставить того, кому вкладка открыта: выдача, HRD, суперадмины."""
    ids = sorted({int(x) for x in ids or () if x})
    if not ids:
        return []
    cursor.execute("""
        SELECT u.id, u.name FROM users u
         WHERE u.id = ANY(%s) AND COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')
         ORDER BY u.name
    """, (ids,))
    return _all(cursor)


def super_admin_ids(cursor):
    cursor.execute("""
        SELECT id FROM users WHERE lower(COALESCE(role, '')) = 'super_admin'
           AND COALESCE(status, 'working') NOT IN ('fired', 'dismissal')
    """)
    return [int(row[0]) for row in cursor.fetchall()]


def granted_ids(cursor):
    cursor.execute("SELECT user_id FROM hiring_nl_people")
    return [int(row[0]) for row in cursor.fetchall()]


def user_exists(cursor, user_id):
    cursor.execute("SELECT 1 FROM users WHERE id = %s", (int(user_id),))
    return cursor.fetchone() is not None


def department_exists(cursor, department_id):
    cursor.execute("SELECT 1 FROM departments WHERE id = %s", (int(department_id),))
    return cursor.fetchone() is not None


def company_exists(cursor, company_id):
    if not _table_exists(cursor, 'hr_companies'):
        return False
    cursor.execute("SELECT 1 FROM hr_companies WHERE id = %s", (int(company_id),))
    return cursor.fetchone() is not None


# ─── Вакансии ────────────────────────────────────────────────────────────────

def _vacancy_select(cursor):
    """SELECT вакансии с подписями: отдел, руководитель, ответственный, заменяемый, компания (если есть справочник)."""
    company = _table_exists(cursor, 'hr_companies')
    return """
        SELECT v.*, d.name AS department_name, m.name AS manager_name, r.name AS recruiter_name,
               COALESCE(ru.name, v.replaced_name) AS replaced_label, """ + ("co.name" if company else "NULL") + """ AS company_name
          FROM hiring_nl_vacancies v
          LEFT JOIN departments d ON d.id = v.department_id
          LEFT JOIN users m ON m.id = v.manager_id
          LEFT JOIN users r ON r.id = v.recruiter_id
          LEFT JOIN users ru ON ru.id = v.replaced_user_id
          """ + ("LEFT JOIN hr_companies co ON co.id = v.company_id" if company else "") + """
    """


def _filters(filters, today):
    where, params = [], {'today': today}
    filters = filters or {}
    if filters.get('q'):
        where.append("""(v.title ILIKE %(q)s OR COALESCE(v.city, '') ILIKE %(q)s OR COALESCE(d.name, '') ILIKE %(q)s
                         OR COALESCE(m.name, '') ILIKE %(q)s OR COALESCE(r.name, '') ILIKE %(q)s
                         OR CAST(v.id AS TEXT) = %(q_exact)s)""")
        params['q'] = '%' + str(filters['q']).strip() + '%'
        params['q_exact'] = str(filters['q']).strip().lstrip('№').strip()
    if filters.get('department_id'):
        where.append("v.department_id = %(department_id)s")
        params['department_id'] = int(filters['department_id'])
    if filters.get('recruiter_id'):
        where.append("v.recruiter_id = %(recruiter_id)s")
        params['recruiter_id'] = int(filters['recruiter_id'])
    return where, params


_OVERDUE = "(v.status = 'in_work' AND (%(today)s::date - v.opened_at) > v.plan_days)"


def list_vacancies(cursor, filters, today):
    """Вакансии по отбору (плитка — group: in_work / paused / closed / overdue) и числа плиток по тому же поиску."""
    where, params = _filters(filters, today)
    base = _vacancy_select(cursor)
    cursor.execute("""
        SELECT COUNT(*) AS all,
               COUNT(*) FILTER (WHERE v.status = 'in_work') AS in_work,
               COUNT(*) FILTER (WHERE v.status = 'paused') AS paused,
               COUNT(*) FILTER (WHERE v.status = 'closed') AS closed,
               COUNT(*) FILTER (WHERE """ + _OVERDUE + """) AS overdue
          FROM hiring_nl_vacancies v
          LEFT JOIN departments d ON d.id = v.department_id
          LEFT JOIN users m ON m.id = v.manager_id
          LEFT JOIN users r ON r.id = v.recruiter_id
    """ + (" WHERE " + " AND ".join(where) if where else ""), params)
    counts = _one(cursor)
    group = (filters or {}).get('group')
    if group in nl.STATUSES:
        where.append("v.status = %(group)s")
        params['group'] = group
    elif group == 'overdue':
        where.append(_OVERDUE)
    cursor.execute(base + (" WHERE " + " AND ".join(where) if where else "") + """
         ORDER BY CASE v.status WHEN 'in_work' THEN 0 WHEN 'paused' THEN 1 ELSE 2 END,
                  COALESCE(v.closed_at, v.opened_at) DESC, v.id DESC
         LIMIT 1000
    """, params)
    return _all(cursor), {key: int(value or 0) for key, value in (counts or {}).items()}


def get_vacancy(cursor, vacancy_id, lock=False):
    if lock:
        cursor.execute("SELECT id FROM hiring_nl_vacancies WHERE id = %s FOR UPDATE", (int(vacancy_id),))
        if cursor.fetchone() is None:
            return None
    cursor.execute(_vacancy_select(cursor) + " WHERE v.id = %s", (int(vacancy_id),))
    return _one(cursor)


def insert_vacancy(cursor, fields):
    keys = [key for key in fields if key in VACANCY_WRITABLE + ('created_by', 'created_at')]
    cursor.execute("INSERT INTO hiring_nl_vacancies (%s) VALUES (%s) RETURNING id"
                   % (', '.join(keys), ', '.join(['%s'] * len(keys))), [fields[key] for key in keys])
    return int(cursor.fetchone()[0])


def update_vacancy(cursor, vacancy_id, fields):
    keys = [key for key in fields if key in VACANCY_WRITABLE]
    if not keys:
        return
    cursor.execute("UPDATE hiring_nl_vacancies SET %s WHERE id = %%s" % ', '.join('%s = %%s' % key for key in keys),
                   [fields[key] for key in keys] + [int(vacancy_id)])


def vacancy_by_hh(cursor, hh_vacancy_id, lock=False):
    cursor.execute("SELECT id, title FROM hiring_nl_vacancies WHERE hh_vacancy_id = %s" + (" FOR UPDATE" if lock else ""),
                   (int(hh_vacancy_id),))
    return _one(cursor)


def hh_links(cursor):
    """Закреплённые вакансии hh: {номер вакансии hh (строкой): вакансия} — приём откликов моста, «Интеграции» и просьба
    мосту дочитать прежние (только подтверждённые)."""
    cursor.execute("""
        SELECT id, title, status, opened_at, hh_vacancy_id, hh_linked_at, hh_backlog_since, hh_backfill_at,
               hh_backfill_done_at
          FROM hiring_nl_vacancies WHERE hh_vacancy_id IS NOT NULL
    """)
    return {str(row['hh_vacancy_id']): row for row in _all(cursor)}


def vacancy_by_backlog_task(cursor, task_id):
    """Вакансия, ждущая этот счёт прежних откликов (под замком). Связь сменили — задание уже ничьё."""
    cursor.execute("SELECT id, hh_vacancy_id, hh_backlog_since FROM hiring_nl_vacancies WHERE hh_backlog_task_id = %s "
                   "FOR UPDATE", (int(task_id),))
    return _one(cursor)


def mark_backfill_done(cursor, vacancy_id, now):
    cursor.execute("UPDATE hiring_nl_vacancies SET hh_backfill_done_at = %s WHERE id = %s AND hh_backfill_done_at IS NULL",
                   (now, int(vacancy_id)))
    return cursor.rowcount == 1


# ─── Кандидаты ───────────────────────────────────────────────────────────────

_CANDIDATE_SELECT = """
    SELECT c.*, cb.name AS created_by_name
      FROM hiring_nl_candidates c
      LEFT JOIN users cb ON cb.id = c.created_by
"""


def counts(cursor, vacancy_ids):
    """{вакансия: {new: всего резюме, phone…hired: сколько дошло до шага, unseen: новые неоткрытые, active: в работе}}."""
    ids = sorted({int(x) for x in vacancy_ids or () if x})
    if not ids:
        return {}
    cursor.execute("""
        SELECT vacancy_id, COUNT(*) AS total, COUNT(phone_at) AS phone, COUNT(hr_at) AS hr,
               COUNT(recommended_at) AS recommended, COUNT(offer_at) AS offer, COUNT(start_date) AS hired,
               COUNT(*) FILTER (WHERE seen_at IS NULL AND rejected_at IS NULL) AS unseen,
               COUNT(*) FILTER (WHERE rejected_at IS NULL) AS active
          FROM hiring_nl_candidates WHERE vacancy_id = ANY(%s) GROUP BY vacancy_id
    """, (ids,))
    result = {}
    for row in _all(cursor):
        result[int(row['vacancy_id'])] = {
            nl.NEW: int(row['total']), nl.PHONE: int(row['phone']), nl.HR: int(row['hr']),
            nl.RECOMMENDED: int(row['recommended']), nl.OFFER: int(row['offer']), nl.HIRED: int(row['hired']),
            'unseen': int(row['unseen']), 'active': int(row['active']),
        }
    return result


def accepted(cursor, vacancy_ids):
    """Принявшие предложение (и вышедшие) без отказа — «ФИО принятого на работу», источник закрытия, ИС, выход."""
    ids = sorted({int(x) for x in vacancy_ids or () if x})
    if not ids:
        return {}
    cursor.execute("""
        SELECT vacancy_id, id, full_name, source, source_note, offer_answer_at, start_date, probation_end,
               probation_result
          FROM hiring_nl_candidates
         WHERE vacancy_id = ANY(%s) AND offer_answer = 'accepted' AND rejected_at IS NULL
         ORDER BY vacancy_id, offer_answer_at, id
    """, (ids,))
    result = {}
    for row in _all(cursor):
        result.setdefault(int(row['vacancy_id']), []).append(row)
    return result


def candidates(cursor, vacancy_id):
    """Резюме вакансии: в работе — сверху, дальше всех продвинувшиеся первыми (вышедшие, предложение, у руководителя…),
    на одном шаге — свежие отклики первыми; отказы — ниже всех."""
    cursor.execute(_CANDIDATE_SELECT + """
         WHERE c.vacancy_id = %s
         ORDER BY (c.rejected_at IS NOT NULL),
                  CASE c.stage WHEN 'hired' THEN 5 WHEN 'offer' THEN 4 WHEN 'recommended' THEN 3 WHEN 'hr' THEN 2
                               WHEN 'phone' THEN 1 ELSE 0 END DESC,
                  c.received_at DESC, c.id DESC
    """, (int(vacancy_id),))
    return _all(cursor)


def all_candidates(cursor, vacancy_ids):
    ids = sorted({int(x) for x in vacancy_ids or () if x})
    if not ids:
        return []
    cursor.execute(_CANDIDATE_SELECT + " WHERE c.vacancy_id = ANY(%s) ORDER BY c.vacancy_id, c.received_at, c.id", (ids,))
    return _all(cursor)


def get_candidate(cursor, candidate_id, lock=False):
    if lock:
        cursor.execute("SELECT id FROM hiring_nl_candidates WHERE id = %s FOR UPDATE", (int(candidate_id),))
        if cursor.fetchone() is None:
            return None
    cursor.execute(_CANDIDATE_SELECT + " WHERE c.id = %s", (int(candidate_id),))
    return _one(cursor)


def candidate_by_phone(cursor, vacancy_id, key, exclude_id=None):
    """Резюме с тем же телефоном в этой вакансии — повтор."""
    if not key:
        return None
    cursor.execute("""
        SELECT id, full_name, rejected_at FROM hiring_nl_candidates
         WHERE vacancy_id = %s AND phone_key = %s AND id <> %s
         ORDER BY (rejected_at IS NOT NULL), id DESC LIMIT 1
    """, (int(vacancy_id), key, int(exclude_id or 0)))
    return _one(cursor)


def insert_candidate(cursor, fields):
    keys = [key for key in fields if key in CANDIDATE_WRITABLE + ('vacancy_id', 'hh_topic_id', 'created_by', 'created_at')]
    cursor.execute("INSERT INTO hiring_nl_candidates (%s) VALUES (%s) RETURNING id"
                   % (', '.join(keys), ', '.join(['%s'] * len(keys))), [fields[key] for key in keys])
    return int(cursor.fetchone()[0])


def update_candidate(cursor, candidate_id, fields):
    keys = [key for key in fields if key in CANDIDATE_WRITABLE]
    if not keys:
        return
    cursor.execute("UPDATE hiring_nl_candidates SET %s WHERE id = %%s" % ', '.join('%s = %%s' % key for key in keys),
                   [fields[key] for key in keys] + [int(candidate_id)])


def mark_seen(cursor, candidate_id, now):
    cursor.execute("UPDATE hiring_nl_candidates SET seen_at = %s WHERE id = %s AND seen_at IS NULL", (now, int(candidate_id)))


def hh_topics(cursor, candidate_id):
    """Отклики hh резюме: письмо и полное резюме (их приносит мост) — новые сверху."""
    cursor.execute("""
        SELECT topic_id, hh_vacancy_id, vacancy_name, responded_at, resume_url, letter, resume, auto_response
          FROM hiring_hh_topics
         WHERE nl_candidate_id = %s
         ORDER BY responded_at DESC NULLS LAST, topic_id DESC
         LIMIT 10
    """, (int(candidate_id),))
    return [{'topic_id': str(row[0]), 'vacancy_id': str(row[1]), 'vacancy_name': row[2], 'responded_at': row[3],
             'resume_url': row[4], 'letter': row[5],
             'resume': json.loads(row[6]) if isinstance(row[6], str) else row[6], 'auto_response': row[7]}
            for row in cursor.fetchall()]


# ─── История ─────────────────────────────────────────────────────────────────

def add_event(cursor, vacancy_id, candidate_id, kind, body, author_id, author_name, at, meta=None):
    cursor.execute("""
        INSERT INTO hiring_nl_events (vacancy_id, candidate_id, kind, body, meta, author_id, author_name, at)
        VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s)
    """, (int(vacancy_id), candidate_id, kind, body, json.dumps(meta or {}, ensure_ascii=False, default=str),
          author_id, author_name, at))


def events(cursor, *, vacancy_id=None, candidate_id=None, limit=200):
    if candidate_id is not None:
        cursor.execute("""
            SELECT id, vacancy_id, candidate_id, kind, body, meta, author_name, at FROM hiring_nl_events
             WHERE candidate_id = %s ORDER BY id DESC LIMIT %s
        """, (int(candidate_id), int(limit)))
    else:
        cursor.execute("""
            SELECT e.id, e.vacancy_id, e.candidate_id, e.kind, e.body, e.meta, e.author_name, e.at,
                   c.full_name AS candidate_name
              FROM hiring_nl_events e LEFT JOIN hiring_nl_candidates c ON c.id = e.candidate_id
             WHERE e.vacancy_id = %s ORDER BY e.id DESC LIMIT %s
        """, (int(vacancy_id), int(limit)))
    rows = _all(cursor)
    for row in rows:
        if isinstance(row.get('meta'), str):
            row['meta'] = json.loads(row['meta'])
    return rows
