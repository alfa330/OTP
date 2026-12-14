"""«Аналитика» задач (IC-8, ТЗ §11–§12): методика без базы.

Что человеку видно, решает база (tests/test_task_analytics_postgres.py); здесь —
что из уже отобранных задач считается правильно: доли и их знаменатели, «в срок»
по первому и нынешнему сроку против времени сдачи, время работы по истории статусов,
динамика, разрезы по доскам и отделам, направления, фильтры и разбор запроса, Excel.
"""
import unittest
from datetime import date, datetime

from openpyxl import load_workbook

import task_analytics as A
import task_analytics_export as X

NOW = datetime(2026, 12, 3, 12, 0)


def D(day, hour=10):
    return datetime(2026, 11, day, hour, 0)


def _task(tid, status, **extra):
    base = {'id': tid, 'status': status, 'created_at': D(1), 'due_at': None, 'initial_due_at': None,
            'returns': 0, 'review_waits': [], 'postponements': 0, 'assignee_ids': [], 'is_backlog': False}
    base.update(extra)
    return base


def _metrics(tasks, viewer=None):
    return A.metrics_by_key(A.compute_metrics(tasks, NOW, viewer))


class QueryTests(unittest.TestCase):
    def test_unknown_values_fall_back_instead_of_failing(self):
        query = A.normalize_query({
            'mode': 'units', 'basis': 'whenever', 'sub_role': 'boss', 'subject_id': 'x',
            'project_ids': '5,personal,none,abc,5', 'department_ids': '3,none', 'person_ids': '7,none,-1',
            'statuses': 'done,cancelled', 'tags': 'task,zzz', 'priorities': 'urgent,huge',
        }, tag_codes=('task', 'problem'))
        # Неизвестный режим — None: режим по умолчанию выбирает база по роли смотрящего.
        self.assertEqual((query['mode'], query['basis'], query['sub_role'], query['subject_id']),
                         (None, 'created', 'assignee', None))
        self.assertEqual(query['project_ids'], [5, 'personal', 'none'])
        self.assertEqual(query['department_ids'], [3, 'none'])
        self.assertEqual(query['person_ids'], [7])
        self.assertEqual(query['statuses'], ['done'])
        self.assertEqual(query['tags'], ['task'])
        self.assertEqual(query['priorities'], ['urgent'])

    def test_modes_are_those_of_the_tz(self):
        # ТЗ §11: «Я исполнитель», «Я постановщик», «Мои подчинённые», «Мои подразделения» — и только они.
        self.assertEqual(A.MODES, ('assignee', 'author', 'subordinates', 'department'))
        self.assertEqual([A.MODE_LABELS[key] for key in A.MODES],
                         ['Я исполнитель', 'Я постановщик', 'Мои подчинённые', 'Мои подразделения'])
        self.assertEqual(A.normalize_query({'mode': 'department'})['mode'], 'department')
        self.assertIsNone(A.normalize_query({'mode': 'all'})['mode'])


class PeriodTests(unittest.TestCase):
    def test_default_period_is_the_last_thirty_days_and_previous_is_as_long(self):
        start, end = A.period_bounds(None, None, date(2026, 12, 3))
        self.assertEqual((start, end), (date(2026, 11, 4), date(2026, 12, 3)))
        self.assertEqual(A.previous_period(start, end), (date(2026, 10, 5), date(2026, 11, 3)))

    def test_basis_picks_the_date_that_puts_a_task_in_the_period(self):
        task = _task(1, 'accepted', created_at=D(2), due_at=D(20), submitted_at=D(18), accepted_at=D(25),
                     activity_dates=[D(10)])
        inside = lambda basis, a, b: A.in_period(task, date(2026, 11, a), date(2026, 11, b), basis)  # noqa: E731
        self.assertTrue(inside('created', 1, 3))
        self.assertTrue(inside('due', 19, 21))
        self.assertTrue(inside('completed', 24, 26))       # принята — по дате приёмки
        self.assertFalse(inside('completed', 17, 19))
        self.assertTrue(inside('activity', 9, 11))
        on_review = _task(2, 'completed', created_at=D(2), submitted_at=D(18))
        self.assertTrue(A.in_period(on_review, date(2026, 11, 17), date(2026, 11, 19), 'completed'))


