# -*- coding: utf-8 -*-
"""Линия СЗоВ из двух источников — Oktell и FreePBX (szov_station/merge.py и обвязка монолита).

Звонок принимает либо Oktell, либо станция, поэтому источники складываются: сумма верна до
переноса, после него и в сам день переноса. Здесь — правила сложения и единственное прощение:
отказ Oktell не роняет отчёт за сутки, когда он линию уже не вёл.

Номера и люди выдуманы.
"""

import ast
import logging
import time
import unittest
from datetime import date, datetime, timedelta

from szov_station import merge
from tests import source_cache

MOVED = date(2026, 12, 18)


class OktellRefusalTests(unittest.TestCase):

    def test_refusal_is_forgiven_only_after_the_day_of_the_move(self):
        self.assertFalse(merge.oktell_optional(MOVED - timedelta(days=1), MOVED))
        self.assertTrue(merge.oktell_optional(MOVED, MOVED), 'с суток переноса линию ведёт станция')
        self.assertTrue(merge.oktell_optional(MOVED + timedelta(days=1), MOVED))
        self.assertFalse(merge.oktell_optional(MOVED, None), 'переноса ещё не было')

    def test_the_day_of_the_move_is_known_and_can_be_taken_back(self):
        self.assertEqual(merge.moved_on({}), date(2026, 12, 18))
        self.assertEqual(merge.moved_on({'SZOV_LINE_MOVED_ON': '2026-12-21'}), date(2026, 12, 21))
        self.assertIsNone(merge.moved_on({'SZOV_LINE_MOVED_ON': '0'}), 'линию вернули на Oktell')
        self.assertEqual(merge.moved_on({'SZOV_LINE_MOVED_ON': 'завтра'}), merge.MOVED_ON)


