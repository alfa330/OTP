# -*- coding: utf-8 -*-
"""Запись и чтение «Процессов». База — через переданный Database (его курсор и помощники
задач: номер задачи в доске, состав исполнителей). Правила без базы — rules.py.

КТО ЧТО ДЕЛАЕТ
  * Собирает процессы (конструктор) — админ раздела «Задачи» (роль в разделе от admin:
    суперадмин и админ, не возглавляющий отдел, — те, кто и доски настраивает). Задачи
    процесса падают на доски отделов в обход состава доски — маршрут утвердил тот, кто
    вправе ставить задачи в любую доску.
  * Запускает и видит запуски — «отдел-инициатор»: сотрудники и главы отделов из
    «Кто запускает», люди оттуда же поимённо, админ раздела. Тот, кто запустил, видит
    свой запуск и после того, как его убрали из списка.
  * Пункты задачи этапа заполняет её исполнитель — пока задача не сдана.
  * Значения пунктов видят: сторона инициатора — все, вместе с паролями (по кнопке);
    исполнитель шага — свои; исполнители следующих этапов — строки прошлых этапов без
    паролей (данные бывают нужны дальше по цепочке); остальным — только ход этапов.

ПЕРЕХОД ЭТАПОВ — advance_run_tx под замком строки запуска: смена статуса задачи шага
(update_task_status, в той же транзакции, своим SAVEPOINT'ом — сбой процессов статус
задачи не роняет) и задание worker раз в минуту (tick: «поступает через N часов» и
страховка для путей мимо update_task_status — перенос карточки уволенного и т. п.).
Два отдела сдали задачи этапа в одну секунду — вторая транзакция ждёт замка запуска и
видит уже сданную первую: следующий этап открывается ровно один раз.
"""

import logging
from datetime import timedelta

from psycopg2.extras import Json, execute_values

from db.core import normalize_role_value, role_has_min
import task_projects

from . import crypto, rules

log = logging.getLogger(__name__)

_NOW_SQL = "SELECT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')::timestamp"

# Таблица шагов есть в базе — проверяем один раз на процесс, до первого «да». Пока
# схемы нет (старт в процессе, схема не применилась), задачи работают как раньше.
_SCHEMA_READY = {'ok': False}


def _schema_ready(cursor):
    if _SCHEMA_READY['ok']:
        return True
    cursor.execute("SELECT to_regclass('task_flow_run_steps') IS NOT NULL")
    row = cursor.fetchone()
    if row and row[0]:
        _SCHEMA_READY['ok'] = True
    return _SCHEMA_READY['ok']


def _now(cursor):
    cursor.execute(_NOW_SQL)
    return cursor.fetchone()[0]


def _iso(value):
    return value.isoformat() if hasattr(value, 'isoformat') else value


# ── Кто смотрит ──────────────────────────────────────────────────────────────

class Viewer:
    """Смотрящий: id, роль в разделе «Задачи», свой отдел и отделы, которые он возглавляет."""

    __slots__ = ('user_id', 'role', 'department_id', 'headed_ids')

    def __init__(self, user_id, role, department_id=None, headed_ids=()):
        self.user_id = int(user_id)
        self.role = normalize_role_value(role)
        self.department_id = int(department_id) if department_id else None
        self.headed_ids = tuple(int(item) for item in (headed_ids or ()))

    @property
    def is_manager(self):
        # Тот же порог, что у настройки досок (Database._task_projects_admin).
        return role_has_min(self.role, 'admin')

    @property
    def department_ids(self):
        ids = set(self.headed_ids)
        if self.department_id:
            ids.add(self.department_id)
        return sorted(ids)


def load_viewer(db, user_id, role):
    with db._get_cursor() as cursor:
        return load_viewer_tx(cursor, user_id, role)


def load_viewer_tx(cursor, user_id, role):
    cursor.execute("""
        SELECT u.department_id,
               ARRAY(SELECT d.id FROM departments d WHERE d.head_user_id = u.id AND d.is_active ORDER BY d.id)
          FROM users u
         WHERE u.id = %s
    """, (int(user_id),))
    row = cursor.fetchone()
    if not row:
        return Viewer(user_id, role)
    return Viewer(user_id, role, row[0], row[1] or ())


def can_launch(viewer, template):
    if viewer.is_manager:
        return True
    if viewer.user_id in (template.get('launcher_user_ids') or ()):
        return True
    departments = set(template.get('launcher_department_ids') or ())
    return any(department_id in departments for department_id in viewer.department_ids)


def is_initiator_side(viewer, run, template):
    """Сторона инициатора: запустивший, «кто запускает» процесса, админ раздела."""
    return (viewer.is_manager
            or int(run.get('launched_by') or 0) == viewer.user_id
            or can_launch(viewer, template))


# ── Процессы (шаблоны) ───────────────────────────────────────────────────────

_TEMPLATE_COLUMNS = """
    t.id, t.name, t.description, t.definition, t.launcher_department_ids, t.launcher_user_ids,
    t.is_archived, t.revision, t.created_by, t.created_at, t.updated_by, t.updated_at
"""


def _template_from_row(row):
    return {
        'id': row[0],
        'name': row[1],
        'description': row[2] or '',
        'definition': row[3] or {},
        'launcher_department_ids': list(row[4] or []),
        'launcher_user_ids': list(row[5] or []),
        'is_archived': bool(row[6]),
        'revision': int(row[7] or 1),
        'created_by': row[8],
        'created_at': row[9],
        'updated_by': row[10],
        'updated_at': row[11],
    }


def _template_tx(cursor, template_id, lock=None):
    suffix = {'update': ' FOR UPDATE', 'share': ' FOR SHARE'}.get(lock, '')
    cursor.execute(f"SELECT {_TEMPLATE_COLUMNS} FROM task_flow_templates t WHERE t.id = %s{suffix}",
                   (int(template_id),))
    row = cursor.fetchone()
    return _template_from_row(row) if row else None


def _int_ids(values):
    """Целые id из списка; мусор (испорченный снимок шаблона) — мимо, а не исключение на весь экран."""
    ids = set()
    for value in values or ():
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0:
            ids.add(number)
    return sorted(ids)


def _safe_int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _boards_tx(cursor, project_ids):
    """Доски по id: код, название, отдел — для подписей шагов."""
    ids = _int_ids(project_ids)
    if not ids:
        return {}
    cursor.execute("""
        SELECT p.id, p.code, p.name, p.is_archived, p.board_type, d.name
          FROM task_projects p
          LEFT JOIN departments d ON d.id = p.department_id
         WHERE p.id = ANY(%s)
    """, (ids,))
    return {
        row[0]: {'id': row[0], 'code': row[1], 'name': row[2], 'is_archived': bool(row[3]),
                 'board_type': row[4], 'department_name': row[5]}
        for row in cursor.fetchall()
    }


