# -*- coding: utf-8 -*-
"""Живой канал iCORE Phone (phone_control/live.py, routes.build_phone_stream) и развилка на пути колокола.

Владелец 03.12.2026: «Пуш но максимально безопасный вариант, самый безопасный». Здесь — то, на чём держится
«безопасный»: свои места и потолок, один поток на компьютер, защита от цикла переподключения, адресные тычки,
предел жизни потока, и колокол на том же пути живёт как жил."""
import threading
import time
import unittest

from notifications import realtime as bell
from phone_control import live, routes, schema, store

USER = 7
DEVICE = '{11111111-2222-3333-4444-555555555555}'
OTHER_DEVICE = '{99999999-2222-3333-4444-555555555555}'


class LiveStateMixin:
    """Модуль live держит состояние процесса — каждый тест начинает с чистого и слушатель не поднимает."""

    def setUp(self):
        live._reset_for_tests()
        self._saved_started = live._listener_started
        live._listener_started = True  # базы нет: настоящий слушатель крутился бы в переподключениях
        self._saved_bell = (list(bell._ticks), bell._seq, bell._active_streams, bell._listener_started)
        bell._listener_started = True

    def tearDown(self):
        live._reset_for_tests()
        live._listener_started = self._saved_started
        ticks, seq, streams, started = self._saved_bell
        bell._ticks.clear()
        bell._ticks.extend(ticks)
        bell._seq = seq
        bell._active_streams = streams
        bell._listener_started = started


class PayloadTest(unittest.TestCase):
    def test_round_trip_and_garbage(self):
        self.assertEqual((7, frozenset({'A', 'B'})), live.parse_payload(live.payload(7, ['B', 'A', 'A'])))
        self.assertEqual((7, None), live.parse_payload(live.payload(7)))
        for raw in ('', 'не json', '[1]', '{"u":0}', '{"u":"x"}', '{"d":["A"]}'):
            self.assertIsNone(live.parse_payload(raw), raw)

    def test_payload_caps_devices(self):
        parsed = live.parse_payload(live.payload(1, ['D%03d' % i for i in range(100)]))
        self.assertEqual(live.MAX_DEVICES_IN_PAYLOAD, len(parsed[1]))

    def test_notify_goes_through_the_callers_transaction(self):
        calls = []

        class Cursor:
            def execute(self, sql, params):
                calls.append((sql, params))

        live.notify(Cursor(), 7, [DEVICE])
        self.assertEqual('SELECT pg_notify(%s, %s)', calls[0][0])
        self.assertEqual(live.CHANNEL, calls[0][1][0])


