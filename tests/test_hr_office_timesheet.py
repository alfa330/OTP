"""«Табель учета рабочего времени»: расчёт без базы — план, статусы, минуты, правки, итоги.

Числа взяты из сверки с образцом HR за октябрь 2026: 5/2 — 21 плановый день (26.10 —
перенос праздника), опоздание — минусом под ячейкой, переработка — в комментарий."""
import re
import unittest
from datetime import date, time
from pathlib import Path
from unittest import mock

from hr_office import rules, timesheet

OCTOBER = rules.month_days(date(2026, 10, 1), date(2026, 10, 31))
HOLIDAYS = {date(2026, 10, 25), date(2026, 10, 26)}


def fact(late=0, over=0, present=True, plan_hours=None):
    return {'late': late, 'over': over, 'present': present, 'planned': plan_hours is not None,
            'plan_hours': plan_hours}


def row(person=None, plan=None, periods=(), facts=None, edits=None, note=None, until=date(2026, 10, 31),
        fact_until=date(2026, 10, 31)):
    person = {'user_id': 1, 'name': 'Тестов Тест', 'status': 'working', **(person or {})}
    if plan is None:
        plan, _source, _pattern = timesheet.person_plan(person, OCTOBER, HOLIDAYS, None, set(), facts or {},
                                                        fact_until, periods)
    return timesheet.build_person_row(person, OCTOBER, holidays=HOLIDAYS, until=until, fact_until=fact_until,
                                      plan=plan, plan_source='calendar', pattern='5/2', periods=periods,
                                      facts=facts or {}, edits=edits or {}, note=note)


class PlanTests(unittest.TestCase):
    def test_calendar_five_two_october_2026_is_21_days(self):
        plan, source, pattern = timesheet.person_plan({}, OCTOBER, HOLIDAYS, None, set(), {}, date(2026, 10, 31))
        self.assertEqual((len(plan), source, pattern), (21, 'calendar', '5/2'))
        self.assertNotIn(date(2026, 10, 26), plan)
        self.assertEqual(sum(plan.values()), 168)

    def test_day_hours_override(self):
        plan, *_ = timesheet.person_plan({'day_hours': 4}, OCTOBER, HOLIDAYS, None, set(), {}, date(2026, 10, 31))
        self.assertEqual(sum(plan.values()), 84)

    def test_icore_shifts_win_and_follow_shift_length(self):
        shifts = [(date(2026, 10, 3), time(9, 0), time(18, 0)), (date(2026, 10, 4), time(9, 0), time(21, 0))]
        plan, source, _ = timesheet.person_plan({}, OCTOBER, HOLIDAYS, shifts, set(), {}, date(2026, 10, 31))
        self.assertEqual(source, 'icore')
        self.assertEqual(plan, {date(2026, 10, 3): 8.0, date(2026, 10, 4): 11.0})

    def test_personal_schedule_from_otmetki_for_past_days(self):
        # Почасовик: план есть только по вторникам по 2 часа — календарь 5/2 его бы исказил.
        facts = {day: fact(plan_hours=2.0) for day in OCTOBER if day.weekday() == 1}
        plan, source, _ = timesheet.person_plan({}, OCTOBER, HOLIDAYS, None, set(), facts, date(2026, 10, 31))
        self.assertEqual(source, 'otmetki')
        self.assertEqual(set(plan), set(facts))
        self.assertTrue(all(hours == 2.0 for hours in plan.values()))

    def test_vacation_days_keep_calendar_norm_for_plan(self):
        facts = {day: fact(plan_hours=8.0) for day in OCTOBER if day.weekday() < 5 and day.day > 2 and day not in HOLIDAYS}
        periods = [('annual_leave', date(2026, 10, 1), date(2026, 10, 2))]
        plan, *_ = timesheet.person_plan({}, OCTOBER, HOLIDAYS, None, set(), facts, date(2026, 10, 31), periods)
        self.assertEqual(len(plan), 21)


