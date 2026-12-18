# -*- coding: utf-8 -*-
"""Быстрые ответы ChatApp в окне шаблонов «Чатов Тез» (18.12.2026): разметка WhatsApp, обновление копии
по updatedAt, порядок и разделы окна, сборка списка ручкой шаблонов. Без сети и боевой базы: ChatApp —
подделка, ручка — на SQLite из tests/test_wazzup_templates.py."""
import sqlite3
import unittest
from unittest.mock import patch

from flask import Blueprint, Flask, jsonify

from tests.test_wazzup_templates import LocalDatabase
from tez_chats import quick_responses
from wazzup import templates

TECH_CHANNEL = 'ca-72861-caWhatsApp'


class WhatsAppTextTests(unittest.TestCase):
    def test_bold_of_the_chatapp_editor_becomes_whatsapp_bold(self):
        self.assertEqual(quick_responses.whatsapp_text('Өтуіңізді **Tez Driver қосымшасы** арқылы. ** **'),
                         'Өтуіңізді *Tez Driver қосымшасы* арқылы.')
        self.assertEqual(quick_responses.whatsapp_text('*уже WhatsApp* и _курсив_'), '*уже WhatsApp* и _курсив_')

    def test_links_become_label_and_address(self):
        convert = quick_responses.whatsapp_text
        self.assertEqual(convert('[Ссылка на скачивание приложения](https://onelink.to/x1)⬅️'),
                         'Ссылка на скачивание приложения: https://onelink.to/x1 ⬅️')
        self.assertEqual(convert('🔗[Видеоинструкция](https://youtube.com/watch?v=a1)'),
                         '🔗Видеоинструкция: https://youtube.com/watch?v=a1')
        self.assertEqual(convert('[Ссылка на 2Гис ](https://go.2gis.com/a1)'), 'Ссылка на 2Гис: https://go.2gis.com/a1')
        self.assertEqual(convert('[Адрес:](https://go.2gis.com/a1).'), 'Адрес: https://go.2gis.com/a1.')
        self.assertEqual(convert('[https://meet.jit.si/a](https://meet.jit.si/a)'), 'https://meet.jit.si/a')
        self.assertEqual(convert('[](https://meet.jit.si/a)'), 'https://meet.jit.si/a')

    def test_line_breaks_and_edges(self):
        self.assertEqual(quick_responses.whatsapp_text('  Каз\r\nРус\rКонец  \n'), 'Каз\nРус\nКонец')
        self.assertEqual(quick_responses.whatsapp_text(None), '')


class FakeQuickClient:
    """Разделы и ответы ChatApp; failing — id разделов/ответов, на которых запрос падает."""

    def __init__(self, lists, items, texts, failing=()):
        self.lists, self.items, self.texts, self.failing = lists, items, texts, set(failing)
        self.calls = []

    def list_quick_response_lists(self):
        self.calls.append(('lists',))
        if 'lists' in self.failing:
            raise RuntimeError('нет связи')
        return self.lists

    def list_quick_responses(self, list_id):
        self.calls.append(('items', list_id))
        if ('list', list_id) in self.failing:
            raise RuntimeError('раздел')
        return self.items.get(list_id, [])

    def get_quick_response(self, list_id, response_id):
        self.calls.append(('item', list_id, response_id))
        if ('item', response_id) in self.failing:
            raise RuntimeError('ответ')
        return {'id': response_id, 'text': self.texts[response_id]}


def quick_client(**kwargs):
    return FakeQuickClient(
        lists=[{'id': 13770, 'name': 'Регистрация', 'sort': None}, {'id': 13772, 'name': 'Пополнение баланса'}],
        items={13770: [{'id': 101555, 'name': 'Рег через Tez Driver', 'updatedAt': 100, 'sort': 1, 'parentId': None},
                       {'id': 101556, 'name': 'Рег через чат', 'updatedAt': 100, 'sort': 2, 'parentId': None}],
               13772: [{'id': 101557, 'name': 'Способы пополнения', 'updatedAt': 200, 'sort': 1, 'parentId': None}]},
        texts={101555: 'Скачайте **Tez Driver**', 101556: 'Пришлите документы', 101557: 'Kaspi или карта'},
        **kwargs)


