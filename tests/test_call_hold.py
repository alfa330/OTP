# -*- coding: utf-8 -*-
"""Удержание звонка на табло ОП и СЗоВ (call_hold/, повторная проверка СЗоВ 18.12.2026): «На удержании» вместо
«В разговоре», только поверх «занят» и только после него; станция не перебивает удержание; в цифрах — разговор.
Хранилище — на настоящем PostgreSQL (DIAL_LIST_TEST_PORT), остальное без базы. Люди выдуманы."""
import os
import sys
import unittest
import uuid
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import call_hold  # noqa: E402
from call_hold import store  # noqa: E402
from op_wallboard import snapshot  # noqa: E402
from szov_station import merge  # noqa: E402
from tests import source_cache  # noqa: E402

PORT = os.environ.get('DIAL_LIST_TEST_PORT')
NOW = datetime(2099, 3, 4, 12, 0, 0)


class OverlayTests(unittest.TestCase):
    def test_hold_after_talking_becomes_hold_with_its_own_clock(self):
        statuses = {7: {'status_key': 'занят', 'event_at': '2099-03-04T11:58:00', 'seconds': 120}}
        out = call_hold.overlay(statuses, {7: datetime(2099, 3, 4, 11, 59, 15)}, NOW)
        self.assertEqual(out[7], {'status_key': 'удержание', 'event_at': '2099-03-04T11:59:15', 'seconds': 45})
        self.assertEqual(statuses[7]['status_key'], 'занят', 'исходный словарь не меняется')

    def test_old_hold_does_not_stick_to_the_next_call(self):
        # Телефон упал с клиентом на удержании в 11:00, новый разговор — с 11:58: это разговор, а не удержание.
        statuses = {7: {'status_key': 'занят', 'event_at': '2099-03-04T11:58:00', 'seconds': 120}}
        self.assertEqual(call_hold.overlay(statuses, {7: datetime(2099, 3, 4, 11, 0)}, NOW), statuses)

    def test_only_talking_people_can_be_on_hold(self):
        statuses = {7: {'status_key': 'готов', 'event_at': '2099-03-04T11:58:00', 'seconds': 120},
                    8: {'status_key': 'перерыв', 'event_at': '2099-03-04T11:50:00', 'seconds': 600}}
        holds = {7: datetime(2099, 3, 4, 11, 59), 8: datetime(2099, 3, 4, 11, 59), 9: datetime(2099, 3, 4, 11, 59)}
        self.assertEqual(call_hold.overlay(statuses, holds, NOW), statuses)

    def test_text_moments_from_the_base_are_understood(self):
        statuses = {7: {'status_key': ' Занят ', 'event_at': '2099-03-04 11:58:00'}}
        out = call_hold.overlay(statuses, {7: '2099-03-04 11:59:00'}, NOW)
        self.assertEqual((out[7]['status_key'], out[7]['seconds']), ('удержание', 60))


class BoardTests(unittest.TestCase):
    def row(self, key, ext, status_at=''):
        return {'id': int(ext), 'ext': ext, 'in_roster': True, 'status_key': key, 'status_at': status_at}

    def test_station_talking_does_not_hide_the_hold(self):
        rows = [self.row('hold', '6701', '2099-03-04T11:59:15'), self.row('talking', '6702')]
        talking = dict(snapshot.LIVE_TALKING, since='2099-03-04 11:58:00', direction='in')
        snapshot.apply_live(rows, {'6701': talking, '6702': talking})
        self.assertEqual((rows[0]['live']['status_key'], rows[0]['live']['status_label'], rows[0]['live']['since']),
                         ('hold', 'На удержании', '2099-03-04T11:59:15'))
        self.assertEqual(rows[1]['live']['status_key'], 'talking')
        # Звонка на станции нет (коннектор молчит) — строка живёт своим статусом «На удержании».
        snapshot.apply_live(rows, {})
        self.assertIsNone(rows[0]['live'])

    def test_hold_counts_as_talking_and_online(self):
        rows = [self.row('hold', '6701'), self.row('talking', '6702'), self.row('free', '6703')]
        now = snapshot.count_now(rows)
        self.assertEqual((now['operators_talking'], now['operators_online'], now['operators_free']), (2, 3, 1))

    def test_old_szov_tiles_count_hold_as_talking(self):
        board = {'now': {}, 'operators': [{'in_roster': True, 'status_key': 'free', 'live': {'status_key': 'hold'}}]}
        out = merge.overlay_line_snapshot(merge.empty_line_snapshot(20), board, [])
        self.assertEqual((out['now']['operators_talking'], out['now']['talking_calls']), (1, 1))


class MonolithTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = source_cache.read(source_cache.monolith_flat_path())

    def body(self, name):
        start = self.source.index('def %s(' % name)
        return self.source[start:self.source.index('\n\n\n', start)]

    def test_both_boards_read_statuses_with_holds(self):
        self.assertIn('live_statuses=_with_call_holds(db.get_operator_live_statuses),', self.source)
        self.assertIn('live_statuses=_with_call_holds(_szov_line_live_statuses),', self.source)
        self.assertIn('status_entry=_op_wallboard_status_entry,', self.source)
        self.assertIn("return _op_wallboard_status_entry(status_key)", self.body('_szov_line_status_entry'))
        # Подпись удержания — только у этих двух табло: в общем каталоге статусов телефона (табло Тез, палитра
        # «Графиков») «удержания» нет — это не событие телефона.
        catalog = self.source[self.source.index('_TEZ_WALLBOARD_STATUS_CATALOG = {'):]
        self.assertNotIn("'удержание'", catalog[:catalog.index('\n}')])
        self.assertIn("_CALL_HOLD_STATUS_ENTRY = ('На удержании', 'hold', 12)", self.source)

    def test_endpoint_writes_own_hold_and_pokes_the_board(self):
        self.assertIn("@app.route('/api/operator/call_hold', methods=['POST', 'OPTIONS'])", self.source)
        body = self.body('operator_call_hold_endpoint')
        self.assertIn('requester_id, _requester, auth_error = _get_authenticated_requester()', body)
        self.assertIn("if not isinstance(data.get('held'), bool):", body)
        self.assertIn("call_hold_store.set_hold(cursor, requester_id, data['held'], at_value)", body)
        self.assertLess(body.index('set_hold('), body.index('_op_wallboard_poke_status(requester_id)'))


@unittest.skipUnless(PORT, 'needs local PostgreSQL (DIAL_LIST_TEST_PORT)')
class StorePostgresTests(unittest.TestCase):
    def setUp(self):
        import psycopg2
        from call_hold import schema
        self.schema_name = 't_hold_' + uuid.uuid4().hex
        self.conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres')
        self.conn.autocommit = True
        self.cur = self.conn.cursor()
        self.cur.execute('CREATE SCHEMA ' + self.schema_name)
        self.cur.execute('SET search_path TO ' + self.schema_name)
        self.assertTrue(schema.apply(self.cur))
        self.assertFalse(schema.apply(self.cur), 'на готовой схеме DDL не идёт')

    def tearDown(self):
        self.cur.execute('DROP SCHEMA ' + self.schema_name + ' CASCADE')
        self.conn.close()

    def test_repeat_keeps_the_start_and_release_clears_it(self):
        store.set_hold(self.cur, 7, True, datetime(2099, 3, 4, 11, 59))
        store.set_hold(self.cur, 7, True, datetime(2099, 3, 4, 11, 59, 30))
        store.set_hold(self.cur, 8, True, datetime(2099, 3, 4, 7, 0))   # дольше четырёх часов — телефон умер
        self.assertEqual(store.held_since(self.cur, [7, 8, 9], NOW), {7: datetime(2099, 3, 4, 11, 59)})
        store.set_hold(self.cur, 7, False, datetime(2099, 3, 4, 12, 0))
        self.assertEqual(store.held_since(self.cur, [7], NOW), {})
        store.set_hold(self.cur, 7, True, datetime(2099, 3, 4, 12, 0))
        self.assertEqual(store.held_since(self.cur, [7], NOW), {7: datetime(2099, 3, 4, 12, 0)})


if __name__ == '__main__':
    unittest.main()
