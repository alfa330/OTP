# -*- coding: utf-8 -*-
"""«Табло ОП»: ОСС (занятость) сотрудника в списке «Сотрудники» — op_wallboard/occupancy.py.

Что закреплено:
  * ОСС = разговор и набор ÷ всё время на линии; на линии — рабочий статус вместе со звонками,
    перерыв, тех. перерыв, тренинг, «Офлайн» и выход — нет;
  * идущий статус считается до «сейчас» (ожидание тоже время на линии), пока смена не кончилась
    по правилам движка «Активности операторов»: выход или 8 ч тишины после рабочего статуса;
  * сутки календарные: ночнику после полуночи — только сегодняшнее;
  * телефон, который сам возвращал статус после сна компьютера, на линии не считается;
  * за закончившиеся сутки — ровно то же время на линии и в работе, что у «ОСС» «Отчёта по входу»;
  * в снимке у каждой строки: секунды на линии, секунды в работе и ОСС (пусто без времени на линии).
"""

import unittest
from datetime import date, datetime, timedelta

from cdr import inbound_staffing
from op_wallboard import occupancy as O

DAY = date(2026, 12, 2)


def at(text):
    return datetime.strptime(text if ' ' in text else '2026-12-02 ' + text, '%Y-%m-%d %H:%M:%S')


def events(*pairs):
    return [(at(moment), key) for moment, key in pairs]


def occ(pairs, now, moments=(), day=DAY):
    return O.operator_occupancy(events(*pairs), sorted(at(m) for m in moments), day, at(now))


class OperatorOccupancyTests(unittest.TestCase):
    def test_waiting_now_is_time_on_line_until_the_snapshot(self):
        """Разговор 10 мин из получаса: последние 10 мин человек ждёт звонка, и это тоже линия."""
        pairs = (('10:00:00', 'готов'), ('10:10:00', 'занят'), ('10:20:00', 'готов'))
        self.assertEqual(occ(pairs, '10:30:00'), (1800, 600))
        # Без хвоста до «сейчас» было бы 1200 на линии и 50 % вместо 33 %.

    def test_current_call_is_busy_until_now(self):
        self.assertEqual(occ((('10:00:00', 'готов'), ('10:20:00', 'занят')), '10:30:00'), (1800, 600))

    def test_just_logged_in_is_on_line_with_nothing_done(self):
        """Одно событие — для отчёта ещё не смена, а для стены — полчаса на линии без звонков."""
        self.assertEqual(occ((('10:00:00', 'готов'),), '10:30:00'), (1800, 0))
        rows = [{'id': 1, 'ext': '6650'}]
        O.attach(rows, {1: events(('10:00:00', 'готов'))}, [], DAY, at('10:30:00'))
        self.assertEqual(rows[0]['occ'], 0.0)

    def test_dialing_is_work_and_outbound_status_is_on_line(self):
        """ЯР и Поток работают из «Исхода»: набор и разговор — работа, сам «Исход» — линия."""
        pairs = (('09:00:00', 'исход'), ('09:10:00', 'соединение'), ('09:11:00', 'занят'),
                 ('09:15:00', 'исход'), ('09:20:00', 'автодозвон'), ('09:25:00', 'соединение'),
                 ('09:26:00', 'автодозвон'))
        self.assertEqual(occ(pairs, '09:30:00'), (1800, 360))
        # «перезвон» — старое имя «Исхода» (до 05.10.2026): то же самое.
        old = tuple((moment, 'перезвон' if key == 'исход' else key) for moment, key in pairs)
        self.assertEqual(occ(old, '09:30:00'), (1800, 360))

    def test_breaks_training_offline_and_logout_are_not_on_line(self):
        pairs = (('09:00:00', 'готов'), ('09:30:00', 'перерыв'), ('09:45:00', 'готов'),
                 ('10:00:00', 'тренинг'), ('10:30:00', 'тех причина'), ('10:40:00', 'готов'),
                 ('10:50:00', 'офлайн'), ('11:00:00', 'готов'), ('11:10:00', 'выключен'))
        # 30 + 15 + 10 + 10 минут в «Активном»; после выхода в 11:10 часы стоят.
        self.assertEqual(occ(pairs, '12:00:00'), (3900, 0))

    def test_pause_now_adds_nothing(self):
        pairs = (('09:00:00', 'готов'), ('09:20:00', 'занят'), ('09:30:00', 'перерыв'))
        self.assertEqual(occ(pairs, '09:45:00'), (1800, 600))

    def test_logout_stops_the_clock(self):
        pairs = (('09:00:00', 'готов'), ('09:30:00', 'занят'), ('09:40:00', 'готов'),
                 ('10:00:00', 'выключен'))
        self.assertEqual(occ(pairs, '12:00:00'), (3600, 600))

    def test_night_shift_counts_only_after_midnight(self):
        pairs = (('2026-12-01 20:00:00', 'готов'), ('2026-12-01 23:30:00', 'занят'),
                 ('00:10:00', 'готов'))
        self.assertEqual(occ(pairs, '01:00:00'), (3600, 600))

    def test_forgotten_phone_stops_counting_after_eight_quiet_hours(self):
        """Выход потерялся, «Активный» висит: хвост тянется, пока движок считает смену идущей."""
        pairs = (('08:00:00', 'готов'), ('08:10:00', 'занят'), ('08:20:00', 'готов'))
        self.assertEqual(occ(pairs, '16:19:00'), (8 * 3600 + 1140, 600))
        self.assertEqual(occ(pairs, '16:30:00'), (1200, 600))

    def test_phone_that_wakes_up_by_itself_is_not_on_line(self):
        """Компьютер засыпал и просыпался сам, телефон возвращал «Активный», человека не было."""
        pairs = (('01:00:00', 'выключен'), ('01:30:00', 'готов'), ('01:35:00', 'выключен'),
                 ('02:00:00', 'готов'), ('02:05:00', 'выключен'), ('02:30:00', 'готов'))
        self.assertEqual(occ(pairs, '02:31:00'), (60, 0))
        # Звонок человека в 01:32 — у телефона был человек, эти пять минут — линия.
        self.assertEqual(occ(pairs, '02:31:00', moments=('2026-12-02 01:32:00',)), (360, 0))

    def test_nothing_before_midnight_or_without_events(self):
        self.assertEqual(O.operator_occupancy([], [], DAY, at('10:00:00')), (0, 0))
        self.assertEqual(occ((('09:00:00', 'готов'),), '2026-12-01 23:00:00'), (0, 0))


