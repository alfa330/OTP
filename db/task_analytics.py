"""База данных: сквозная аналитика задач — вкладка «Аналитика» (IC-8, ТЗ §11–12).

Отбор — охват списка раздела (_task_scope_filters): аналитика не видит ничего сверх
того, что человек видит на досках, и каждое число открывается списком без «скрытых»
задач. С 14.12.2026 в охват входят и задачи сотрудников на любых досках — их видят
руководители (глава отдела и «Руководитель» из карточки), только на просмотр.
Расчёт показателей — в чистом модуле task_analytics.
"""
from collections import defaultdict
from datetime import datetime, timedelta

import task_analytics
from db.core import TASK_TAG_CODES, normalize_role_value, role_has_min


class TaskAnalyticsMixin:

    def _task_analytics_people_tx(self, cursor, viewer_id):
        """Сотрудники смотрящего — по иерархии личных досок: люди отдела, который он
        возглавляет (отдел активен), и те, у кого он «Руководитель» в карточке."""
        cursor.execute("""
            SELECT u.id, u.name, d.name, (u.supervisor_id IS NOT DISTINCT FROM %s)
              FROM users u
              LEFT JOIN departments d ON d.id = u.department_id
             WHERE u.id <> %s
               AND COALESCE(u.status, 'working') <> 'fired'
               AND ((d.is_active AND d.head_user_id = %s) OR u.supervisor_id = %s)
             ORDER BY d.name NULLS LAST, u.name, u.id
        """, (viewer_id, viewer_id, viewer_id, viewer_id))
        return [{'id': int(row[0]), 'name': row[1], 'department': row[2], 'is_direct': bool(row[3])}
                for row in cursor.fetchall()]

    def _task_analytics_own_departments_tx(self, cursor, viewer_id, everything=False):
        """Отделы зоны — режим «Мои подразделения»: которые смотрящий возглавляет; у
        суперадмина (everything) — все действующие."""
        cursor.execute(f"""
            SELECT id, name FROM departments
             WHERE is_active {'' if everything else 'AND head_user_id = %s'}
             ORDER BY name, id
        """, () if everything else (viewer_id,))
        return [{'id': int(row[0]), 'name': row[1]} for row in cursor.fetchall()]

    def _task_analytics_department_people_tx(self, cursor, department_ids):
        """Сотрудники отделов зоны (не уволенные) — строки «По сотрудникам» и выбор сотрудника."""
        if not department_ids:
            return {}
        cursor.execute("""
            SELECT id, name FROM users
             WHERE department_id = ANY(%s) AND COALESCE(status, 'working') <> 'fired'
        """, (list(department_ids),))
        return {int(row[0]): row[1] for row in cursor.fetchall()}

    def get_task_analytics(self, requester_id, requester_role, query=None, include_tasks=False):
        """Отчёт «Аналитики»: показатели со сравнением периодов, динамика и разрезы.

        query — см. task_analytics.normalize_query: mode (all | assignee | author |
        subordinates | department), basis, date_from/date_to, sub_role и subject_id
        (сотрудник в «Моих сотрудниках»), фильтры project_ids, department_ids,
        person_ids, statuses, tags, priorities. include_tasks — отдать и сами строки
        задач периода (для Excel), без них ответ лёгкий.
        """
        requester_id = int(requester_id)
        role = normalize_role_value(requester_role)
        query = task_analytics.normalize_query(query, tag_codes=TASK_TAG_CODES)
        now = self._task_now()
        start, end = task_analytics.period_bounds(query['date_from'], query['date_to'], now.date())
        prev_start, prev_end = task_analytics.previous_period(start, end)

        scope = self._task_scope_filters(requester_id, role)
        if scope is None:
            raise PermissionError("TASK_FORBIDDEN")
        conditions, params, _person_board, _person_rest = scope
        conditions = list(conditions)
        params = list(params)

        # Вся компания — у суперадмина (он и так видит все задачи раздела, решение 01.12.2026).
        company = role_has_min(role, 'super_admin')
        with self._get_cursor() as cursor:
            people = self._task_analytics_people_tx(cursor, requester_id)
            own_departments = self._task_analytics_own_departments_tx(cursor, requester_id, everything=company)
            # Режимы по ТЗ §11: свои задачи — у всех, «Мои подчинённые» — у руководителя (глава отдела,
            # «Руководитель» из карточки), «Мои подразделения» — у главы, у суперадмина — вся компания.
            modes = ['assignee', 'author']
            if people:
                modes.append('subordinates')
            if own_departments:
                modes.append('department')
            # Без выбора (или выбор недоступен) — самый широкий из доступных: подразделения,
            # подчинённые, у сотрудника — «Я исполнитель».
            default_mode = next(key for key in ('department', 'subordinates', 'assignee') if key in modes)
            mode = query['mode'] if query['mode'] in modes else default_mode
            subject_id = None
            directions_for = None
            # Зона для разбивок по людям и отделам (ТЗ §03–04): персональная и подразделенческая
            # аналитика — только своих. None — без ограничения (вся компания).
            zone_people, zone_departments, people_role = set(), set(), 'assignee'
            zone_names = {}

            if mode == 'assignee':
                conditions.append(self._TASK_ASSIGNEE_EXISTS_SQL)
                params.extend([requester_id, requester_id])
            elif mode == 'author':
                conditions.append("(t.created_by = %s OR t.requested_by_id = %s)")
                params.extend([requester_id, requester_id])
            elif mode == 'subordinates':
                subject_ids = [person['id'] for person in people]
                if query['subject_id'] in subject_ids:
                    subject_id = query['subject_id']
                    subject_ids = [subject_id]
                zone_people = set(subject_ids)
                zone_names = {person['id']: person['name'] for person in people}
                people_role = 'author' if query['sub_role'] == 'author' else 'assignee'
                if query['sub_role'] == 'author':
                    conditions.append("(t.created_by = ANY(%s) OR t.requested_by_id = ANY(%s))")
                    params.extend([subject_ids, subject_ids])
                else:
                    conditions.append(
                        "(t.assigned_to = ANY(%s) OR EXISTS (SELECT 1 FROM task_assignees an_sa"
                        " WHERE an_sa.task_id = t.id AND an_sa.user_id = ANY(%s)))")
                    params.extend([subject_ids, subject_ids])
            elif mode == 'department' and company:
                # «Все подразделения» суперадмина — все задачи; разбивки без ограничения.
                zone_people, zone_departments = None, None
            elif mode == 'department':
                directions_for = [item['id'] for item in own_departments]
                zone_departments = set(directions_for)
                zone_names = self._task_analytics_department_people_tx(cursor, directions_for)
                zone_names.update({person['id']: person['name'] for person in people})
                zone_people = set(zone_names)
                # Задача отдела — где постановщик, поручитель или исполнитель из отдела,
                # и все задачи досок, привязанных к отделу.
                conditions.append(
                    "(EXISTS (SELECT 1 FROM users an_du WHERE an_du.id IN (t.created_by, t.requested_by_id)"
                    " AND an_du.department_id = ANY(%s))"
                    " OR EXISTS (SELECT 1 FROM task_assignees an_dta JOIN users an_dtu ON an_dtu.id = an_dta.user_id"
                    " WHERE an_dta.task_id = t.id AND an_dtu.department_id = ANY(%s))"
                    " OR EXISTS (SELECT 1 FROM task_projects an_dp WHERE an_dp.id = t.project_id"
                    " AND an_dp.board_type = 'project' AND an_dp.department_id = ANY(%s)))")
                params.extend([directions_for, directions_for, directions_for])

            # Грубый отсев по датам в базе (оба периода сразу); точный — по дате отбора ниже.
            lo = datetime.combine(prev_start, datetime.min.time())
            hi = datetime.combine(end + timedelta(days=1), datetime.min.time())
            basis = query['basis']
            if basis == 'created':
                conditions.append("t.created_at >= %s AND t.created_at < %s")
                params.extend([lo, hi])
            elif basis == 'due':
                conditions.append("t.due_at >= %s AND t.due_at < %s")
                params.extend([lo, hi])
            elif basis == 'completed':
                conditions.append(
                    "t.status IN ('completed', 'accepted') AND ((t.completed_at >= %s AND t.completed_at < %s)"
                    " OR EXISTS (SELECT 1 FROM task_status_history an_hx WHERE an_hx.task_id = t.id"
                    " AND an_hx.status_code IN ('completed', 'accepted')"
                    " AND an_hx.changed_at >= %s AND an_hx.changed_at < %s))")
                params.extend([lo, hi, lo, hi])
            else:
                conditions.append("t.created_at < %s AND (t.updated_at >= %s OR t.created_at >= %s)")
                params.extend([hi, lo, lo])

            # Неактуальные (сняты суперадмином с доски, 17.12.2026) в показатели не идут:
            # иначе снятая задача так и числилась бы «в работе» или «просроченной».
            conditions.append("t.irrelevant_at IS NULL")

            where_sql = 'WHERE ' + ' AND '.join(conditions) if conditions else ''
            cursor.execute(f"""
                SELECT t.id, t.status, t.is_backlog, t.created_at, t.started_at, t.completed_at, t.due_at,
                       t.initial_due_at, t.created_by, t.requested_by_id, t.estimate_minutes,
                       (t.is_regulation OR t.regulation_parent_id IS NOT NULL), t.project_id, p.name, p.code,
                       p.board_type, t.updated_at, t.tag, t.priority, t.assigned_to, t.subject, t.project_number
                  FROM tasks t
                  LEFT JOIN task_projects p ON p.id = t.project_id
                {where_sql}
                 ORDER BY t.id
                 LIMIT %s
            """, tuple(params) + (task_analytics.MAX_ROWS + 1,))
            rows = cursor.fetchall()
            truncated = len(rows) > task_analytics.MAX_ROWS
            rows = rows[:task_analytics.MAX_ROWS]
            task_ids = [int(row[0]) for row in rows]

            assignees = defaultdict(list)
            events = defaultdict(list)
            due_rows = defaultdict(list)
            spent = {}
            if task_ids:
                cursor.execute("""
                    SELECT task_id, user_id FROM task_assignees
                     WHERE task_id = ANY(%s) ORDER BY task_id, position, user_id
                """, (task_ids,))
                for task_id, user_id in cursor.fetchall():
                    assignees[int(task_id)].append(int(user_id))
                cursor.execute("""
                    SELECT task_id, status_code, changed_at FROM task_status_history
                     WHERE task_id = ANY(%s) ORDER BY task_id, changed_at, id
                """, (task_ids,))
                for task_id, code, at in cursor.fetchall():
                    events[int(task_id)].append((code, at))
                cursor.execute("""
                    SELECT c.task_id, c.old_due_at, c.new_due_at, c.reason, c.changed_at, u.name
                      FROM task_due_changes c LEFT JOIN users u ON u.id = c.changed_by
                     WHERE c.task_id = ANY(%s) ORDER BY c.task_id, c.changed_at, c.id
                """, (task_ids,))
                for task_id, old_due, new_due, reason, changed_at, changed_by_name in cursor.fetchall():
                    due_rows[int(task_id)].append((old_due, new_due, reason, changed_at, changed_by_name))
                cursor.execute("""
                    SELECT task_id, SUM(spent_minutes) FROM task_reports
                     WHERE task_id = ANY(%s) AND spent_minutes IS NOT NULL GROUP BY task_id
                """, (task_ids,))
                spent = {int(row[0]): int(row[1] or 0) for row in cursor.fetchall()}

            people_ids = {pid for ids in assignees.values() for pid in ids}
            for row in rows:
                for person_id in (row[8], row[9], row[19]):
                    if person_id:
                        people_ids.add(int(person_id))
            names, user_departments = {}, {}
            if people_ids:
                cursor.execute("SELECT id, name, department_id FROM users WHERE id = ANY(%s)", (list(people_ids),))
                for person_id, name, department_id in cursor.fetchall():
                    names[int(person_id)] = name
                    if department_id:
                        user_departments[int(person_id)] = int(department_id)
            department_names = {}
            department_ids = set(user_departments.values()) | set(directions_for or [])
            if department_ids:
                cursor.execute("SELECT id, name FROM departments WHERE id = ANY(%s)", (list(department_ids),))
                department_names = {int(row[0]): row[1] for row in cursor.fetchall()}

        tasks = []
        for row in rows:
            tid = int(row[0])
            timeline = task_analytics.task_timeline(row[3], events.get(tid), started_at=row[4],
                                                    completed_at=row[5], status=row[1])
            changes = due_rows.get(tid, [])
            postponements = sum(1 for old_due, new_due, *_rest in changes
                                if self._task_due_postponed(old_due, new_due))
            ids = assignees.get(tid) or ([int(row[19])] if row[19] else [])
            tasks.append({
                'id': tid, 'status': row[1], 'is_backlog': bool(row[2]), 'created_at': row[3],
                'started_at': row[4], 'completed_at': row[5], 'due_at': row[6], 'initial_due_at': row[7],
                'created_by': row[8], 'requested_by_id': row[9], 'estimate_minutes': row[10],
                'is_regular': bool(row[11]), 'project_id': row[12], 'project_name': row[13],
                'project_code': row[14], 'board_type': row[15], 'tag': row[17], 'priority': row[18],
                'assignee_ids': ids, 'postponements': postponements, 'due_changes': changes,
                'spent_minutes': spent.get(tid), 'subject': row[20], 'project_number': row[21],
                'activity_dates': [at for _code, at in events.get(tid, ())]
                + [change[3] for change in changes] + [row[16]],
                **timeline,
            })

        # Варианты фильтров — из задач режима и периода до самих фильтров: иначе выбрав
        # доску, другую уже не выбрать. Сотрудники и отделы — только своей зоны (ТЗ §03–04).
        in_any_period = [t for t in tasks if task_analytics.in_period(t, start, end, basis)
                         or task_analytics.in_period(t, prev_start, prev_end, basis)]
        names = {**names, **zone_names}
        options = self._task_analytics_options(in_any_period, names, user_departments, department_names, query,
                                               zone_people=zone_people, zone_departments=zone_departments,
                                               mode=mode)

        filtered = [t for t in tasks if task_analytics.matches_filters(t, query, user_departments)]
        current = [t for t in filtered if task_analytics.in_period(t, start, end, basis)]
        previous = [t for t in filtered if task_analytics.in_period(t, prev_start, prev_end, basis)]
        mode_labels = dict(task_analytics.MODE_LABELS)
        if company:
            mode_labels['department'] = task_analytics.COMPANY_LABEL
        personal = mode in ('assignee', 'author')
        metrics = task_analytics.compare(
            task_analytics.compute_metrics(current, now, requester_id),
            task_analytics.compute_metrics(previous, now, requester_id),
        )
        report = {
            'mode': mode,
            'mode_label': mode_labels[mode],
            'modes': [{'value': key, 'label': mode_labels[key]} for key in modes],
            'basis': basis,
            'basis_label': task_analytics.BASIS_LABELS[basis],
            'period': {'from': start.isoformat(), 'to': end.isoformat()},
            'previous_period': {'from': prev_start.isoformat(), 'to': prev_end.isoformat()},
            'generated_at': now.isoformat(),
            'sub_role': query['sub_role'],
            'subject_id': subject_id,
            'people': people,
            'own_departments': own_departments,
            'filters': {key: query[key] for key in ('project_ids', 'department_ids', 'person_ids',
                                                    'statuses', 'tags', 'priorities') if query[key]},
            'options': options,
            'metrics': metrics,
            'dynamics': task_analytics.dynamics(current, start, end, now),
            # Свои задачи — только по доскам: сравнение людей и отделов — аналитика руководителя
            # (ТЗ §03–04); у руководителя — только его люди и подразделения.
            'groups': {
                'boards': task_analytics.by_boards(current, now),
                'people': None if personal else task_analytics.by_people(
                    current, now, names, only=zone_people, role=people_role),
                'departments': None if personal else task_analytics.by_departments(
                    current, now, department_names, user_departments, only=zone_departments),
                'directions': (task_analytics.by_direction(current, directions_for, user_departments, now)
                               if directions_for else None),
            },
            'truncated': truncated,
        }
        if include_tasks:
            report['tasks'] = current
            report['names'] = names
            report['department_names'] = department_names
            report['user_departments'] = user_departments
        return report

    @staticmethod
    def _task_analytics_options(tasks, names, user_departments, department_names, query,
                                zone_people=None, zone_departments=None, mode=None):
        """Варианты фильтров. Сотрудники и отделы — только зоны смотрящего (None — вся компания);
        в своих задачах их нет вовсе, в «Моих подчинённых» сотрудник выбирается над отчётом."""
        boards, departments, people = {}, {}, {}
        with_people = mode == 'department'
        for task in tasks:
            key, label, _code = task_analytics.board_group(task)
            boards[key] = label
            if not with_people:
                continue
            for person_id in task.get('assignee_ids') or ():
                if zone_people is not None and person_id not in zone_people:
                    continue
                people[person_id] = names.get(person_id) or 'Сотрудник'
                department_id = user_departments.get(person_id)
                if zone_departments is not None and department_id not in zone_departments:
                    continue
                if department_id:
                    departments[department_id] = department_names.get(department_id) or 'Отдел'
                else:
                    departments['none'] = 'Без отдела'
            for person_id in (task.get('created_by'), task.get('requested_by_id')):
                if person_id and (zone_people is None or int(person_id) in zone_people):
                    people[int(person_id)] = names.get(int(person_id)) or 'Сотрудник'
        # Выбранное остаётся в списке, даже если за период задач по нему нет.
        for key in query.get('project_ids') or []:
            boards.setdefault(key, 'Доска')
        for key in query.get('department_ids') or []:
            departments.setdefault(key, department_names.get(key) or 'Отдел')
        for key in query.get('person_ids') or []:
            people.setdefault(key, names.get(key) or 'Сотрудник')

        def listed(items, order=None):
            values = [{'value': str(key), 'label': label} for key, label in items.items()]
            values.sort(key=order or (lambda item: str(item['label']).lower()))
            return values

        def board_order(item):
            # Проектные доски по подписи (ключ впереди), личные и «без проекта» — в конце.
            tail = {task_analytics.PERSONAL_BOARDS_KEY: 1, 'none': 2}.get(item['value'], 0)
            return (tail, str(item['label']).lower())

        return {
            'boards': listed(boards, board_order),
            'departments': listed(departments, lambda item: (item['value'] == 'none', str(item['label']).lower())),
            'people': listed(people),
        }
