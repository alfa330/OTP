# -*- coding: utf-8 -*-
"""«Дисциплина», дополнение к ТЗ IC-389 (СЗоВ, 15.12.2026): чистые правила.

* счёт по оператору и типу нарушения (п. 4), записи до перехода — по-старому;
* первая ступень — «Предупреждение», запись закрыта сразу (п. 4, 8);
* положенные перерывы (п. 3) и отсутствие на смене по статусам (п. 2);
* опоздания из «Учета часов» и отчёт «Штрафы за месяц» (п. 2, 6);
* уведомление СВ группы о каждой записи (п. 5).

Без базы: запросы подменены. То же на настоящем Postgres — в
tests/test_discipline_ic389_postgres.py.
"""

import unittest
from datetime import date, datetime, time, timedelta
from unittest import mock

from discipline import access, auto, catalog, report, service

AT = datetime(2026, 12, 17, 12, 0)
LATE, SLEEP = 11, 12

BY_TYPE = catalog.normalize_settings({'ladder': list(catalog.LADDER_IC389), 'period_days': 90})


def rec(record_id, days_ago, type_id=LATE, title='Опоздание к началу смены', created=None, **extra):
    data = {'id': record_id, 'occurred_at': AT - timedelta(days=days_ago), 'weight': 1, 'department_id': 1,
            'type_id': type_id, 'type_title': title, 'created_at': created or AT - timedelta(days=days_ago),
            'cancelled': False}
    data.update(extra)
    return data