class AttachTests(unittest.TestCase):
    def test_rows_get_seconds_and_occupancy_strangers_stay_empty(self):
        rows = [{'id': 1, 'ext': '6650'}, {'id': None, 'ext': '6999'}, {'id': 2, 'ext': '6651'}]
        by_operator = {1: events(('09:00:00', 'готов'), ('09:20:00', 'занят'), ('09:30:00', 'готов'),
                                 ('10:00:00', 'выключен'))}
        O.attach(rows, by_operator, [], DAY, at('11:00:00'))
        self.assertEqual([(r['online_seconds'], r['busy_seconds']) for r in rows], [(3600, 600), (0, 0), (0, 0)])
        self.assertAlmostEqual(rows[0]['occ'], 1 / 6)
        self.assertIsNone(rows[1]['occ'])
        self.assertIsNone(rows[2]['occ'])

    def test_calls_of_the_rows_own_number_prove_a_person(self):
        """Звонок человека на станции берётся по внутреннему номеру строки, а не чужому."""
        pairs = events(('01:00:00', 'выключен'), ('01:30:00', 'готов'), ('01:35:00', 'выключен'))
        touches = [{'ext': '6650', 'call_type': 'Исходящий', 'started_at': '2026-12-02 01:32:00'},
                   {'ext': '6651', 'call_type': 'Исходящий', 'started_at': '2026-12-02 01:33:00'},
                   # Непринятый входящий — след того, что у телефона пусто, а не человека.
                   {'ext': '6652', 'call_type': 'Входящий (не приняли)', 'started_at': '2026-12-02 01:31:00'}]
        rows = [{'id': 1, 'ext': '6650'}, {'id': 2, 'ext': '6652'}, {'id': 3, 'ext': '6653'}]
        O.attach(rows, {1: pairs, 2: pairs, 3: pairs}, touches, DAY, at('03:00:00'))
        self.assertEqual([r['online_seconds'] for r in rows], [300, 0, 0])


