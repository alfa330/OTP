# -*- coding: utf-8 -*-
"""Сообщение водителю о подписании через Syntony (владелец, 15.12.2026): разговор с Syntony и чистые правила
(dial_list/syntony_messages.py). Настоящих запросов нет; правила «раз в сутки» и журнал — на Postgres
(tests/test_dial_list_syntony_messages_postgres.py).

Номера — учебный блок, ключи выдуманы.
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dial_list import syntony_messages as sm  # noqa: E402

SECRET = 'sk_live_fake_for_tests_only'
DRIVER, SENDER = '77005550001', '77005550100'
NOW = datetime(2026, 12, 15, 9, 5, tzinfo=timezone.utc)   # 14:05 по Алматы


def reply(status, payload=None, headers=None, content=b'{}'):
    def as_json():
        if payload is None:
            raise ValueError('не JSON')
        return payload
    return SimpleNamespace(status_code=status, json=as_json, headers=headers or {}, content=content)


def refused(status, code, details=None):
    return reply(status, {"error": {"code": code, "message": "текст Syntony", "details": details or {}}})


class Web:
    """Syntony понарошку: отдаёт ответы по очереди и помнит запросы."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, url, **kwargs):
        self.calls.append(dict(kwargs, method=method, url=url))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def client(*answers, environ=None):
    web = Web(*answers)
    pauses = []
    environ = environ if environ is not None else {'SYNTONY_WINDOW_API_KEY': SECRET}
    made = sm.SyntonyMessages(config_loader=lambda: sm.load_config(environ), request=web, sleep=pauses.append)
    return made, web, pauses


def send(made):
    return made.send_template(DRIVER, SENDER, 'podpisanie', 'ru', ['Айбек'], 'icore-sign-1')


OK = {"messageId": "m-1", "isDuplicate": False, "status": "sent", "phoneNumber": SENDER, "channelOverridden": False}