class TimelineTests(unittest.TestCase):
    def test_work_includes_rework_and_review_wait_is_separate(self):
        events = [('in_progress', D(2, 9)), ('completed', D(2, 13)), ('returned', D(3, 9)),
                  ('completed', D(3, 11)), ('accepted', D(4, 9))]
        line = A.task_timeline(D(1, 9), events, status='accepted')
        self.assertEqual(line['work_minutes'], 4 * 60 + 2 * 60)       # 4 ч до сдачи + 2 ч доработки
        self.assertEqual(line['review_waits'], [20 * 60, 22 * 60])    # ожидание проверки — отдельно
        self.assertEqual(line['returns'], 1)
        self.assertEqual(line['submitted_at'], D(3, 11))
        self.assertEqual(line['cycle_minutes'], 3 * 24 * 60)

    def test_submitted_without_taking_in_work_has_unknown_work_time(self):
        line = A.task_timeline(D(1, 9), [('completed', D(2, 9)), ('accepted', D(2, 12))], status='accepted')
        self.assertIsNone(line['work_minutes'])
        self.assertEqual(line['review_waits'], [180])

    def test_old_task_without_history_counts_from_start_to_submission(self):
        line = A.task_timeline(D(1), [], started_at=D(1, 12), completed_at=D(1, 15), status='accepted')
        self.assertEqual(line['work_minutes'], 180)
        self.assertEqual(line['submitted_at'], D(1, 15))
        self.assertEqual(line['cycle_minutes'], 5 * 60)


class MetricTests(unittest.TestCase):
    def test_rates_use_the_documented_denominators(self):
        tasks = [
            # Сдана вовремя по нынешнему сроку, но позже первого: срок переносили.
            _task(1, 'accepted', due_at=D(20), initial_due_at=D(10), submitted_at=D(15), postponements=1),
            # Сдана с опозданием, был возврат.
            _task(2, 'accepted', due_at=D(10), initial_due_at=D(10), submitted_at=D(12), returns=1),
            _task(3, 'in_progress', due_at=D(25)),                     # не сдана, срок прошёл
            _task(4, 'assigned'),                                      # без срока
            # На проверке после срока — исполнитель сдал, просрочкой не считается.
            _task(6, 'completed', due_at=D(20), submitted_at=D(21), created_by=42, requested_by_id=None),
            _task(7, 'completed', due_at=D(28), submitted_at=D(27), created_by=42, requested_by_id=9),
        ]
        m = _metrics(tasks, viewer=42)
        self.assertEqual(m['total']['value'], 6)
        self.assertEqual((m['completion_rate']['numerator'], m['completion_rate']['denominator']), (2, 6))
        self.assertEqual(m['on_time_rate']['value'], 50.0)            # 1 из 2 принятых со сроком
        self.assertEqual(m['on_time_initial_rate']['value'], 0.0)     # по первому сроку — 0 из 2
        self.assertEqual(m['overdue']['ids'], [3])
        # Открытая просрочка — из незданных со сроком: 1 из 1.
        self.assertEqual((m['open_overdue_rate']['numerator'], m['open_overdue_rate']['denominator']), (1, 1))
        self.assertEqual(m['no_deadline']['ids'], [4])
        self.assertEqual(m['postponed']['ids'], [1])
        self.assertEqual(m['first_pass_rate']['value'], 50.0)
        # Принимает поручитель, без него — постановщик: моя приёмка — только задача 6.
        self.assertEqual(m['awaiting_my_review']['ids'], [6])
        self.assertEqual(m['awaiting_review']['ids'], [6, 7])

    def test_zero_denominator_is_no_data_not_zero_percent(self):
        m = _metrics([_task(1, 'assigned')])
        for key in ('on_time_rate', 'on_time_initial_rate', 'first_pass_rate', 'avg_work', 'regular_on_time_rate',
                    'open_overdue_rate', 'planned_effort', 'effort_delta'):
            with self.subTest(key=key):
                self.assertIsNone(m[key]['value'])
        self.assertEqual(m['completion_rate']['value'], 0.0)
        self.assertEqual(m['total']['value'], 1)

    def test_effort_and_regular_tasks(self):
        tasks = [
            _task(1, 'accepted', estimate_minutes=60, spent_minutes=90, is_regular=True, due_at=D(5),
                  submitted_at=D(4)),
            _task(2, 'in_progress', estimate_minutes=30, is_regular=True, due_at=D(6)),
            _task(3, 'assigned', spent_minutes=15),
        ]
        m = _metrics(tasks)
        self.assertEqual(m['planned_effort']['value'], 90)
        self.assertEqual(m['actual_effort']['value'], 105)
        self.assertEqual(m['effort_delta']['value'], 30)              # только где есть и план, и факт
        self.assertEqual(m['regular_on_time_rate']['value'], 50.0)    # 1 из 2 повторов с наступившим сроком

    def test_previous_period_gives_a_signed_delta(self):
        now = A.compute_metrics([_task(1, 'accepted'), _task(2, 'accepted')], NOW)
        before = A.compute_metrics([_task(3, 'accepted')], NOW)
        compared = A.metrics_by_key(A.compare(now, before))
        self.assertEqual((compared['done']['value'], compared['done']['previous'], compared['done']['delta']), (2, 1, 1))
        self.assertIsNone(compared['on_time_rate']['delta'])

    def test_no_cancel_or_queue_metrics_on_this_board_format(self):
        keys = {key for key, _label, _unit in A.METRICS}
        self.assertFalse(keys & {'cancelled', 'no_assignee'})