class CellTests(unittest.TestCase):
    def test_statuses_become_letters_and_weekends_v(self):
        result = row(periods=[('annual_leave', date(2026, 10, 1), date(2026, 10, 2)),
                              ('bs', date(2026, 10, 12), date(2026, 10, 12)),
                              ('sick_leave', date(2026, 10, 13), date(2026, 10, 13))])
        cells = result['cells']
        self.assertEqual([cells[0]['v'], cells[1]['v'], cells[2]['v']], ['О', 'О', 'В'])
        self.assertEqual(cells[11]['v'], 'А')
        self.assertEqual(cells[12]['v'], 'Б')
        self.assertEqual(cells[25]['v'], 'В')   # 26.10 — перенос праздника
        self.assertEqual(result['totals']['absences'], 4)
        self.assertEqual(result['totals']['shifts'], 17)

    def test_lateness_is_negative_under_the_cell_and_overwork_goes_to_comment(self):
        facts = {date(2026, 10, 5): fact(late=31), date(2026, 10, 6): fact(over=45)}
        result = row(facts=facts)
        self.assertEqual(result['cells'][4]['m'], -31)
        self.assertIsNone(result['cells'][5]['m'])
        self.assertEqual(result['totals']['minutes'], -31)
        self.assertIn('Переработка 45 мин', result['note_auto'])

    def test_manual_edit_wins_and_is_marked(self):
        result = row(edits={date(2026, 10, 5): {'value': '4', 'minutes': 'в офисе'}})
        cell = result['cells'][4]
        self.assertEqual((cell['v'], cell['cv'], cell['m'], cell['edited']), ('4', '8', 'в офисе', True))
        self.assertEqual(result['totals']['hours'], 164)

    def test_days_before_hire_are_empty_and_comment_tells_why(self):
        result = row(person={'hire_date': date(2026, 10, 12)})
        self.assertEqual(result['cells'][10]['v'], '')
        self.assertEqual(result['cells'][11]['v'], '8')
        self.assertIn('Прием 12.10.2026', result['note_auto'])
        self.assertEqual(result['plan_days'], 21)   # норма месяца, как в образце HR

    def test_days_after_until_are_empty(self):
        result = row(until=date(2026, 10, 15))
        self.assertEqual(result['cells'][14]['v'], '8')
        self.assertEqual(result['cells'][15]['v'], '')

    def test_no_marks_on_planned_day_is_flagged_for_people_with_card(self):
        result = row(person={'has_card': True}, facts={date(2026, 10, 6): fact(present=False)})
        self.assertTrue(result['cells'][4]['no_marks'])
        self.assertTrue(result['cells'][5]['no_marks'])


class DayFactTests(unittest.TestCase):
    """Окно дня (15.12.2026): приход и уход против плана — из строк «Отметок»."""

    def test_two_rows_give_first_in_and_last_out(self):
        rows = [{'plan_in': '2026-10-05T09:00:00+05:00', 'plan_out': '2026-10-05T13:00:00+05:00',
                 'fact_in': '2026-10-05T09:14:00+05:00', 'fact_out': '2026-10-05T13:02:00+05:00', 'late_minutes': 14},
                {'plan_in': '2026-10-05T14:00:00+05:00', 'plan_out': '2026-10-05T18:00:00+05:00',
                 'fact_in': '2026-10-05T13:58:00+05:00', 'fact_out': '2026-10-05T19:05:00+05:00',
                 'overwork_minutes': 51}]
        result = timesheet.day_fact(rows)
        self.assertEqual((result['plan_in'], result['plan_out'], result['in'], result['out']),
                         ('09:00', '18:00', '09:14', '19:05'))
        self.assertEqual((result['late'], result['over'], result['norm']), (14, 51, None))

    def test_utc_time_is_shown_on_almaty_clock(self):
        result = timesheet.day_fact([{'plan_in': '2026-10-05T04:00:00Z', 'fact_in': '2026-10-05T04:14:00+00:00'}])
        self.assertEqual((result['plan_in'], result['in']), ('09:00', '09:14'))

    def test_night_shift_keeps_its_own_clock(self):
        result = timesheet.day_fact([{'plan_in': '2026-10-05T20:00:00+05:00', 'plan_out': '2026-10-06T08:00:00+05:00',
                                      'fact_in': '2026-10-05T19:55:00+05:00', 'fact_out': '2026-10-06T08:40:00+05:00'}])
        self.assertEqual((result['plan_in'], result['plan_out'], result['in'], result['out']),
                         ('20:00', '08:00', '19:55', '08:40'))

    def test_hourly_worker_has_norm_instead_of_shift(self):
        result = timesheet.day_fact([{'plan_mode': 'hours', 'hours_norm': 2.5, 'fact_in': '2026-10-05T10:00:00+05:00'}])
        self.assertEqual((result['norm'], result['plan_in'], result['in'], result['out']), (2.5, None, '10:00', None))

    def test_cell_keeps_only_filled_fields(self):
        self.assertEqual(timesheet.cell_fact({'plan_in': '09:00', 'plan_out': '18:00', 'in': None, 'out': None,
                                              'norm': None, 'late': 0, 'over': 0, 'present': False}),
                         {'plan_in': '09:00', 'plan_out': '18:00'})
        self.assertIsNone(timesheet.cell_fact(fact()))

    def test_day_window_gets_facts_up_to_fact_until(self):
        facts = {date(2026, 10, 5): {**fact(late=14, over=30), 'plan_in': '09:00', 'plan_out': '18:00',
                                     'in': '09:14', 'out': '18:44'},
                 date(2026, 10, 20): {**fact(), 'in': '09:00'}}
        result = row(facts=facts, fact_until=date(2026, 10, 15))
        self.assertEqual(result['cells'][4]['fact'], {'plan_in': '09:00', 'plan_out': '18:00', 'in': '09:14',
                                                      'out': '18:44', 'late': 14, 'over': 30})
        self.assertNotIn('fact', result['cells'][19])
        self.assertNotIn('fact', result['cells'][5])