class PokesAndPlacesTest(LiveStateMixin, unittest.TestCase):
    def _open(self, device=DEVICE, limit=10, now=None):
        generation, refused = live.open_stream(USER, device, limit, now=now)
        self.assertIsNone(refused)
        return generation

    def test_poke_reaches_only_its_computer(self):
        generation = self._open()
        live.publish(USER, frozenset({OTHER_DEVICE}))
        poked, alive, _ = live.wait_for_poke(0, USER, DEVICE, generation, 0.05)
        self.assertFalse(poked, 'тычок другому компьютеру того же оператора не будит этот')
        self.assertTrue(alive)
        live.publish(USER + 1, None)
        poked, _, _ = live.wait_for_poke(0, USER, DEVICE, generation, 0.05)
        self.assertFalse(poked, 'тычок другому оператору не будит')
        live.publish(USER, frozenset({DEVICE}))
        poked, _, cursor = live.wait_for_poke(0, USER, DEVICE, generation, 0.05)
        self.assertTrue(poked)
        poked, _, _ = live.wait_for_poke(cursor, USER, DEVICE, generation, 0.05)
        self.assertFalse(poked, 'курсор продвинулся — тот же тычок второй раз не будит')

    def test_poke_without_devices_and_broadcast_reach_everyone(self):
        generation = self._open()
        live.publish(USER, None)
        self.assertTrue(live.wait_for_poke(0, USER, DEVICE, generation, 0.05)[0])
        seq = live.current_seq()
        live.publish(None)  # слушатель переподключился: сверка всем
        self.assertTrue(live.wait_for_poke(seq, USER, DEVICE, generation, 0.05)[0])

    def test_ring_overrun_forces_a_sync(self):
        generation = self._open()
        for _ in range(live.BUFFER_MAXLEN + 5):
            live.publish(USER + 1, None)
        poked, alive, _ = live.wait_for_poke(0, USER, DEVICE, generation, 0.05)
        self.assertTrue(poked and alive, 'вытесненный из кольца тычок мог быть нашим — сверка дешевле догадок')

    def test_wait_wakes_up_on_a_poke_from_another_thread(self):
        generation = self._open()
        threading.Timer(0.05, lambda: live.publish(USER, None)).start()
        started = time.monotonic()
        poked, _, _ = live.wait_for_poke(live.current_seq(), USER, DEVICE, generation, 5)
        self.assertTrue(poked)
        self.assertLess(time.monotonic() - started, 2, 'тычок будит сразу, а не по таймауту')

    def test_places_are_bounded_and_returned(self):
        first = self._open(device=DEVICE, limit=1)
        self.assertEqual((None, 'busy'), live.open_stream(USER, OTHER_DEVICE, 1))
        self.assertEqual(1, live.active_count(), 'отказ не съедает место')
        live.close_stream(USER, DEVICE, first)
        self.assertEqual(0, live.active_count())
        self.assertIsNotNone(live.open_stream(USER, OTHER_DEVICE, 1)[0])

    def test_second_stream_of_the_same_computer_retires_the_first(self):
        first = self._open(now=100.0)
        second = self._open(now=100.0 + live.REOPEN_MIN_SECONDS + 0.1)
        poked, alive, _ = live.wait_for_poke(0, USER, DEVICE, first, 0.05)
        self.assertFalse(alive, 'старый поток того же компьютера уходит — двух не бывает')
        self.assertTrue(live.wait_for_poke(0, USER, DEVICE, second, 0.05)[1])
        # Старый закрывается после нового — место его, а поколение нового не трогается.
        live.close_stream(USER, DEVICE, first)
        self.assertTrue(live.wait_for_poke(live.current_seq(), USER, DEVICE, second, 0.05)[1])
        self.assertEqual(1, live.active_count())

    def test_reconnect_loop_of_one_computer_is_refused(self):
        self._open(now=50.0)
        self.assertEqual((None, 'too_often'), live.open_stream(USER, DEVICE, 10, now=50.5))
        # Другой компьютер того же оператора — своя очередь.
        self.assertIsNone(live.open_stream(USER, OTHER_DEVICE, 10, now=50.5)[1])


class _FakeDb:
    def _get_cursor(self):
        class _Ctx:
            def __enter__(self_inner):
                return object()

            def __exit__(self_inner, *exc):
                return False
        return _Ctx()