class ByTypeCountingTests(unittest.TestCase):
    def test_settings_count_by_type(self):
        self.assertEqual(BY_TYPE['count_scope'], catalog.COUNT_BY_TYPE)
        # Это правило раздела, а не настройка: прислать «все вместе» нельзя.
        self.assertEqual(catalog.normalize_settings({'count_scope': 'all'})['count_scope'], catalog.COUNT_BY_TYPE)

    def test_other_types_do_not_move_the_ladder(self):
        records = [rec(1, 30), rec(2, 20, SLEEP, 'Сон на рабочем месте'), rec(3, 10), rec(4, 5),
                   rec(5, 2, SLEEP, 'Сон на рабочем месте')]
        steps = catalog.compute_steps(records, lambda *_: BY_TYPE)
        # Опоздания: предупреждение → объясн. №1 → объясн. №2; сон — свой счёт.
        self.assertEqual([steps[i]['action'] for i in (1, 3, 4)], ['warning', 'explanation', 'explanation'])
        self.assertEqual([steps[i]['explanation_no'] for i in (3, 4)], [1, 2])
        self.assertEqual([steps[i]['action'] for i in (2, 5)], ['warning', 'explanation'])
        self.assertEqual(steps[5]['ordinal'], 2)
        self.assertTrue(steps[5]['by_type'])
        self.assertEqual(steps[4]['window_ids'], [1, 3, 4])

    def test_fourth_of_a_type_is_act_within_90_days(self):
        records = [rec(i, 80 - i * 20) for i in range(1, 5)]
        steps = catalog.compute_steps(records, lambda *_: BY_TYPE)
        self.assertEqual(steps[4]['action'], 'act')
        self.assertEqual(catalog.step_title(steps[4]['action'], steps[4]['explanation_no']), 'Объясн. №3 + акт')

    def test_records_before_switch_count_all_types_together(self):
        since = AT - timedelta(days=15)

        def rules(_department, created):
            return dict(BY_TYPE, count_scope=catalog.COUNT_ALL) if created and created < since else BY_TYPE

        records = [rec(1, 30), rec(2, 20, SLEEP, 'Сон на рабочем месте'), rec(3, 2, SLEEP, 'Сон на рабочем месте')]
        steps = catalog.compute_steps(records, rules)
        # Сон 20 дней назад — до перехода: он второй среди всех видов, как и был.
        self.assertEqual(steps[2]['action'], 'explanation')
        self.assertFalse(steps[2]['by_type'])
        # Новый сон — по своему типу: второй сон, а опоздание в его окно не входит.
        self.assertEqual((steps[3]['ordinal'], steps[3]['window_ids']), (2, [2, 3]))

    def test_type_key_follows_catalog_not_title(self):
        renamed = rec(2, 3, LATE, 'Опоздание')
        self.assertEqual(catalog.type_key(rec(1, 5)), catalog.type_key(renamed))
        self.assertEqual(catalog.type_key({'type_title': '  Сон  на месте'}), catalog.type_key({'type_title': 'сон на месте'}))
        self.assertNotEqual(catalog.type_key({'type_id': 3}), catalog.type_key({'type_title': 'id:3'}))

    def test_next_step_counts_the_chosen_type(self):
        history = [rec(1, 20), rec(2, 10, SLEEP, 'Сон на рабочем месте'), rec(3, 5)]
        late = catalog.next_step(history, AT, BY_TYPE, new_type={'type_id': LATE, 'type_title': 'x'})
        self.assertEqual((late['count'], late['action'], late['explanation_no']), (2, 'explanation', 2))
        sleep = catalog.next_step(history, AT, BY_TYPE, new_type={'type_id': SLEEP, 'type_title': 'x'})
        self.assertEqual((sleep['count'], sleep['action'], sleep['explanation_no']), (1, 'explanation', 1))
        fresh = catalog.next_step(history, AT, BY_TYPE, new_type={'type_id': 99, 'type_title': 'Без телефона'})
        self.assertEqual((fresh['count'], fresh['action']), (0, 'warning'))

    def test_without_type_the_step_is_not_promised(self):
        history = [rec(1, 20), rec(2, 10, SLEEP, 'Сон на рабочем месте')]
        step = catalog.next_step(history, AT, BY_TYPE)
        self.assertEqual((step['count'], step['action'], step['type_known']), (2, None, False))
        plate = catalog.plate(step)
        self.assertEqual((plate['tone'], plate['title']), ('yellow', 'За период уже 2 нарушения'))
        self.assertIn('выберите тип нарушения', plate['text'])
        # Нарушений нет вовсе — любое будет первым, ступень известна и без типа.
        empty = catalog.plate(catalog.next_step([], AT, BY_TYPE))
        self.assertEqual((empty['tone'], empty['text']), ('gray', 'Это будет первое — предупреждение.'))

    def test_plate_speaks_of_this_type(self):
        history = [rec(1, 4)]
        plate = catalog.plate(catalog.next_step(history, AT, BY_TYPE, new_type={'type_id': LATE, 'type_title': ''}))
        self.assertEqual(plate['title'], 'За период уже 1 нарушение этого типа (13.12)')
        self.assertEqual(plate['text'], 'Это будет второе — объяснительная №1.')
        none = catalog.plate(catalog.next_step(history, AT, BY_TYPE, new_type={'type_id': SLEEP, 'type_title': ''}))
        self.assertEqual(none['title'], 'Нарушений этого типа за период нет')
        three = [rec(1, 30), rec(2, 20), rec(3, 10)]
        act = catalog.plate(catalog.next_step(three, AT, BY_TYPE, new_type={'type_id': LATE, 'type_title': ''}))
        self.assertEqual(act['tone'], 'red')
        self.assertEqual(act['title'], 'За период уже 3 нарушения этого типа')
        self.assertIn('Это четвёртое — потребуется акт', act['text'])