class MonthTotalsTests(unittest.TestCase):
    """Конец строки (15.12.2026): сколько раз за месяц опоздал и переработал и сколько минут."""

    def test_counts_and_minutes(self):
        facts = {date(2026, 10, 5): fact(late=14), date(2026, 10, 6): fact(late=31, over=20),
                 date(2026, 10, 7): fact(over=45)}
        totals = row(facts=facts)['totals']
        self.assertEqual((totals['late_days'], totals['late_minutes']), (2, 45))
        self.assertEqual((totals['over_days'], totals['over_minutes']), (2, 65))

    def test_hr_edit_under_the_cell_wins(self):
        # «+40» — переработка дня по HR вместо расчёта; пустая правка снимает опоздание; «−5» — опоздание по HR,
        # переработка дня при этом остаётся по расчёту.
        facts = {date(2026, 10, 5): fact(late=14, over=90), date(2026, 10, 6): fact(late=31),
                 date(2026, 10, 7): fact(over=45)}
        edits = {date(2026, 10, 5): {'minutes': '40'}, date(2026, 10, 6): {'minutes': ''},
                 date(2026, 10, 7): {'minutes': '-5'}}
        result = row(facts=facts, edits=edits)
        totals = result['totals']
        self.assertEqual((totals['late_days'], totals['late_minutes']), (1, 5))
        self.assertEqual((totals['over_days'], totals['over_minutes']), (2, 85))
        self.assertEqual(result['overwork'], 85)
        self.assertIn('Переработка 85 мин', result['note_auto'])

    def test_text_under_the_cell_is_not_lateness(self):
        result = row(facts={date(2026, 10, 5): fact(late=14)}, edits={date(2026, 10, 5): {'minutes': 'в офисе'}})
        self.assertEqual((result['totals']['late_days'], result['totals']['late_minutes']), (0, 0))

    def test_overwork_in_vacation_is_not_counted(self):
        result = row(facts={date(2026, 10, 5): fact(over=60)},
                     periods=[('annual_leave', date(2026, 10, 5), date(2026, 10, 5))])
        self.assertEqual((result['totals']['over_days'], result['totals']['over_minutes'], result['overwork']), (0, 0, 0))

    def test_screen_comment_has_no_overwork_but_file_comment_does(self):
        result = row(person={'hire_date': date(2026, 10, 12)}, facts={date(2026, 10, 13): fact(over=45)})
        self.assertEqual(result['note_events'], 'Прием 12.10.2026')
        self.assertEqual(result['note_auto'], 'Прием 12.10.2026; Переработка 45 мин')


class DayWindowHintsTests(unittest.TestCase):
    """Окно дня (владелец 15.12.2026: «не понятно — нужны значки i, расшифровка»): у каждой кнопки «Значения
    дня» есть расшифровка — строка легенды табеля, а у каждого блока окна — своя «i»."""

    SOURCE = (Path(__file__).resolve().parents[1] / 'src' / 'components' / 'hr_office' / 'HrTimesheetTab.jsx')

    def test_quick_values_are_exactly_the_legend_codes(self):
        source = self.SOURCE.read_text(encoding='utf-8')
        quick = re.search(r"const QUICK = \[([^\]]*)\]", source).group(1)
        self.assertEqual(re.findall(r"'([^']+)'", quick), [code for code, _text in rules.LEGEND])
        self.assertIn('legend={boot.legend || []}', source)

    def test_every_block_of_the_window_has_its_i(self):
        source = self.SOURCE.read_text(encoding='utf-8')
        for label in ('<WindowLabel text="По «Отметкам»"', '<WindowLabel text="Значение дня"',
                      '<WindowLabel text="Под ячейкой"', 'title="По расчёту"'):
            self.assertIn(label, source)