def _people_tx(cursor, user_ids):
    ids = _int_ids(user_ids)
    if not ids:
        return {}
    cursor.execute("SELECT id, name FROM users WHERE id = ANY(%s)", (ids,))
    return {row[0]: row[1] for row in cursor.fetchall()}


def _definition_project_ids(definition):
    return [step.get('project_id') for _stage, _position, step in rules.iter_steps(definition)]


def _check_definition_boards_tx(cursor, definition):
    """Доски шагов живые и не личные; выбранные исполнители — исполнители своей доски."""
    boards = _boards_tx(cursor, _definition_project_ids(definition))
    for _stage, _position, step in rules.iter_steps(definition):
        board = boards.get(step['project_id'])
        if (not board or board['is_archived']
                or board['board_type'] == task_projects.BOARD_PERSONAL):
            raise ValueError('FLOW_STEP_BOARD_INVALID')
        if step['assignees'] == rules.ASSIGN_ALL:
            continue
        executors, has_members = _board_executors_tx(cursor, step['project_id'])
        allowed = set(executors) if has_members else _active_user_ids_tx(cursor, step['assignees'])
        if any(person_id not in allowed for person_id in step['assignees']):
            raise ValueError('FLOW_STEP_ASSIGNEES_INVALID')
    return boards


def _board_executors_tx(cursor, project_id):
    """Исполнители доски по порядку имён и есть ли у доски люди вообще.

    Тот же смысл, что Database._task_project_assignable_ids_tx: в составе исполнитель —
    тот, кому ставят задачи доски; уволенных не считаем; доска совсем без людей задачу
    принимает «как раньше» — от выбранных в шаге людей.
    """
    cursor.execute("""
        SELECT pm.user_id, pm.is_executor
          FROM task_project_members pm
          JOIN users u ON u.id = pm.user_id
         WHERE pm.project_id = %s
           AND COALESCE(u.status, 'working') <> 'fired'
         ORDER BY u.name, u.id
    """, (int(project_id),))
    rows = cursor.fetchall()
    return [int(row[0]) for row in rows if row[1]], bool(rows)


def _active_user_ids_tx(cursor, user_ids):
    ids = [int(item) for item in user_ids or ()]
    if not ids:
        return set()
    cursor.execute("SELECT id FROM users WHERE id = ANY(%s) AND COALESCE(status, 'working') <> 'fired'", (ids,))
    return {int(row[0]) for row in cursor.fetchall()}


def _check_launchers_tx(cursor, department_ids, user_ids):
    """Отделы — существующие, сотрудники — не уволенные; чужие id молча отбрасываются."""
    departments, people = [], []
    if department_ids:
        cursor.execute("SELECT id FROM departments WHERE id = ANY(%s)", (list(department_ids),))
        known = {int(row[0]) for row in cursor.fetchall()}
        departments = [item for item in department_ids if item in known]
    if user_ids:
        known = _active_user_ids_tx(cursor, user_ids)
        people = [item for item in user_ids if item in known]
    if not departments and not people:
        raise ValueError('FLOW_LAUNCHERS_REQUIRED')
    return departments, people


def save_template(db, viewer, payload, template_id=None):
    """Создать (template_id=None) или переписать процесс целиком. Возвращает id и ревизию."""
    if not viewer.is_manager:
        raise PermissionError('FLOW_MANAGE_FORBIDDEN')
    payload = payload if isinstance(payload, dict) else {}
    name = rules.normalize_name(payload.get('name'))
    description = rules._multiline(payload.get('description'), rules.DESCRIPTION_MAX) or None
    definition = rules.normalize_definition(payload.get('definition'))
    department_ids, user_ids = rules.normalize_launchers(
        payload.get('launcher_department_ids'), payload.get('launcher_user_ids'))
    with db._get_cursor() as cursor:
        _check_definition_boards_tx(cursor, definition)
        department_ids, user_ids = _check_launchers_tx(cursor, department_ids, user_ids)
        if template_id is None:
            cursor.execute("""
                INSERT INTO task_flow_templates
                    (name, description, definition, launcher_department_ids, launcher_user_ids,
                     created_by, updated_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, revision
            """, (name, description, Json(definition), department_ids, user_ids,
                  viewer.user_id, viewer.user_id))
            row = cursor.fetchone()
            return {'id': row[0], 'revision': row[1]}
        current = _template_tx(cursor, template_id, lock='update')
        if not current:
            raise LookupError('FLOW_NOT_FOUND')
        expected = payload.get('revision')
        if expected is not None and str(expected).strip() != '' and int(expected) != current['revision']:
            raise ValueError('FLOW_REVISION_CONFLICT')
        cursor.execute("""
            UPDATE task_flow_templates
               SET name = %s, description = %s, definition = %s,
                   launcher_department_ids = %s, launcher_user_ids = %s,
                   revision = revision + 1, updated_by = %s,
                   updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
             WHERE id = %s
         RETURNING id, revision
        """, (name, description, Json(definition), department_ids, user_ids, viewer.user_id, int(template_id)))
        row = cursor.fetchone()
        return {'id': row[0], 'revision': row[1]}


def archive_template(db, viewer, template_id, archived):
    if not viewer.is_manager:
        raise PermissionError('FLOW_MANAGE_FORBIDDEN')
    with db._get_cursor() as cursor:
        cursor.execute("""
            UPDATE task_flow_templates
               SET is_archived = %s, revision = revision + 1, updated_by = %s,
                   updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
             WHERE id = %s
         RETURNING id, revision, is_archived
        """, (bool(archived), viewer.user_id, int(template_id)))
        row = cursor.fetchone()
        if not row:
            raise LookupError('FLOW_NOT_FOUND')
        return {'id': row[0], 'revision': row[1], 'is_archived': bool(row[2])}