class SendTests(unittest.TestCase):
    def test_request_is_the_contract(self):
        made, web, _ = client(reply(200, OK))
        self.assertEqual(send(made), {"message_id": "m-1", "phone": SENDER, "duplicate": False, "failed": False})
        call = web.calls[0]
        self.assertEqual((call["method"], call["url"]), ('POST', 'https://app.syntony.kz/v1/messages'))
        self.assertEqual(call["json"], {
            "to": DRIVER, "channel": {"phoneNumber": SENDER},
            "template": {"name": 'podpisanie', "language": 'ru', "parameters": ['Айбек']},
            "idempotencyKey": 'icore-sign-1'})
        self.assertEqual(call["headers"], {"Authorization": "Bearer " + SECRET})
        self.assertFalse(call["allow_redirects"])                     # ключ не уходит по редиректу

    def test_unknown_outcome_is_retried_once_with_the_same_key(self):
        for first in (requests.ReadTimeout(), requests.ConnectionError(), reply(502), reply(500, {"error": {}}),
                      reply(200), reply(200, {"status": "sent"})):
            made, web, pauses = client(first, reply(200, dict(OK, isDuplicate=True)))
            self.assertTrue(send(made)["duplicate"])
            self.assertEqual([c["json"]["idempotencyKey"] for c in web.calls], ['icore-sign-1'] * 2)
            self.assertEqual(pauses, [sm.RETRY_PAUSE_SECONDS])
        made, web, _ = client(requests.ReadTimeout(), requests.ReadTimeout())
        with self.assertRaises(sm.SyntonyError) as caught:
            send(made)
        self.assertEqual((caught.exception.unknown, len(web.calls)), (True, 2))

    def test_refusal_is_final_and_is_not_retried(self):
        for answer, code in ((refused(422, 'invalid_number'), 'invalid_number'),
                             (refused(403, 'insufficient_scope'), 'insufficient_scope'),
                             (refused(429, 'rate_limited'), 'rate_limited'),
                             (refused(503, 'provider_unavailable'), 'provider_unavailable'),
                             (reply(404), 'unreachable'), (reply(302), 'unreachable'),
                             (requests.ConnectTimeout(), 'unreachable')):
            made, web, _ = client(answer)
            with self.assertRaises(sm.SyntonyError) as caught:
                send(made)
            self.assertEqual((caught.exception.code, caught.exception.unknown, len(web.calls)), (code, False, 1))

    def test_template_refused_for_one_driver_is_not_a_settings_fault(self):
        """Открытый чат на другом номере: Syntony шлёт туда, шаблона там нет — а с нашего он уходит."""
        ours = {"name": 'podpisanie', "language": 'ru', "sendable": True}
        for code in ('template_not_found', 'template_not_approved', 'template_provider_unsupported'):
            made, web, _ = client(refused(422, code), reply(200, {"templates": [ours]}))
            with self.assertRaises(sm.SyntonyError) as caught:
                send(made)
            self.assertEqual((caught.exception.code, caught.exception.unknown), (sm.OTHER_NUMBER, False))
            self.assertEqual([(c["method"], c["params"]) for c in web.calls],
                             [('POST', None), ('GET', {"phoneNumber": SENDER})])
        self.assertNotIn('руководителю', sm.error_text(caught.exception))
        # Шаблона и правда нет (или не тот язык, или он не уходит), или Syntony не сказала — её отказ как есть.
        for answer in (reply(200, {"templates": []}), reply(200, {"templates": [dict(ours, language='kk')]}),
                       reply(200, {"templates": [dict(ours, sendable=False)]}), reply(502), requests.ReadTimeout()):
            made, _, _ = client(refused(422, 'template_not_found'), answer)
            with self.assertRaises(sm.SyntonyError) as caught:
                send(made)
            self.assertEqual((caught.exception.code, caught.exception.unknown), ('template_not_found', False))
        self.assertIn('Скажите руководителю', sm.error_text(caught.exception))

    def test_message_may_leave_from_another_number_or_fail_already(self):
        made, _, _ = client(reply(200, dict(OK, phoneNumber='77005550200', channelOverridden=True)))
        self.assertEqual(send(made)["phone"], '77005550200')
        made, _, _ = client(reply(200, dict(OK, status='failed', isDuplicate=True)))
        self.assertTrue(send(made)["failed"])

    def test_nothing_secret_reaches_the_log(self):
        made, _, _ = client(reply(502), refused(422, 'contact_blocked'))
        with self.assertLogs(sm.log, 'WARNING') as logs, self.assertRaises(sm.SyntonyError):
            send(made)
        text = '\n'.join(logs.output)
        for secret in (SECRET, DRIVER, SENDER, 'Айбек', 'icore-sign-1'):
            self.assertNotIn(secret, text)

    def test_own_key_is_stronger_than_the_window_key(self):
        own = 'sk_live_own'
        self.assertEqual(sm.load_config({'SYNTONY_WINDOW_API_KEY': SECRET, sm.ENV_KEY: own}).key, own)
        self.assertEqual(sm.load_config({'SYNTONY_WINDOW_API_KEY': SECRET}).key, SECRET)
        self.assertIsNone(sm.load_config({}))
        made, web, _ = client(environ={})
        self.assertFalse(made.configured())
        with self.assertRaises(sm.SyntonyError):
            send(made)
        self.assertEqual(web.calls, [])


class SettingsTests(unittest.TestCase):
    def test_connection(self):
        made, web, _ = client(reply(200, {"scopes": ['messages:send'], "channels": [
            {"phoneNumber": SENDER, "transport": 'waba_direct', "status": 'active'},
            {"phoneNumber": '77005550200', "transport": 'whatsmeow', "status": 'inactive'},
            {"phoneNumber": None, "transport": 'waba_direct', "status": 'active'}]}))
        self.assertEqual(made.connection(), {"scopes": {'messages:send'}, "channels": [
            {"phone": SENDER, "transport": 'waba_direct', "active": True},
            {"phone": '77005550200', "transport": 'whatsmeow', "active": False}]})
        self.assertEqual((web.calls[0]["method"], web.calls[0]["json"]), ('GET', None))

    def test_templates_of_the_number(self):
        made, web, _ = client(reply(200, {"templates": [
            {"name": 'akciya', "language": 'ru', "status": 'APPROVED', "bodyText": 'Скидка {{1}}', "sendable": False,
             "unsendableReason": 'marketing_not_allowed', "parameterCount": 1},
            {"name": 'podpisanie', "language": 'ru', "status": 'APPROVED', "parameterCount": 1, "sendable": True,
             "bodyText": '{{1}}, подпишите документы', "unsendableReason": None},
            {"language": 'ru'}]}))
        rows = made.templates(SENDER)
        self.assertEqual(web.calls[0]["params"], {"phoneNumber": SENDER})
        self.assertEqual([(r["id"], r["params_count"], r["supported"], r["block_reason"]) for r in rows], [
            ('podpisanie/ru', 1, True, ''), ('akciya/ru', 1, False, 'рекламный — Syntony не разрешила')])

    def test_reading_failure_is_never_unknown(self):
        for answer in (requests.ReadTimeout(), reply(502)):
            made, web, _ = client(answer)
            with self.assertRaises(sm.SyntonyError) as caught:
                made.connection()
            self.assertEqual((caught.exception.unknown, len(web.calls)), (False, 1))

    def test_sender_phone(self):
        self.assertEqual([sm.sender_phone(v) for v in (None, '', 0, 77005550100, '+7 700 555 01 00')],
                         [None, None, None, SENDER, SENDER])
        for wrong in ('12345', 79005550100999, 'мусор', '87005550100'):
            with self.assertRaises(ValueError):
                sm.sender_phone(wrong)