class StepCombinationTests(unittest.TestCase):
    """Ступень — сочетание мероприятий (владелец, 17.12.2026): «объяснительная +
    тренинг», «тренинг + предупреждение»."""

    def test_codes_keep_old_ladders_valid(self):
        self.assertEqual(catalog.normalize_ladder(['explanation', 'explanation', 'act']),
                         ['explanation', 'explanation', 'act'])
        self.assertEqual(catalog.normalize_ladder([['warning', 'training'], 'training+explanation', 'explanation+act']),
                         ['training+warning', 'explanation+training', 'act'])
        self.assertEqual(catalog.step_parts('act'), {'explanation', 'act'})
        for bad in ([[]], ['nap'], ['explanation+nap']):
            with self.assertRaises(catalog.SettingsError):
                catalog.normalize_ladder(bad)

    def test_titles_and_plate_text(self):
        self.assertEqual(catalog.step_label('training+warning'), 'Тренинг + предупреждение')
        self.assertEqual(catalog.step_title('explanation+training', 1), 'Объясн. №1 + тренинг')
        self.assertEqual(catalog.step_title('act', 3), 'Объясн. №3 + акт')
        ladder = catalog.normalize_settings({'ladder': ['training+warning', 'explanation+training', 'act']})
        legacy = dict(ladder, count_scope=catalog.COUNT_ALL)
        self.assertEqual(catalog.plate(catalog.next_step([], AT, legacy))['text'],
                         'Это будет первое — тренинг + предупреждение.')
        second = catalog.next_step([rec(1, 3)], AT, legacy)
        self.assertEqual(catalog.plate(second)['text'], 'Это будет второе — объяснительная №1 + тренинг.')
        self.assertEqual(catalog.act_step(ladder['ladder']), 3)

    def test_each_part_keeps_its_requirement(self):
        record = {'needs_explanation': True}
        self.assertEqual(catalog.close_blockers(record, 'explanation+training'), ['explanation', 'training'])
        self.assertEqual(catalog.record_state(dict(record, explanation_received_at=AT), 'explanation+training'),
                         'training_required')
        self.assertEqual(catalog.record_state(dict(record, explanation_received_at=AT, training_id=4),
                                              'explanation+training'), 'explanation_received')
        self.assertEqual(catalog.close_blockers(record, 'training+warning'), ['training'])
        self.assertFalse(catalog.is_warning_only('training+warning'))
        # Под контролем после акта второй акт не составляется: остаётся остальное.
        control = {'act_id': 7, 'act_record_id': 1}
        self.assertEqual(catalog.effective_action('training+act', control, record_id=2), 'explanation+training')
        self.assertEqual(catalog.effective_action('act', control, record_id=2), 'explanation')


class SettingsCacheScopeTests(unittest.TestCase):
    def test_records_before_switch_get_all_types_rules(self):
        since = datetime(2026, 12, 18, 3, 0)
        with mock.patch.object(service.queries, 'get_settings', return_value=dict(BY_TYPE)), \
                mock.patch.object(service.queries, 'counting_versions', return_value=[]), \
                mock.patch.object(service.queries, 'switch_since', return_value=since) as switch:
            cache = service.SettingsCache(object())
            self.assertEqual(cache(1, since - timedelta(seconds=1))['count_scope'], catalog.COUNT_ALL)
            self.assertEqual(cache(1, since)['count_scope'], catalog.COUNT_BY_TYPE)
            self.assertEqual(cache(1)['count_scope'], catalog.COUNT_BY_TYPE)
            self.assertEqual(cache(2, since + timedelta(days=1))['count_scope'], catalog.COUNT_BY_TYPE)
            self.assertEqual(switch.call_count, 1)

    def test_without_switch_everything_counts_by_type(self):
        with mock.patch.object(service.queries, 'get_settings', return_value=dict(BY_TYPE)), \
                mock.patch.object(service.queries, 'counting_versions', return_value=[]), \
                mock.patch.object(service.queries, 'switch_since', return_value=None):
            self.assertEqual(service.SettingsCache(object())(1, datetime(2020, 1, 1))['count_scope'],
                             catalog.COUNT_BY_TYPE)