def editor_options(db, viewer):
    """Конструктору: живые доски отделов с исполнителями, отделы и люди для «Кто запускает»."""
    if not viewer.is_manager:
        raise PermissionError('FLOW_MANAGE_FORBIDDEN')
    from db.core import _TASK_SECTION_PEOPLE_SQL

    with db._get_cursor() as cursor:
        cursor.execute("""
            SELECT p.id, p.code, p.name, p.department_id, d.name
              FROM task_projects p
              LEFT JOIN departments d ON d.id = p.department_id
             WHERE NOT p.is_archived AND p.board_type <> 'personal'
             ORDER BY p.name, p.id
        """)
        boards = [{'id': row[0], 'code': row[1], 'name': row[2], 'department_id': row[3],
                   'department_name': row[4], 'executors': [], 'has_members': False}
                  for row in cursor.fetchall()]
        by_id = {board['id']: board for board in boards}
        if by_id:
            cursor.execute("""
                SELECT pm.project_id, u.id, u.name, pm.is_executor
                  FROM task_project_members pm
                  JOIN users u ON u.id = pm.user_id
                 WHERE pm.project_id = ANY(%s)
                   AND COALESCE(u.status, 'working') <> 'fired'
                 ORDER BY pm.project_id, u.name, u.id
            """, (list(by_id),))
            for project_id, person_id, person_name, is_executor in cursor.fetchall():
                board = by_id[project_id]
                board['has_members'] = True
                if is_executor:
                    board['executors'].append({'id': person_id, 'name': person_name})
        cursor.execute("SELECT id, name FROM departments WHERE is_active ORDER BY name, id")
        departments = [{'id': row[0], 'name': row[1]} for row in cursor.fetchall()]
        cursor.execute(f"""
            SELECT u.id, u.name, d.name
              FROM users u
              LEFT JOIN departments d ON d.id = u.department_id
             WHERE {_TASK_SECTION_PEOPLE_SQL}
             ORDER BY u.name, u.id
        """)
        people = [{'id': row[0], 'name': row[1], 'department': row[2]} for row in cursor.fetchall()]
    return {'boards': boards, 'departments': departments, 'people': people}


# ── Запуск ───────────────────────────────────────────────────────────────────