class MonolithTests(unittest.TestCase):
    """Обвязка bot_schedule2: настоящие функции, двойники — только базы и Oktell."""

    NAMES = {'_szov_line_refusal', '_szov_oktell_part', '_szov_oktell_skip', '_SZOV_OKTELL_SKIP_SECONDS', '_szov_line_billing_rows',
             '_szov_line_detail_page', '_szov_line_hourly_raw', '_szov_line_resource_hours',
             '_szov_line_operator_rows'}

    def namespace(self, *, first_day=None, station=None, oktell=None):
        """station — что вернёт станция по имени функции rows.*; oktell — то же для Oktell (исключение — отказ)."""
        tree = source_cache.tree(source_cache.monolith_flat_path())
        body = [node for node in tree.body
                if (isinstance(node, ast.FunctionDef) and node.name in self.NAMES)
                or (isinstance(node, ast.Assign)
                    and any(getattr(target, 'id', '') in self.NAMES for target in node.targets))]
        self.oktell_calls = []

        def answer(name, *args, **kwargs):
            self.oktell_calls.append(name)
            value = (oktell or {}).get(name, [])
            if isinstance(value, Exception):
                raise value
            return value(*args, **kwargs) if callable(value) else value

        def station_read(reader, *args, **kwargs):
            value = (station or {}).get(reader.__name__, [])
            return value(*args, **kwargs) if callable(value) else value

        def build_page(rows, page, per_page, snapshot_id=None):
            total = rows[0]['total_count'] if rows else 0
            return {'rows': [dict(row) for row in rows], 'snapshot_id': rows[0]['snapshot_id'] if rows else snapshot_id,
                    'pagination': {'page': page, 'per_page': per_page, 'total': total,
                                   'total_pages': (total + per_page - 1) // per_page}}

        ns = {
            'time': time, 'datetime': datetime, 'logging': logging, 'ZoneInfo': __import__('zoneinfo').ZoneInfo,
            'SZOV_BROADCAST_TIMEZONE': 'Asia/Almaty', 'SZOV_WALLBOARD_OKTELL_TIMEOUT_SECONDS': 20,
            'OKTELL_BILLING_SL_DEFAULT_SECONDS': 20,
            '_szov_station_first_day': lambda: first_day,
            '_szov_station_read': station_read,
            '_oktell_fetch_billing_rows': lambda *a, **k: answer('billing', *a, **k),
            '_oktell_fetch_billing_operator_rows': lambda *a, **k: answer('operators', *a, **k),
            '_oktell_fetch_billing_detail_page': lambda *a, **k: answer('detail', *a, **k),
            '_oktell_billing_build_detail_page': build_page,
            '_oktell_fetch_resource_hours': lambda *a, **k: answer('resource', *a, **k),
            '_oktell_wallboard_hourly_sql': lambda hour_to=None, day=None: 'SQL',
            '_oktell_query': lambda sql, timeout=None: answer('hourly'),
            '_szov_wallboard_operator_lookup': lambda: ({'lookup': True}, 1),
            '_status_import_resolve_operator_matches': lambda name, lookup: (
                [{'id': 7, 'name': 'Иванова Анна Петровна'}] if name == 'Иванова Анна' else []),
        }
        exec(compile(ast.Module(body=body, type_ignores=[]), '<szov-station>', 'exec'), ns)
        missing = sorted(name for name in self.NAMES if name not in ns)
        self.assertEqual(missing, [])
        return ns

    def test_billing_is_the_sum_of_both_sources(self):
        ns = self.namespace(station={'billing_rows': [{'taxi_park': 'A', 'arrived': 2}]},
                            oktell={'billing': [{'taxi_park': 'A', 'arrived': 5}]})
        rows = ns['_szov_line_billing_rows'](MOVED, MOVED, 0, 1439, 20)
        self.assertEqual([row['arrived'] for row in rows], [5, 2])

    def test_dead_oktell_stops_a_report_that_starts_before_the_move(self):
        """Звонки до переноса — только в Oktell: отчёт без них выдал бы часть периода за весь."""
        ns = self.namespace(first_day=MOVED, station={'billing_rows': [{'arrived': 2}]},
                            oktell={'billing': RuntimeError('HTTP 500')})
        with self.assertRaises(RuntimeError):
            ns['_szov_line_billing_rows'](MOVED - timedelta(days=1), MOVED + timedelta(days=3), 0, 1439, 20)
        refusal = ns['_szov_line_refusal']({'start_day': MOVED - timedelta(days=1)})
        self.assertIn('хранятся в Oktell', refusal)
        self.assertIn('Выберите период с %s' % MOVED.strftime('%d.%m.%Y'), refusal)
        self.assertNotIn('Oktell', ns['_szov_line_refusal']({'start_day': MOVED}))

    def test_the_day_of_the_move_is_counted_by_the_station(self):
        """Ночь на 18.12.2026: линии перевели, Oktell выключили — отчёт за эти сутки обязан собраться."""
        ns = self.namespace(first_day=MOVED, station={'billing_rows': [{'arrived': 2}]},
                            oktell={'billing': RuntimeError('HTTP 500')})
        self.assertEqual(ns['_szov_line_billing_rows'](MOVED, MOVED, 0, 1439, 20), [{'arrived': 2}])

    def test_dead_oktell_is_skipped_after_the_move_and_not_asked_again_for_a_while(self):
        ns = self.namespace(first_day=MOVED, station={'billing_rows': [{'arrived': 2}]},
                            oktell={'billing': RuntimeError('HTTP 500')})
        day = MOVED + timedelta(days=1)
        self.assertEqual(ns['_szov_line_billing_rows'](day, day, 0, 1439, 20), [{'arrived': 2}])
        self.assertEqual(ns['_szov_line_billing_rows'](day, day, 0, 1439, 20), [{'arrived': 2}])
        self.assertEqual(self.oktell_calls, ['billing'], 'второй отчёт не ждёт таймаута Oktell')
        # А за дни до переноса Oktell спрашивают и в эти минуты: без него отчёт неполон.
        with self.assertRaises(RuntimeError):
            ns['_szov_line_billing_rows'](MOVED - timedelta(days=1), day, 0, 1439, 20)

    def wallboard(self, *, board, moved, oktell=None):
        """Снимок прежнего табло, отбивки и /tablo: board — снимок станции, oktell — Oktell (None — не отвечает)."""
        tree = source_cache.tree(source_cache.monolith_flat_path())
        names = {'_szov_line_wallboard_fetch', '_szov_oktell_skip', '_SZOV_OKTELL_SKIP_SECONDS'}
        body = [node for node in tree.body
                if getattr(node, 'name', '') in names
                or (isinstance(node, ast.Assign) and any(getattr(t, 'id', '') in names for t in node.targets))]
        asked = []

        def fetch():
            asked.append(1)
            if oktell is None:
                raise RuntimeError('Oktell выключен')
            return oktell

        ns = {'time': time, 'datetime': datetime, 'logging': logging, 'ZoneInfo': __import__('zoneinfo').ZoneInfo,
              'OKTELL_BILLING_SL_DEFAULT_SECONDS': 20, '_szov_station_first_day': lambda: moved,
              '_szov_station_read': lambda reader, *a, **k: [], '_szov_wallboard_fetch_snapshot': fetch,
              '_szov_line_board_snapshot': board}
        exec(compile(ast.Module(body=body, type_ignores=[]), '<szov-board>', 'exec'), ns)
        return ns['_szov_line_wallboard_fetch'], asked

    def test_old_wallboard_lives_without_oktell_from_the_day_of_the_move(self):
        """Первый час после переноса: звонков ещё нет, а табло уже по станции — не последний снимок Oktell."""
        fetch, asked = self.wallboard(board=lambda: {'now': {}, 'operators': []}, moved=date(2020, 1, 1))
        for _ in range(2):
            snapshot = fetch()
            self.assertEqual((snapshot['station'], snapshot['today']['arrived']), (True, 0))
        self.assertEqual(len(asked), 1, 'выключенный Oktell не спрашиваем на каждое обновление табло')

    def test_old_wallboard_does_not_show_zeros_when_the_station_is_not_read(self):
        def broken():
            raise RuntimeError('база занята')
        fetch, _asked = self.wallboard(board=broken, moved=date(2020, 1, 1))
        with self.assertRaises(RuntimeError):
            fetch()

    def test_old_wallboard_waits_for_the_move(self):
        fetch, _asked = self.wallboard(board=lambda: {'now': {}, 'operators': []}, moved=date(2099, 1, 1))
        with self.assertRaises(RuntimeError):
            fetch()

    def test_resource_hours_have_one_row_per_hour(self):
        """Строку часа читатель кладёт по ключу: вторая за тот же час перезаписала бы первую."""
        row = {'report_date': '2026-12-18', 'hour': 14, 'received_calls': 10, 'talk_time_seconds': 600}
        ns = self.namespace(station={'resource_rows': [dict(row, received_calls=3, talk_time_seconds=100)]},
                            oktell={'resource': [row]})
        rows = ns['_szov_line_resource_hours'](MOVED, MOVED)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['received_calls'], rows[0]['talk_time_seconds']), (13, 700))

    def test_operator_of_both_sources_is_one_line(self):
        ns = self.namespace(
            station={'operator_rows': ([{'operator_name': 'Иванова Анна Петровна', 'served_in': 3}], [])},
            oktell={'operators': ([{'operator_name': 'Иванова Анна', 'served_in': 4},
                                   {'operator_name': 'Незнакомый', 'served_in': 1}], [])})
        calls, _states = ns['_szov_line_operator_rows'](MOVED, MOVED, 0, 1439)
        self.assertEqual([row['operator_name'] for row in calls],
                         ['Иванова Анна Петровна', 'Незнакомый', 'Иванова Анна Петровна'])

    def test_operator_names_stay_as_oktell_wrote_them_before_the_move(self):
        ns = self.namespace(station={'operator_rows': ([], [])},
                            oktell={'operators': ([{'operator_name': 'Иванова Анна', 'served_in': 4}], [])})
        calls, _states = ns['_szov_line_operator_rows'](MOVED, MOVED, 0, 1439)
        self.assertEqual(calls[0]['operator_name'], 'Иванова Анна')

    def test_detail_pages_go_through_both_sources(self):
        """7 звонков станции и 5 в Oktell по 3 на страницу: 3 страницы станции, затем 2 Oktell."""
        def oktell_page(_from, _to, _mf, _mt, page, per_page, snapshot=None):
            rows = [{'id': 500 - index, 'total_count': 5, 'snapshot_id': 500} for index in range(5)]
            return rows[(page - 1) * per_page:page * per_page] or [dict(rows[0], id=None)][:0]

        def station_page(_from, _to, _mf, _mt, page, per_page, snapshot=None):
            ids = list(range(1, 8))
            return [{'id': item} for item in ids[(page - 1) * per_page:page * per_page]]

        ns = self.namespace(station={'detail_count': (7, 3600), 'detail_rows': station_page},
                            oktell={'detail': oktell_page})
        seen, snapshot = [], None
        first = ns['_szov_line_detail_page'](MOVED, MOVED, 0, 1439, 1, 3)
        self.assertEqual(first['pagination'], {'page': 1, 'per_page': 3, 'total': 12, 'total_pages': 5})
        snapshot = first['snapshot_id']
        for page in range(1, 6):
            answer = ns['_szov_line_detail_page'](MOVED, MOVED, 0, 1439, page, 3, snapshot)
            self.assertEqual(answer['snapshot_id'], snapshot)
            seen += [row['id'] for row in answer['rows']]
        self.assertEqual(seen, [1, 2, 3, 4, 5, 6, 7, 500, 499, 498, 497, 496])

    def test_detail_without_station_calls_is_the_old_page(self):
        rows = [{'id': 9, 'total_count': 1, 'snapshot_id': 77}]
        ns = self.namespace(station={'detail_count': (0, None)}, oktell={'detail': rows})
        page = ns['_szov_line_detail_page'](MOVED, MOVED, 0, 1439, 1, 50)
        self.assertEqual((page['snapshot_id'], page['pagination']['total']), (77, 1))

    def test_detail_of_a_day_without_calls_is_empty_and_not_an_error(self):
        """18.12.2026, первые часы после переноса: на станции ещё ни звонка, Oktell выключен — раздел отвечал 502."""
        ns = self.namespace(first_day=MOVED, station={'detail_count': (0, None)},
                            oktell={'detail': RuntimeError('HTTP 500')})
        page = ns['_szov_line_detail_page'](MOVED, MOVED, 0, 1439, 1, 25)
        self.assertEqual((page['rows'], page['snapshot_id']), ([], None))
        self.assertEqual(page['pagination'], {'page': 1, 'per_page': 25, 'total': 0, 'total_pages': 0})
        before = MOVED - timedelta(days=1)
        with self.assertRaises(RuntimeError):
            ns['_szov_line_detail_page'](before, MOVED, 0, 1439, 1, 25)


