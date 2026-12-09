# -*- coding: utf-8 -*-
"""«Передан» внутренним комментарием в чат Syntony (driver_chats/syntony_notes.py, 09.12.2026) —
без базы: тело POST /v1/notes, разбор ответов Syntony, тексты для оператора, шаг потока доставки.

Ручка «Передан» целиком — tests/test_driver_chats_syntony.py, SQL очереди на настоящем Postgres —
tests/test_driver_chats_syntony_postgres.py. Номера и люди выдуманы.
"""

import sys
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

from driver_chats import syntony_notes as notes  # noqa: E402
from syntony_window import client as window_client  # noqa: E402

KEY = 'sk_live_' + 'c' * 32
CONFIG = window_client.Config(url='https://app.syntony.kz/v1/iframe', key=KEY)
NOW = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, status_code, payload=None, headers=None, raw=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.content = raw if raw is not None else (b'{}' if payload is not None else b'')

    def json(self):
        if self._payload is None:
            raise ValueError('не JSON')
        return self._payload


def replying(*replies):
    """Подмена requests.post: ответы по очереди; запросы — в .calls."""
    queue = list(replies)

    def post(url, **kwargs):
        post.calls.append(dict(kwargs, url=url))
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(reply, Exception):
            raise reply
        return FakeResponse(*reply) if isinstance(reply, tuple) else reply

    post.calls = []
    return post


class BodyTests(unittest.TestCase):
    def test_address_is_the_conversation_and_never_both(self):
        body = notes.body(user_id=7, text='Комментарий', idempotency_key='icore-dch-1',
                          conversation_id='conv-1', phone='77011234567')
        self.assertEqual(body, {'partnerUserId': '7', 'text': 'Комментарий',
                                'idempotencyKey': 'icore-dch-1', 'conversationId': 'conv-1'})
        body = notes.body(user_id='7', text='x', idempotency_key='k', phone='77011234567')
        self.assertEqual((body.get('phone'), 'conversationId' in body), ('77011234567', False))

    def test_text_fits_the_syntony_limit(self):
        body = notes.body(user_id=7, text='я' * 2500, idempotency_key='k', conversation_id='c')
        self.assertEqual(len(body['text']), notes.TEXT_MAX_LENGTH)

    def test_repeat_key_is_random_and_short(self):
        first, second = notes.new_key(), notes.new_key()
        self.assertNotEqual(first, second, 'у стенда и прода разные ключи при одном номере строки')
        self.assertTrue(first.startswith(notes.KEY_PREFIX))
        self.assertLessEqual(len(first), 128)

    def test_method_lives_on_the_host_of_the_window(self):
        self.assertEqual(notes.notes_url(CONFIG), 'https://app.syntony.kz/v1/notes')
        staging = window_client.Config(url='https://stage.syntony.kz/v1/iframe', key=KEY)
        self.assertEqual(notes.notes_url(staging), 'https://stage.syntony.kz/v1/notes')


class SwitchTests(unittest.TestCase):
    def test_needs_the_window_key_and_can_be_switched_off(self):
        env = {window_client.ENV_KEY: KEY}
        self.assertIsNotNone(notes.load_config(env))
        self.assertIsNone(notes.load_config({}), 'без ключа — только отметка в журнале')
        for value in ('false', '0', 'off', 'no', ' FALSE '):
            with self.subTest(value=value):
                self.assertIsNone(notes.load_config(dict(env, DRIVER_CHATS_SYNTONY_NOTES=value)))
        self.assertIsNotNone(notes.load_config(dict(env, DRIVER_CHATS_SYNTONY_NOTES='true')))

    def test_no_worker_without_the_key(self):
        original = notes.load_config
        notes.load_config = lambda *_a, **_k: None
        self.addCleanup(setattr, notes, 'load_config', original)
        self.assertIsNone(notes.start_worker(MagicMock()))