class FetchTests(unittest.TestCase):
    def fetch(self, client, known=None):
        return quick_responses.fetch(client, known or {}, sleep=lambda _s: None)

    def test_first_read_takes_every_text(self):
        client = quick_client()
        rows, complete = self.fetch(client)
        self.assertTrue(complete)
        self.assertEqual([(r['response_id'], r['list_name'], r['name'], r['body']) for r in rows], [
            (101555, 'Регистрация', 'Рег через Tez Driver', 'Скачайте **Tez Driver**'),
            (101556, 'Регистрация', 'Рег через чат', 'Пришлите документы'),
            (101557, 'Пополнение баланса', 'Способы пополнения', 'Kaspi или карта')])
        self.assertEqual(sum(call[0] == 'item' for call in client.calls), 3)

    def test_unchanged_answers_are_not_read_again(self):
        client = quick_client()
        known = {101555: (100, 'старый текст'), 101556: (99, 'старый текст'), 101557: (200, 'Kaspi или карта')}
        rows, complete = self.fetch(client, known)
        self.assertTrue(complete)
        self.assertEqual([call for call in client.calls if call[0] == 'item'], [('item', 13770, 101556)])
        self.assertEqual({r['response_id']: r['body'] for r in rows}[101555], 'старый текст')
        self.assertEqual({r['response_id']: r['body'] for r in rows}[101556], 'Пришлите документы')

    def test_a_failed_section_or_answer_keeps_the_copy_and_is_not_complete(self):
        client = quick_client(failing=[('list', 13772), ('item', 101555), ('item', 101556)])
        rows, complete = self.fetch(client, {101556: (90, 'старый текст')})
        self.assertFalse(complete)
        # 101555 — новый и не прочитан: его нет; 101556 — старый текст со старой отметкой (перечитается).
        self.assertEqual([(r['response_id'], r['body'], r['updated_at']) for r in rows],
                         [(101556, 'старый текст', 90)])

    def test_no_section_list_is_an_error_for_the_caller(self):
        with self.assertRaises(RuntimeError):
            self.fetch(quick_client(failing=['lists']))


class ItemsCursor:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, params=None):
        self.sql = sql

    def fetchall(self):
        return self.rows


class ItemsTests(unittest.TestCase):
    def test_sections_in_chatapp_order_folders_in_the_section_name(self):
        rows = [
            # response_id, list_id, list_name, list_sort, parent_id, name, body, sort
            (5, 20, 'Пополнение баланса', None, None, 'Способы', 'Kaspi', 1),
            (4, 10, 'Регистрация', None, 3, 'Через чат', '**Пришлите** документы', 2),
            (3, 10, 'Регистрация', None, None, 'Папка', '', 1),
            (2, 10, 'Регистрация', None, None, 'Через приложение', 'Скачайте', 1),
            (1, 30, 'Сначала', 1, None, '', 'x' * (quick_responses.MAX_TEXT + 1), None),
            (7, 40, 'Петля', None, 8, 'А', 'текст', 1),
            (8, 40, 'Петля', None, 7, 'Б', '', 2),
        ]
        items = quick_responses.items(ItemsCursor(rows))
        self.assertEqual([(i['id'], i['group'], i['title']) for i in items], [
            ('qr-1', 'Сначала', 'Без названия'),
            ('qr-2', 'Регистрация', 'Через приложение'),
            ('qr-4', 'Регистрация / Папка', 'Через чат'),
            ('qr-5', 'Пополнение баланса', 'Способы'),
            ('qr-7', 'Петля / Б', 'А'),
        ])
        by_id = {item['id']: item for item in items}
        self.assertEqual(by_id['qr-4']['text'], '*Пришлите* документы')
        self.assertEqual((by_id['qr-4']['source'], by_id['qr-4']['kind'], by_id['qr-4']['supported']),
                         ('chatapp', 'text', True))
        self.assertFalse(by_id['qr-1']['supported'])
        self.assertIn('4096', by_id['qr-1']['unsupportedReason'])