class SnapshotTotalsTests(unittest.TestCase):
    """Табель, закрытый до 15.12.2026: итоги опозданий и переработки досчитываются по самому снимку."""

    def test_old_snapshot_gets_totals_from_its_cells(self):
        person = {'cells': [{'m': -14}, {'m': 'в офисе'}, {'m': -31}, {'m': 40}, {'m': None}, {}],
                  'totals': {'minutes': -5}, 'overwork': 95, 'note_auto': 'Прием 12.10.2026; Переработка 95 мин'}
        timesheet.fill_day_totals({'groups': [{'people': [person]}]})
        totals = person['totals']
        self.assertEqual((totals['late_days'], totals['late_minutes']), (2, 45))
        self.assertEqual((totals['over_days'], totals['over_minutes']), (None, 95))
        self.assertEqual((totals['minutes'], person['note_events']), (-5, 'Прием 12.10.2026'))

    def test_new_snapshot_is_left_as_is(self):
        totals = {'late_days': 0, 'late_minutes': 0, 'over_days': 0, 'over_minutes': 0}
        person = {'cells': [{'m': -14}], 'totals': dict(totals), 'overwork': 10, 'note_events': '',
                  'note_auto': 'Переработка 10 мин'}
        timesheet.fill_day_totals({'groups': [{'people': [person]}]})
        self.assertEqual((person['totals'], person['note_events']), (totals, ''))


class LiveTodayCellTests(unittest.TestCase):
    """Сегодняшний день на экране (14.12.2026): опоздание сразу после прихода, точка — после начала смены."""

    TODAY = date(2026, 10, 14)

    def cell(self, result, day):
        return result['cells'][day.day - 1]

    def test_lateness_is_shown_as_soon_as_the_person_came(self):
        result = timesheet.build_person_row(
            {'user_id': 1, 'name': 'Тестов Тест', 'status': 'working'}, OCTOBER, holidays=HOLIDAYS,
            until=date(2026, 10, 31), fact_until=self.TODAY, plan={self.TODAY: 8.0}, plan_source='otmetki',
            pattern='', periods=(), facts={self.TODAY: fact(late=12, plan_hours=8.0)}, edits={}, note=None,
            live_day=self.TODAY)
        self.assertEqual((self.cell(result, self.TODAY)['v'], self.cell(result, self.TODAY)['m']), ('8', -12))

    def build(self, facts, person=None):
        person = {'user_id': 1, 'name': 'Тестов Тест', 'status': 'working', **(person or {})}
        plan, *_ = timesheet.person_plan(person, OCTOBER, HOLIDAYS, None, set(), {}, self.TODAY)
        return timesheet.build_person_row(person, OCTOBER, holidays=HOLIDAYS, until=date(2026, 10, 31),
                                          fact_until=self.TODAY, plan=plan, plan_source='calendar', pattern='5/2',
                                          periods=(), facts=facts, edits={}, note=None, live_day=self.TODAY)

    def test_not_arrived_yet_is_not_flagged_before_the_shift_starts(self):
        result = self.build({self.TODAY: fact(present=False)})
        self.assertFalse(self.cell(result, self.TODAY)['no_marks'])

    def test_no_show_after_the_threshold_is_flagged(self):
        absent = {**fact(present=False), 'absent': True}
        result = self.build({self.TODAY: absent})
        self.assertTrue(self.cell(result, self.TODAY)['no_marks'])

    def test_card_owner_without_a_row_today_waits_but_yesterday_is_flagged(self):
        result = self.build({}, person={'has_card': True})
        self.assertFalse(self.cell(result, self.TODAY)['no_marks'])
        self.assertTrue(self.cell(result, date(2026, 10, 13))['no_marks'])

    def test_overwork_after_leaving_today_goes_to_comment(self):
        result = self.build({self.TODAY: fact(over=30)})
        self.assertIn('Переработка 30 мин', result['note_auto'])

    def test_absent_status_is_the_otmetki_one(self):
        from group_late import attendance
        self.assertEqual(timesheet.ABSENT_STATUS, attendance.STATUS_ABSENT)
        self.assertTrue(timesheet.day_fact([{'status': attendance.STATUS_ABSENT}])['absent'])
        self.assertFalse(timesheet.day_fact([{'status': attendance.STATUS_PENDING}])['absent'])