class PushTests(unittest.TestCase):
    PAYLOAD = {'conversationId': 'conv-1', 'partnerUserId': '7',
               'text': 'Комментарий от оператора Тест: водитель просит перезвонить',
               'idempotencyKey': 'icore-dch-1'}

    def push(self, *replies):
        post = replying(*replies)
        return notes.push(CONFIG, dict(self.PAYLOAD), post=post), post

    def test_accepted_comment(self):
        outcome, post = self.push((200, {'noteId': 'n-1', 'conversationId': 'conv-1',
                                         'isDuplicate': False}))
        self.assertTrue(outcome.delivered)
        self.assertEqual((outcome.note_id, outcome.code), ('n-1', 'created'))
        call, = post.calls
        self.assertEqual((call['url'], call['json']), ('https://app.syntony.kz/v1/notes', self.PAYLOAD))
        self.assertEqual(call['headers']['Authorization'], 'Bearer ' + KEY)
        self.assertIs(call['allow_redirects'], False, 'ключ не уходит по редиректу')
        self.assertTrue(call['timeout'])

    def test_repeat_with_the_same_key_is_the_same_comment(self):
        outcome, _ = self.push((200, {'noteId': 'n-1', 'isDuplicate': True}))
        self.assertEqual((outcome.note_id, outcome.code), ('n-1', 'duplicate'))

    def test_refusals_on_the_merits_are_final(self):
        for status, code in ((409, 'operator_not_linked'), (404, 'conversation_not_found'),
                             (400, 'invalid_request')):
            with self.subTest(code=code):
                outcome, _ = self.push((status, {'error': {'code': code, 'message': '…'}}))
                self.assertFalse(outcome.delivered)
                self.assertEqual((outcome.final, outcome.retry_after), (code, None))
        outcome, _ = self.push((409, {'error': 'operator_not_linked'}))
        self.assertEqual(outcome.final, 'operator_not_linked', 'код строкой — тоже код')
        outcome, _ = self.push((404, None))
        self.assertEqual(outcome.final, 'http_404')

    def test_transient_failures_are_retried_with_the_same_key(self):
        cases = (
            ((503, {'error': {'code': 'operator_lookup_unavailable'}}), 60, 'operator_lookup_unavailable'),
            (FakeResponse(429, {'error': {'code': 'rate_limited'}}, headers={'Retry-After': '7'}),
             7, 'rate_limited'),
            ((502, None, None, b'<html>'), 60, 'http_502'),
            (requests.ConnectionError('нет сети'), 60, 'network'),
            (requests.Timeout('долго'), 60, 'network'),
            ((200, {'conversationId': 'conv-1'}), 60, 'bad_reply'),
            ((403, {'error': {'code': 'insufficient_scope'}}), notes.KEY_RETRY_SECONDS,
             'insufficient_scope'),
            ((401, None), notes.KEY_RETRY_SECONDS, 'http_401'),
        )
        for reply, delay, code in cases:
            with self.subTest(code=code):
                outcome, _ = self.push(reply)
                self.assertFalse(outcome.delivered)
                self.assertIsNone(outcome.final)
                self.assertEqual((outcome.retry_after, outcome.code), (delay, code))

    def test_huge_reply_is_not_parsed(self):
        outcome, _ = self.push((200, {'noteId': 'n-1'}, None, b'x' * (notes.MAX_REPLY_BYTES + 1)))
        self.assertFalse(outcome.delivered)

    def test_key_and_text_never_reach_the_server_log(self):
        with self.assertLogs(notes.logger, level='WARNING') as logs:
            self.push((409, {'error': {'code': 'operator_not_linked', 'message': KEY}}))
            self.push(requests.ConnectionError('https://app.syntony.kz ' + KEY))
        joined = '\n'.join(logs.output)
        self.assertNotIn(KEY, joined)
        self.assertNotIn('просит перезвонить', joined)
        self.assertNotIn('conv-1', joined)


class ScreenTextTests(unittest.TestCase):
    def test_operator_learns_what_happened_to_the_comment(self):
        delivered = notes.view(notes.Outcome(note_id='n-1', code='created'))
        self.assertEqual(delivered, {'state': 'delivered', 'result': 'created', 'message': ''})
        pending = notes.view(notes.Outcome(retry_after=60, code='network'))
        self.assertEqual((pending['state'], pending['message']), ('pending', notes.PENDING_MESSAGE))
        linked = notes.view(notes.Outcome(final='operator_not_linked', code='operator_not_linked'))
        self.assertEqual(linked['state'], 'failed')
        self.assertIn('учётка не связана с сотрудником Syntony', linked['message'])
        missing = notes.view(notes.Outcome(final='conversation_not_found'))
        self.assertIn('нет этой переписки', missing['message'])
        other = notes.view(notes.Outcome(final='invalid_request'))
        self.assertEqual(other['message'], notes.FAILED_MESSAGE)
        for view in (pending, linked, missing, other):
            self.assertIn('Отметка сохранена', view['message'], 'отметка в журнале есть всегда')


class DeliverTests(unittest.TestCase):
    """Шаг потока: сутки — предел, связь пропала — остальных в этот прогон не дёргаем."""

    def build(self, due_rows):
        cursor = MagicMock()
        cursor.fetchall.return_value = due_rows
        db = MagicMock()

        @contextmanager
        def _get_cursor():
            yield cursor

        db._get_cursor = _get_cursor
        return db, cursor

    ROWS = [(41, 'icore-dch-a', 7, 'Комментарий 1', 'conv-1', '77011234567'),
            (42, 'icore-dch-b', 8, 'Комментарий 2', None, '77017654321'),
            (43, 'icore-dch-c', 9, 'Комментарий 3', 'conv-3', '77010000003')]

    def test_sends_what_is_due_and_stops_when_syntony_is_down(self):
        db, cursor = self.build(list(self.ROWS))
        post = replying((200, {'noteId': 'n-41'}), (503, {'error': {'code': 'operator_lookup_unavailable'}}),
                        (200, {'noteId': 'n-43'}))
        self.assertEqual(notes.deliver(db, config=CONFIG, now=NOW, post=post), 1)
        self.assertEqual([call['json']['idempotencyKey'] for call in post.calls],
                         ['icore-dch-a', 'icore-dch-b'], 'третьего после 503 не трогаем')
        self.assertEqual(post.calls[1]['json'].get('phone'), '77017654321',
                         'диалога в журнале нет — адрес номером')
        statements = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertIn("result = %s, settled_at = %s", statements[0], 'сначала — сутки истекли')
        self.assertTrue(any("state = 'delivered'" in sql for sql in statements))

    def test_final_refusal_does_not_stop_the_others(self):
        db, _ = self.build(list(self.ROWS[:2]))
        post = replying((409, {'error': {'code': 'operator_not_linked'}}), (200, {'noteId': 'n-42'}))
        self.assertEqual(notes.deliver(db, config=CONFIG, now=NOW, post=post), 1)
        self.assertEqual(len(post.calls), 2)

    def test_without_the_key_nothing_happens(self):
        db, cursor = self.build(list(self.ROWS))
        original = notes.load_config
        notes.load_config = lambda *_a, **_k: None
        self.addCleanup(setattr, notes, 'load_config', original)
        self.assertEqual(notes.deliver(db), 0)
        cursor.execute.assert_not_called()


if __name__ == '__main__':
    unittest.main()