class TextTests(unittest.TestCase):
    def test_parameters(self):
        params = ['{first_name}', '{name}', 'Оператор {operator}', 'ноябрь?\nдекабрь']
        self.assertEqual(sm.parameters(params, 'Серіков Айбек Болатұлы', 'Айбек', 'Алия'),
                         ['Айбек', 'Серіков Айбек Болатұлы', 'Оператор Алия', 'ноябрь? декабрь'])
        # ФИО с «?» вместо казахской буквы и пустое — водителю такого имени не шлём.
        self.assertEqual(sm.parameters(['{first_name}', '{name}'], 'Сер?ков Айбек', 'Айбек', ''), ['Айбек', 'водитель'])
        self.assertEqual(sm.parameters(['{first_name}'], '', '', ''), ['водитель'])
        self.assertEqual(sm.parameters(None, 'Иванов Иван', 'Иван', ''), [])

    def test_labels(self):
        day = timedelta(hours=24)
        self.assertEqual(sm.sent_label(NOW, 24, NOW), 'Отправлено сегодня в 14:05, снова можно завтра в 14:05')
        self.assertEqual(sm.sent_label(NOW - day / 2, 24, NOW), 'Отправлено сегодня в 02:05, снова можно завтра в 02:05')
        self.assertEqual(sm.sent_label(NOW - day * 0.75, 24, NOW), 'Отправлено вчера в 20:05, снова можно сегодня в 20:05')
        self.assertEqual(sm.day_label(NOW + 5 * day, NOW), '20.12 в 14:05')

    def test_the_only_template_goes_without_its_technical_name(self):
        ru = {"id": 'podpisanie_dokumentov/ru', "title": 'podpisanie_dokumentov', "language": 'ru'}
        self.assertEqual(sm.phone_title(ru, False), 'Сообщение о подписании')
        self.assertEqual([sm.phone_title(dict(ru, language=lang), True) for lang in ('ru', 'kk', 'en_US', 'uz')],
                         ['podpisanie dokumentov · рус.', 'podpisanie dokumentov · каз.',
                          'podpisanie dokumentov · англ.', 'podpisanie dokumentov · uz'])

    def test_every_refusal_has_words(self):
        """Коды «Ошибок отправки» документа Syntony v1.1 — человеческим текстом, без кода на экране."""
        for code in ('contact_blocked', 'template_not_found', 'template_not_approved', 'template_provider_unsupported',
                     'marketing_not_allowed', 'invalid_number', 'no_whatsapp_channel', 'channel_not_found',
                     'quiet_hours', 'rate_limited', 'provider_unavailable', 'invalid_key', 'key_revoked',
                     'key_expired', 'connection_inactive', 'insufficient_scope', 'unreachable', 'delivery_failed',
                     sm.OTHER_NUMBER):
            text = sm.error_text(sm.SyntonyError(code), NOW)
            self.assertNotIn(code, text)
            self.assertNotIn('Syntony отказала', text)
            self.assertLessEqual(len(text), 60, text)      # строка статуса телефона, дальше многоточие
        self.assertIn('something_new', sm.error_text(sm.SyntonyError('something_new'), NOW))
        self.assertEqual(sm.error_text(sm.SyntonyError('quiet_hours', retry_after=19 * 3600), NOW),
                         'Сейчас тихие часы — сообщения не уходят, можно завтра в 09:05')

    def test_retry_after_is_read_from_the_reply(self):
        made, _, _ = client(refused(422, 'quiet_hours', {"retryAfter": 600}))
        with self.assertRaises(sm.SyntonyError) as caught:
            send(made)
        self.assertEqual(caught.exception.retry_after, 600)


if __name__ == '__main__':
    unittest.main()