class AllowedBreakTests(unittest.TestCase):
    def test_tz_table(self):
        self.assertEqual(catalog.allowed_break_minutes(360), 30)
        for minutes in (540, 570, 600):
            self.assertEqual(catalog.allowed_break_minutes(minutes), 60)
        # Таблица ТЗ главнее плана графика.
        self.assertEqual(catalog.allowed_break_minutes(360, 45), 30)

    def test_other_lengths_use_planned_breaks(self):
        self.assertEqual(catalog.allowed_break_minutes(480, 45), 45)
        self.assertEqual(catalog.allowed_break_minutes(720, 75), 75)
        self.assertIsNone(catalog.allowed_break_minutes(480, 0))
        self.assertIsNone(catalog.allowed_break_minutes(300))

    def test_auto_department_is_szov(self):
        self.assertTrue(catalog.is_auto_department('SZOV'))
        self.assertFalse(catalog.is_auto_department('op'))
        self.assertFalse(catalog.is_auto_department(None))


def _shift(operator_id, day, start, end, planned=0):
    return {'id': 1, 'operator_id': operator_id, 'shift_date': day, 'start_time': start, 'end_time': end,
            'planned_minutes': planned}


def _segment(operator_id, start, end, key='перерыв'):
    return {'operator_id': operator_id, 'start_at': start, 'end_at': end, 'status_key': key}


class AbsenceItemsTests(unittest.TestCase):
    NOW = datetime(2026, 12, 17, 12, 0)

    def _items(self, shifts, segments, keys=('перерыв',)):
        with mock.patch.object(auto.queries, 'shifts_with_planned_breaks', return_value=shifts), \
                mock.patch.object(auto.queries, 'status_segments', return_value=segments) as seg:
            result = auto.absence_items(None, [5], window_start=self.NOW - timedelta(days=3),
                                        settle_until=self.NOW - timedelta(hours=1),
                                        break_keys_for=lambda _c, ids: {i: set(keys) for i in ids})
        return result, seg

    def test_night_shift_counts_whole(self):
        day = date(2026, 12, 15)
        shifts = [_shift(5, day, time(21, 0), time(7, 0))]
        segments = [_segment(5, datetime(2026, 12, 15, 23, 30), datetime(2026, 12, 16, 0, 10)),
                    _segment(5, datetime(2026, 12, 16, 3, 0), datetime(2026, 12, 16, 3, 31))]
        (wanted, examined, loaded, _range), seg = self._items(shifts, segments)
        key = (5, 'absence:2026-12-15 21:00')
        self.assertIn(key, examined)
        # 10 часов → положено 60; 40 + 31 = 71 → сверх положенного 11.
        item = wanted[key]
        self.assertEqual((item['minutes'], item['occurred_at'], item['shift_label']),
                         (11, datetime(2026, 12, 15, 21, 0), '21:00–07:00'))
        self.assertIn('71 минута при положенных 60', item['description'])
        self.assertEqual(seg.call_args[0][2:4], (datetime(2026, 12, 15, 21, 0), datetime(2026, 12, 16, 7, 0)))

    def test_seconds_over_count_as_a_minute_and_overlaps_merge(self):
        day = date(2026, 12, 16)
        shifts = [_shift(5, day, time(9, 0), time(15, 0))]
        segments = [_segment(5, datetime(2026, 12, 16, 10, 0), datetime(2026, 12, 16, 10, 20)),
                    _segment(5, datetime(2026, 12, 16, 10, 10), datetime(2026, 12, 16, 10, 30, 5)),
                    _segment(5, datetime(2026, 12, 16, 8, 0), datetime(2026, 12, 16, 9, 0))]
        (wanted, _examined, _loaded, _range), _seg = self._items(shifts, segments)
        # 30 мин 5 с внутри смены (до начала — не в счёт) при положенных 30 → 1 минута.
        self.assertEqual(wanted[(5, 'absence:2026-12-16 09:00')]['minutes'], 1)

    def test_within_allowed_or_unknown_rule_gives_nothing(self):
        day = date(2026, 12, 16)
        shifts = [_shift(5, day, time(9, 0), time(15, 0)), _shift(5, date(2026, 12, 15), time(8, 0), time(16, 0))]
        segments = [_segment(5, datetime(2026, 12, 16, 10, 0), datetime(2026, 12, 16, 10, 30)),
                    _segment(5, datetime(2026, 12, 15, 10, 0), datetime(2026, 12, 15, 12, 0))]
        (wanted, examined, _loaded, _range), _seg = self._items(shifts, segments)
        self.assertEqual(wanted, {})
        # Восьмичасовая без плановых перерывов — правила нет, но смена посчитана.
        self.assertIn((5, 'absence:2026-12-15 08:00'), examined)

    def test_planned_breaks_for_other_lengths_and_other_statuses_ignored(self):
        day = date(2026, 12, 16)
        shifts = [_shift(5, day, time(8, 0), time(16, 0), planned=45)]
        segments = [_segment(5, datetime(2026, 12, 16, 10, 0), datetime(2026, 12, 16, 10, 50)),
                    _segment(5, datetime(2026, 12, 16, 11, 0), datetime(2026, 12, 16, 11, 40), key='готов')]
        (wanted, _examined, _loaded, _range), _seg = self._items(shifts, segments)
        self.assertEqual(wanted[(5, 'absence:2026-12-16 08:00')]['minutes'], 5)

    def test_unfinished_and_old_shifts_are_not_examined(self):
        shifts = [_shift(5, date(2026, 12, 17), time(9, 0), time(18, 0)),
                  _shift(5, date(2026, 12, 13), time(9, 0), time(18, 0))]
        (wanted, examined, loaded, (date_from, date_to)), _seg = self._items(shifts, [])
        self.assertEqual(examined, set())
        self.assertEqual(loaded, {(5, 'absence:2026-12-17 09:00'), (5, 'absence:2026-12-13 09:00')})
        self.assertEqual((date_from, date_to), (date(2026, 12, 13), date(2026, 12, 17)))


