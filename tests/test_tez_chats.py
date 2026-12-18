# -*- coding: utf-8 -*-
"""«Чаты Тез» (18.12.2026): переписка ChatApp в архиве чатов iCORE — мост, отправка, шаблоны, вебхук,
атрибуция ответов в ночном сборе и доступ. Без сети и базы: ChatApp и курсор — подделки.

Номера — учебный блок 7xx555xxxx (tests/test_no_personal_data_in_repo.py)."""
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import requests

from tez_chats import attribution, bridge, send, sync
from wazzup import access, accounts

LICENSE = 72861
MESSENGER = 'caWhatsApp'
CHANNEL = 'ca-72861-caWhatsApp'
PHONE = '77055550101'
OWN_APP = 'app_00000_1'


def message(**fields):
    item = {'id': 'wamid.IN1', 'side': 'in', 'time': 1797572859, 'type': 'text',
            'message': {'text': 'Здравствуйте'}, 'fromUser': {'phone': PHONE, 'name': 'Водитель'},
            'fromApp': None, 'created': None, 'status': None, 'edited': False, 'destroyed': None}
    item.update(fields)
    return item


def convert(raw, **kwargs):
    options = dict(license_id=LICENSE, messenger_type=MESSENGER, chat_id=PHONE, own_app_id=OWN_APP)
    options.update(kwargs)
    return bridge.message_to_wazzup(raw, **options)


