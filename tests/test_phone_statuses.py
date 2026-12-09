# -*- coding: utf-8 -*-
"""«Статусы ОП в iCORE Phone» для партнёров (phone_statuses): правила, хвост события и ручки без базы.

Что здесь сторожится:

* **Слова телефона → статусы партнёра.** Каждое слово живого статуса телефона (каталог перевода
  звонка phone_transfer.STATES) либо фаза звонка, либо известный статус — новое слово не может
  молча пропасть; разбор совпадает с отчётом активности ОП; подписи — как в меню телефона.
* **Фазы звонка не уходят** (владелец 09.12.2026: «Нет, только статусы»), и «Исход» после звонка —
  не смена: событие только при смене статуса партнёра.
* **Причина** — выброс за простой, «нет связи с телефоном», «связь восстановлена».
* **Хвост** не ходит в базу без подписки и для фаз звонка, повтор доставки и того же состояния
  не шлёт, сбой групп события не отменяет.
* **Дверь** — ключ с областью «Статусы ОП в iCORE Phone»: 401 / 403 / 503 / 429, ping со
  справочником статусов, подписка сбрасывает память «есть ли подписка».

SQL, очередь доставки и подпись — в tests/test_phone_statuses_postgres.py.
"""

import sys
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from flask import Flask
except ImportError:  # pragma: no cover
    Flask = None

from partner_keys import keys, scopes  # noqa: E402
from phone_statuses import queries, routes, rules, service as service_mod  # noqa: E402

KEY = 'otpk_FAKE-phone-statuses-key-0123456789-abcdef'
KEY_ROW = (9, 'Syntony', keys.mark(KEY), ['knowledge', 'op_phone_statuses'], 'operator', 1, 'СЗоВ', 'szov',
           3, 'Админ', None, None, 0, None, None, None)
OTHER_DOOR_ROW = KEY_ROW[:3] + (['knowledge'],) + KEY_ROW[4:]


