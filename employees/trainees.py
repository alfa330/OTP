# -*- coding: utf-8 -*-
"""Стажёры, которых ещё не оформили операторами, — окно «Добавить оператора».

Владелец 17.12.2026: «Сейчас у тренера накопились стажерские аккаунты которых супервайзеры не перевели в полноценный
операторский, надо сделать так что бы в моменте когда СВ хотят открыть ещё один аккаунт выходило окно с аккаунтами
стажеров у данного отдела и что бы среди них можно было выбрать, дозаполнить данные и перевести его на операторский
аккаунт». До этого СВ заводил человеку вторую учётку, а стажёрская так и оставалась.

Кто в окне
----------
* стажёрские учётки (роль trainee) — их заводит «Воронка найма» при переводе на обучение (hiring/accounts.py) и тренер;
* операторские без группы, оставшиеся с прежнего порядка: до 17.12.2026 тренер отмечал «Вышел на линию», воронка делала
  учётку операторской, а группу, супервайзера, направление и SIP ей никто не давал. В «Операторах» это и есть «Без
  направления». Такая — только та, что была стажёрской, ни разу не состояла в группе и не оформлена через это окно
  (история: SETTLED_FIELD). Отсеянного с линии не предлагаем: операторскую учётку воронка при отсеве не закрывает, её
  увольняют в «Учёте сотрудников».

Сверху — сдавшие аттестацию: обучение они закончили и ждут только аккаунта (владелец 17.12.2026: «Как они могут выйти на
линию если операторского аккаунта ещё нет… Вышел на линию нужно поменять на сдал аттестацию»).

Чей стажёр
----------
Отдела учётки и отдела вакансии его карточки. И отдела группы обучения, если вакансию карточки никто осознанно не
выбирал (rules.TOUCH_VACANCY): кандидата, пришедшего по тех. поддержке, учат в группе отдела продаж, а вакансия остаётся
от отклика. СВ продаж такого стажёра у себя не находил — так появились все дубли учёток, найденные на проде 17.12.2026.

Функции принимают готовый курсор и ничего не пишут.
"""

import re
from datetime import date, timedelta

from hiring import rules

CLOSED_STATUSES = ('fired', 'dismissal')
# Строка истории сотрудника «стажёра оформили оператором через окно» — кто и когда; по ней учётка из окна уходит и там, где
# группа необязательна (IT, аналитика).
SETTLED_FIELD = 'trainee_account'
# Секции окна: сдали аттестацию (ждут оформления прямо сейчас), учатся, приглашены, заведены вручную без карточки.
PASSED, TRAINING, INVITED, OTHER = 'passed', 'training', 'invited', 'other'
SECTIONS = (PASSED, TRAINING, INVITED, OTHER)
# Тёзка — тот же человек, только если учётку завели не раньше чем за столько дней до его обучения: давний оператор с той же
# фамилией и именем — другой.
SAME_NAME_DAYS = 7

_PENDING_SQL = """
    SELECT u.id, u.name, lower(COALESCE(u.role, '')) AS role, u.login, u.phone, u.hire_date, u.department_id,
           d.name AS department_name, c.id AS card_id, c.stage, c.phone AS card_phone, c.city AS card_city, c.vacancy_id,
           v.name AS vacancy_name, v.department_id AS vacancy_department_id, g.name AS training_group,
           COALESCE(c.training_started_at, c.training_date, g.start_date) AS training_day, t.name AS trainer_name,
           COALESCE(gv.department_id, g.department_id) AS training_department_id, c.line_started_at, c.attestation,
           c.attestation_at,
           EXISTS (SELECT 1 FROM hiring_touches ct WHERE ct.card_id = c.id AND ct.result = %(vacancy_changed)s) AS vacancy_chosen,
           (SELECT COUNT(*) FROM hiring_attendance a WHERE a.card_id = c.id AND a.present) AS days_present
      FROM users u
      LEFT JOIN departments d ON d.id = u.department_id
      LEFT JOIN LATERAL (SELECT x.* FROM hiring_cards x WHERE x.employee_user_id = u.id
                          ORDER BY x.is_closed, x.id DESC LIMIT 1) c ON TRUE
      LEFT JOIN hiring_vacancies v ON v.id = c.vacancy_id
      LEFT JOIN hiring_groups g ON g.id = c.group_id
      LEFT JOIN hiring_vacancies gv ON gv.id = g.vacancy_id
      LEFT JOIN users t ON t.id = g.trainer_id
     WHERE lower(COALESCE(u.status, 'working')) <> ALL(%(closed)s)
       AND (lower(COALESCE(u.role, '')) = 'trainee'
            OR (lower(COALESCE(u.role, '')) = 'operator' AND u.supervisor_id IS NULL
                AND NOT EXISTS (SELECT 1 FROM group_operator_memberships m WHERE m.operator_id = u.id)
                AND EXISTS (SELECT 1 FROM user_history h WHERE h.user_id = u.id AND h.field_changed = 'role'
                                                          AND h.old_value = 'trainee' AND h.new_value = 'operator')
                AND NOT EXISTS (SELECT 1 FROM user_history h WHERE h.user_id = u.id AND h.field_changed = %(settled)s)))
       AND (%(user_id)s::int IS NULL OR u.id = %(user_id)s::int)
"""