class ChannelKeysTests(unittest.TestCase):
    def test_channel_is_the_chatapp_line_and_never_a_wazzup_uuid(self):
        self.assertEqual(bridge.channel_id(LICENSE, MESSENGER), CHANNEL)
        self.assertEqual(bridge.parse_channel(CHANNEL), (LICENSE, MESSENGER))
        for bad in ('', None, 'ca-', 'ca-x-caWhatsApp', 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee', 'ca-1-ca WhatsApp'):
            self.assertIsNone(bridge.parse_channel(bad), bad)
        # Своя форма канала у каждого аккаунта: UUID — у Wazzup, линия — у «Тез».
        self.assertEqual(accounts.clean_channel_id('tez', CHANNEL), CHANNEL)
        self.assertIsNone(accounts.clean_channel_id('tez', 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'))
        self.assertIsNone(accounts.clean_channel_id('op', CHANNEL))

    def test_whatsapp_chat_is_the_number_in_digits(self):
        self.assertEqual(bridge.chat_key('77055550101@c.us', 'grWhatsApp'), PHONE)
        self.assertEqual(bridge.chat_key(PHONE, MESSENGER), PHONE)
        self.assertIsNone(bridge.chat_key('', MESSENGER))
        self.assertEqual(bridge.chat_type(MESSENGER), 'whatsapp')

    def test_tez_is_a_processing_account_outside_the_wazzup_switch(self):
        self.assertIn('tez', accounts.PROCESSING_ACCOUNTS)
        self.assertTrue(accounts.is_chatapp('tez'))
        self.assertEqual(accounts.normalize_account('tez'), 'tez')
        self.assertNotIn('tez', [item['key'] for item in accounts.public_accounts()])
        self.assertNotIn('tez', accounts.WAZZUP_ACCOUNTS)
        self.assertEqual(accounts.api_key('tez'), '')
        self.assertIsNone(accounts.account_by_webhook_token(''))


class BridgeTests(unittest.TestCase):
    def test_inbound_text_takes_the_contact_from_the_sender(self):
        item = convert(message())
        self.assertEqual(item['messageId'], 'wamid.IN1')
        self.assertEqual((item['channelId'], item['chatId'], item['chatType']), (CHANNEL, PHONE, 'whatsapp'))
        self.assertFalse(item['isEcho'])
        self.assertEqual((item['type'], item['text'], item['status']), ('text', 'Здравствуйте', 'inbound'))
        self.assertEqual(item['contact'], {'name': 'Водитель', 'phone': PHONE})
        self.assertNotIn('authorId', item)
        self.assertEqual(item['dateTime'], '2026-12-18T05:47:39+00:00')

    def test_reply_from_the_chatapp_window_is_an_operator_with_his_name(self):
        item = convert(message(id='wamid.OUT', side='out', fromApp={'id': 'webchat', 'sender': 'employee'},
                               created={'id': 95639}, status='viewed'),
                       employee_name={95639: 'Оператор Тез'}.get)
        self.assertTrue(item['isEcho'])
        self.assertEqual((item['authorId'], item['authorName'], item['sentFromApp']),
                         ('ca:95639', 'Оператор Тез', True))
        self.assertEqual(item['status'], 'read', 'viewed у ChatApp — «прочитано» архива')

    def test_robots_close_nothing_and_name_nobody(self):
        for app in ({'id': 'bitrix', 'sender': 'employee'}, {'id': 'webchat', 'sender': 'system'},
                    {'id': 'msbot', 'sender': 'employee'}):
            item = convert(message(id='wamid.BOT', side='out', fromApp=app, created={'id': 84210}))
            self.assertNotIn('authorId', item, app)
            self.assertIs(item['sentFromApp'], False, app)

    def test_own_app_send_takes_its_author_from_our_records(self):
        raw = message(id='wamid.TPL', side='out', type='template', fromApp={'id': OWN_APP, 'sender': 'employee'},
                      created={'id': 84210}, message={'text': 'Шаблон', 'template': {'id': '1'}})
        item = convert(raw, own_author={'wamid.TPL': ('icore:702', 'Оператор автообзвона')}.get)
        self.assertEqual((item['type'], item['authorId'], item['authorName']),
                         ('text', 'icore:702', 'Оператор автообзвона'))
        # Ответ из iCORE: автора поставит триггер по журналу отправок — мост его не выдумывает.
        item = convert(dict(raw, id='wamid.ICORE'))
        self.assertNotIn('authorId', item)
        self.assertNotIn('sentFromApp', item)

    def test_files_keep_their_name_and_media_kind(self):
        raw = message(id='wamid.F', type='file', message={'file': {
            'link': 'https://cdn-eu-central-2.chatapp.online/x/abc.pdf', 'name': 'Справка водителя.pdf',
            'contentType': 'application/pdf'}})
        item = convert(raw)
        self.assertEqual(item['type'], 'document')
        self.assertTrue(item['contentUri'].startswith('https://cdn-eu-central-2.chatapp.online/x/abc.pdf#filename='))
        self.assertIn('%D0%A1%D0%BF%D1%80%D0%B0%D0%B2%D0%BA%D0%B0', item['contentUri'])
        photo = convert(message(id='wamid.P', type='file', message={'file': {
            'link': 'https://cdn-eu-central-2.chatapp.online/x/1.jpg', 'name': '1.jpg', 'contentType': 'image/jpeg'}}))
        self.assertEqual(photo['type'], 'image')
        voice = convert(message(id='wamid.V', type='voice', message={'file': {
            'link': 'https://cdn-eu-central-2.chatapp.online/x/1.oga', 'contentType': 'audio/ogg; codecs=opus'}}))
        self.assertEqual(voice['type'], 'audio')
        lost = convert(message(id='wamid.L', type='image', message={'text': ''}))
        self.assertEqual(lost['type'], 'unsupported', 'вложение без ссылки — подпись, а не пустой пузырь')

    def test_location_call_quote_deletion_and_service_events(self):
        geo = convert(message(id='wamid.G', type='location', message={'location': {
            'latitude': 43.25, 'longitude': 76.95, 'name': 'Офис', 'address': 'Алматы'}}))
        self.assertEqual((geo['type'], geo['contentUri'], geo['text']),
                         ('geo', 'https://maps.google.com/?q=43.250000,76.950000', 'Офис · Алматы'))
        self.assertEqual(convert(message(id='wamid.C', type='call_log', message={'text': '[Call - miss]'}))['type'],
                         'missing_call')
        quoted = convert(message(id='wamid.Q', quotedMessage={'id': 'wamid.IN1', 'type': 'image',
                                                              'message': {'caption': 'фото'}}))
        self.assertEqual(quoted['quotedMessage'], {'messageId': 'wamid.IN1', 'type': 'image', 'text': 'фото'})
        self.assertTrue(convert(message(id='wamid.D', destroyed={'time': 1}))['isDeleted'])
        self.assertIsNone(convert(message(type='system')), '«Назначен ответственный» — не переписка')
        self.assertIsNone(convert(message(id='')))
        self.assertIsNone(convert(message(time=None)))

    def test_statuses(self):
        self.assertEqual(bridge.status_to_wazzup({'id': 'wamid.OUT', 'type': 'failed', 'time': 1797572859}),
                         {'messageId': 'wamid.OUT', 'status': 'error', 'timestamp': '2026-12-18T05:47:39+00:00'})
        self.assertIsNone(bridge.status_to_wazzup({'id': 'x', 'type': 'typing'}))
        self.assertEqual(bridge.error_text({'error': {'messageLang': {'ru': 'Окно закрыто'}}}), 'Окно закрыто')

    def test_tracking_of_our_sends(self):
        request_id = '11111111-2222-3333-4444-555555555555'
        self.assertEqual(bridge.request_id_of_tracking(bridge.own_tracking(request_id)), request_id)
        self.assertIsNone(bridge.request_id_of_tracking('dial-123'))


class FakeClient:
    def __init__(self, reply=None, error=None, templates=None, token_error=None):
        self.reply, self.error, self.calls = reply, error, []
        self.templates = templates or []
        self.token_error = token_error

    def access_token(self, force_new=False):
        if self.token_error:
            raise self.token_error
        return 'token'

    def post_message(self, license_id, messenger_type, chat_id, kind, *, json_body=None, timeout=None):
        self.calls.append((license_id, messenger_type, chat_id, kind, json_body))
        if self.error:
            raise self.error
        return self.reply

    def list_templates(self, license_id, messenger_type='caWhatsApp'):
        self.calls.append(('templates', license_id, messenger_type))
        return self.templates


class SendTests(unittest.TestCase):
    def setUp(self):
        send._cache.clear()

    def test_accepted_send_carries_its_message_id_and_our_tracking(self):
        client = FakeClient(reply=(200, {'success': True, 'data': {'id': 'wamid.NEW'}}))
        outcome = send.post(client, CHANNEL, PHONE, 'text', send.text_body('Добрый день', 'req-1', 'wamid.IN1'))
        self.assertEqual((outcome.state, outcome.message_id), ('sent', 'wamid.NEW'))
        self.assertEqual(client.calls[0][:4], (LICENSE, MESSENGER, PHONE, 'text'))
        self.assertEqual(client.calls[0][4], {'text': 'Добрый день', 'tracking': 'icore:req-1',
                                              'quotedMessageId': 'wamid.IN1'})

    def test_refusal_is_definite_and_explains_the_closed_window(self):
        client = FakeClient(reply=(400, {'success': False, 'error': {
            'code': 'ApiValidationError', 'message': 'More than 24 hours have passed since the customer last replied'}}))
        outcome = send.post(client, CHANNEL, PHONE, 'text', send.text_body('x', 'r'))
        self.assertEqual(outcome.state, 'failed')
        self.assertEqual(outcome.explanation, send.WINDOW_HINT)

    def test_lost_answers_are_ambiguous_and_never_retried(self):
        for error, code in ((requests.Timeout(), 'SEND_TIMEOUT'), (requests.ConnectionError(), 'SEND_NETWORK_ERROR')):
            client = FakeClient(error=error)
            outcome = send.post(client, CHANNEL, PHONE, 'text', send.text_body('x', 'r'))
            self.assertEqual((outcome.state, outcome.code), ('unknown', code))
            self.assertEqual(len(client.calls), 1, 'один запрос — повторов нет')
        outcome = send.post(FakeClient(reply=(502, {})), CHANNEL, PHONE, 'text', {})
        self.assertEqual((outcome.state, outcome.code), ('unknown', 'HTTP_502'))
        outcome = send.post(FakeClient(reply=(200, {'success': True, 'data': {}})), CHANNEL, PHONE, 'text', {})
        self.assertEqual((outcome.state, outcome.code), ('unknown', 'SEND_NO_ID'))

    def test_no_token_means_nothing_left(self):
        client = FakeClient(token_error=RuntimeError('quota'))
        outcome = send.post(client, CHANNEL, PHONE, 'text', {})
        self.assertEqual((outcome.state, outcome.code), ('failed', 'SEND_AUTH'))
        self.assertEqual(client.calls, [])
        self.assertEqual(send.post(client, 'aaaa', PHONE, 'text', {}).state, 'failed')

    def test_templates_of_the_line(self):
        client = FakeClient(templates=[
            {'id': '1593605769225229', 'elementName': 'tez_otp_ru', 'status': 'APPROVED', 'templateType': 'TEXT',
             'category': 'AUTHENTICATION', 'data': 'Ваш код — *{{1}}*'},
            {'id': '1068482872539575', 'elementName': 'kentau_new_driv', 'status': 'APPROVED', 'templateType': 'TEXT',
             'category': 'MARKETING', 'data': 'Здравствуйте, {{1}}! Ждём вас, {{2}}.'},
            {'id': '852708677193057', 'elementName': 'with_image', 'status': 'APPROVED', 'templateType': 'IMAGE',
             'data': 'Бонус'},
            {'id': '999', 'elementName': 'draft', 'status': 'PENDING', 'templateType': 'TEXT', 'data': 'Черновик'},
        ])
        listing = send.list_templates(client, CHANNEL)
        titles = [item['title'] for item in listing['items']]
        self.assertNotIn('tez_otp_ru', titles, 'коды подтверждения шлёт приложение, не оператор')
        text = next(item for item in listing['items'] if item['title'] == 'kentau_new_driv')
        self.assertEqual((text['source'], text['kind'], text['supported'], text['variables']),
                         ('chatapp', 'waba', True, ['bodyVar1', 'bodyVar2']))
        self.assertEqual(text['templateCode'], '@template: ca:1068482872539575 {[[bodyVar1]];[[bodyVar2]]}')
        image = next(item for item in listing['items'] if item['title'] == 'with_image')
        self.assertFalse(image['supported'])
        self.assertIsNone(image['templateCode'])
        draft = next(item for item in listing['items'] if item['title'] == 'draft')
        self.assertEqual(draft['unsupportedReason'], 'Шаблон ещё не одобрен WhatsApp.')
        # Кэш: второй список не спрашивает ChatApp.
        before = len(client.calls)
        send.list_templates(client, CHANNEL)
        self.assertEqual(len(client.calls), before)
        filled = '@template: ca:1068482872539575 {[[Аскар]];[[Кентау]]}'
        self.assertIsNone(send.validate_template(client, CHANNEL, filled))
        self.assertEqual(send.template_preview(client, CHANNEL, filled), 'Здравствуйте, Аскар! Ждём вас, Кентау.')
        self.assertEqual(send.template_body(filled, 'r'), {'template': {'id': '1068482872539575',
                                                                      'params': ['Аскар', 'Кентау']},
                                                         'tracking': 'icore:r'})
        self.assertIn('переменные', send.validate_template(client, CHANNEL, '@template: ca:1068482872539575 {[[Аскар]]}'))
        self.assertIn('недоступен', send.validate_template(client, CHANNEL, '@template: ca:777 {}'))
        self.assertIsNone(send.validate_template(client, CHANNEL, 'обычный текст'))


class FakeDb:
    def __init__(self):
        self.stored, self.statuses, self.refreshed = [], [], []

    def store_wazzup_messages(self, items, account='op', received_at=None):
        self.stored.append((account, items))
        return len(items)

    def update_wazzup_statuses(self, statuses, account='op'):
        self.statuses.append((account, statuses))
        return len(statuses)

    @contextmanager
    def _get_cursor(self):
        yield FakeCursor()

    def _refresh_wazzup_chat_tx(self, cursor, channel_id, chat_id, account='op'):
        self.refreshed.append((account, channel_id, chat_id))


class FakeCursor:
    def __init__(self, rows=None):
        self.rows, self.sql = rows or [], []

    def execute(self, sql, params=None):
        self.sql.append((' '.join(sql.split()), params))

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    @property
    def rowcount(self):
        return 0


class FakeSource:
    own_app_id = OWN_APP

    def __init__(self, licenses=((LICENSE, MESSENGER),)):
        self._licenses = list(licenses)

    def cached_licenses(self):
        return self._licenses

    def licenses(self):
        return self._licenses


class WebhookTests(unittest.TestCase):
    def setUp(self):
        sync.names._items, sync.names._at = {}, 10 ** 9   # справочник имён — «свежий» и пустой
        sync.names.clock = lambda: 10 ** 9

    def tearDown(self):
        sync.names.clock = __import__('time').monotonic
        sync.names._at = None

    def event(self, kind, data, license_id=LICENSE, messenger=MESSENGER):
        return {'data': data, 'meta': {'type': kind, 'licenseId': license_id, 'messengerType': messenger}}

    def test_message_event_goes_to_the_tez_account(self):
        db = FakeDb()
        raw = message(chat={'id': PHONE, 'phone': PHONE, 'name': 'Водитель'})
        result = sync.handle_event(db, self.event('message', [raw]), FakeSource())
        self.assertEqual(result, {'messages': 1, 'settled': 0})
        account, items = db.stored[0]
        self.assertEqual(account, 'tez')
        self.assertEqual((items[0]['channelId'], items[0]['chatId']), (CHANNEL, PHONE))

    def test_status_and_deletion_events(self):
        db = FakeDb()
        sync.handle_event(db, self.event('messageStatus', [{'id': 'wamid.OUT', 'type': 'delivered', 'time': 1}]),
                          FakeSource())
        self.assertEqual(db.statuses, [('tez', [{'messageId': 'wamid.OUT', 'status': 'delivered',
                                                  'timestamp': '1970-01-01T00:00:01+00:00'}])])
        self.assertEqual(sync.handle_event(db, self.event('chatRename', []), FakeSource()), {'ignored': 'chatRename'})

    def test_foreign_lines_and_other_messengers_are_not_our_archive(self):
        db = FakeDb()
        self.assertEqual(sync.handle_event(db, self.event('message', [message()], license_id=70000), FakeSource()),
                         {'ignored': 'foreign_license'})
        self.assertEqual(sync.handle_event(db, self.event('message', [message()], messenger='telegram'),
                                           FakeSource(((LICENSE, 'telegram'),))), {'ignored': 'messenger'})
        self.assertEqual(sync.handle_event(db, {'meta': {'type': 'message'}}, FakeSource()), {'ignored': 'no_license'})
        self.assertEqual(db.stored, [])


class WebhookSecretTests(unittest.TestCase):
    """Секрет пути вебхука: под с устаревшим кэшем после смены секрета не отвечает ChatApp 404 целую минуту."""

    def test_a_missed_secret_is_reread_but_not_more_often_than_every_five_seconds(self):
        from tez_chats import routes, store

        now = [100.0]
        current = {'value': 'old-secret'}
        reads = []

        class Db:
            @contextmanager
            def _get_cursor(self):
                yield object()

        def read(_cursor, create=False):
            reads.append(current['value'])
            return current['value']

        cache = routes._SecretCache(clock=lambda: now[0])
        with patch.object(store, 'webhook_secret', read):
            self.assertTrue(cache.matches(Db(), 'old-secret'))
            current['value'] = 'new-secret'          # секрет сменили на другом поде
            self.assertFalse(cache.matches(Db(), 'new-secret'), 'кэш свежий — базу не дёргаем')
            self.assertEqual(len(reads), 1)
            now[0] += routes.SECRET_REFRESH_ON_MISS_SECONDS
            self.assertTrue(cache.matches(Db(), 'new-secret'), 'не совпал и кэш старше 5 с — перечитали')
            self.assertFalse(cache.matches(Db(), 'old-secret'), 'прежний секрет больше не действует')
            self.assertFalse(cache.matches(Db(), ''))
        self.assertEqual(reads, ['old-secret', 'new-secret'])


class WebhookSecretRaceTests(unittest.TestCase):
    def test_a_neighbour_refresh_during_the_check_is_not_a_miss(self):
        """Два пробных POST ChatApp в одну миллисекунду: первый перечитал секрет, второй сверялся ещё со
        старым и увидел «свежий» кэш — он должен сверить и новое значение, а не ответить 404."""
        from tez_chats import routes

        cache = routes._SecretCache(clock=lambda: 100.0)
        cache.value, cache.at = 'new-secret', 100.0       # соседний запрос только что перечитал

        def stale_get(_db):
            return 'old-secret'                           # а этот успел взять прежнее значение

        cache.get = stale_get
        self.assertTrue(cache.matches(object(), 'new-secret'))
        self.assertFalse(cache.matches(object(), 'other'))


class AttributionTests(unittest.TestCase):
    def test_icore_reply_becomes_the_operators_manual_reply(self):
        class Cursor(FakeCursor):
            def execute(self, sql, params=None):
                super().execute(sql, params)
                text = ' '.join(sql.split())
                if 'FROM wazzup_pilot_outbox' in text:
                    self.rows = [('wamid.ICORE', 702, 'Оператор Тез')]
                elif 'FROM chatapp_operator_map' in text:
                    self.rows = [(98823,)]
                else:
                    self.rows = []

        rows = [{'message_id': 'wamid.ICORE', 'side': 'out', 'app_id': OWN_APP, 'app_sender': 'employee',
                 'employee_id': 84210},
                {'message_id': 'wamid.DIAL', 'side': 'out', 'app_id': OWN_APP, 'app_sender': 'employee',
                 'employee_id': 84210},
                {'message_id': 'wamid.IN', 'side': 'in', 'app_id': None, 'employee_id': None}]
        cursor = Cursor()
        self.assertEqual(attribution.attribute_icore_sends(cursor, rows, OWN_APP), 1)
        self.assertEqual((rows[0]['employee_id'], rows[0]['app_id'], rows[0]['app_sender']),
                         (98823, 'webchat', 'employee'))
        # Шаблон автообзвона (его в журнале отправок чатов нет) остаётся отправкой приложения.
        self.assertEqual((rows[1]['employee_id'], rows[1]['app_id']), (84210, OWN_APP))
        outbox_sql = next(params for sql, params in cursor.sql if 'FROM wazzup_pilot_outbox' in sql)
        self.assertEqual(outbox_sql[0], 'tez')

    def test_operator_without_a_chatapp_account_gets_a_twin(self):
        class Cursor(FakeCursor):
            def execute(self, sql, params=None):
                super().execute(sql, params)
                text = ' '.join(sql.split())
                self.rows = [('wamid.X', 703, 'Новый оператор')] if 'FROM wazzup_pilot_outbox' in text else []

        rows = [{'message_id': 'wamid.X', 'side': 'out', 'app_id': OWN_APP, 'employee_id': 84210}]
        cursor = Cursor()
        attribution.attribute_icore_sends(cursor, rows, OWN_APP)
        self.assertEqual(rows[0]['employee_id'], -703)
        insert = next(params for sql, params in cursor.sql if sql.startswith('INSERT INTO chatapp_operator_map'))
        self.assertEqual(insert, (-703, 'Новый оператор', 'iCORE', 703))
        self.assertEqual(attribution.attribute_icore_sends(FakeCursor(), rows, None), 0)


class AccessTests(unittest.TestCase):
    def test_tez_operator_rule(self):
        self.assertTrue(access.is_tez_operator('operator', 'tez', 'working'))
        self.assertFalse(access.is_tez_operator('trainee', 'tez'))
        self.assertFalse(access.is_tez_operator('operator', 'op'))
        self.assertFalse(access.is_tez_operator('operator', 'tez', 'fired'))
        self.assertIn(access.MODE_TEZ, access.GATED_MODES)
        self.assertIn(access.MODE_TEZ, access.CREDITED_MODES)
        self.assertEqual(access.MODE_ACCOUNTS[access.MODE_TEZ], 'tez')

    def test_operator_state_needs_the_portal_qr_of_this_session(self):
        class Cursor(FakeCursor):
            def __init__(self, row):
                super().__init__([row])

        session = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
        cursor = Cursor(('operator', 'working', 'tez', True))
        self.assertEqual(access.load_tez_operator_state(cursor, 702, session, 560), {'operator': True, 'unlocked': True})
        self.assertIn('sensitive_data_unlocked', cursor.sql[0][0])
        self.assertEqual(cursor.sql[0][1]['tez_department_id'], 560)
        self.assertEqual(access.load_tez_operator_state(Cursor(('operator', 'working', 'tez', True)), 702, None, 560),
                         {'operator': True, 'unlocked': False}, 'без сессии — замок')
        self.assertEqual(access.load_tez_operator_state(Cursor(('sv', 'working', 'tez', True)), 702, session, 560),
                         {'operator': False, 'unlocked': False})


class ClientChatappTests(unittest.TestCase):
    def test_post_message_sends_once_and_renews_only_a_dead_token(self):
        from tez.chatapp_client import ChatAppClient

        class Response:
            def __init__(self, status, body):
                self.status_code, self._body = status, body

            def json(self):
                return self._body

        class Session:
            def __init__(self, answers):
                self.answers, self.posts = list(answers), []

            def post(self, url, json=None, headers=None, timeout=None):
                self.posts.append((url, json, headers))
                return self.answers.pop(0)

        session = Session([Response(401, {'success': False, 'error': {'code': 'ApiInvalidTokenError'}}),
                           Response(200, {'success': True, 'data': {'id': 'wamid.NEW'}})])
        client = ChatAppClient('e', 'p', 'a', session=session)
        tokens = iter(['old', 'new'])
        with patch.object(ChatAppClient, 'access_token', lambda self, force_new=False: next(tokens)):
            status, body = client.post_message(LICENSE, MESSENGER, '+7 705 555 01 01', 'text', json_body={'text': 'x'})
        self.assertEqual((status, body['data']['id']), (200, 'wamid.NEW'))
        self.assertEqual(len(session.posts), 2)
        self.assertTrue(session.posts[0][0].endswith(f'/v1/licenses/{LICENSE}/messengers/{MESSENGER}/chats/{PHONE}/messages/text'))
        self.assertEqual([post[2]['Authorization'] for post in session.posts], ['old', 'new'])
        with self.assertRaises(ValueError):
            client.post_message(LICENSE, MESSENGER, PHONE, 'sticker')

    def test_shared_token_client_reads_the_pair_from_the_base_every_time(self):
        """Клиент «Чатов Тез» живёт весь процесс: пару токенов он берёт из базы перед каждым запросом, а
        протухший токен сначала сверяет с базой — сосед мог её уже обновить (квота tokens.make 100 в сутки)."""
        import time as time_module

        from tez_chats import sync

        later = int(time_module.time()) + 3600

        def pair(name):
            return {'accessToken': name, 'accessTokenEndTime': later, 'refreshToken': 'r-' + name,
                    'refreshTokenEndTime': later + 86400}

        class Store:
            def __init__(self):
                self.pair, self.loads, self.saved, self.broken = pair('A'), 0, [], False

            def load(self):
                self.loads += 1
                if self.broken:
                    raise RuntimeError('база мигнула')
                return dict(self.pair)

            def save(self, data):
                self.saved.append(data)
                self.pair = dict(data)

        class Response:
            status_code, text = 200, ''

            def __init__(self, body):
                self._body = body

            def json(self):
                return self._body

        class Session:
            def __init__(self):
                self.posts = []

            def post(self, url, json=None, headers=None, timeout=None):
                self.posts.append(url)
                return Response({'success': True, 'data': pair('C')})

        store, session = Store(), Session()
        client = sync.shared_token_client({'email': 'e', 'password': 'p', 'app_id': 'a'}, store)
        client.session = session
        self.assertEqual(client.access_token(), 'A')
        store.pair = pair('B')    # сосед обновил пару
        self.assertEqual(client.access_token(), 'B', 'пара — из базы, не из памяти')
        # Токен B отвергнут, а в базе уже D от соседа — берём её, ни обновления, ни новой выдачи.
        store.pair = pair('D')
        self.assertEqual(client.access_token(force_new=True), 'D')
        self.assertEqual(session.posts, [])
        # В базе тот же отвергнутый токен — тогда обновление по refreshToken из базы.
        self.assertEqual(client.access_token(force_new=True), 'C')
        self.assertEqual(len(session.posts), 1)
        self.assertTrue(session.posts[0].endswith('/v1/tokens/refresh'))
        self.assertEqual(store.saved[-1]['accessToken'], 'C')
        # База мигнула — работаем на паре, прочитанной прошлым запросом.
        store.broken = True
        self.assertEqual(client.access_token(), 'C')

    def test_source_gives_each_thread_its_own_client(self):
        import threading

        from tez_chats import sync

        class Db:
            pass

        env = {'CHATAPP_EMAIL': 'e', 'CHATAPP_PASSWORD': 'p', 'CHATAPP_APP_ID': 'a'}
        src = sync.Source(Db(), environ=env)
        mine = src.client
        self.assertIs(src.client, mine)
        other = []
        thread = threading.Thread(target=lambda: other.append(src.client))
        thread.start()
        thread.join()
        self.assertIsNot(other[0], mine)
        fixed = object()
        self.assertIs(sync.Source(Db(), environ=env, client=fixed).client, fixed)


if __name__ == '__main__':
    unittest.main()