class DynamicsTests(unittest.TestCase):
    def test_bucket_follows_the_period_length(self):
        self.assertEqual(A.bucket_size(date(2026, 11, 1), date(2026, 11, 30)), 'day')
        self.assertEqual(A.bucket_size(date(2026, 9, 1), date(2026, 11, 30)), 'week')
        self.assertEqual(A.bucket_size(date(2026, 1, 1), date(2026, 12, 31)), 'month')

    def test_created_done_and_overdue_land_in_their_days(self):
        tasks = [
            _task(1, 'accepted', created_at=D(2), accepted_at=D(4), submitted_at=D(3)),
            _task(2, 'in_progress', created_at=D(2), due_at=D(5)),
            _task(3, 'accepted', created_at=D(3), due_at=D(4), submitted_at=D(4, 9), accepted_at=D(6)),
        ]
        rows = {row['start']: row for row in A.dynamics(tasks, date(2026, 11, 1), date(2026, 11, 7), NOW)['rows']}
        self.assertEqual(rows['2026-11-02']['created'], 2)
        self.assertEqual(rows['2026-11-04']['done'], 1)
        self.assertEqual(rows['2026-11-05']['overdue'], 1)
        self.assertEqual(rows['2026-11-04']['overdue'], 0)            # сдана до срока


class GroupTests(unittest.TestCase):
    def test_personal_boards_are_one_row_and_no_project_is_separate(self):
        tasks = [
            _task(1, 'assigned', project_id=5, project_code='IC', project_name='iCore', board_type='project'),
            _task(2, 'assigned', project_id=9, project_code='P448', project_name='Личная', board_type='personal'),
            _task(3, 'assigned', project_id=10, project_code='P2', project_name='Личная', board_type='personal'),
            _task(4, 'assigned', project_id=None),
        ]
        rows = {row['id']: row for row in A.by_boards(tasks, NOW)}
        self.assertEqual(rows[5]['name'], 'IC · iCore')
        self.assertEqual((rows['personal']['name'], rows['personal']['total']), ('Личные доски', 2))
        self.assertEqual(rows['none']['name'], 'Без проекта')

    def test_departments_by_assignee_and_coassignees_count_for_each(self):
        tasks = [_task(1, 'accepted', assignee_ids=[11, 12]), _task(2, 'assigned', assignee_ids=[13])]
        rows = {row['id']: row for row in A.by_departments(tasks, NOW, {1: 'СЗоВ', 2: 'IT'}, {11: 1, 12: 2})}
        self.assertEqual((rows[1]['name'], rows[1]['total']), ('СЗоВ', 1))
        self.assertEqual((rows[2]['name'], rows[2]['total']), ('IT', 1))
        self.assertEqual((rows['none']['name'], rows['none']['total']), ('Без отдела', 1))
        people = {row['id']: row['total'] for row in A.by_people(tasks, NOW, {11: 'А', 12: 'Б', 13: 'В'})}
        self.assertEqual(people, {11: 1, 12: 1, 13: 1})

    def test_breakdowns_show_only_the_viewers_zone(self):
        # ТЗ §03–04: персональная и подразделенческая аналитика — только своих людей и отделов.
        tasks = [_task(1, 'accepted', assignee_ids=[11, 12], created_by=31),
                 _task(2, 'assigned', assignee_ids=[13], created_by=11, requested_by_id=32)]
        names = {11: 'А', 12: 'Б', 13: 'В', 31: 'Г', 32: 'Д'}
        rows = {row['id']: row['total'] for row in A.by_people(tasks, NOW, names, only={11, 13})}
        self.assertEqual(rows, {11: 1, 13: 1})
        # «Поставили» в «Моих подчинённых» — строки по постановщику и поручителю.
        rows = {row['id']: row['total'] for row in A.by_people(tasks, NOW, names, only={11, 32}, role='author')}
        self.assertEqual(rows, {11: 1, 32: 1})
        departments = {row['id'] for row in A.by_departments(tasks, NOW, {1: 'СЗоВ', 2: 'IT'}, {11: 1, 12: 2, 13: 2},
                                                             only={1})}
        self.assertEqual(departments, {1})

    def test_four_directions_relative_to_the_department(self):
        user_departments = {1: 7, 2: 7, 3: 8, 4: 8}
        tasks = [
            _task(1, 'assigned', created_by=1, assignee_ids=[2]),   # внутри отдела 7
            _task(2, 'assigned', created_by=3, assignee_ids=[1]),   # пришла в отдел 7
            _task(3, 'assigned', created_by=2, assignee_ids=[4]),   # ушла из отдела 7
            _task(4, 'assigned', created_by=3, assignee_ids=[4]),   # на доске отдела, но между чужими
        ]
        rows = {row['id']: row['ids'] for row in A.by_direction(tasks, [7], user_departments, NOW)}
        self.assertEqual(rows, {'internal': [1], 'incoming': [2], 'outgoing': [3], 'external': [4]})