class RuleTests(unittest.TestCase):
    def test_phone_words(self):
        expected = {'готов': 'active', 'исход': 'outbound', 'перезвон': 'outbound', 'автодозвон': 'autodial',
                    'перерыв': 'break', 'тех причина': 'tech_break', 'тренинг': 'training', 'офлайн': 'idle',
                    'выключен': 'offline'}
        for key, code in expected.items():
            self.assertEqual(rules.code_of(key), code, key)
            self.assertEqual(rules.code_of('  ' + key.upper() + ' '), code, key)
        for variant in ('tech.break', 'тех_причина', 'Технический перерыв', 'status-tech-break'):
            self.assertEqual(rules.code_of(variant), 'tech_break', variant)

    def test_call_phases_and_strangers_are_not_statuses(self):
        for key in ('соединение', 'занят', 'Занята', '', None, 'онлайн', 'закрытие чатов', 'active', 'вход'):
            self.assertIsNone(rules.code_of(key), key)

    def test_every_live_phone_word_is_known(self):
        """Каталог живых статусов телефона (перевод звонка) — каждое слово либо фаза, либо статус."""
        from phone_transfer.targets import STATES
        for key in STATES:
            self.assertTrue(key in rules.CALL_PHASE_KEYS or rules.code_of(key), key)

    def test_same_reading_as_the_op_activity_report(self):
        from op_wallboard import activity
        kinds = {activity.KIND_BREAK: 'break', activity.KIND_TECH: 'tech_break',
                 activity.KIND_TRAINING: 'training', activity.KIND_IDLE: 'idle', activity.KIND_LOGOUT: 'offline'}
        for key in ('готов', 'исход', 'перезвон', 'автодозвон', 'перерыв', 'тех причина', 'tech.break', 'тренинг',
                    'офлайн', 'выключен', 'соединение', 'занят', 'занята'):
            kind, base = activity.classify(key)
            if kind in (activity.KIND_TALK, activity.KIND_DIAL):
                self.assertIsNone(rules.code_of(key), key)
            elif base:
                self.assertEqual(rules.code_of(key), base, key)
            else:
                self.assertEqual(rules.code_of(key), kinds[kind], key)

    def test_labels_are_the_phone_menu_words(self):
        from phone_control.rules import STATUS_LABELS
        for code in ('active', 'outbound', 'autodial', 'break', 'tech_break', 'training'):
            self.assertEqual(rules.label_of(code), STATUS_LABELS[code], code)
        # У телефона код «Офлайна» — offline; партнёру offline — «Не в сети», как в Syntony.
        self.assertEqual(rules.label_of('idle'), STATUS_LABELS['offline'])
        self.assertEqual(rules.label_of('offline'), 'Не в сети')
        self.assertEqual([rules.state_of(code) for code in rules.CODES],
                         ['working'] * 3 + ['pause'] * 3 + ['off'] * 2)

    def test_browser_prefix_is_the_workspace_one(self):
        from wazzup.shift import CLIENT_EVENT_PREFIX
        self.assertEqual(rules.BROWSER_EVENT_PREFIX, CLIENT_EVENT_PREFIX)

    def test_reasons(self):
        self.assertEqual(rules.reason_of('офлайн', 'авто'), 'idle_timeout')
        self.assertEqual(rules.reason_of('выключен', 'нет связи с телефоном'), 'no_connection')
        self.assertEqual(rules.reason_of('исход', 'связь восстановлена'), 'connection_restored')
        self.assertEqual(rules.reason_of('офлайн', 'связь восстановлена'), 'connection_restored')
        for key, note in (('выключен', None), ('офлайн', None), ('перерыв', 'обед'), ('исход', 'нет связи с телефоном')):
            self.assertIsNone(rules.reason_of(key, note), (key, note))

    def test_changed(self):
        self.assertTrue(rules.changed('break', 'outbound'))
        self.assertTrue(rules.changed('outbound', None))
        self.assertFalse(rules.changed('outbound', 'outbound'))
        self.assertFalse(rules.changed(None, 'outbound'))

    def test_moments(self):
        self.assertEqual(rules.moment_iso(datetime(2026, 12, 9, 15, 15, 3)), '2026-12-09T15:15:03.000+05:00')
        self.assertEqual(rules.moment_iso(datetime(2026, 12, 9, 10, 15, 3, 250000, tzinfo=timezone.utc)),
                         '2026-12-09T15:15:03.250+05:00')
        self.assertEqual(rules.local_naive('2026-12-09T10:15:03+00:00'), datetime(2026, 12, 9, 15, 15, 3))
        self.assertEqual(rules.local_naive('2026-12-09T15:15:03'), datetime(2026, 12, 9, 15, 15, 3))
        self.assertIsNone(rules.moment_iso(None))
        with self.assertRaises(ValueError):
            rules.local_naive(12)

    def test_event_document(self):
        person = {'id': 9126, 'name': ' Исходова Дана ', 'email': 'Dana@Example.kz'}
        doc = rules.event_document(person, 'break', datetime(2026, 12, 9, 15, 15, 3), group='yar',
                                   previous_code='outbound', previous_at=datetime(2026, 12, 9, 14, 0))
        self.assertEqual(doc, {
            'operator': {'id': 9126, 'name': 'Исходова Дана', 'email': 'dana@example.kz', 'group': 'yar',
                         'group_label': 'ЯР'},
            'status': 'break', 'status_label': 'Перерыв', 'state': 'pause',
            'at': '2026-12-09T15:15:03.000+05:00', 'reason': None,
            'previous': {'status': 'outbound', 'status_label': 'Исход', 'at': '2026-12-09T14:00:00.000+05:00'},
        })
        first = rules.event_document({'id': 1, 'name': 'Н', 'email': ''}, 'offline', datetime(2026, 12, 9, 9),
                                     reason='no_connection', group='чужая')
        self.assertIsNone(first['previous'])
        self.assertEqual((first['operator']['email'], first['operator']['group'], first['operator']['group_label']),
                         (None, None, None))
        self.assertEqual(first['reason'], 'no_connection')
        self.assertIsNone(rules.status_document({'id': 1, 'name': 'Н'}, 'idle', datetime(2026, 12, 9, 9),
                                                reason='выдумка')['reason'])

    def test_scope_is_in_the_catalog(self):
        self.assertIn(scopes.OP_PHONE_STATUSES, scopes.BY_CODE)
        self.assertEqual(service_mod.SCOPE, scopes.OP_PHONE_STATUSES)
        self.assertLessEqual(len(scopes.OP_PHONE_STATUSES), 32)  # partner_webhooks.scope VARCHAR(32)