# Действующие операторы, среди которых может оказаться сам стажёр: учётка, которую ему уже завели вручную. Недооформленные
# из окна сюда не входят — это они же и есть; card_id — карточка «Воронки», к которой учётка уже прикреплена.
_OPERATORS_SQL = """
    SELECT u.id, u.name, u.phone, u.login, u.hire_date, u.department_id, grp.name AS group_name,
           (SELECT x.id FROM hiring_cards x WHERE x.employee_user_id = u.id ORDER BY x.id DESC LIMIT 1) AS card_id
      FROM users u
      LEFT JOIN LATERAL (SELECT gr.name FROM group_operator_memberships m JOIN groups gr ON gr.id = m.group_id
                          WHERE m.operator_id = u.id AND m.end_date IS NULL
                          ORDER BY m.start_date DESC, m.id DESC LIMIT 1) grp ON TRUE
     WHERE lower(COALESCE(u.role, '')) = 'operator' AND lower(COALESCE(u.status, 'working')) <> ALL(%(closed)s)
       AND u.id <> ALL(%(pending)s)
"""


def _rows(cursor):
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def pending(cursor, departments=None, user_id=None):
    """Кто ждёт оформления: отделов departments (None — всей компании), user_id — один человек. Порядок — как в окне."""
    cursor.execute(_PENDING_SQL, {'closed': list(CLOSED_STATUSES), 'settled': SETTLED_FIELD, 'user_id': user_id,
                                  'vacancy_changed': rules.TOUCH_VACANCY})
    rows = [row for row in _rows(cursor) if row['role'] != 'operator' or row['stage'] not in (rules.DROPPED, rules.REFUSED)]
    if departments is not None:
        wanted = {int(item) for item in departments}
        rows = [row for row in rows if home_departments(row) & wanted]
    return sorted(rows, key=_order)


def pending_one(cursor, user_id):
    rows = pending(cursor, user_id=int(user_id))
    return rows[0] if rows else None


def home_departments(row):
    """Отделы, чей это стажёр (правило — в шапке модуля)."""
    own = {row.get('department_id'), row.get('vacancy_department_id')}
    if not row.get('vacancy_chosen'):
        own.add(row.get('training_department_id'))
    return {int(item) for item in own if item}


def hire_department(row):
    """Отдел, в который стажёра, скорее всего, оформляют, — для того, кто выбирает отдел сам (кадровик, админ): куда его
    учат, а если вакансию выбрали осознанно — её отдел."""
    training = None if row.get('vacancy_chosen') else row.get('training_department_id')
    return training or row.get('vacancy_department_id') or row.get('department_id')


def section(row):
    """Обучение закончено — и у тех, кого тренер по прежнему порядку отметил «Вышел на линию» без аккаунта."""
    if row.get('role') == 'operator' or row.get('stage') in (rules.ON_LINE, rules.HIRED):
        return PASSED
    if row.get('stage') == rules.ON_TRAINING:
        return PASSED if row.get('attestation') == rules.ATTESTATION_PASSED else TRAINING
    return INVITED if row.get('stage') == rules.INVITED_TRAINING else OTHER


def passed_day(row):
    """С какого дня человек ждёт аккаунта: день отметки «Сдал», без неё — прежний «Вышел на линию»."""
    moment = row.get('attestation_at') if row.get('attestation') == rules.ATTESTATION_PASSED else None
    return (moment.date() if hasattr(moment, 'date') else moment) or row.get('line_started_at')


def _order(row):
    """Сдавшие аттестацию — давно ждущие сверху; дальше по ФИО."""
    part = section(row)
    waits = (passed_day(row) or date.max) if part == PASSED else date.max
    return SECTIONS.index(part), waits, str(row.get('name') or '').lower(), row['id']


# ─── Учётка, которую этому человеку уже завели ────────────────────────────────

def _words(name):
    text = re.sub(r'[^\w\s]', ' ', str(name or '').lower().replace('ё', 'е'))
    return [word for word in text.split() if len(word) > 1]