class ReadFactsTests(unittest.TestCase):
    """Окно факта: экран — по сегодня с памятью, закрытие — по вчера, сбой источников — как раньше."""

    START, END, TODAY = date(2026, 10, 1), date(2026, 10, 31), date(2026, 10, 14)

    def read(self, payload=None, error=None, **kwargs):
        from group_late import attendance_cache
        kwargs = {'until': self.END, 'today': self.TODAY, **kwargs}
        with mock.patch.object(attendance_cache, 'rows_for', side_effect=error,
                               return_value=payload or {'rows': [], 'pending_days': [], 'live_ok': True}) as rows_for:
            result = timesheet.read_facts(object(), self.START, kwargs['until'], kwargs['today'],
                                          live_today=kwargs.get('live_today', False))
        return result, rows_for

    def test_screen_reads_through_today_with_memory(self):
        result, rows_for = self.read(live_today=True)
        self.assertEqual(rows_for.call_args.args[1:], (self.START, self.TODAY))
        self.assertEqual(rows_for.call_args.kwargs, {'live_memo_seconds': timesheet.LIVE_TODAY_MEMO_SECONDS})
        self.assertEqual((result['fact_until'], result['live_day'], result['live_failed']),
                         (self.TODAY, self.TODAY, False))

    def test_closing_stops_at_yesterday_without_sources(self):
        result, rows_for = self.read()
        self.assertEqual(rows_for.call_args.args[1:], (self.START, date(2026, 10, 13)))
        self.assertEqual(rows_for.call_args.kwargs, {'live_memo_seconds': None})
        self.assertIsNone(result['live_day'])

    def test_failed_today_is_shown_as_before(self):
        rows = [{'date': '2026-10-13', 'employee_id': 'wp:1'}, {'date': '2026-10-14', 'employee_id': 'wp:1'}]
        result, _ = self.read(payload={'rows': rows, 'pending_days': [], 'live_ok': False}, live_today=True)
        self.assertEqual([item['date'] for item in result['rows']], ['2026-10-13'])
        self.assertEqual((result['fact_until'], result['live_day'], result['live_failed'], result['ok']),
                         (date(2026, 10, 13), None, True, True))

    def test_until_before_today_has_no_live_day(self):
        result, rows_for = self.read(until=date(2026, 10, 10), live_today=True)
        self.assertEqual(rows_for.call_args.args[1:], (self.START, date(2026, 10, 10)))
        self.assertEqual(rows_for.call_args.kwargs, {'live_memo_seconds': None})
        self.assertIsNone(result['live_day'])

    def test_first_day_of_month(self):
        result, rows_for = self.read(today=self.START, live_today=True)
        self.assertEqual(rows_for.call_args.args[1:], (self.START, self.START))
        self.assertEqual(result['live_day'], self.START)
        result, rows_for = self.read(today=self.START)
        self.assertEqual((rows_for.call_count, result['rows']), (0, []))

    def test_broken_cache_is_not_ok_and_has_no_live_day(self):
        result, _ = self.read(error=RuntimeError('база'), live_today=True)
        self.assertEqual((result['ok'], result['live_day'], result['fact_until']), (False, None, date(2026, 10, 13)))


class DismissalTests(unittest.TestCase):
    def test_dismissal_day_is_the_last_working_day(self):
        result = row(person={'status': 'fired'}, periods=[('dismissal', date(2026, 10, 15), None)])
        self.assertEqual(result['cells'][14]['v'], '8')     # 15.10 — последний рабочий
        self.assertEqual(result['cells'][15]['v'], '')
        self.assertIn('Увольнение 15.10.2026', result['note_auto'])

    def test_open_dismissal_of_working_person_is_ignored(self):
        # На проде у действующего СВ с весны висит открытое «Увольнение» — табель не пустеет.
        result = row(person={'status': 'working'}, periods=[('dismissal', date(2026, 3, 1), None)])
        self.assertEqual(result['cells'][20]['v'], '8')

    def test_closed_dismissal_blanks_only_its_days(self):
        result = row(person={'status': 'working'}, periods=[('dismissal', date(2026, 10, 5), date(2026, 10, 11))])
        self.assertEqual(result['cells'][4]['v'], '8')      # 05.10 — последний день перед уходом
        self.assertEqual(result['cells'][5]['v'], '')
        self.assertEqual(result['cells'][11]['v'], '8')     # 12.10 — вернулся