# ── Хвост события ──────────────────────────────────────────────────────────────

class _CountingDb:
    def __init__(self):
        self.cursors = 0

    @contextmanager
    def _get_cursor(self):
        self.cursors += 1
        yield MagicMock()


class TailTests(unittest.TestCase):
    AT = datetime(2026, 12, 9, 15, 15, 3)

    def setUp(self):
        self.db = _CountingDb()
        self.groups_calls = []
        self.service = service_mod.PhoneStatusesService(self.db, groups=self._groups, clock=lambda: 100.0)
        self.subscribed = True
        # Прошлое событие — повтор «Исхода» после звонка в 15:00, а в «Исходе» человек с 14:00.
        self.person = {'id': 42, 'name': 'Исходова Дана', 'email': 'dana@example.kz',
                       'previous': {'id': 500, 'status_key': 'исход', 'state_note': None,
                                    'event_at': datetime(2026, 12, 9, 15, 0)}}
        self.since_calls = []
        self.published = []
        self.woken = []
        patches = [
            patch.object(queries, 'has_subscribers', side_effect=lambda cursor, scope: self.subscribed),
            patch.object(queries, 'subject', side_effect=lambda cursor, op, at, event_id: self.person),
            patch.object(queries, 'status_since', side_effect=lambda cursor, op, event: self.since_calls.append(
                (op, event['id'])) or datetime(2026, 12, 9, 14, 0)),
            patch.object(service_mod.partner_webhooks, 'publish_with_cursor',
                         side_effect=lambda cursor, scope, event, payload: self.published.append(
                             (scope, event, payload)) or 1),
            patch.object(service_mod.partner_webhooks, 'wake', side_effect=lambda: self.woken.append(1)),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def _groups(self, ids, day):
        self.groups_calls.append((list(ids), day))
        return {42: {'status_group': 'yar'}}

    def tail(self, key, note=None, result=None):
        result = {'duplicate': False, 'event_id': 501} if result is None else result
        return self.service.on_status_event(42, key, note, self.AT, result)

    def test_status_change_is_published(self):
        self.assertEqual(self.tail('перерыв'), 1)
        scope, event, payload = self.published[0]
        self.assertEqual((scope, event), ('op_phone_statuses', 'status.changed'))
        self.assertEqual((payload['status'], payload['previous']['status'], payload['operator']['group']),
                         ('break', 'outbound', 'yar'))
        self.assertEqual(payload['at'], '2026-12-09T15:15:03.000+05:00')
        self.assertEqual(payload['previous']['at'], '2026-12-09T14:00:00.000+05:00', 'с какого момента, не повтор')
        self.assertEqual(self.since_calls, [(42, 500)])
        self.assertEqual(self.groups_calls, [([42], self.AT.date())])
        self.assertEqual(self.woken, [1])

    def test_outbound_after_a_call_is_not_a_change(self):
        self.assertEqual(self.tail('исход'), 0)
        self.assertEqual(self.published, [])
        self.assertEqual(self.since_calls, [], 'начало статуса ищется только при смене')

    def test_first_status_ever_is_published_without_previous(self):
        self.person['previous'] = None
        self.assertEqual(self.tail('исход'), 1)
        self.assertIsNone(self.published[0][2]['previous'])
        self.assertEqual(self.since_calls, [])

    def test_call_phases_and_repeats_do_not_touch_the_database(self):
        for key in ('соединение', 'занят', 'онлайн'):
            self.assertEqual(self.tail(key), 0, key)
        for result in ({'duplicate': True, 'event_id': 501}, {'duplicate': False, 'noop': True, 'event_id': 501},
                       {'duplicate': False}, None, 'ok'):
            self.assertEqual(self.service.on_status_event(42, 'перерыв', None, self.AT, result), 0, result)
        self.assertEqual(self.db.cursors, 0)

    def test_no_subscription_no_work(self):
        self.subscribed = False
        self.assertEqual(self.tail('перерыв'), 0)
        self.assertEqual(self.tail('тренинг'), 0)
        self.assertEqual(self.db.cursors, 1, 'вторая смена — из памяти, без базы')
        self.service.forget_subscribers()
        self.subscribed = True
        self.assertEqual(self.tail('тренинг'), 1)

    def test_not_op(self):
        self.person = None
        self.assertEqual(self.tail('перерыв'), 0)
        self.assertEqual(self.published, [])

    def test_group_failure_does_not_cancel_the_event(self):
        def broken(ids, day):
            raise RuntimeError('groups down')
        self.service._groups = broken
        with self.assertLogs(service_mod.log, level='WARNING'):
            self.assertEqual(self.tail('перерыв'), 1)
        self.assertIsNone(self.published[0][2]['operator']['group'])

    def test_reason_travels(self):
        self.assertEqual(self.tail('офлайн', 'авто'), 1)
        self.assertEqual((self.published[0][2]['status'], self.published[0][2]['reason']), ('idle', 'idle_timeout'))

    def test_subscribers_memory_and_failure(self):
        clock = {'t': 0.0}
        calls = []
        svc = service_mod.PhoneStatusesService(self.db, clock=lambda: clock['t'], subscribers_ttl=60)
        with patch.object(queries, 'has_subscribers', side_effect=lambda cursor, scope: calls.append(1) or True):
            self.assertTrue(svc.has_subscribers())
            clock['t'] = 59.0
            self.assertTrue(svc.has_subscribers())
            clock['t'] = 61.0
            self.assertTrue(svc.has_subscribers())
        self.assertEqual(len(calls), 2)
        svc.forget_subscribers()

        def broken(cursor, scope):
            raise RuntimeError('db down')
        with patch.object(queries, 'has_subscribers', side_effect=broken):
            with self.assertLogs(service_mod.log, level='WARNING'):
                self.assertFalse(svc.has_subscribers())

    def test_current_list(self):
        rows = [
            # Вошла в «Исход» восстановлением связи в 14:00, в 15:00 — повтор после звонка.
            {'id': 42, 'name': 'Исходова Дана', 'email': 'dana@example.kz', 'status_key': 'исход',
             'event_at': datetime(2026, 12, 9, 15, 0), 'start_key': 'исход', 'start_note': 'связь восстановлена',
             'since': datetime(2026, 12, 9, 14, 0)},
            {'id': 43, 'name': 'Чужое Слово', 'email': None, 'status_key': 'онлайн',
             'event_at': datetime(2026, 12, 9, 15, 0), 'start_key': 'онлайн', 'start_note': None,
             'since': datetime(2026, 12, 9, 15, 0)},
        ]
        svc = service_mod.PhoneStatusesService(self.db, groups=self._groups,
                                               now=lambda: datetime(2026, 12, 9, 16, 0))
        with patch.object(queries, 'current', side_effect=lambda cursor, since: rows) as current:
            payload = svc.current()
        self.assertEqual(current.call_args[0][1], datetime(2026, 12, 2, 16, 0))
        self.assertEqual(payload['generated_at'], '2026-12-09T16:00:00.000+05:00')
        self.assertEqual(len(payload['operators']), 1)
        item = payload['operators'][0]
        self.assertEqual((item['status'], item['reason'], item['at'], item['operator']['group_label']),
                         ('outbound', 'connection_restored', '2026-12-09T14:00:00.000+05:00', 'ЯР'))
        self.assertNotIn('previous', item)


# ── Ручки ──────────────────────────────────────────────────────────────────────

class _Cursor:
    def __init__(self, *, ready=True, key_row=KEY_ROW):
        self.calls = []
        self.ready = ready
        self.key_row = key_row
        self._one = None

    def execute(self, sql, params=None):
        text = ' '.join(str(sql).split())
        self.calls.append((text, params))
        self._one = None
        if 'to_regclass' in text:
            self._one = (self.ready,)
        elif 'FROM partner_keys k' in text and 'WHERE k.key_hash' in text:
            self._one = self.key_row if params and params[0] == keys.digest(KEY) else None
        elif text.startswith('INSERT INTO partner_key_calls'):
            self._one = (1,)
        elif text.startswith('INSERT INTO partner_webhooks'):
            moment = datetime(2026, 12, 9, 15, 0)
            self._one = (5, 9, params['scope'], params['url'], params['secret'], params['events'], True,
                         moment, moment, None, None, None, 0)

    def fetchone(self):
        return self._one

    def fetchall(self):
        return []

    def journal(self):
        return [params for text, params in self.calls if text.startswith('INSERT INTO partner_key_calls')]


class FakeService:
    def __init__(self):
        self.calls = []

    def current(self):
        self.calls.append('current')
        return {'generated_at': '2026-12-09T16:00:00.000+05:00',
                'operators': [{'operator': {'id': 42}, 'status': 'break'}]}

    def forget_subscribers(self):
        self.calls.append('forget')

    def ping(self, key_id):
        self.calls.append(('ping', key_id))
        return 1


@unittest.skipIf(Flask is None, 'flask не установлен')
class RouteTests(unittest.TestCase):
    def build(self, *, ready=True, key_row=KEY_ROW, per_minute=None):
        self.cursor = _Cursor(ready=ready, key_row=key_row)
        self.service = FakeService()
        db = MagicMock()

        @contextmanager
        def _get_cursor():
            yield self.cursor

        db._get_cursor = _get_cursor
        app = Flask(__name__)
        app.config['TESTING'] = True
        app.register_blueprint(routes.build_phone_statuses_blueprint(
            db=db, service=self.service, client_ip=lambda: '203.0.113.7', environ={}, per_minute=per_minute))
        return app.test_client()

    def headers(self, key=KEY):
        return {keys.HEADER: key} if key is not None else {}

    def test_refusals(self):
        response = self.build(ready=False).get('/api/phone-statuses', headers=self.headers())
        self.assertEqual((response.status_code, response.get_json()['code']), (503, 'PHONE_STATUSES_NOT_CONFIGURED'))
        client = self.build()
        self.assertEqual(client.get('/api/phone-statuses').status_code, 401)
        self.assertEqual(client.get('/api/phone-statuses', headers=self.headers(KEY + 'x')).status_code, 401)
        response = self.build(key_row=OTHER_DOOR_ROW).get('/api/phone-statuses', headers=self.headers())
        self.assertEqual((response.status_code, response.get_json()['code']), (403, 'PHONE_STATUSES_FORBIDDEN'))
        self.assertEqual(self.service.calls, [])

    def test_minute_limit(self):
        client = self.build(per_minute=1)
        self.assertEqual(client.get('/api/phone-statuses/ping', headers=self.headers()).status_code, 200)
        response = client.get('/api/phone-statuses/ping', headers=self.headers())
        self.assertEqual((response.status_code, response.get_json()['code']), (429, 'PHONE_STATUSES_LIMIT'))
        self.assertTrue(int(response.headers['Retry-After']) >= 1)
        self.assertEqual(self.cursor.journal()[0]['outcome'], 'limit')

    def test_ping(self):
        payload = self.build().get('/api/phone-statuses/ping', headers=self.headers()).get_json()
        self.assertEqual((payload['key'], payload['events']), ('Syntony', ['status.changed']))
        self.assertEqual([item['status'] for item in payload['statuses']], list(rules.CODES))
        self.assertEqual(payload['statuses'][0], {'status': 'active', 'status_label': 'Активный', 'state': 'working'})

    def test_current(self):
        client = self.build()
        response = client.get('/api/phone-statuses', headers=self.headers())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(response.get_json()['operators'][0]['status'], 'break')
        self.assertEqual(self.cursor.journal()[0]['summary'], 'текущие статусы: 1')

    def test_subscription(self):
        client = self.build()
        for body in (None, {'url': 'http://example.kz/hook'}, {'url': 'https://example.kz/hook', 'secret': 'short'},
                     {'url': 'https://example.kz/hook', 'events': ['call.completed']}):
            response = client.put('/api/phone-statuses/webhook', headers=self.headers(), json=body)
            self.assertEqual((response.status_code, response.get_json()['code']),
                             (400, 'PHONE_STATUSES_BAD_REQUEST'), body)
        self.assertEqual(self.service.calls, [])
        response = client.put('/api/phone-statuses/webhook', headers=self.headers(),
                              json={'url': 'https://api.syntony.example/icore/statuses'})
        payload = response.get_json()
        self.assertEqual((response.status_code, payload['status']), (200, 'saved'))
        self.assertTrue(len(payload['secret']) >= 32)
        self.assertEqual(payload['subscription']['events'], ['status.changed'])
        self.assertEqual(self.service.calls, ['forget'])
        saved = [params for text, params in self.cursor.calls if text.startswith('INSERT INTO partner_webhooks')]
        self.assertEqual(saved[0]['scope'], 'op_phone_statuses')
        # Свой секрет партнёра в ответ не возвращается.
        response = client.put('/api/phone-statuses/webhook', headers=self.headers(),
                              json={'url': 'https://api.syntony.example/icore/statuses', 'secret': 'x' * 40})
        self.assertNotIn('secret', response.get_json())

    def test_no_subscription(self):
        client = self.build()
        for method, path in (('delete', '/api/phone-statuses/webhook'),
                             ('get', '/api/phone-statuses/webhook/deliveries'),
                             ('post', '/api/phone-statuses/webhook/test')):
            response = getattr(client, method)(path, headers=self.headers())
            self.assertEqual((response.status_code, response.get_json()['code']),
                             (404, 'PHONE_STATUSES_NO_SUBSCRIPTION'), path)
        self.assertEqual(self.service.calls, ['forget'])


# ── Проводка в монолите ────────────────────────────────────────────────────────

class WiringTests(unittest.TestCase):
    """Код монолита — вырезанными функциями (source_cache), без импорта bot_schedule2."""

    @classmethod
    def setUpClass(cls):
        import ast
        from tests import source_cache
        cls.ast = ast
        cls.source_cache = source_cache
        cls.bot = ROOT / 'bot_schedule2.py'
        cls.text = source_cache.read(cls.bot)

    def _source(self, name):
        node = self.source_cache.function_node(self.bot, name)
        return self.ast.get_source_segment(self.text, node)

    def _function(self, name, namespace):
        node = self.source_cache.function_copy(self.bot, name)
        node.decorator_list = []
        module = self.ast.Module(body=[node], type_ignores=[])
        self.ast.fix_missing_locations(module)
        exec(compile(module, str(self.bot), 'exec'), namespace)
        return namespace[name]

    def test_tail_runs_after_the_event_and_before_the_reply(self):
        body = self._source('operator_status_event_endpoint')
        append_at = body.index('db.append_operator_status_event(')
        tail_at = body.index("_phone_statuses_after_event(requester_id, status_key, data.get('state_note'), "
                             "event_at_value, result)")
        reply_at = body.index('return jsonify({"status": "success", "result": result}), 200')
        self.assertLess(append_at, tail_at)
        self.assertLess(tail_at, reply_at)
        self.assertNotIn('= _phone_statuses_after_event(', body)

    def test_liveness_writes_through_the_tail_and_routes_are_registered(self):
        self.assertIn('append_event=_phone_liveness_append_event,', self.text)
        self.assertLess(self.text.index('def _phone_liveness_append_event('),
                        self.text.index('PhoneLivenessService(\n'))
        self.assertIn('PhoneStatusesService(db, groups=db.get_operator_status_groups)', self.text)
        self.assertIn('build_phone_statuses_blueprint(db=db, service=_phone_statuses_service,', self.text)

    def test_tail_never_raises(self):
        class Broken:
            def on_status_event(self, *args):
                raise RuntimeError('db down')

        import logging
        tail = self._function('_phone_statuses_after_event',
                              {'_phone_statuses_service': Broken(), 'logging': logging})
        with self.assertLogs(level='ERROR'):
            self.assertEqual(tail(42, 'перерыв', None, datetime(2026, 12, 9, 10), {'event_id': 1}), 0)
        quiet = self._function('_phone_statuses_after_event', {'_phone_statuses_service': None, 'logging': logging})
        self.assertEqual(quiet(42, 'перерыв', None, datetime(2026, 12, 9, 10), {'event_id': 1}), 0)

    def test_liveness_wrapper_returns_the_event_result(self):
        calls = []

        class Db:
            def append_operator_status_event(self, **fields):
                calls.append(('append', fields['status_key']))
                return {'duplicate': False, 'event_id': 7}

        wrapper = self._function('_phone_liveness_append_event', {
            'db': Db(), '_phone_statuses_after_event': lambda *args: calls.append(('tail',) + args[1:3])})
        result = wrapper(operator_id=42, event_at=datetime(2026, 12, 9, 10), status_key='выключен',
                         state_note='нет связи с телефоном', client_event_id='liveness-off-1')
        self.assertEqual(result, {'duplicate': False, 'event_id': 7})
        self.assertEqual(calls, [('append', 'выключен'), ('tail', 'выключен', 'нет связи с телефоном')])


if __name__ == '__main__':
    unittest.main()