class PhoneStreamEndpointTest(LiveStateMixin, unittest.TestCase):
    """Поток телефона через развилку колокола: hello, сверка сразу, тычок, предел жизни, места."""

    def setUp(self):
        super().setUp()
        self.opened = []
        self.closed = []
        self.sync_now = False
        self._saved = (store.stream_open, store.stream_close, schema.ensure_schema, live.STREAM_MAX_SECONDS,
                       live.HEARTBEAT_SECONDS)

        def stream_open(cursor, user_id, device_id, stream_id):
            self.opened.append((user_id, device_id, stream_id))
            return {'known': True, 'sync': self.sync_now}

        def stream_close(cursor, user_id, device_id, stream_id):
            self.closed.append((user_id, device_id, stream_id))
            return 1

        store.stream_open = stream_open
        store.stream_close = stream_close
        schema.ensure_schema = lambda db: True

    def tearDown(self):
        (store.stream_open, store.stream_close, schema.ensure_schema, live.STREAM_MAX_SECONDS,
         live.HEARTBEAT_SECONDS) = self._saved
        super().tearDown()

    def _client(self, *, limit=5, listen_connect=lambda: None, requester=(USER, None, None)):
        from flask import Flask
        from notifications.routes import build_notifications_blueprint

        phone_stream = routes.build_phone_stream(db=_FakeDb(), resolve_requester=lambda: requester,
                                                 listen_connect=listen_connect, stream_limit=limit)
        app = Flask(__name__)
        app.register_blueprint(build_notifications_blueprint(
            db=object(), require_api_key=lambda f: f, build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (2, None, None), viewer_context=lambda rid, r: {'user_id': rid},
            listen_connect=lambda: None, stream_limit=50, phone_stream=phone_stream))
        return app.test_client()

    @staticmethod
    def _frames(response):
        stream = response.response if hasattr(response.response, '__next__') else iter(response.response)
        return (frame.decode('utf-8') if isinstance(frame, bytes) else frame for frame in stream)

    def _get(self, client, device=DEVICE):
        headers = {routes.DEVICE_HEADER: device} if device else {}
        return client.get('/api/notifications/stream?client=icore-phone', headers=headers, buffered=False)

    def test_hello_first_then_poke_becomes_sync(self):
        response = self._get(self._client())
        self.assertEqual(200, response.status_code)
        self.assertEqual('text/event-stream', response.mimetype)
        frames = self._frames(response)
        hello = next(frames)
        self.assertTrue(hello.startswith('event: hello\n'), hello)
        self.assertIn('"hb_s":25', hello)
        self.assertIn('"max_s":600', hello)
        self.assertEqual(1, live.active_count(), 'поток держит место телефонов')
        self.assertEqual(0, bell.active_stream_count(), 'места колокола телефон не трогает')
        live.publish(USER, frozenset({DEVICE}))
        self.assertEqual('event: sync\ndata: {}\n\n', next(frames))
        response.close()
        self.assertEqual(0, live.active_count(), 'место возвращается на закрытии ответа')
        self.assertEqual(1, len(self.closed), 'закрытие потока отмечено')
        self.assertEqual(self.opened[0][2], self.closed[0][2], 'закрывается свой поток, а не чужой')

    def test_pending_work_is_announced_right_after_hello(self):
        self.sync_now = True  # команда ждала, пока потока не было (переподключение)
        frames = self._frames(self._get(self._client()))
        self.assertTrue(next(frames).startswith('event: hello'))
        self.assertEqual('event: sync\ndata: {}\n\n', next(frames))

    def test_idle_stream_sends_comments_and_says_bye_at_lifetime(self):
        live.HEARTBEAT_SECONDS = 0.05
        live.STREAM_MAX_SECONDS = 0.2
        frames = list(self._frames(self._get(self._client())))
        self.assertTrue(frames[0].startswith('event: hello'))
        self.assertTrue(any(frame.startswith(': hb ') for frame in frames), frames)
        self.assertEqual('event: bye\ndata: {"reason":"lifetime"}\n\n', frames[-1])
        self.assertFalse(any('event: sync' in frame for frame in frames), 'без тычка — ни одной сверки')

    def test_places_are_the_phones_own(self):
        client = self._client(limit=1)
        first = self._get(client)
        next(self._frames(first))
        second = self._get(client, device=OTHER_DEVICE)
        self.assertEqual(503, second.status_code)
        self.assertEqual('60', second.headers.get('Retry-After'))
        self.assertEqual('PHONE_STREAM_BUSY', second.get_json()['code'])
        first.close()

    def test_refusals_before_any_place_is_taken(self):
        self.assertEqual(400, self._get(self._client(), device=None).status_code)
        self.assertEqual(400, self._get(self._client(), device='мусор').status_code)
        self.assertEqual(401, self._get(self._client(requester=(None, None, ('Нужен вход', 401)))).status_code)
        off = self._get(self._client(listen_connect=None))
        self.assertEqual(503, off.status_code)
        self.assertEqual('PHONE_STREAM_OFF', off.get_json()['code'])
        self.assertEqual(0, live.active_count())
        self.assertEqual([], self.opened)

    def test_switch_turns_the_stream_off_without_a_release(self):
        import os
        os.environ['ICORE_PHONE_STREAM'] = '0'
        try:
            response = self._get(self._client())
        finally:
            os.environ.pop('ICORE_PHONE_STREAM', None)
        self.assertEqual(503, response.status_code)
        self.assertEqual('600', response.headers.get('Retry-After'))

    def test_bell_on_the_same_path_is_untouched(self):
        client = self._client()
        response = client.get('/api/notifications/stream', buffered=False)
        frames = self._frames(response)
        self.assertIn('connected', next(frames), 'без ?client= это колокол, как был')
        self.assertEqual(1, bell.active_stream_count())
        self.assertEqual(0, live.active_count())
        self.assertEqual([], self.opened)
        response.close()
        self.assertEqual(0, bell.active_stream_count())


if __name__ == '__main__':
    unittest.main()