class FilterTests(unittest.TestCase):
    def test_filters_narrow_by_board_department_person_and_status(self):
        user_departments = {11: 1, 12: 2}
        task = _task(1, 'in_progress', project_id=5, board_type='project', assignee_ids=[11], created_by=20,
                     tag='task', priority='urgent')
        personal = _task(2, 'assigned', project_id=9, board_type='personal', assignee_ids=[12])

        def keep(item, **query):
            base = {'project_ids': [], 'department_ids': [], 'person_ids': [], 'statuses': [], 'tags': [],
                    'priorities': []}
            base.update(query)
            return A.matches_filters(item, base, user_departments)

        self.assertTrue(keep(task))
        self.assertTrue(keep(task, project_ids=[5]))
        self.assertFalse(keep(task, project_ids=['personal']))
        self.assertTrue(keep(personal, project_ids=['personal']))
        self.assertTrue(keep(task, department_ids=[1]))
        self.assertFalse(keep(task, department_ids=[2]))
        self.assertTrue(keep(task, person_ids=[20]))                # постановщик тоже «сотрудник задачи»
        self.assertTrue(keep(task, statuses=['in_progress']))
        self.assertFalse(keep(task, statuses=['done']))
        self.assertFalse(keep(task, priorities=['normal']))


class ExportTests(unittest.TestCase):
    def test_workbook_has_every_sheet_and_lowercase_dates(self):
        task = _task(1, 'accepted', project_id=5, project_code='IC', project_number=12, project_name='iCore',
                     board_type='project', subject='Отчёт', assignee_ids=[11], created_by=20, due_at=D(10),
                     submitted_at=D(9), accepted_at=D(11),
                     due_changes=[(D(5), D(10), 'ждали доступ', D(4), 'Аскар')], postponements=1)
        report = {
            'mode_label': 'Все доступные доски', 'basis_label': 'Дата постановки',
            'period': {'from': '2026-11-01', 'to': '2026-11-30'},
            'previous_period': {'from': '2026-10-02', 'to': '2026-10-31'},
            'filters': {'project_ids': [5]}, 'options': {'boards': [{'value': '5', 'label': 'IC · iCore'}]},
            'metrics': A.compare(A.compute_metrics([task], NOW), A.compute_metrics([], NOW)),
            'dynamics': A.dynamics([task], date(2026, 11, 1), date(2026, 11, 30), NOW),
            'groups': {'boards': A.by_boards([task], NOW), 'people': [], 'departments': [], 'directions': None},
            'tasks': [task], 'names': {11: 'Дана', 20: 'Аскар'},
        }
        book = load_workbook(X.build_workbook(report))
        self.assertEqual(book.sheetnames, ['Показатели', 'Динамика', 'По доскам', 'Сотрудники', 'Отделы',
                                           'Задачи', 'Переносы срока'])
        self.assertIn('доски: IC · iCore', book['Показатели']['A4'].value)
        tasks_sheet = book['Задачи']
        self.assertEqual(tasks_sheet['A2'].value, 'IC-12')
        self.assertEqual(tasks_sheet['G2'].number_format, 'dd.mm.yyyy hh:mm')
        moves = book['Переносы срока']
        self.assertEqual([moves.cell(row=2, column=col).value for col in (1, 5, 6)], ['IC-12', 'ждали доступ', 'Аскар'])
        # Свои задачи («Я исполнитель», «Я постановщик») — без разрезов по людям и отделам, без их листов.
        report['groups'] = {'boards': A.by_boards([task], NOW), 'people': None, 'departments': None, 'directions': None}
        self.assertEqual(load_workbook(X.build_workbook(report)).sheetnames,
                         ['Показатели', 'Динамика', 'По доскам', 'Задачи', 'Переносы срока'])


if __name__ == '__main__':
    unittest.main()
