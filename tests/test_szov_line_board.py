# -*- coding: utf-8 -*-
"""«Линия» табло СЗоВ на FreePBX — второе табло движка «Табло ОП» (владелец 17.12.2026: «сделать табло
как у оп»).

Отделы живут на одной станции, поэтому сторожится граница: каждое табло видит только свои звонки,
читает свою таблицу, держит свои места под живые каналы и пускает своих. Канал СЗоВ открывается
адресом «Табло ОП» — на проде долгие соединения пропускает поимённый маршрут, — но права при этом
проверяет табло СЗоВ, а не ОП.

Люди и номера выдуманы.
"""

import json
import time
import unittest
from unittest import mock

try:
    from flask import Flask
except ImportError:  # pragma: no cover
    Flask = None

from cdr import zones
from op_wallboard import routes as op_routes
from pbx import realtime as pbx_realtime
from tests import test_op_wallboard_live as base

PEOPLE = {zones.OP: [{'id': 1, 'name': 'Продавцов Ержан', 'sip_number': '6650', 'role': 'operator'}],
          zones.SZOV: [{'id': 11, 'name': 'Линейная Анна', 'sip_number': '1001', 'role': 'operator'}]}


@unittest.skipIf(Flask is None, 'flask не установлен')
class TwoBoardsTests(unittest.TestCase):

    def setUp(self):
        self.allowed = {zones.OP: True, zones.SZOV: True}
        self.tables = []
        self.touches = {'cdr_touches': [], 'cdr_touches_szov': []}
        self.lead_reads = 0

        def day_touches(cursor, day, table='cdr_touches'):
            self.tables.append(table)
            return list(self.touches[table])

        def lead_deals(cursor, day):
            self.lead_reads += 1
            return []
        for target, name, value in (
                (op_routes.queries, 'day_touches_compact', day_touches),
                (op_routes.queries, 'agent_state', lambda cursor: {'connected': True, 'live_at': None, 'last_seen_at': None}),
                (op_routes.queries, 'load_directory', lambda cursor: {}),
                (op_routes, 'load_phone_events', lambda cursor, ids, day, lookback_hours=0: []),
                (op_routes, 'load_group_memberships', lambda cursor, ids, day: {}),
                (op_routes, 'load_queue_answers', lambda cursor, day, days=7, table='cdr_touches': []),
                (op_routes, 'load_announcement_deltas', lambda cursor, day, days=7: []),
                (op_routes, 'load_lead_deals', lead_deals),
                (op_routes, 'load_lead_touches', lambda cursor, day: []),
                (op_routes, 'load_lead_sync_age', lambda cursor, day: 0),
                (pbx_realtime, 'ensure_listener', lambda *a, **k: None)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.hub = pbx_realtime.Hub(local_now=lambda: base.NOW)
        self.hub.ready = True
        self.hub.apply_connector({'seen': time.time(), 'ami': True})
        live_boards = {}
        self.boards = {zones.OP: self.board(zones.OP, live_boards=live_boards),
                       zones.SZOV: self.board(zones.SZOV, zone=zones.SZOV, name='szov_line', url_prefix='/api/szov_line',
                                              board_label='Табло СЗоВ · Линия', cache_direction='szov_line',
                                              with_leads=False, with_chat=False, skip_short_drops=False)}
        live_boards['szov_line'] = self.boards[zones.SZOV].live_view
        app = Flask(__name__)
        for blueprint in self.boards.values():
            app.register_blueprint(blueprint)
        app.config['TESTING'] = True
        self.client = app.test_client()

    def board(self, owner, **kwargs):
        def cached(*, cache, fetch, **_ignored):
            if cache.get('payload') is None:
                cache.update(payload=fetch(), ts=time.time())
            return dict(cache['payload'], stale=False, age_seconds=0)

        def guard():
            return (5, None) if self.allowed[owner] else (None, ({'error': 'forbidden'}, 403))
        from datetime import datetime
        return op_routes.build_op_wallboard_blueprint(
            db=base._FakeDb(), require_api_key=lambda fn: fn, build_cors_preflight_response=lambda: ('', 204),
            guard=guard, department_id=lambda: 1, snapshot_with_cache=cached, restore_cache=lambda *a, **k: None,
            persist_cache=lambda *a, **k: None, status_entry=base.status_entry,
            load_people=lambda dept, day: [dict(row) for row in PEOPLE[owner]],
            live_statuses=lambda ids: {i: {'status_key': 'готов', 'seconds': 5, 'event_at': datetime.now().isoformat()} for i in ids},
            listen_connect=lambda: None, live_hub=self.hub, live_loader=lambda: ([], True), live_stream_limit=1, **kwargs)

    def frame(self, response):
        buffer = ''
        for chunk in response.response:
            buffer += chunk.decode('utf-8') if isinstance(chunk, bytes) else chunk
            while '\n\n' in buffer:
                item, buffer = buffer.split('\n\n', 1)
                if item.startswith('event: live'):
                    return json.loads(item.split('data: ', 1)[1])
        self.fail('кадра не было')

    def test_each_board_reads_its_own_calls(self):
        self.client.get('/api/op_wallboard/snapshot')
        self.assertEqual(set(self.tables), {'cdr_touches'})
        self.tables.clear()
        body = self.client.get('/api/szov_line/snapshot').get_json()
        self.assertEqual(set(self.tables), {'cdr_touches_szov'})
        self.assertEqual([row['ext'] for row in body['operators']], ['1001'])
        self.assertIsNone(body['lead_speed'], 'сделок amoCRM у линии нет')

    def test_deals_are_read_only_for_the_sales_board(self):
        self.client.get('/api/szov_line/snapshot')
        self.assertEqual(self.lead_reads, 0)

    def test_short_drop_is_lost_on_the_line_and_is_not_a_call_for_sales(self):
        """AR линии считали так и по Oktell, коридор задан для такого счёта; у продаж — IC-377."""
        drop = {'linkedid': '1.1', 'started_at': '2026-10-22 10:00:00', 'ext': '', 'call_type': 'Входящий (не приняли)',
                'result': 'потерян', 'talk_seconds': 0, 'dial_seconds': 2, 'queue': '3101',
                'queued_at': '2026-10-22 10:00:00', 'wait_seconds': 2, 'answered_at': None, 'hangup_side': 'client'}
        from cdr import touches as touches_mod
        drop['call_type'] = touches_mod.TYPE_IN_MISSED
        self.assertTrue(touches_mod.is_short_drop(drop), 'образец и правда короткий сброс')
        self.touches = {'cdr_touches': [dict(drop, queue='3010')], 'cdr_touches_szov': [drop]}
        sales = self.client.get('/api/op_wallboard/snapshot').get_json()
        line = self.client.get('/api/szov_line/snapshot').get_json()
        self.assertEqual((sales['totals']['arrived'], line['totals']['arrived'], line['totals']['missed']), (0, 1, 1))
        self.assertEqual((sales['short_drops_counted'], line['short_drops_counted']), (False, True))

    def test_live_channel_of_the_line_opens_by_the_sales_address(self):
        line = self.client.get('/api/op_wallboard/live?board=szov_line', buffered=False)
        self.assertEqual(line.status_code, 200)
        self.assertEqual(list(self.frame(line)['operators']), ['11'])
        # Звонок продавца на линии не виден, звонок её оператора — виден сразу.
        self.hub.apply_calls([dict(base.live_call('op.1', state='talking', ext='6650', queue='3010'), rev=1)])
        self.hub.apply_calls([dict(base.live_call('sz.1', state='talking', ext='1001', queue='3101'), rev=2)])
        patch = self.frame(line)
        self.assertEqual(patch['operators']['11']['live']['status_key'], 'talking')
        self.assertEqual(patch['now']['operators_talking'], 1)

    def test_sales_board_does_not_see_calls_of_the_line(self):
        sales = self.client.get('/api/op_wallboard/live', buffered=False)
        self.frame(sales)
        self.hub.apply_calls([dict(base.live_call('sz.1', queue='3101'), rev=1)])
        self.hub.apply_calls([dict(base.live_call('op.1', queue='3010'), rev=2)])
        self.assertEqual(self.frame(sales)['now']['queue'], 1, 'ждёт один — свой')

    def test_rights_are_checked_by_the_board_itself(self):
        self.allowed[zones.SZOV] = False
        self.assertEqual(self.client.get('/api/op_wallboard/live?board=szov_line').status_code, 403)
        self.allowed.update({zones.SZOV: True, zones.OP: False})
        self.assertEqual(self.client.get('/api/op_wallboard/live?board=szov_line', buffered=False).status_code, 200)
        self.assertEqual(self.client.get('/api/op_wallboard/live?board=unknown').status_code, 403)

    def test_walls_of_one_board_do_not_take_places_of_the_other(self):
        """Предел каналов — один: стена СЗоВ не должна оставить без него отдел продаж."""
        line = self.client.get('/api/op_wallboard/live?board=szov_line', buffered=False)
        self.frame(line)
        self.assertEqual(self.client.get('/api/op_wallboard/live?board=szov_line').status_code, 503)
        self.assertEqual(self.client.get('/api/op_wallboard/live', buffered=False).status_code, 200)

    def test_chats_of_verifiers_stay_with_the_sales_board(self):
        self.assertEqual(self.client.get('/api/szov_line/chat_snapshot').status_code, 404)


if __name__ == '__main__':
    unittest.main()