class LateItemsTests(unittest.TestCase):
    def test_confirmed_lateness_becomes_a_record(self):
        rows = [{'operator_id': 5, 'day': date(2026, 12, 16), 'late_minutes': 12, 'fine_amount': 600,
                 'shift_start': time(9, 0), 'shift_end': time(18, 0)},
                {'operator_id': 6, 'day': date(2026, 12, 15), 'late_minutes': 1, 'fine_amount': None,
                 'shift_start': None, 'shift_end': None}]
        with mock.patch.object(auto.queries, 'confirmed_lateness', return_value=rows):
            wanted = auto.late_items(None, [5, 6], date(2026, 10, 16), date(2026, 12, 17), fine_rate=50)
        first = wanted[(5, 'late:2026-12-16')]
        self.assertEqual((first['minutes'], first['amount'], first['occurred_at'], first['shift_label']),
                         (12, 600.0, datetime(2026, 12, 16, 9, 0), '09:00–18:00'))
        self.assertEqual(first['description'],
                         'Опоздание к началу смены 09:00–18:00 — 12 минут. Штраф 600 ₸ (подтверждено в «Учете часов»).')
        # Опоздание есть опоздание: минута — тоже запись; штрафа в «Учете часов» нет — по ставке.
        second = wanted[(6, 'late:2026-12-15')]
        self.assertEqual((second['minutes'], second['amount'], second['occurred_at']),
                         (1, 50.0, datetime(2026, 12, 15, 0, 0)))