def launch(db, viewer, template_id, title, values):
    """Запустить процесс: снимок шаблона, шаги, первый этап — сразу. Возвращает id запуска."""
    with db._get_cursor() as cursor:
        template = _template_tx(cursor, template_id, lock='share')
        if not template:
            raise LookupError('FLOW_NOT_FOUND')
        if template['is_archived']:
            raise ValueError('FLOW_ARCHIVED')
        if not can_launch(viewer, template):
            raise PermissionError('FLOW_LAUNCH_FORBIDDEN')
        definition = template['definition']
        title_norm, values_norm = rules.normalize_launch(definition, title, values)
        now = _now(cursor)
        cursor.execute("""
            INSERT INTO task_flow_runs
                (template_id, template_revision, name, title, definition, launch_values,
                 launched_by, launcher_department_id, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (template['id'], template['revision'], template['name'], title_norm, Json(definition),
              Json(values_norm), viewer.user_id, viewer.department_id, now, now))
        run_id = cursor.fetchone()[0]
        execute_values(cursor, """
            INSERT INTO task_flow_run_steps (run_id, stage_index, step_key, position) VALUES %s
        """, [(run_id, stage_index, step['key'], position)
              for stage_index, position, step in rules.iter_steps(definition)])
        run = _run_tx(cursor, run_id, lock=True)
        _open_stage_tx(db, cursor, run, 0, now)
        return run_id


_RUN_COLUMNS = """
    r.id, r.template_id, r.name, r.title, r.definition, r.launch_values, r.status, r.current_stage,
    r.launched_by, r.created_at, r.updated_at, r.finished_at, r.cancelled_at, r.cancelled_by,
    r.template_revision
"""


def _run_from_row(row):
    return {
        'id': row[0], 'template_id': row[1], 'name': row[2], 'title': row[3],
        'definition': row[4] or {}, 'launch_values': row[5] or {}, 'status': row[6],
        'current_stage': int(row[7] or 0), 'launched_by': row[8], 'created_at': row[9],
        'updated_at': row[10], 'finished_at': row[11], 'cancelled_at': row[12],
        'cancelled_by': row[13], 'template_revision': row[14],
    }


def _run_tx(cursor, run_id, lock=False, skip_locked=False):
    suffix = ''
    if lock:
        suffix = ' FOR UPDATE SKIP LOCKED' if skip_locked else ' FOR UPDATE'
    cursor.execute(f"SELECT {_RUN_COLUMNS} FROM task_flow_runs r WHERE r.id = %s{suffix}", (int(run_id),))
    row = cursor.fetchone()
    return _run_from_row(row) if row else None


def _open_stage_tx(db, cursor, run, stage_index, now):
    """Этап начался: каждая его задача — сразу или «через N» (state scheduled)."""
    cursor.execute("""
        SELECT id, step_key FROM task_flow_run_steps
         WHERE run_id = %s AND stage_index = %s AND state = 'waiting'
         ORDER BY position, id
           FOR UPDATE
    """, (run['id'], int(stage_index)))
    for step_id, step_key in cursor.fetchall():
        step = rules.find_step(run['definition'], step_key)
        if step is None:
            continue
        delay = int(step.get('delay_minutes') or 0)
        if delay > 0:
            cursor.execute("""
                UPDATE task_flow_run_steps SET state = 'scheduled', open_at = %s WHERE id = %s
            """, (now + timedelta(minutes=delay), step_id))
        else:
            _open_step_tx(db, cursor, run, step_id, step, stage_index, now)


def _open_step_tx(db, cursor, run, step_id, step, stage_index, now):
    """Поставить задачу шага на доску отдела. Не вышло — шаг «blocked» с причиной."""
    board = _boards_tx(cursor, [step['project_id']]).get(step['project_id'])
    reason = None
    if not board:
        reason = 'board_missing'
    elif board['is_archived']:
        reason = 'board_archived'
    elif board['board_type'] == task_projects.BOARD_PERSONAL:
        reason = 'board_personal'
    assignees = []
    if reason is None:
        executors, has_members = _board_executors_tx(cursor, step['project_id'])
        chosen = step.get('assignees')
        if has_members:
            if chosen == rules.ASSIGN_ALL:
                assignees = executors
            else:
                # Выбранного сняли с доски — задача уходит остальным выбранным, а если
                # не осталось никого — всем исполнителям доски: процесс не должен встать.
                assignees = [person_id for person_id in chosen if person_id in executors] or executors
        elif chosen != rules.ASSIGN_ALL:
            active = _active_user_ids_tx(cursor, chosen)
            assignees = [person_id for person_id in chosen if person_id in active]
        if not assignees:
            reason = 'no_executors'
    if reason:
        cursor.execute("""
            UPDATE task_flow_run_steps
               SET state = 'blocked', blocked_reason = %s, open_at = COALESCE(open_at, %s)
             WHERE id = %s
        """, (reason, now, step_id))
        return False

    number, _code = db._take_task_project_number_tx(cursor, step['project_id'])
    deadline = int(step.get('deadline_minutes') or 0)
    due_at = now + timedelta(minutes=deadline) if deadline else None
    cursor.execute("""
        INSERT INTO tasks (
            subject, description, tag, priority, status, assigned_to, created_by,
            deadline_duration_minutes, due_at, is_backlog, project_id, project_number,
            created_at, updated_at
        )
        VALUES (%s, %s, 'task', %s, 'assigned', %s, %s, %s, %s, FALSE, %s, %s, %s, %s)
        RETURNING id
    """, (
        rules.task_subject(step['title'], run['title']),
        step.get('description') or None,
        step.get('priority') or 'normal',
        assignees[0],
        run['launched_by'],
        deadline or None,
        due_at,
        step['project_id'],
        number,
        now,
        now,
    ))
    task_id = cursor.fetchone()[0]
    db._sync_task_assignees_tx(cursor, task_id, assignees, added_by=run['launched_by'])
    cursor.execute("""
        INSERT INTO task_status_history (task_id, status_code, changed_by, comment, changed_at)
        VALUES (%s, 'assigned', %s, %s, %s)
    """, (task_id, run['launched_by'],
          'Процесс «%s» · %s' % (run['name'], rules.stage_title(run['definition'], stage_index)), now))
    cursor.execute("""
        UPDATE task_flow_run_steps
           SET state = 'open', opened_at = %s, open_at = COALESCE(open_at, %s), task_id = %s,
               blocked_reason = NULL, notice_state = 'pending', notice_tries = 0
         WHERE id = %s
    """, (now, now, task_id, step_id))
    return True


def _stage_rows_tx(cursor, run_id, stage_index):
    cursor.execute("""
        SELECT s.state, t.status, t.id IS NOT NULL
          FROM task_flow_run_steps s
          LEFT JOIN tasks t ON t.id = s.task_id
         WHERE s.run_id = %s AND s.stage_index = %s
    """, (int(run_id), int(stage_index)))
    return cursor.fetchall()


def advance_run_tx(db, cursor, run_id, now=None, skip_locked=False):
    """Закрыть этапы, все задачи которых сданы, и открыть следующие. True — что-то сдвинулось."""
    run = _run_tx(cursor, run_id, lock=True, skip_locked=skip_locked)
    if not run or run['status'] != rules.RUN_ACTIVE:
        return False
    now = now or _now(cursor)
    # Когда часть отдела сдана впервые — для «сдано за N часов» в ходе запуска.
    cursor.execute("""
        UPDATE task_flow_run_steps s
           SET completed_at = COALESCE(t.completed_at, %s), completed_by = t.completed_by
          FROM tasks t
         WHERE s.run_id = %s AND s.task_id = t.id AND s.completed_at IS NULL
           AND t.status IN ('completed', 'accepted')
    """, (now, run['id']))
    total = rules.stage_count(run['definition'])
    moved = False
    current = run['current_stage']
    for _guard in range(total + 1):
        if not rules.stage_is_done(_stage_rows_tx(cursor, run['id'], current)):
            break
        moved = True
        following = current + 1
        if following >= total:
            cursor.execute("""
                UPDATE task_flow_runs
                   SET status = 'done', finished_at = %s, updated_at = %s, done_notice = 'pending'
                 WHERE id = %s
            """, (now, now, run['id']))
            break
        cursor.execute("UPDATE task_flow_runs SET current_stage = %s, updated_at = %s WHERE id = %s",
                       (following, now, run['id']))
        run['current_stage'] = following
        _open_stage_tx(db, cursor, run, following, now)
        current = following
    return moved


def on_task_status_tx(db, cursor, task_id):
    """Задачу шага взяли, сдали, приняли или вернули — сдвинуть запуск в той же транзакции.

    Своим SAVEPOINT'ом: ошибка процессов не должна отменять смену статуса задачи —
    запуск догонит задание worker (tick).
    """
    try:
        if not _schema_ready(cursor):
            return
    except Exception:  # noqa: BLE001 — каталог не ответил: задача важнее процесса
        log.exception("Процессы: не удалось проверить схему")
        return
    cursor.execute("SAVEPOINT task_flow_status_hook")
    try:
        cursor.execute("SELECT run_id FROM task_flow_run_steps WHERE task_id = %s", (int(task_id),))
        row = cursor.fetchone()
        if row:
            advance_run_tx(db, cursor, row[0])
    except Exception:  # noqa: BLE001
        cursor.execute("ROLLBACK TO SAVEPOINT task_flow_status_hook")
        log.exception("Процессы: запуск не сдвинулся после смены статуса задачи %s", task_id)
    else:
        cursor.execute("RELEASE SAVEPOINT task_flow_status_hook")


def check_completion_tx(cursor, task_id):
    """Перед сдачей задачи шага: обязательные пункты выполнены. Нет — FLOW_STEP_INCOMPLETE."""
    try:
        if not _schema_ready(cursor):
            return
    except Exception:  # noqa: BLE001
        log.exception("Процессы: не удалось проверить схему")
        return
    cursor.execute("SAVEPOINT task_flow_gate")
    try:
        cursor.execute("""
            SELECT s.step_key, s.checks, s.field_values, s.secret_values, r.definition, r.status
              FROM task_flow_run_steps s
              JOIN task_flow_runs r ON r.id = s.run_id
             WHERE s.task_id = %s
        """, (int(task_id),))
        row = cursor.fetchone()
    except Exception:  # noqa: BLE001
        cursor.execute("ROLLBACK TO SAVEPOINT task_flow_gate")
        log.exception("Процессы: не удалось проверить пункты задачи %s", task_id)
        return
    cursor.execute("RELEASE SAVEPOINT task_flow_gate")
    if not row or row[5] == rules.RUN_CANCELLED:
        return
    step = rules.find_step(row[4], row[0])
    if step is None:
        return
    filled = {key for key, value in (row[3] or {}).items() if value}
    _done, _total, missing = rules.step_progress(step, row[1] or {}, row[2] or {}, filled)
    if missing:
        raise ValueError('FLOW_STEP_INCOMPLETE')


def cancel_run(db, viewer, run_id):
    with db._get_cursor() as cursor:
        run = _run_tx(cursor, run_id, lock=True)
        if not run:
            raise LookupError('FLOW_RUN_NOT_FOUND')
        template = _template_tx(cursor, run['template_id'])
        if not is_initiator_side(viewer, run, template or {}):
            raise PermissionError('FLOW_RUN_FORBIDDEN')
        if run['status'] != rules.RUN_ACTIVE:
            raise ValueError('FLOW_RUN_CLOSED')
        now = _now(cursor)
        cursor.execute("""
            UPDATE task_flow_runs
               SET status = 'cancelled', cancelled_at = %s, cancelled_by = %s, updated_at = %s
             WHERE id = %s
        """, (now, viewer.user_id, now, run['id']))
        cursor.execute("""
            UPDATE task_flow_run_steps SET state = 'cancelled'
             WHERE run_id = %s AND state IN ('waiting', 'scheduled', 'blocked')
        """, (run['id'],))
        return {'id': run['id'], 'status': rules.RUN_CANCELLED}


def retry_step(db, viewer, run_id, step_id):
    """Задача шага не встала (доска без исполнителей и т. п.) — после правки доски поставить снова."""
    with db._get_cursor() as cursor:
        run = _run_tx(cursor, run_id, lock=True)
        if not run:
            raise LookupError('FLOW_RUN_NOT_FOUND')
        template = _template_tx(cursor, run['template_id'])
        if not is_initiator_side(viewer, run, template or {}):
            raise PermissionError('FLOW_RUN_FORBIDDEN')
        if run['status'] != rules.RUN_ACTIVE:
            raise ValueError('FLOW_RUN_CLOSED')
        cursor.execute("""
            SELECT id, step_key, stage_index, state FROM task_flow_run_steps
             WHERE id = %s AND run_id = %s FOR UPDATE
        """, (int(step_id), run['id']))
        row = cursor.fetchone()
        if not row:
            raise LookupError('FLOW_STEP_NOT_FOUND')
        if row[3] != rules.STEP_BLOCKED:
            raise ValueError('FLOW_STEP_NOT_BLOCKED')
        step = rules.find_step(run['definition'], row[1])
        if step is None:
            raise LookupError('FLOW_STEP_NOT_FOUND')
        opened = _open_step_tx(db, cursor, run, row[0], step, row[2], _now(cursor))
        return {'opened': opened}


# ── Пункты задачи шага ───────────────────────────────────────────────────────

def _step_context_tx(cursor, step_id, lock=False):
    cursor.execute(f"""
        SELECT s.id, s.run_id, s.stage_index, s.step_key, s.task_id, s.checks, s.field_values,
               s.secret_values, t.id IS NOT NULL, t.status, r.definition, r.status
          FROM task_flow_run_steps s
          JOIN task_flow_runs r ON r.id = s.run_id
          LEFT JOIN tasks t ON t.id = s.task_id
         WHERE s.id = %s
         {'FOR UPDATE OF s' if lock else ''}
    """, (int(step_id),))
    row = cursor.fetchone()
    if not row:
        return None
    return {
        'id': row[0], 'run_id': row[1], 'stage_index': row[2], 'step_key': row[3], 'task_id': row[4],
        'checks': row[5] or {}, 'field_values': row[6] or {}, 'secret_values': row[7] or {},
        'task_exists': bool(row[8]), 'task_status': row[9], 'definition': row[10] or {},
        'run_status': row[11],
    }


def _is_task_assignee_tx(cursor, task_id, user_id):
    if not task_id:
        return False
    cursor.execute("SELECT 1 FROM task_assignees WHERE task_id = %s AND user_id = %s",
                   (int(task_id), int(user_id)))
    return cursor.fetchone() is not None


def update_step(db, viewer, step_id, checks=None, values=None):
    """Исполнитель отмечает пункты и вписывает поля. Возвращает id запуска."""
    with db._get_cursor() as cursor:
        context = _step_context_tx(cursor, step_id, lock=True)
        if not context or not context['task_id']:
            raise LookupError('FLOW_STEP_NOT_FOUND')
        if not _is_task_assignee_tx(cursor, context['task_id'], viewer.user_id):
            raise PermissionError('FLOW_STEP_FORBIDDEN')
        if not context['task_exists'] or context['task_status'] not in rules.EDITABLE_TASK_STATUSES:
            raise ValueError('FLOW_STEP_LOCKED')
        step = rules.find_step(context['definition'], context['step_key'])
        if step is None:
            raise LookupError('FLOW_STEP_NOT_FOUND')
        checks_update, plain_update, secret_update = rules.normalize_step_patch(step, checks, values)
        now = _now(cursor)
        merged_checks = dict(context['checks'])
        for key, done in checks_update.items():
            if done:
                merged_checks.setdefault(key, {'by': viewer.user_id, 'at': _iso(now)})
            else:
                merged_checks.pop(key, None)
        merged_plain = dict(context['field_values'])
        for key, value in plain_update.items():
            if value is None:
                merged_plain.pop(key, None)
            else:
                merged_plain[key] = value
        merged_secret = dict(context['secret_values'])
        for key, value in secret_update.items():
            if value is None:
                merged_secret.pop(key, None)
                continue
            try:
                merged_secret[key] = crypto.encrypt(value, context['id'], key)
            except crypto.KeyMissing:
                raise ValueError('FLOW_SECRET_KEY_MISSING')
        cursor.execute("""
            UPDATE task_flow_run_steps
               SET checks = %s, field_values = %s, secret_values = %s,
                   values_updated_at = %s, values_updated_by = %s
             WHERE id = %s
        """, (Json(merged_checks), Json(merged_plain), Json(merged_secret), now, viewer.user_id, context['id']))
        return context['run_id']


def reveal_secrets(db, viewer, step_id):
    """Пароли шага открытым текстом — стороне инициатора и исполнителю шага."""
    with db._get_cursor() as cursor:
        context = _step_context_tx(cursor, step_id)
        if not context:
            raise LookupError('FLOW_STEP_NOT_FOUND')
        run = _run_tx(cursor, context['run_id'])
        template = _template_tx(cursor, run['template_id']) or {}
        allowed = (is_initiator_side(viewer, run, template)
                   or _is_task_assignee_tx(cursor, context['task_id'], viewer.user_id))
        if not allowed:
            raise PermissionError('FLOW_STEP_FORBIDDEN')
        return {
            key: crypto.decrypt(token, context['id'], key)
            for key, token in context['secret_values'].items() if token
        }


# ── Чтение: процессы и запуски ───────────────────────────────────────────────

def _template_view(template, viewer, boards):
    definition = template['definition']
    return {
        'id': template['id'],
        'name': template['name'],
        'description': template['description'],
        'definition': definition,
        'launcher_department_ids': template['launcher_department_ids'],
        'launcher_user_ids': template['launcher_user_ids'],
        'is_archived': template['is_archived'],
        'revision': template['revision'],
        'updated_at': _iso(template['updated_at']),
        'can_launch': can_launch(viewer, template) and not template['is_archived'],
        'can_edit': viewer.is_manager,
        'boards': {str(project_id): {'name': board['name'], 'code': board['code'],
                                     'department_name': board['department_name']}
                   for project_id, board in boards.items()
                   if project_id in set(_definition_project_ids(definition))},
    }


def overview(db, viewer, status=rules.RUN_ACTIVE, limit=100):
    """Вкладка «Процессы»: процессы смотрящего, запуски его стороны и счётчики."""
    status = status if status in rules.RUN_STATUSES else rules.RUN_ACTIVE
    with db._get_cursor() as cursor:
        cursor.execute(f"SELECT {_TEMPLATE_COLUMNS} FROM task_flow_templates t ORDER BY t.is_archived, t.name, t.id")
        templates = [_template_from_row(row) for row in cursor.fetchall()]
        visible = [template for template in templates
                   if viewer.is_manager or (not template['is_archived'] and can_launch(viewer, template))]
        project_ids = []
        for template in visible:
            project_ids.extend(_definition_project_ids(template['definition']))

        scope_sql, scope_params = _run_scope_sql(viewer)
        cursor.execute(f"""
            SELECT r.status, COUNT(*)::INT
              FROM task_flow_runs r
              JOIN task_flow_templates t ON t.id = r.template_id
             WHERE {scope_sql}
             GROUP BY r.status
        """, scope_params)
        counts = {key: 0 for key in rules.RUN_STATUSES}
        counts.update({row[0]: row[1] for row in cursor.fetchall()})
        cursor.execute(f"""
            SELECT {_RUN_COLUMNS}
              FROM task_flow_runs r
              JOIN task_flow_templates t ON t.id = r.template_id
             WHERE {scope_sql} AND r.status = %s
             ORDER BY r.created_at DESC, r.id DESC
             LIMIT %s
        """, scope_params + (status, int(limit)))
        runs = [_run_from_row(row) for row in cursor.fetchall()]
        for run in runs:
            project_ids.extend(_definition_project_ids(run['definition']))
        boards = _boards_tx(cursor, project_ids)
        run_views = _runs_view_tx(cursor, runs, viewer, boards, with_items=False)
    return {
        'can_manage': viewer.is_manager,
        'templates': [_template_view(template, viewer, boards) for template in visible],
        'runs': run_views,
        'counts': counts,
        'status': status,
    }


def _run_scope_sql(viewer):
    """Запуски стороны инициатора: админ — все; иначе свои и процессов, которые он запускает."""
    if viewer.is_manager:
        return 'TRUE', ()
    return ("(r.launched_by = %s OR %s = ANY(t.launcher_user_ids) "
            "OR t.launcher_department_ids && %s::int[])",
            (viewer.user_id, viewer.user_id, viewer.department_ids or [0]))


def run_detail(db, viewer, run_id):
    with db._get_cursor() as cursor:
        run = _run_tx(cursor, run_id)
        if not run:
            raise LookupError('FLOW_RUN_NOT_FOUND')
        template = _template_tx(cursor, run['template_id']) or {}
        initiator = is_initiator_side(viewer, run, template)
        if not initiator and not _run_assignee_stages_tx(cursor, run['id'], viewer.user_id):
            raise PermissionError('FLOW_RUN_FORBIDDEN')
        boards = _boards_tx(cursor, _definition_project_ids(run['definition']))
        return _runs_view_tx(cursor, [run], viewer, boards, with_items=True,
                             initiator_runs={run['id']} if initiator else set())[0]


def task_block(db, viewer, task_id, task_visible):
    """Блок «Процесс» в карточке задачи: запуск, этапы и пункты — по правам смотрящего.

    task_visible — смотрящий видит саму задачу (решил раздел «Задачи»). Без этого блок
    отдаётся только стороне инициатора и исполнителям шагов запуска.
    """
    with db._get_cursor() as cursor:
        if not _schema_ready(cursor):
            return None
        cursor.execute("SELECT id, run_id FROM task_flow_run_steps WHERE task_id = %s", (int(task_id),))
        row = cursor.fetchone()
        if not row:
            return None
        step_id, run_id = row
        run = _run_tx(cursor, run_id)
        template = _template_tx(cursor, run['template_id']) or {}
        initiator = is_initiator_side(viewer, run, template)
        if not (task_visible or initiator or _run_assignee_stages_tx(cursor, run_id, viewer.user_id)):
            raise PermissionError('FLOW_RUN_FORBIDDEN')
        boards = _boards_tx(cursor, _definition_project_ids(run['definition']))
        view = _runs_view_tx(cursor, [run], viewer, boards, with_items=True,
                             initiator_runs={run_id} if initiator else set())[0]
    view['current_step_id'] = step_id
    return view


def tasks_flow_info(cursor, task_ids):
    """К списку задач раздела: {task_id: {run_id, step_id, name, title, stage, stages}}.

    Один пакетный запрос на страницу; схемы нет — пусто (список задач от неё не зависит).
    """
    ids = [int(item) for item in task_ids or ()]
    if not ids:
        return {}
    try:
        if not _schema_ready(cursor):
            return {}
    except Exception:  # noqa: BLE001
        return {}
    cursor.execute("SAVEPOINT task_flow_list_info")
    try:
        cursor.execute("""
            SELECT s.task_id, s.id, s.run_id, s.stage_index, r.name, r.title,
                   jsonb_array_length(COALESCE(r.definition -> 'stages', '[]'::jsonb)), r.status
              FROM task_flow_run_steps s
              JOIN task_flow_runs r ON r.id = s.run_id
             WHERE s.task_id = ANY(%s)
        """, (ids,))
        rows = cursor.fetchall()
    except Exception:  # noqa: BLE001
        cursor.execute("ROLLBACK TO SAVEPOINT task_flow_list_info")
        log.exception("Процессы: не удалось прочитать процессы задач")
        return {}
    cursor.execute("RELEASE SAVEPOINT task_flow_list_info")
    return {
        row[0]: {'step_id': row[1], 'run_id': row[2], 'stage': row[3] + 1, 'stages': row[6],
                 'name': row[4], 'title': row[5], 'run_status': row[7]}
        for row in rows
    }


def _run_assignee_stages_tx(cursor, run_id, user_id):
    """Этапы запуска, где смотрящий — исполнитель задачи шага."""
    cursor.execute("""
        SELECT DISTINCT s.stage_index
          FROM task_flow_run_steps s
          JOIN task_assignees ta ON ta.task_id = s.task_id
         WHERE s.run_id = %s AND ta.user_id = %s
    """, (int(run_id), int(user_id)))
    return {int(row[0]) for row in cursor.fetchall()}


def _runs_view_tx(cursor, runs, viewer, boards, with_items, initiator_runs=None):
    """Запуски для экрана: этапы → задачи отделов со статусом, сроками и (по правам) пунктами."""
    if not runs:
        return []
    run_ids = [run['id'] for run in runs]
    cursor.execute("""
        SELECT s.id, s.run_id, s.stage_index, s.step_key, s.position, s.state, s.open_at, s.opened_at,
               s.task_id, s.blocked_reason, s.completed_at, s.checks, s.field_values, s.secret_values,
               s.values_updated_at, s.values_updated_by,
               t.id IS NOT NULL, t.status, t.due_at, t.project_number, p.code
          FROM task_flow_run_steps s
          LEFT JOIN tasks t ON t.id = s.task_id
          LEFT JOIN task_projects p ON p.id = t.project_id
         WHERE s.run_id = ANY(%s)
         ORDER BY s.run_id, s.stage_index, s.position, s.id
    """, (run_ids,))
    step_rows = cursor.fetchall()
    task_ids = [row[8] for row in step_rows if row[8] and row[16]]
    assignees = {}
    if task_ids:
        cursor.execute("""
            SELECT ta.task_id, u.id, u.name
              FROM task_assignees ta
              JOIN users u ON u.id = ta.user_id
             WHERE ta.task_id = ANY(%s)
             ORDER BY ta.task_id, ta.position, ta.user_id
        """, (task_ids,))
        for task_id, person_id, person_name in cursor.fetchall():
            assignees.setdefault(task_id, []).append({'id': person_id, 'name': person_name})
    people = _people_tx(cursor, [run['launched_by'] for run in runs]
                        + [run['cancelled_by'] for run in runs]
                        + [row[15] for row in step_rows])
    # Чей это запуск со стороны инициатора: в списке «Процессов» — все (их туда и отобрали).
    if initiator_runs is None:
        initiator_runs = set(run_ids)

    steps_by_run = {}
    for row in step_rows:
        steps_by_run.setdefault(row[1], []).append(row)

    views = []
    for run in runs:
        definition = run['definition']
        run_steps = steps_by_run.get(run['id'], [])
        initiator = run['id'] in initiator_runs
        # Этапы, где смотрящий исполнитель (для «что видно» — строки прошлых этапов).
        my_stages = {row[2] for row in run_steps if row[8] and viewer.user_id in
                     {person['id'] for person in assignees.get(row[8], [])}}
        latest_my_stage = max(my_stages) if my_stages else -1
        stages = []
        total_done = 0
        total_steps = 0
        for stage_index, stage in enumerate(definition.get('stages') or []):
            stage_steps = [row for row in run_steps if row[2] == stage_index]
            step_views = []
            for row in stage_steps:
                step = rules.find_step(definition, row[3]) or {}
                task_exists = bool(row[16])
                status = rules.step_status(row[5], row[17], task_exists)
                done = rules.step_is_done(row[5], row[17], task_exists)
                total_steps += 1
                total_done += 1 if done else 0
                step_assignees = assignees.get(row[8], []) if task_exists else []
                is_my_step = any(person['id'] == viewer.user_id for person in step_assignees)
                if initiator or is_my_step:
                    access = 'all'
                elif stage_index < latest_my_stage:
                    access = 'plain'
                else:
                    access = 'none'
                filled = {key for key, value in (row[13] or {}).items() if value}
                items_done, items_total, _missing = rules.step_progress(step, row[11] or {}, row[12] or {}, filled)
                board = boards.get(step.get('project_id')) or {}
                view = {
                    'id': row[0],
                    'key': row[3],
                    'title': step.get('title') or '',
                    'board': {'id': step.get('project_id'), 'name': board.get('name') or '',
                              'code': board.get('code') or '',
                              'department_name': board.get('department_name') or ''},
                    'state': row[5],
                    'status': status,
                    'done': done,
                    'open_at': _iso(row[6]),
                    'opened_at': _iso(row[7]),
                    'completed_at': _iso(row[10]),
                    'blocked_reason': rules.BLOCK_REASONS.get(row[9] or '', '') if row[5] == rules.STEP_BLOCKED else '',
                    'delay_minutes': _safe_int(step.get('delay_minutes')),
                    'deadline_minutes': _safe_int(step.get('deadline_minutes')),
                    'progress': {'done': items_done, 'total': items_total},
                    'task': ({
                        'id': row[8],
                        'key': task_projects.format_task_key(row[20], row[19]) if row[20] else None,
                        'status': row[17],
                        'due_at': _iso(row[18]),
                        'assignees': step_assignees,
                    } if task_exists else None),
                    'value_access': access,
                }
                if with_items:
                    view['description'] = step.get('description') or ''
                    view['items'] = _items_view(step, row, access) if access != 'none' else []
                    view['can_edit'] = bool(is_my_step and task_exists and row[17] in rules.EDITABLE_TASK_STATUSES)
                    view['has_secrets'] = access == 'all' and bool(filled)
                    view['values_updated_at'] = _iso(row[14]) if access != 'none' else None
                    view['values_updated_by'] = people.get(row[15]) if access != 'none' else None
                step_views.append(view)
            stage_done = bool(step_views) and all(item['done'] for item in step_views)
            if stage_done:
                stage_state = 'done'
            elif run['status'] == rules.RUN_CANCELLED:
                stage_state = 'stopped' if stage_index >= run['current_stage'] else 'done'
            elif stage_index == run['current_stage']:
                stage_state = 'active'
            elif stage_index < run['current_stage']:
                stage_state = 'done'
            else:
                stage_state = 'waiting'
            stages.append({
                'index': stage_index,
                'title': stage.get('title') or '',
                'label': rules.stage_title(definition, stage_index),
                'state': stage_state,
                'steps': step_views,
            })
        views.append({
            'id': run['id'],
            'template_id': run['template_id'],
            'name': run['name'],
            'title': run['title'],
            'title_label': definition.get('title_label') or rules.DEFAULT_TITLE_LABEL,
            'status': run['status'],
            'current_stage': run['current_stage'],
            'stage_count': len(stages),
            'launch_values': rules.launch_value_rows(definition, run['launch_values']),
            'launched_by': {'id': run['launched_by'], 'name': people.get(run['launched_by'])},
            'created_at': _iso(run['created_at']),
            'finished_at': _iso(run['finished_at']),
            'cancelled_at': _iso(run['cancelled_at']),
            'cancelled_by': people.get(run['cancelled_by']) if run['cancelled_by'] else None,
            'progress': {'done': total_done, 'total': total_steps},
            'can_manage': initiator and run['status'] == rules.RUN_ACTIVE,
            'is_initiator': initiator,
            'stages': stages,
        })
    return views


def _items_view(step, row, access):
    checks = row[11] or {}
    plain = row[12] or {}
    secrets = row[13] or {}
    items = []
    for item in step.get('items') or []:
        fields = []
        for field in item.get('fields') or []:
            is_secret = field.get('type') == rules.FIELD_SECRET
            entry = {'key': field['key'], 'label': field['label'], 'type': field['type'],
                     'required': bool(field.get('required'))}
            if is_secret:
                # Пароль в ответ не кладём никогда — только «вписан ли»; открывает кнопка.
                entry['has_value'] = access == 'all' and bool(secrets.get(field['key']))
            else:
                entry['value'] = plain.get(field['key']) or ''
            if is_secret and access != 'all':
                continue
            fields.append(entry)
        check = checks.get(item['key']) if not item.get('fields') else None
        items.append({
            'key': item['key'],
            'title': item['title'],
            'required': rules.item_required(item),
            'kind': 'fields' if item.get('fields') else 'check',
            'done': rules.item_done(item, checks, plain,
                                    {key for key, value in secrets.items() if value}),
            'checked_at': check.get('at') if isinstance(check, dict) else None,
            'fields': fields,
        })
    return items


# ── Задание worker ───────────────────────────────────────────────────────────

def tick(db, limit=50):
    """Раз в минуту: поступившие «через N» задачи и страховочный проход по идущим запускам."""
    stats = {'opened': 0, 'advanced': 0}
    with db._get_cursor() as cursor:
        if not _schema_ready(cursor):
            return stats
        cursor.execute("""
            SELECT s.id, s.run_id
              FROM task_flow_run_steps s
              JOIN task_flow_runs r ON r.id = s.run_id
             WHERE s.state = 'scheduled'
               AND s.open_at <= (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
               AND r.status = 'active'
             ORDER BY s.open_at, s.id
             LIMIT %s
        """, (int(limit),))
        due = cursor.fetchall()
        cursor.execute("SELECT id FROM task_flow_runs WHERE status = 'active' ORDER BY id LIMIT 500")
        active = [row[0] for row in cursor.fetchall()]
    for step_id, run_id in due:
        try:
            with db._get_cursor() as cursor:
                run = _run_tx(cursor, run_id, lock=True, skip_locked=True)
                if not run or run['status'] != rules.RUN_ACTIVE:
                    continue
                cursor.execute("""
                    SELECT step_key, stage_index FROM task_flow_run_steps
                     WHERE id = %s AND state = 'scheduled' FOR UPDATE
                """, (step_id,))
                row = cursor.fetchone()
                step = rules.find_step(run['definition'], row[0]) if row else None
                if step is None:
                    continue
                if _open_step_tx(db, cursor, run, step_id, step, row[1], _now(cursor)):
                    stats['opened'] += 1
        except Exception:  # noqa: BLE001 — один запуск не держит остальные
            log.exception("Процессы: не удалось поставить задачу шага %s", step_id)
    for run_id in active:
        try:
            with db._get_cursor() as cursor:
                if advance_run_tx(db, cursor, run_id, skip_locked=True):
                    stats['advanced'] += 1
        except Exception:  # noqa: BLE001
            log.exception("Процессы: запуск %s не сдвинулся", run_id)
    return stats


def pending_notices(db, limit=40):
    """Очередь Telegram: поступившие задачи шагов (исполнителям) и завершённые запуски (запустившему)."""
    with db._get_cursor() as cursor:
        if not _schema_ready(cursor):
            return [], []
        cursor.execute("""
            SELECT s.id, s.stage_index, r.name, r.title, jsonb_array_length(COALESCE(r.definition -> 'stages', '[]'::jsonb)),
                   t.id, t.subject, t.due_at, t.project_number, p.code, launcher.name,
                   ARRAY(SELECT u.telegram_id FROM task_assignees ta JOIN users u ON u.id = ta.user_id
                          WHERE ta.task_id = t.id AND u.telegram_id IS NOT NULL
                          ORDER BY ta.position, ta.user_id)
              FROM task_flow_run_steps s
              JOIN task_flow_runs r ON r.id = s.run_id
              LEFT JOIN tasks t ON t.id = s.task_id
              LEFT JOIN task_projects p ON p.id = t.project_id
              LEFT JOIN users launcher ON launcher.id = r.launched_by
             WHERE s.notice_state = 'pending'
             ORDER BY s.id
             LIMIT %s
        """, (int(limit),))
        steps = [{
            'step_id': row[0], 'stage': row[1] + 1, 'name': row[2], 'title': row[3], 'stages': row[4],
            'task_id': row[5], 'subject': row[6], 'due_at': row[7],
            'key': task_projects.format_task_key(row[9], row[8]) if row[9] else None,
            'launcher_name': row[10], 'chat_ids': [chat for chat in (row[11] or []) if chat],
        } for row in cursor.fetchall()]
        cursor.execute("""
            SELECT r.id, r.name, r.title, u.telegram_id
              FROM task_flow_runs r
              LEFT JOIN users u ON u.id = r.launched_by
             WHERE r.done_notice = 'pending'
             ORDER BY r.id
             LIMIT %s
        """, (int(limit),))
        runs = [{'run_id': row[0], 'name': row[1], 'title': row[2], 'chat_id': row[3]} for row in cursor.fetchall()]
    return steps, runs


def mark_step_notice(db, step_id, state):
    with db._get_cursor() as cursor:
        cursor.execute("""
            UPDATE task_flow_run_steps
               SET notice_state = CASE WHEN %s = 'retry' AND notice_tries + 1 < 5 THEN 'pending'
                                       WHEN %s = 'retry' THEN 'failed' ELSE %s END,
                   notice_tries = notice_tries + 1
             WHERE id = %s
        """, (state, state, state, int(step_id)))


def mark_run_notice(db, run_id, state):
    with db._get_cursor() as cursor:
        cursor.execute("""
            UPDATE task_flow_runs
               SET done_notice = CASE WHEN %s = 'retry' AND done_notice_tries + 1 < 5 THEN 'pending'
                                      WHEN %s = 'retry' THEN 'failed' ELSE %s END,
                   done_notice_tries = done_notice_tries + 1
             WHERE id = %s
        """, (state, state, state, int(run_id)))
