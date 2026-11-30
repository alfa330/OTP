# -*- coding: utf-8 -*-
"""Шаблоны WhatsApp в клиенте ChatApp (автообзвон Тез КЦ, 15.10.2026): список шаблонов лицензии и
отправка шаблона — без сети, на подделке requests.Session. Главное правило отправки: повтора при
сбое нет (сообщение могло уйти), кроме протухшего токена — тогда ChatApp запрос не принял."""
import os
import sys
import time
import unittest

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tez import chatapp_client  # noqa: E402


class _Resp:
    def __init__(self, body, status=200):
        self.body, self.status_code, self.text = body, status, str(body)

    def json(self):
        return self.body


class _Session:
    """Ответы — по очереди из posts/gets; исключение в очереди — бросается."""

    def __init__(self, posts=(), gets=(), patches=()):
        self.posts, self.gets, self.patches, self.sent = list(posts), list(gets), list(patches), []

    def _next(self, queue):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def post(self, url, json=None, headers=None, timeout=None, data=None, files=None):
        self.sent.append(('POST', url, json, dict(headers or {})))
        self.forms = getattr(self, 'forms', []) + [(data, files)]
        return self._next(self.posts)

    def patch(self, url, json=None, headers=None, timeout=None):
        self.sent.append(('PATCH', url, json, dict(headers or {})))
        self.timeouts = getattr(self, 'timeouts', []) + [timeout]
        return self._next(self.patches)

    def get(self, url, params=None, headers=None, timeout=None):
        self.sent.append(('GET', url, params, dict(headers or {})))
        return self._next(self.gets)


class _Store:
    def __init__(self, data):
        self.data = data

    def load(self):
        return dict(self.data)

    def save(self, data):
        self.data = dict(data)


def _client(session, access='tok-1'):
    future = int(time.time()) + 3600
    store = _Store({"accessToken": access, "accessTokenEndTime": future, "refreshToken": "ref-1",
                    "refreshTokenEndTime": future + 86400})
    return chatapp_client.ChatAppClient('a@b.c', 'pw', 'app', api_url='https://api.example', token_store=store,
                                        session=session), store