class MatchingTests(unittest.TestCase):
    """Тёзка из другого отдела не отдаёт свои опоздания человеку из табеля."""

    def test_namesake_outside_roster_does_not_leak_into_roster(self):
        from db.group_late import GroupLateMixin

        class FakeDb(GroupLateMixin):
            # Таблица свёртки казахских букв живёт в Database — та же, что у «Отметок».
            _GLB_NAME_FOLD = str.maketrans({'ә': 'а', 'ғ': 'г', 'қ': 'к', 'ң': 'н', 'ө': 'о', 'ұ': 'у', 'ү': 'у',
                                            'һ': 'х', 'і': 'и', 'ё': 'е', 'й': 'и', 'ь': '', 'ъ': ''})

        everyone = [{'user_id': 1, 'name': 'Иванова Анна Петровна', 'status': 'working'},
                    {'user_id': 2, 'name': 'Иванова Анна Сергеевна', 'status': 'working'}]
        rows = [{'employee_id': 'wp-2', 'employee': 'Иванова Анна Сергеевна', 'date': '2026-10-05', 'late_minutes': 40}]
        cards = [{'ext_id': 'wp-2', 'full_name': 'Иванова Анна Сергеевна'}]
        facts, owners = timesheet.match_rows_to_people(FakeDb, {1}, everyone, rows, cards, {})
        self.assertEqual(facts, {})
        self.assertEqual(owners, set())


class RosterTests(unittest.TestCase):
    PEOPLE = [
        {'user_id': 1, 'project_value': 'ЦО', 'status': 'working', 'hire_date': None, 'dismissal_from': None},
        {'user_id': 2, 'project_value': 'Регионы', 'status': 'working', 'hire_date': None, 'dismissal_from': None},
        {'user_id': 3, 'project_value': 'ЦО', 'status': 'working', 'hire_date': date(2026, 11, 3), 'dismissal_from': None},
        {'user_id': 4, 'project_value': 'ЦО', 'status': 'fired', 'hire_date': None, 'dismissal_from': date(2026, 10, 20)},
        {'user_id': 5, 'project_value': 'ЦО', 'status': 'fired', 'hire_date': None, 'dismissal_from': date(2026, 9, 1)},
        {'user_id': 6, 'project_value': 'ЦО', 'status': 'fired', 'hire_date': None, 'dismissal_from': None},
    ]

    def test_project_hire_and_dismissal_bounds(self):
        ids = [p['user_id'] for p in timesheet.roster(self.PEOPLE, 'ЦО', date(2026, 10, 1), date(2026, 10, 31))]
        self.assertEqual(ids, [1, 4])

    def test_chosen_people_ignore_project(self):
        ids = [p['user_id'] for p in timesheet.roster(self.PEOPLE, 'ЦО', date(2026, 10, 1), date(2026, 10, 31), [2])]
        self.assertEqual(ids, [2])


class WorkbookTests(unittest.TestCase):
    """Excel — как лист « 2026» «Приложения 2» HR: шапка в строках 1–2, человек — строки 3–4."""

    def test_workbook_has_two_rows_per_person_and_formulas(self):
        from io import BytesIO
        from openpyxl import load_workbook
        person = row(facts={date(2026, 10, 5): fact(late=10)})
        model = {'title': 'Октябрь 2026', 'project': 'ЦО',
                 'days': [{'date': d.isoformat(), 'day': d.day, 'weekday': rules.WEEKDAYS_UPPER[d.weekday()],
                           'weekend': d.weekday() >= 5, 'holiday': d in HOLIDAYS} for d in OCTOBER],
                 'groups': [{'name': 'HR отдел', 'people': [dict(person, contract_label='ГПХ ИП «Тест»',
                                                                  job_title='HR менеджер')]}]}
        sheet = load_workbook(BytesIO(timesheet.workbook(model))).active
        self.assertEqual(sheet.cell(row=2, column=4).value, 'Ф.И.О должностного лица')
        self.assertEqual(sheet.cell(row=3, column=4).value, 'Тестов Тест')
        self.assertEqual(sheet.cell(row=3, column=5).value, 'ГПХ ИП Тест')   # компания — без ёлочек, как у HR
        self.assertEqual(sheet.cell(row=4, column=13).value, -10)    # минуты — строкой ниже, 5-е число
        self.assertEqual(sheet.cell(row=3, column=40).value, '=COUNT(I3:AM3)')
        self.assertEqual(sheet.cell(row=3, column=43).value, '=SUM(I4:AM4)')


if __name__ == '__main__':
    unittest.main()