class FinesReportTests(unittest.TestCase):
    ROWS = [
        {'operator_id': 1, 'operator_name': 'Б', 'group_id': 7, 'group_name': 'Группа 7', 'minutes': 10, 'amount': 500},
        {'operator_id': 2, 'operator_name': 'А', 'group_id': 8, 'group_name': 'Группа 8', 'minutes': 30, 'amount': 1500},
        {'operator_id': 3, 'operator_name': 'В', 'group_id': None, 'group_name': None, 'minutes': 2, 'amount': 100},
    ]

    def test_sorted_by_sum_with_total(self):
        rows, total, groups = report.report_fines(self.ROWS)
        self.assertEqual([r['operator_id'] for r in rows], [2, 1, 3])
        self.assertEqual(total, {'minutes': 42, 'amount': 2100.0})
        self.assertEqual(groups, [{'id': 7, 'name': 'Группа 7'}, {'id': 8, 'name': 'Группа 8'}])

    def test_group_filter(self):
        rows, total, groups = report.report_fines(self.ROWS, '7')
        self.assertEqual([r['operator_id'] for r in rows], [1])
        self.assertEqual(total, {'minutes': 10, 'amount': 500.0})
        # Список групп для фильтра — по всему месяцу, а не по выбранной.
        self.assertEqual(len(groups), 2)

    def test_registered_with_columns(self):
        self.assertEqual(report.REPORTS['fines'], 'Штрафы за месяц')
        self.assertEqual([c[1] for c in report.FINES_COLUMNS], ['operator_name', 'group_name', 'minutes', 'amount'])


class NotifyAndAccessTests(unittest.TestCase):
    def test_group_supervisor_event_goes_to_telegram(self):
        events = {code: (label, who, default) for code, label, who, default in catalog.NOTIFY_EVENTS}
        self.assertEqual(events['group_recorded'], ('Нарушение в группе', 'Супервайзеру группы', True))
        self.assertTrue(catalog.DEFAULT_SETTINGS['telegram']['group_recorded'])

    def test_my_group_filter_only_for_those_who_see_more(self):
        departments = {'szov': 1, 'op': 2, 'tez': 3}
        manager = {'user_id': 300, 'role': 'sv', 'department_id': 1, 'group_ids': [9],
                   'section_departments': departments, 'headed_department_ids': [1]}
        self.assertTrue(access.capabilities(manager)['my_group_filter'])
        supervisor = dict(manager, headed_department_ids=[])
        self.assertFalse(access.capabilities(supervisor)['my_group_filter'])
        head_without_groups = dict(manager, group_ids=[])
        self.assertFalse(access.capabilities(head_without_groups)['my_group_filter'])

    def test_system_closed_warning_stays_correctable(self):
        # Предупреждение закрыто системой — руководитель его отменяет и правит, как
        # открытую запись; закрытую человеком — нет.
        departments = {'szov': 1, 'op': 2, 'tez': 3}
        head = {'user_id': 100, 'role': 'admin', 'department_id': 1, 'group_ids': [],
                'section_departments': departments, 'headed_department_ids': [1]}
        record = {'operator_id': 400, 'department_id': 1, 'operator_department_id': 1, 'created_by': 300,
                  'operator_group_ids': [10], 'closed_at': AT, 'auto_closed': True}
        self.assertTrue(access.can_cancel_record(head, record))
        self.assertTrue(access.can_edit_record(head, record))
        by_person = dict(record, auto_closed=False)
        self.assertFalse(access.can_cancel_record(head, by_person))
        self.assertFalse(access.can_edit_record(head, by_person))
        self.assertFalse(access.can_cancel_record(head, dict(record, cancelled_at=AT)))

    def test_auto_types_for_szov(self):
        titles = [t['title'] for t in catalog.AUTO_DEPARTMENT_TYPES]
        self.assertEqual(titles, ['Отсутствие на смене', 'Без телефона / на исходе / без входа'])
        self.assertIn(catalog.LATE_TYPE_TITLE, [t['title'] for t in catalog.DEFAULT_TYPES])
        self.assertEqual(catalog.AUTO_DEPARTMENT_CODES, ('szov',))


if __name__ == '__main__':
    unittest.main()