class ChatAppTemplatesTests(unittest.TestCase):
    def test_send_template_posts_once_and_returns_message_id(self):
        session = _Session(posts=[_Resp({"success": True, "data": {"id": "msg-77"}})])
        client, _store = _client(session)
        self.assertEqual(client.send_template(70651, '77010000001', 'tpl-bonus', ['Иван'], tracking='out-1'),
                         'msg-77')
        method, url, payload, headers = session.sent[0]
        self.assertEqual((method, url), ('POST', 'https://api.example/v1/licenses/70651/messengers/caWhatsApp'
                                                 '/chats/77010000001/messages/template'))
        self.assertEqual(payload, {"template": {"id": "tpl-bonus", "params": ["Иван"]}, "tracking": "out-1"})
        self.assertEqual(headers["Authorization"], 'tok-1')

    def test_template_with_a_file_goes_as_a_form(self):
        """Шаблон с картинкой (06.11.2026): формой, как в примере ChatApp wabaSendTemplateFile —
        template[id], template[params][n], fileName, tracking и сам файл полем file; JSON не уходит."""
        session = _Session(posts=[_Resp({"success": True, "data": {"id": "msg-88"}})])
        client, _store = _client(session)
        png = b'\x89PNG\r\n\x1a\n' + b'0' * 10
        self.assertEqual(client.send_template(70651, '77010000001', 'tpl-promo', ['Иван'], tracking='out-2',
                                              file=('promo.png', png, 'image/png')), 'msg-88')
        _method, url, payload, headers = session.sent[0]
        self.assertTrue(url.endswith('/chats/77010000001/messages/template'))
        self.assertIsNone(payload)
        data, files = session.forms[0]
        self.assertEqual(data, [('template[id]', 'tpl-promo'), ('template[params][0]', 'Иван'),
                                ('fileName', 'promo.png'), ('tracking', 'out-2')])
        self.assertEqual(files, {'file': ('promo.png', png, 'image/png')})
        self.assertEqual(headers['Authorization'], 'tok-1')

    def test_network_failure_is_not_retried(self):
        session = _Session(posts=[requests.ConnectionError('reset'), _Resp({"success": True, "data": {"id": "x"}})])
        client, _store = _client(session)
        with self.assertRaises(chatapp_client.ChatAppError):
            client.send_template(70651, '+7 701 000 00 01', 'tpl')
        self.assertEqual(len(session.sent), 1)

    def test_api_error_is_not_retried_but_stale_token_is(self):
        session = _Session(posts=[_Resp({"success": False, "error": {"code": "ApiTemplateError",
                                                                     "message": "шаблон не одобрен"}}, 400)])
        client, _store = _client(session)
        with self.assertRaises(chatapp_client.ChatAppError) as ctx:
            client.send_template(70651, '77010000001', 'tpl')
        self.assertIn('шаблон не одобрен', str(ctx.exception))
        self.assertEqual(len(session.sent), 1)
        # Протухший токен: refresh и один повтор — запрос ChatApp не принял, второго сообщения не будет.
        session = _Session(posts=[
            _Resp({"success": False, "error": {"code": "ApiInvalidTokenError", "message": "token"}}, 401),
            _Resp({"success": True, "data": {"accessToken": "tok-2", "accessTokenEndTime": int(time.time()) + 3600,
                                             "refreshToken": "ref-2"}}),
            _Resp({"success": True, "data": {"id": "msg-2"}})])
        client, store = _client(session)
        self.assertEqual(client.send_template(70651, '77010000001', 'tpl'), 'msg-2')
        self.assertEqual([s[1].rsplit('/', 2)[-2:] for s in session.sent],
                         [['messages', 'template'], ['tokens', 'refresh'], ['messages', 'template']])
        self.assertEqual(session.sent[2][3]["Authorization"], 'tok-2')
        self.assertEqual(store.data["accessToken"], 'tok-2')

    def test_empty_number_is_refused_without_a_request(self):
        session = _Session()
        client, _store = _client(session)
        with self.assertRaises(chatapp_client.ChatAppError):
            client.send_template(70651, '', 'tpl')
        self.assertEqual(session.sent, [])

    def test_set_chat_responsible_patches_the_chat_with_the_employee_id(self):
        """Ответственный в чате (20.11.2026): PATCH …/chats/<номер цифрами>/responsible с id сотрудника
        строкой (v1.chats.responsible.edit), заголовок — токен без Bearer, свой таймаут."""
        session = _Session(patches=[_Resp({"success": True, "data": []})])
        client, _store = _client(session)
        self.assertTrue(client.set_chat_responsible(70651, '+7 701 000 00 01', 103888, timeout=15))
        method, url, payload, headers = session.sent[0]
        self.assertEqual((method, url), ('PATCH', 'https://api.example/v1/licenses/70651/messengers/caWhatsApp'
                                                  '/chats/77010000001/responsible'))
        self.assertEqual(payload, {"responsible": "103888"})
        self.assertEqual(headers["Authorization"], 'tok-1')
        self.assertEqual(session.timeouts, [15])

    def test_set_chat_responsible_retries_busy_answers_and_stale_token(self):
        """Назначение идемпотентно: 429/5xx и обрыв сети — повтор (как у чтения), протухший токен —
        refresh и повтор; отказ по делу («сотрудник не найден») — ошибка без повторов."""
        future = int(time.time()) + 3600
        session = _Session(
            patches=[_Resp({}, 429), requests.ConnectionError('reset'),
                     _Resp({"success": False, "error": {"code": "ApiInvalidTokenError", "message": "token"}}, 401),
                     _Resp({"success": True, "data": []})],
            posts=[_Resp({"success": True, "data": {"accessToken": "tok-2", "accessTokenEndTime": future,
                                                    "refreshToken": "ref-2"}})])
        client, _store = _client(session)
        original_sleep = chatapp_client.time.sleep
        chatapp_client.time.sleep = lambda _s: None
        try:
            self.assertTrue(client.set_chat_responsible(70651, '77010000001', 5))
        finally:
            chatapp_client.time.sleep = original_sleep
        self.assertEqual([s[0] for s in session.sent], ['PATCH', 'PATCH', 'PATCH', 'POST', 'PATCH'])
        self.assertEqual(session.sent[-1][3]["Authorization"], 'tok-2')
        session = _Session(patches=[_Resp({"success": False, "error": {"code": "ApiCompanyError",
                                                                       "message": "Сотрудник не был найден"}}, 400)])
        client, _store = _client(session)
        with self.assertRaises(chatapp_client.ChatAppError) as ctx:
            client.set_chat_responsible(70651, '77010000001', 5)
        self.assertIn('Сотрудник не был найден', str(ctx.exception))
        self.assertEqual(len(session.sent), 1)

    def test_set_chat_responsible_without_a_chat_or_employee_makes_no_request(self):
        session = _Session()
        client, _store = _client(session)
        for chat, employee in (('', 5), ('77010000001', None), ('77010000001', 0), ('77010000001', 'abc')):
            with self.assertRaises(chatapp_client.ChatAppError):
                client.set_chat_responsible(70651, chat, employee)
        self.assertEqual(session.sent, [])

    def test_set_chat_name_patches_the_chat_with_the_driver_full_name(self):
        """#469, п. 7: имя чата — ФИО водителя: PATCH …/chats/<номер цифрами>/name {name} (v1.chats.name.edit), без
        лишних пробелов и не длиннее 250 знаков."""
        session = _Session(patches=[_Resp({"success": True, "data": []}), _Resp({"success": True, "data": []})])
        client, _store = _client(session)
        self.assertTrue(client.set_chat_name(70651, '+7 701 000 00 01', '  Иванов   Иван\tИванович ', timeout=15))
        method, url, payload, headers = session.sent[0]
        self.assertEqual((method, url), ('PATCH', 'https://api.example/v1/licenses/70651/messengers/caWhatsApp'
                                                  '/chats/77010000001/name'))
        self.assertEqual(payload, {"name": "Иванов Иван Иванович"})
        self.assertEqual(headers["Authorization"], 'tok-1')
        self.assertEqual(session.timeouts, [15])
        client.set_chat_name(70651, '77010000001', 'Я' * 400)
        self.assertEqual(len(session.sent[1][2]["name"]), chatapp_client.CHAT_NAME_MAX)

    def test_set_chat_name_retries_busy_answers_and_stale_token_and_stops_on_a_refusal(self):
        future = int(time.time()) + 3600
        session = _Session(
            patches=[_Resp({}, 503), requests.ConnectionError('reset'),
                     _Resp({"success": False, "error": {"code": "ApiInvalidTokenError", "message": "token"}}, 401),
                     _Resp({"success": True, "data": []})],
            posts=[_Resp({"success": True, "data": {"accessToken": "tok-2", "accessTokenEndTime": future,
                                                    "refreshToken": "ref-2"}})])
        client, _store = _client(session)
        original_sleep = chatapp_client.time.sleep
        chatapp_client.time.sleep = lambda _s: None
        try:
            self.assertTrue(client.set_chat_name(70651, '77010000001', 'Иванов Иван'))
        finally:
            chatapp_client.time.sleep = original_sleep
        self.assertEqual([s[0] for s in session.sent], ['PATCH', 'PATCH', 'PATCH', 'POST', 'PATCH'])
        self.assertEqual(session.sent[-1][3]["Authorization"], 'tok-2')
        session = _Session(patches=[_Resp({"success": False, "error": {"code": "ApiChatError",
                                                                       "message": "Чат не найден"}}, 404)])
        client, _store = _client(session)
        with self.assertRaises(chatapp_client.ChatAppError) as ctx:
            client.set_chat_name(70651, '77010000001', 'Иванов Иван')
        self.assertIn('Чат не найден', str(ctx.exception))
        self.assertEqual(len(session.sent), 1)

    def test_set_chat_name_without_a_chat_or_name_makes_no_request(self):
        session = _Session()
        client, _store = _client(session)
        for chat, name in (('', 'Иванов'), ('77010000001', ''), ('77010000001', '   '), ('77010000001', None)):
            with self.assertRaises(chatapp_client.ChatAppError):
                client.set_chat_name(70651, chat, name)
        self.assertEqual(session.sent, [])

    def test_list_templates(self):
        items = [{"id": "t1", "elementName": "bonus", "data": "Привет, {{1}}", "status": "APPROVED",
                  "templateType": "TEXT"}, "мусор"]
        session = _Session(gets=[_Resp({"success": True, "data": {"items": items}})])
        client, _store = _client(session)
        self.assertEqual(client.list_templates(70651), [items[0]])
        self.assertEqual(session.sent[0][1], 'https://api.example/v1/licenses/70651/messengers/caWhatsApp/templates')


if __name__ == '__main__':
    unittest.main()
