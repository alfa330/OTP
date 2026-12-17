# -*- coding: utf-8 -*-
"""Ручки сторожа очередей (pbx/routes.py): отчёт коннектора и экран «Очереди». База подменена
двойником SQL-слоя — оснастка tests/test_pbx_routes.py.

Что закреплено:
  * отчёт о составе очередей и события сторожа пишутся из пачки коннектора, ответ называет режим
    (`queue_guard`); выключатель окружения PBX_QUEUE_GUARD сильнее выбора на экране;
  * сломанный отчёт откатывается своим SAVEPOINT — живые звонки той же пачки сохраняются, режим
    не называется (коннектор остаётся «только сообщать»); без таблиц сторожа — так же;
  * экран: очереди с подписью парка, участники с оператором по справочнику и флагом «номера нет
    на АТС», журнал с тем, кто убрал по кнопке; периметр — как у раздела;
  * убрать участника — глобальный админ и глава отдела продаж, только существующего участника и
    только при живом коннекторе; режим сторожа — только глобальный админ.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pbx import queries, routes as pbx_routes  # noqa: E402
from tests import test_pbx_routes as base  # noqa: E402

OPERATOR, SV_OP, talking_call = base.OPERATOR, base.SV_OP, base.talking_call

HEAD_OP = {'user_id': 3, 'name': 'Глава ОП', 'role': 'admin', 'department_id': 5, 'department_code': 'op',
           'headed_department_ids': [5], 'headed_department_codes': ['op']}


class QueueRecorder:
    def __init__(self):
        self.reports = []
        self.events = []
        self.mode = 'auto'
        self.mode_set = []
        self.fail_report = False
        self.members = [
            {'queue': '3010', 'interface': 'Local/6764@from-queue/n', 'ext': '6764', 'name': 'Uchebnyi Operator',
             'membership': 'dynamic', 'status': 4, 'paused': False, 'paused_reason': '', 'calls_taken': 0,
             'last_call_at': None, 'in_call': False, 'on_station': False, 'first_seen_at': '2026-11-28T08:30:00+00:00'},
            {'queue': '3010', 'interface': 'Local/6726@from-queue/n', 'ext': '6726', 'name': 'Odin',
             'membership': 'dynamic', 'status': 1, 'paused': False, 'paused_reason': '', 'calls_taken': 12,
             'last_call_at': '2026-12-06T15:59:00', 'in_call': False, 'on_station': True,
             'first_seen_at': '2026-09-01T08:30:00+00:00'},
            {'queue': '3041', 'interface': 'Local/6726@from-queue/n', 'ext': '6726', 'name': 'Odin',
             'membership': 'dynamic', 'status': 5, 'paused': True, 'paused_reason': 'Break', 'calls_taken': 3,
             'last_call_at': None, 'in_call': False, 'on_station': True, 'first_seen_at': None},
        ]
        self.log = [{'id': 2, 'at': '2026-12-07T09:05:00', 'action': 'manual', 'queue': '3010',
                     'interface': 'Local/6772@from-queue/n', 'ext': '6772', 'name': '6772', 'membership': 'dynamic',
                     'message': 'убран по кнопке на портале', 'requested_by': 1},
                    {'id': 1, 'at': '2026-12-07T09:01:00', 'action': 'removed', 'queue': '3010',
                     'interface': 'Local/6764@from-queue/n', 'ext': '6764', 'name': 'Uchebnyi Operator',
                     'membership': 'dynamic', 'message': 'номера 6764 нет на станции — убран', 'requested_by': None}]

    def save_queue_report(self, cursor, report):
        if self.fail_report:
            raise RuntimeError('сломанный отчёт')
        self.reports.append(report)
        return len(report.get('members') or [])

    def add_queue_events(self, cursor, events):
        self.events.extend(events)
        return len(events)

    def queue_guard_mode(self, cursor):
        return self.mode, 1, '2026-12-07T04:00:00+00:00'

    def set_queue_guard_mode(self, cursor, mode, user_id):
        if mode not in queries.QUEUE_GUARD_MODES:
            raise ValueError('bad mode')
        self.mode_set.append((mode, user_id))
        self.mode = mode

    def queue_state(self, cursor):
        return {'at': '2026-12-07T04:01:00+00:00', 'params': {'3010': {'strategy': 'leastrecent', 'calls': 2},
                                                               '3041': {'strategy': 'rrmemory', 'calls': 0}},
                'error': None, 'directory': 419, 'directory_error': None}

    def queue_members(self, cursor):
        return [dict(m) for m in self.members]

    def queue_member(self, cursor, queue, interface):
        return any(m['queue'] == queue and m['interface'] == interface for m in self.members)

    def queue_log(self, cursor, limit=100, days=30):
        return [dict(row) for row in self.log]


class PbxQueueRoutesTests(unittest.TestCase):
    def setUp(self):
        base.PbxRoutesTests.setUp(self)
        self.queues = QueueRecorder()
        patches = [mock.patch.object(queries, name, getattr(self.queues, name)) for name in (
            'save_queue_report', 'add_queue_events', 'queue_guard_mode', 'set_queue_guard_mode', 'queue_state',
            'queue_members', 'queue_member', 'queue_log')]
        patches.append(mock.patch.object(pbx_routes.schema, 'queues_ready', lambda cursor: True))
        patches.append(mock.patch.object(pbx_routes, '_queues_schema_ready', {'ok': False}))
        patches.append(mock.patch.dict(os.environ, {'PBX_QUEUE_GUARD': ''}))
        # Статусы телефонов для паузы по iCORE: двойник SQL-слоя, кэш процесса — с чистого листа.
        self.icore_calls = []
        self.icore_map = {'6752': ['перерыв', 40], '6739': ['готов', 300]}
        self.icore_error = None

        def icore_statuses(cursor, now=None):
            self.icore_calls.append(now)
            if self.icore_error:
                raise self.icore_error
            return {ext: list(value) for ext, value in self.icore_map.items()}
        patches.append(mock.patch.object(queries, 'icore_statuses', icore_statuses))
        patches.append(mock.patch.dict(pbx_routes._icore_cache, {'at': 0.0, 'value': None}))
        # Кому iCORE разрешает входящие очереди: «Настройки SIP» (двойник) и входящие очереди ОП.
        self.sip_operators = [
            {'sip_number': '6739', 'fop2_enabled': True, 'department_provider': 'asterisk'},
            {'sip_number': '6766', 'fop2_enabled': True, 'department_provider': 'asterisk'},
            {'sip_number': '6781', 'fop2_enabled': False, 'department_provider': 'asterisk'},   # «Поток»
            {'sip_number': '925', 'fop2_enabled': True, 'department_provider': 'binotel'},     # Тез — не АТС
            {'sip_number': '', 'fop2_enabled': True, 'department_provider': 'asterisk'},
            {'sip_number': '6661', 'fop2_enabled': True, 'department_provider': 'asterisk'},
            # Линия СЗоВ на той же станции (12.2026): в очереди ОП её номерам нельзя — и наоборот.
            {'sip_number': '1001', 'fop2_enabled': True, 'department_provider': 'asterisk', 'department_code': 'szov'},
            {'sip_number': '1002', 'fop2_enabled': False, 'department_provider': 'asterisk', 'department_code': 'szov'},
            # Логин Oktell, оставшийся в карточке: на станции это номер продавца.
            {'sip_number': '6726', 'fop2_enabled': True, 'department_provider': 'asterisk', 'department_code': 'szov'},
        ]
        self.sip_reads = 0
        self.sip_error = None

        def get_sip_operators():
            self.sip_reads += 1
            if self.sip_error:
                raise self.sip_error
            return [dict(row) for row in self.sip_operators]
        self.db.get_sip_operators = get_sip_operators
        patches.append(mock.patch.object(queries, 'inbound_queues', lambda cursor, days=14: ['3010', '3034']))
        patches.append(mock.patch.dict(pbx_routes._allow_cache, {'at': 0.0, 'value': None}))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.recorder.directory = {'6726': {'periods': [{'name': 'Оператор Один', 'direction': 'Основа'}]}}

    sync = base.PbxRoutesTests.sync

    # ── отчёт коннектора ─────────────────────────────────────────────────────

    def test_sync_stores_the_report_and_events_and_names_the_mode(self):
        report = {'at': '2026-12-07T09:01:00', 'mode': 'report', 'members': [{'queue': '3010'}], 'params': {}}
        events = [{'action': 'removed', 'queue': '3010', 'ext': '6764'}]
        response = self.sync({'events': [talking_call()], 'queues': report, 'queue_events': events})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()['queue_guard'], 'auto')
        self.assertEqual(self.queues.reports, [report])
        self.assertEqual(self.queues.events, events)
        self.assertEqual([c['linkedid'] for c in self.recorder.stored], ['1.100'])

    def test_sync_hands_the_connector_phone_statuses(self):
        """Пауза по iCORE (коннектор 2.2): ответ на пачку несёт статусы телефонов — номер →
        [статус, секунд в нём]."""
        response = self.sync({'events': []})
        self.assertEqual(response.get_json()['icore'], {'statuses': {'6752': ['перерыв', 40],
                                                                     '6739': ['готов', 300]}})

    def test_statuses_are_read_once_per_ttl_and_aged_on_the_way(self):
        clock = [1000.0]
        with mock.patch.object(pbx_routes.time, 'monotonic', lambda: clock[0]):
            self.sync({'events': []})
            clock[0] += 4
            reply = self.sync({'events': []}).get_json()
            self.assertEqual(len(self.icore_calls), 1, 'пачки идут по каждому событию — статусы из кэша')
            self.assertEqual(reply['icore']['statuses']['6752'], ['перерыв', 44], 'возраст досчитан')
            clock[0] += pbx_routes.ICORE_STATUSES_TTL
            self.sync({'events': []})
            self.assertEqual(len(self.icore_calls), 2)

    def test_guard_off_or_unknown_sends_no_statuses(self):
        with mock.patch.dict(os.environ, {'PBX_QUEUE_GUARD': 'off'}):
            self.assertNotIn('icore', self.sync({'events': []}).get_json())
        pbx_routes._queues_schema_ready['ok'] = False   # готовность таблиц кэшируется процессом
        with mock.patch.object(pbx_routes.schema, 'queues_ready', lambda cursor: False):
            self.assertNotIn('icore', self.sync({'events': []}).get_json())
        self.assertEqual(self.icore_calls, [])

    def test_broken_statuses_keep_the_calls_and_say_nothing(self):
        self.icore_error = RuntimeError('нет таблицы')
        response = self.sync({'events': [talking_call()]})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertNotIn('icore', response.get_json())
        self.assertEqual(response.get_json()['queue_guard'], 'auto')
        self.assertEqual([c['linkedid'] for c in self.recorder.stored], ['1.100'])

    def test_pause_events_are_kept_in_the_log(self):
        for action in ('paused', 'unpaused'):
            self.assertIsNotNone(queries.clean_queue_event({'action': action, 'interface': 'Local/6752@from-queue/n',
                                                            'ext': '6752', 'message': 'в iCORE «перерыв»'}))

    def test_sync_names_who_may_stand_in_the_inbound_queues(self):
        """Владелец 07.12.2026: «для всех кроме основы рег в очереди входа полностью должен быть закрыт».
        Разрешённые — у кого действует вход в FOP2 и номер на локальной АТС."""
        allow = self.sync({'events': []}).get_json()['queue_allow']
        self.assertEqual(allow['exts'], ['6661', '6739', '6766'])
        self.assertEqual(allow['queues'], ['3010', '3034'])

    def test_szov_numbers_get_their_own_queues_only(self):
        """Перенос СЗоВ: список ОП судит только очереди ОП, у СЗоВ — свой. Коннектор до 2.3 знает один
        список и по нему очередей СЗоВ не трогает: их в нём нет."""
        allow = self.sync({'events': []}).get_json()['queue_allow']
        self.assertNotIn('1001', allow['exts'])
        self.assertFalse([queue for queue in allow['queues'] if queue.startswith('31')])
        zone = allow['zones'][0]
        self.assertEqual(zone['name'], 'СЗоВ')
        self.assertEqual(zone['exts'], ['1001'])
        self.assertEqual((zone['queues'][0], zone['queues'][-1], len(zone['queues'])), ('3101', '3127', 27))

    def test_allow_list_is_read_once_a_minute_and_failure_sends_nothing(self):
        clock = [500.0]
        with mock.patch.object(pbx_routes.time, 'monotonic', lambda: clock[0]):
            self.sync({'events': []})
            clock[0] += 30
            self.sync({'events': []})
            self.assertEqual(self.sip_reads, 1)
            clock[0] += pbx_routes.QUEUE_ALLOW_TTL
            self.sip_error = RuntimeError('база недоступна')
            response = self.sync({'events': [talking_call()]})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('queue_allow', response.get_json(), 'сбой — коннектор списка не получает и никого не убирает')
        self.assertIn('1.100', [c['linkedid'] for c in self.recorder.stored])

    def test_guard_off_sends_no_allow_list(self):
        with mock.patch.dict(os.environ, {'PBX_QUEUE_GUARD': 'off'}):
            self.assertNotIn('queue_allow', self.sync({'events': []}).get_json())
        self.assertEqual(self.sip_reads, 0)

    def test_env_switch_beats_the_screen_choice(self):
        with mock.patch.dict(os.environ, {'PBX_QUEUE_GUARD': 'off'}):
            response = self.sync({'events': []})
        self.assertEqual(response.get_json()['queue_guard'], 'off')

    def test_broken_report_is_rolled_back_but_calls_are_kept(self):
        self.queues.fail_report = True
        response = self.sync({'events': [talking_call()], 'queues': {'members': []}})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertNotIn('queue_guard', response.get_json(), 'отчёт не записался — режим не называется')
        self.assertEqual([c['linkedid'] for c in self.recorder.stored], ['1.100'])

    def test_without_guard_tables_the_connector_is_told_nothing(self):
        with mock.patch.object(pbx_routes.schema, 'queues_ready', lambda cursor: False):
            response = self.sync({'events': [], 'queues': {'members': []}})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('queue_guard', response.get_json())
        self.assertEqual(self.queues.reports, [])

    def test_malformed_queue_fields_are_a_bad_request(self):
        self.assertEqual(self.sync({'events': [], 'queues': ['не объект']}).status_code, 400)
        self.assertEqual(self.sync({'events': [], 'queue_events': [{}] * 201}).status_code, 400)

    # ── экран ────────────────────────────────────────────────────────────────

    def test_live_announces_the_queues_screen(self):
        """Фронт уходит в прод пушем раньше бэкенда: кнопку «Очереди» он рисует только по этому флагу."""
        body = self.client.get('/api/pbx/live').get_json()
        self.assertIs(body['queues_screen'], True)

    def test_screen_shows_queues_members_and_log(self):
        response = self.client.get('/api/pbx/queues')
        self.assertEqual(response.status_code, 200, response.get_json())
        body = response.get_json()
        self.assertEqual(body['guard']['mode'], 'auto')
        self.assertEqual(body['guard']['directory'], 419)
        self.assertEqual([(q['queue'], q['label'], q['strategy'], q['members'], q['missing'], q['online'])
                          for q in body['queues']],
                         [('3010', 'Центр регистрации', 'leastrecent', 2, 1, 1), ('3041', 'Ноль такси', 'rrmemory', 1, 0, 0)])
        dead = body['members'][0]
        self.assertTrue(dead['missing'])
        self.assertFalse(dead['phone_online'])
        self.assertEqual(dead['label'], 'Центр регистрации')
        alive = body['members'][1]
        self.assertEqual((alive['operator'], alive['direction'], alive['missing']), ('Оператор Один', 'Основа', False))
        self.assertEqual([row['action'] for row in body['log']], ['manual', 'removed'])
        self.assertEqual(body['log'][1]['label'], 'Центр регистрации')
        self.assertEqual(body['me'], {'can_manage_queues': True, 'can_set_queue_guard': True})

    def test_screen_is_closed_outside_the_section(self):
        self.recorder.ctx = OPERATOR
        self.assertEqual(self.client.get('/api/pbx/queues').status_code, 403)

    def test_sales_supervisor_sees_but_cannot_change(self):
        self.recorder.ctx = SV_OP
        body = self.client.get('/api/pbx/queues').get_json()
        self.assertEqual(body['me'], {'can_manage_queues': False, 'can_set_queue_guard': False})
        response = self.client.post('/api/pbx/queues/remove', json={'queue': '3010',
                                                                      'interface': 'Local/6764@from-queue/n'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.post('/api/pbx/queues/mode', json={'mode': 'off'}).status_code, 403)
        self.assertEqual(self.recorder.enqueued, [])

    # ── убрать участника ─────────────────────────────────────────────────────

    def test_head_of_sales_removes_an_existing_member(self):
        self.recorder.ctx = HEAD_OP
        with mock.patch.object(pbx_routes, '_connector_alive', lambda state, now=None: True):
            response = self.client.post('/api/pbx/queues/remove', json={'queue': '3010',
                                                                          'interface': 'Local/6764@from-queue/n'})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(self.recorder.enqueued, [{'kind': 'queue_remove', 'params': {
            'queue': '3010', 'interface': 'Local/6764@from-queue/n', 'by': 3}, 'requested_by': 3, 'linkedid': None}])
        self.assertIn('cmd', [n['k'] for n in self.db.cursor.notified])

    def test_unknown_member_or_dead_connector_is_refused(self):
        with mock.patch.object(pbx_routes, '_connector_alive', lambda state, now=None: True):
            response = self.client.post('/api/pbx/queues/remove', json={'queue': '3010', 'interface': 'SIP/evil'})
        self.assertEqual(response.status_code, 409)
        with mock.patch.object(pbx_routes, '_connector_alive', lambda state, now=None: False):
            response = self.client.post('/api/pbx/queues/remove', json={'queue': '3010',
                                                                          'interface': 'Local/6764@from-queue/n'})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.client.post('/api/pbx/queues/remove', json={}).status_code, 400)
        self.assertEqual(self.recorder.enqueued, [])

    # ── режим ────────────────────────────────────────────────────────────────

    def test_global_admin_sets_the_mode(self):
        response = self.client.post('/api/pbx/queues/mode', json={'mode': 'report'})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()['mode'], 'report')
        self.assertEqual(self.queues.mode_set, [('report', 1)])
        self.assertEqual(self.client.post('/api/pbx/queues/mode', json={'mode': 'everything'}).status_code, 400)

    def test_head_of_sales_cannot_set_the_mode(self):
        self.recorder.ctx = HEAD_OP
        self.assertEqual(self.client.post('/api/pbx/queues/mode', json={'mode': 'off'}).status_code, 403)
        self.assertEqual(self.queues.mode_set, [])


if __name__ == '__main__':
    unittest.main()