class TezTemplateRouteTests(unittest.TestCase):
    """Окно шаблонов «Чатов Тез»: iCORE, быстрые ответы ChatApp, шаблоны WhatsApp — разделами."""

    def setUp(self):
        self.db = LocalDatabase()
        self.addCleanup(self.db.conn.close)
        self.db.conn.execute('''CREATE TABLE tez_quick_responses (
            response_id INTEGER PRIMARY KEY, list_id INTEGER NOT NULL, list_name TEXT NOT NULL DEFAULT '',
            list_sort INTEGER, parent_id INTEGER, name TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
            sort INTEGER, updated_at INTEGER NOT NULL DEFAULT 0, changed_at TEXT)''')
        self.db.conn.executemany(
            'INSERT INTO tez_quick_responses (response_id, list_id, list_name, name, body, sort) VALUES (?,?,?,?,?,?)',
            [(101556, 13770, 'Регистрация', 'Рег через чат', 'Пришлите [документы](https://example.test/d)', 2),
             (101555, 13770, 'Регистрация', 'Рег через Tez Driver', 'Скачайте **Tez Driver**', 1)])
        self.db.conn.execute("INSERT INTO wazzup_quick_templates(id,account,title,body) VALUES "
                             "('11111111-1111-1111-1111-111111111111','tez','Свой ответ','Свой текст'),"
                             "('22222222-2222-2222-2222-222222222222','op','Чужой','Чужой текст')")
        self.db.conn.commit()
        app = Flask(__name__)
        bp = Blueprint('tez-templates-test', __name__, url_prefix='/pilot')
        templates.register_template_routes(bp, lambda: ([42, None, None, 'operator'], None), lambda f: f,
                                           lambda: ('', 204), self.db)
        app.register_blueprint(bp)
        self.client = app.test_client()
        vendor = patch.object(templates, 'list_templates', return_value=dict(items=[], stale=False, sourceWarnings=[]))
        vendor.start()
        self.addCleanup(vendor.stop)

    def test_without_a_line_icore_then_chatapp_sections(self):
        listing = self.client.get('/pilot/templates?account=tez').json
        self.assertEqual([(i['group'], i['title']) for i in listing['items']], [
            ('Шаблоны iCORE', 'Свой ответ'),
            ('Регистрация', 'Рег через Tez Driver'),
            ('Регистрация', 'Рег через чат')])
        texts = {item['title']: item['text'] for item in listing['items']}
        self.assertEqual(texts['Рег через Tez Driver'], 'Скачайте *Tez Driver*')
        self.assertEqual(texts['Рег через чат'], 'Пришлите документы: https://example.test/d')
        self.assertEqual(listing['sourceWarnings'], [])

    def test_whatsapp_templates_of_the_line_come_last_under_their_own_section(self):
        waba = {'id': '1653428462705206', 'source': 'chatapp', 'kind': 'waba', 'title': 'privetsvie', 'text': 'Сәлем',
                'templateCode': '@template: ca:1653428462705206 {}', 'variables': [], 'supported': True,
                'unsupportedReason': None, 'buttons': [], 'channels': [TECH_CHANNEL]}

        class Source:
            client = object()

        with patch('tez_chats.sync.is_configured', return_value=True), \
                patch('tez_chats.sync.source', return_value=Source()), \
                patch('tez_chats.send.list_templates', return_value=dict(items=[waba], stale=False, sourceWarnings=[])):
            listing = self.client.get('/pilot/templates?account=tez&channelId=' + TECH_CHANNEL).json
        self.assertEqual([i['group'] for i in listing['items']],
                         ['Шаблоны iCORE', 'Регистрация', 'Регистрация', 'Шаблоны WhatsApp'])
        self.assertEqual(listing['items'][-1]['templateCode'], waba['templateCode'])

    def test_a_broken_copy_leaves_the_other_templates_and_says_so(self):
        self.db.conn.execute('DROP TABLE tez_quick_responses')
        with self.assertLogs('wazzup.templates', level='WARNING'):
            listing = self.client.get('/pilot/templates?account=tez').json
        self.assertEqual([i['title'] for i in listing['items']], ['Свой ответ'])
        self.assertEqual(listing['sourceWarnings'], ['Быстрые ответы ChatApp не загрузились. Откройте список ещё раз.'])

    def test_verificators_keep_their_list_without_sections(self):
        listing = self.client.get('/pilot/templates').json
        self.assertEqual([i['title'] for i in listing['items']], ['Чужой'])
        self.assertNotIn('group', listing['items'][0])

    def test_new_and_edited_icore_template_of_tez_is_in_its_section(self):
        created = self.client.post('/pilot/templates', json=dict(account='tez', title='Новый', text='Текст')).json['item']
        self.assertEqual(created['group'], 'Шаблоны iCORE')
        edited = self.client.patch('/pilot/templates/' + created['id'] + '?account=tez',
                                   json=dict(account='tez', title='Новее', text='Текст')).json['item']
        self.assertEqual(edited['group'], 'Шаблоны iCORE')
        op = self.client.post('/pilot/templates', json=dict(title='Свой', text='Текст')).json['item']
        self.assertNotIn('group', op)


if __name__ == '__main__':
    unittest.main()