class HistoryWindowTests(unittest.TestCase):
    """Разбор 02.12.2026: движок сшивает смены жадно и меряет потолок смены от её первого события,
    поэтому от начала истории зависит, сошьётся ли вечер с утром. С окном времени входа (16 ч)
    табло теряло 4 ч на линии против отчёта; история — с 00:00 прошлых суток, как у отчёта."""

    DAY = date(2026, 12, 1)
    PAIRS = (('2026-11-30 02:59:00', 'тренинг'), ('2026-11-30 03:24:18', 'тех причина'),
             ('2026-11-30 03:49:45', 'соединение'), ('2026-11-30 03:52:18', 'исход'),
             ('2026-11-30 04:14:31', 'соединение'), ('2026-11-30 04:31:58', 'соединение'),
             ('2026-11-30 08:17:06', 'тренинг'), ('2026-11-30 08:41:06', 'исход'),
             ('2026-11-30 15:25:09', 'тренинг'), ('2026-11-30 15:42:48', 'готов'),
             ('2026-11-30 21:26:50', 'занят'), ('2026-11-30 21:44:12', 'готов'),
             ('2026-12-01 04:00:27', 'автодозвон'), ('2026-12-01 10:37:40', 'автодозвон'),
             ('2026-12-01 10:45:17', 'перерыв'), ('2026-12-01 16:23:37', 'выключен'),
             ('2026-12-01 16:51:56', 'тренинг'), ('2026-12-01 17:09:24', 'занят'),
             ('2026-12-01 21:40:09', 'автодозвон'), ('2026-12-01 22:10:03', 'соединение'),
             ('2026-12-01 22:22:13', 'соединение'), ('2026-12-01 22:46:55', 'выключен'))
    NOW = datetime(2026, 12, 2, 9, 0)

    def report(self, stream):
        since = datetime(2026, 11, 30)           # cdr/routes.py: сутки до периода
        return inbound_staffing.day_staffing(
            [self.DAY], shifts=[],
            intervals_by_operator={1: inbound_staffing.online_intervals([e for e in stream if e[0] >= since], [])},
            memberships={1: [{'id': 1, 'start_date': date(2026, 11, 1), 'end_date': None,
                              'group_id': 36, 'model': 'op_osnova'}]},
            now=self.NOW)[self.DAY]

    def test_wall_counts_the_night_the_report_counts(self):
        stream = events(*self.PAIRS)
        expected = self.report(stream)
        self.assertEqual(O.operator_occupancy(stream, [], self.DAY, self.NOW),
                         (expected['online_seconds'], expected['busy_seconds']))
        self.assertEqual(expected['online_seconds'], 58968)   # ночь 00:00–04:00 в «Активном» — на линии

    def test_history_read_further_back_changes_nothing(self):
        """Снимок читает с минутой запаса и больше — счёт обрезает историю по началу прошлых суток сам."""
        stream = events(*self.PAIRS)
        older = events(('2026-11-29 19:00:00', 'готов'), ('2026-11-29 23:59:30', 'занят')) + stream
        self.assertEqual(O.operator_occupancy(older, [], self.DAY, self.NOW),
                         O.operator_occupancy(stream, [], self.DAY, self.NOW))


class SameAsInboundReportTests(unittest.TestCase):
    """За закончившиеся сутки стена и «Отчёт по входу» обязаны совпадать до секунды."""

    def test_finished_day_matches_the_inbound_report(self):
        pairs = (('2026-12-01 21:00:00', 'готов'), ('2026-12-01 23:50:00', 'занят'),
                 ('00:20:00', 'готов'), ('03:00:00', 'перерыв'), ('03:15:00', 'готов'),
                 ('03:40:00', 'соединение'), ('03:41:00', 'занят'), ('03:50:00', 'готов'),
                 ('08:00:00', 'выключен'),
                 ('13:00:00', 'готов'), ('13:01:00', 'выключен'), ('13:30:00', 'готов'),
                 ('13:31:00', 'выключен'),
                 ('19:00:00', 'исход'), ('19:30:00', 'занят'), ('19:45:00', 'исход'),
                 ('23:59:00', 'выключен'))
        moments = [at('2026-12-02 03:40:00'), at('2026-12-02 19:30:00')]
        stream = events(*pairs)
        wall = O.operator_occupancy(stream, moments, DAY, at('2026-12-03 09:00:00'))
        report = inbound_staffing.day_staffing(
            [DAY], shifts=[],
            intervals_by_operator={1: inbound_staffing.online_intervals(stream, moments)},
            memberships={1: [{'id': 1, 'start_date': date(2026, 11, 1), 'end_date': None,
                              'group_id': 36, 'model': 'op_osnova'}]},
            now=at('2026-12-03 09:00:00'))[DAY]
        self.assertEqual(wall, (report['online_seconds'], report['busy_seconds']))
        self.assertGreater(wall[0], 0)
        self.assertGreater(wall[1], 0)


if __name__ == '__main__':
    unittest.main()