class SnapshotNumberTests(unittest.TestCase):
    """Снимок «Детализации» — одно число на оба источника: экран возвращает его как есть."""

    def test_round_trip(self):
        for station, oktell in ((None, 123456), (31_536_000, 9_999_999), (1, None)):
            self.assertEqual(merge.unpack_snapshot(merge.pack_snapshot(station, oktell)), (station, oktell))
        self.assertEqual(merge.unpack_snapshot(None), (None, None))

    def test_javascript_keeps_it_exactly(self):
        twenty_years = 20 * 366 * 24 * 3600
        self.assertLess(merge.pack_snapshot(twenty_years, 9_999_999), 2 ** 53)


class BoardMergeTests(unittest.TestCase):

    HOURS = [{'hh': 10, 'arrived': 10, 'served': 8, 'lost': 2, 'greet_drop': 1, 'served_sl': 6,
              'wait_served_seconds': 80, 'talk_seconds': 800}]

    def test_hours_are_added_by_the_hour(self):
        rows = merge.merge_hours([{'hh': 9, 'arrived': 5}, {'hh': 10, 'arrived': 1, 'served': 1}], self.HOURS)
        self.assertEqual([(row['hh'], row['arrived'], row['served']) for row in rows], [(9, 5, 0), (10, 11, 9)])

    def test_working_means_calls_or_people_today(self):
        self.assertFalse(merge.board_working(None, []))
        self.assertFalse(merge.board_working({'now': {'operators_online': 0, 'queue': 0}}, [{'arrived': 0}]))
        self.assertTrue(merge.board_working(None, self.HOURS))
        self.assertTrue(merge.board_working({'now': {'operators_online': 1}}, []))

    def test_old_snapshot_gets_the_station_on_top(self):
        """Отбивка, виджет и /tablo живут прежним снимком: перенос не должен занизить цифры дня."""
        payload = {'now': {'queue': 1, 'operators_free': 2, 'operators_talking': 1, 'operators_online': 3},
                   'today': {'arrived': 100, 'served': 90, 'lost': 10, 'greet_drop': 4, 'served_sl': 72,
                             'asa_seconds': 20, 'avg_talk_seconds': 100.0}}
        board = {'now': {'queue': 2, 'queue_max_wait_seconds': 31}, 'operators': [
            {'id': 1, 'name': 'Первая', 'in_roster': True, 'status_key': 'free'},
            {'id': 2, 'name': 'Вторая', 'in_roster': True, 'status_key': 'free', 'live': {'status_key': 'talking'}},
            {'id': 3, 'name': 'Третья', 'in_roster': True, 'status_key': 'break', 'status_seconds': 300,
             'status_at': '2026-12-18T10:00:00'},
            {'id': 4, 'name': 'На обзвоне', 'in_roster': True, 'status_key': 'outgoing'},
            {'id': None, 'name': 'Чужой номер', 'in_roster': False, 'status_key': 'free'},
            {'id': 5, 'name': 'Дома', 'in_roster': True, 'status_key': 'offline'}]}
        out = merge.overlay_line_snapshot(payload, board, self.HOURS)
        self.assertEqual(out['now']['queue'], 3)
        self.assertEqual(out['now']['queue_max_wait_seconds'], 31)
        self.assertEqual((out['now']['operators_free'], out['now']['operators_talking']), (3, 2))
        self.assertEqual(out['now']['operators_online'], 5)
        self.assertEqual(out['now']['operators_on_break'], 1)
        self.assertEqual([item['name'] for item in out['now']['break_list']], ['Третья'])
        today = out['today']
        self.assertEqual((today['arrived'], today['served'], today['lost'], today['greet_drop']), (110, 98, 12, 5))
        self.assertAlmostEqual(today['ar_ratio'], 12 / 110)
        self.assertAlmostEqual(today['sl_ratio'], 78 / 110)
        self.assertEqual(today['asa_seconds'], int((20 * 90 + 80) / 98))
        self.assertEqual(today['total'], 115)
        self.assertEqual(payload['today']['arrived'], 100, 'исходный снимок не испорчен')

    def test_snapshot_without_oktell_is_the_station_alone(self):
        out = merge.overlay_line_snapshot(merge.empty_line_snapshot(20), None, self.HOURS)
        self.assertEqual((out['today']['arrived'], out['today']['served'], out['today']['asa_seconds']), (10, 8, 10))
        self.assertAlmostEqual(out['today']['ar_ratio'], 0.2)

    def test_new_board_carries_the_morning_in_oktell(self):
        payload = {'totals': {'arrived': 10, 'answered': 8, 'missed': 2, 'served_sl': 6, 'wait_seconds': 80,
                              'wait_measured': 8, 'avg_talk_seconds': 100, 'greet_drop': 1},
                   'hourly': [{'hour': 9, 'arrived': 0, 'answered': 0, 'missed': 0, 'outgoing': 0},
                              {'hour': 10, 'arrived': 10, 'answered': 8, 'missed': 2, 'outgoing': 1}]}
        oktell = {'totals': {'arrived': 90, 'served': 82, 'lost': 8, 'served_sl': 74, 'greet_drop': 3,
                             'wait_served_seconds': 820, 'talk_seconds': 8200},
                  'hours': [{'hh': 9, 'arrived': 60, 'served': 55, 'lost': 5}, {'hh': 10, 'arrived': 30, 'served': 27, 'lost': 3}]}
        out = merge.extend_board(payload, oktell)
        totals = out['totals']
        self.assertEqual((totals['arrived'], totals['answered'], totals['missed'], totals['greet_drop']), (100, 90, 10, 4))
        self.assertAlmostEqual(totals['ar'], 0.1)
        self.assertAlmostEqual(totals['sl'], 0.8)
        self.assertEqual(totals['avg_wait_seconds'], 10)
        self.assertEqual(totals['avg_talk_seconds'], 100)
        self.assertEqual([(row['hour'], row['arrived'], row['outgoing']) for row in out['hourly']], [(9, 60, 0), (10, 40, 1)])
        self.assertEqual(out['oktell_part'], {'arrived': 90, 'answered': 82, 'missed': 8})

    def test_after_the_move_the_board_is_the_station_alone(self):
        payload = {'totals': {'arrived': 10}}
        self.assertIs(merge.extend_board(payload, {'totals': {'arrived': 0}}), payload)


if __name__ == '__main__':
    unittest.main()