def same_person(row, operator):
    """Оператор — тот же человек: телефон карточки или учётки совпал (phone) либо совпали фамилия и имя, а учётка новая и
    ни к какой другой карточке не прикреплена (name). Нет — None."""
    keys = {rules.phone_key(row.get('card_phone')), rules.phone_key(row.get('phone'))} - {None, ''}
    if keys and rules.phone_key(operator.get('phone')) in keys:
        return 'phone'
    words = _words(row.get('name'))[:2]
    if len(words) < 2 or not set(words) <= set(_words(operator.get('name'))) or operator.get('card_id'):
        return None
    started, hired = row.get('training_day'), operator.get('hire_date')
    return 'name' if started and hired and hired >= started - timedelta(days=SAME_NAME_DAYS) else None


def find_same(cursor, rows):
    """{id стажёра: {'id', 'name', 'login', 'group_name', 'department_id', 'hire_date', 'by'}} — операторская учётка, которую
    ему, похоже, уже завели. Совпавший телефон важнее имени, из равных — свежая."""
    if not rows:
        return {}
    cursor.execute(_OPERATORS_SQL, {'closed': list(CLOSED_STATUSES), 'pending': [int(row['id']) for row in rows]})
    operators = _rows(cursor)
    found = {}
    for row in rows:
        matches = [dict(operator, by=by) for operator in operators for by in (same_person(row, operator),) if by]
        if matches:
            best = max(matches, key=lambda item: (item['by'] == 'phone', item['hire_date'] or date.min, item['id']))
            found[row['id']] = {key: best[key] for key in ('id', 'name', 'login', 'group_name', 'department_id', 'hire_date', 'by')}
    return found


def same_line_day(row, same, today):
    """День выхода на линию, когда СВ узнал в стажёре своего оператора: дата найма той учётки, но не раньше недели до
    обучения — иначе давняя учётка сразу закрыла бы карточку «Отработал 7 дней» сменами, к ней не относящимися."""
    started = min(row.get('training_day') or today, today) - timedelta(days=SAME_NAME_DAYS)
    return max(same.get('hire_date') or today, started)


# ─── Строка окна и черновик формы ─────────────────────────────────────────────

def kz_phone(value):
    """Телефон карточки в виде карточки сотрудника: +7XXXXXXXXXX; иначе — как записан."""
    key = rules.phone_key(value)
    return '+7' + key if key and len(key) == 10 else (str(value or '').strip() or '')


def view(row, employee, same, *, departments, today):
    """Строка окна. draft — поля формы «Добавить оператора»: всё, что у учётки уже заполнено, телефон и город — из
    карточки, дата найма — выход на линию (нет его — сегодня: старт обучения датой найма СВ не ставят). other_vacancy —
    вакансия не отделов, для которых открыли окно: стажёр пришёл по ней, а учится здесь."""
    vacancy_department = row.get('vacancy_department_id')
    draft = {key: value for key, value in employee.items() if key not in ('id', 'group_id', 'group_name', 'supervisor_name')}
    draft.update(phone=employee.get('phone') or kz_phone(row.get('card_phone')), city=employee.get('city') or row.get('card_city') or '',
                 birth_date=_form_date(employee.get('birth_date')), hire_date=(row.get('line_started_at') or today).isoformat(),
                 role='operator', status='working')
    if departments is None:
        draft['department_id'] = hire_department(row)
    elif len(departments) > 1:
        # У главы нескольких отделов — тот из её отделов, чей это стажёр.
        mine = [item for item in (hire_department(row), *sorted(home_departments(row))) if item in departments]
        draft['department_id'] = mine[0] if mine else None
    else:
        draft['department_id'] = departments[0] if departments else None
    return {
        'id': row['id'], 'name': row['name'], 'login': row['login'], 'section': section(row), 'stage': row.get('stage'),
        'department_name': row.get('department_name'), 'vacancy_name': row.get('vacancy_name'),
        'other_vacancy': bool(departments is not None and vacancy_department and int(vacancy_department) not in departments),
        'training_group': row.get('training_group'), 'trainer_name': row.get('trainer_name'),
        'training_day': _iso(row.get('training_day')), 'line_started_at': _iso(row.get('line_started_at')),
        'days_present': int(row.get('days_present') or 0), 'attestation': row.get('attestation'),
        'passed_day': _iso(passed_day(row)) if section(row) == PASSED else None,
        'same': dict(same, hire_date=_iso(same.get('hire_date'))) if same else None, 'draft': draft,
    }


def _iso(value):
    return value.isoformat() if hasattr(value, 'isoformat') else value


def _form_date(value):
    """Дата строки «Учёта сотрудников» («12-03-2001») — как её ждёт форма: «2001-03-12». Пусто — пусто."""
    parts = str(value or '').split('-')
    return '-'.join(reversed(parts)) if len(parts) == 3 and len(parts[2]) == 4 else str(value or '')
