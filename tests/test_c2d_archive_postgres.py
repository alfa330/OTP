# -*- coding: utf-8 -*-
"""Архив Chat2Desk (c2d_archive/store.py) на настоящем Postgres: схема, склейка чата
через полночь двумя частями, сверка суток, поиск по тексту, телефону и № обращения,
листание, чат с подписанными файлами и сводка. Данные выдуманы.

C2D_ARCHIVE_TEST_PORT — порт локального кластера (пароль — PGPASSWORD):

    C2D_ARCHIVE_TEST_PORT=55433 PGPASSWORD=… python -m pytest tests/test_c2d_archive_postgres.py
"""

import os
import sys
import uuid
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from c2d_archive import schema, store  # noqa: E402

PORT = os.environ.get('C2D_ARCHIVE_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (C2D_ARCHIVE_TEST_PORT)')


class _Db:
    def __init__(self, name):
        self.name = name

    @contextmanager
    def _get_cursor(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('PGUSER', 'postgres'),
                                dbname=os.environ.get('PGDATABASE', 'postgres'), connect_timeout=3)
        try:
            with conn.cursor() as cur:
                cur.execute(f'SET search_path TO {self.name}')
                yield cur
            conn.commit()
        finally:
            conn.close()


@pytest.fixture()
def db():
    name = 'c2d_archive_' + uuid.uuid4().hex[:10]
    admin = _Db('public')
    with admin._get_cursor() as cur:
        cur.execute('CREATE SCHEMA ' + name)
    handle = _Db(name)
    with handle._get_cursor() as cur:
        schema.apply(cur)
        schema.apply(cur)                        # идемпотентно
    try:
        yield handle
    finally:
        with admin._get_cursor() as cur:
            cur.execute(f'DROP SCHEMA {name} CASCADE')


def msg(mid, created, kind='from_client', text='', **extra):
    base = {'id': mid, 'created': created, 'type': kind, 'text': text, 'request_id': 500,
            'dialog_id': 9, 'client_id': 77, 'channel_id': 3, 'operator_id': 41}
    base.update(extra)
    return base


def chat(key, messages, **fields):
    return {'key': key, 'messages': messages, **fields}


SIGNER = SimpleNamespace(url=lambda path: f'https://signed/{path}')


def test_two_parts_glue_and_day_reconciles(db):
    with db._get_cursor() as cur:
        store.save_chats(cur, [chat('r:500', [
            msg(1, '2026-11-16T18:58:00 UTC', text='Права не проходят, госномер 123ABC02'),
            msg(2, '2026-11-16T18:59:00 UTC', 'to_client', 'Пришлите фото', _who='Оператор Тестов'),
        ], request_id=500, dialog_id=9, client_id=77, park='Jana Taxi', driver_name='Асхат Нурланов',
            phone='77011234567', start='2026-11-16T23:57:40',
            stats={'request_id': 500, 'reaction_time': 80, 'request_start': '2026-11-16 23:57:40',
                   'request_tags': 'регистрация, документы', 'client_country': 'Казахстан',
                   'client_comment': 'https://fleet.example/drivers/1', 'assigned_name': 'Асхат',
                   'client_custom_fields': '{"Город": "Алматы", "Пусто": ""}', 'channel_phone': '77000000003'})])
        store.save_day(cur, {'day': '2026-11-16', 'vendor_total': 2, 'saved': 2, 'ok': True}, 448)
    with db._get_cursor() as cur:
        written, files = store.save_chats(cur, [chat('r:500', [
            msg(2, '2026-11-16T18:59:00 UTC', 'to_client', 'Пришлите фото', _who='Оператор Тестов'),
            msg(3, '2026-11-16T19:02:00 UTC', text='', _files=[{'path': '2026-11-17/3.jpg', 'label': 'фото'}]),
            msg(4, '2026-11-16T19:03:00 UTC', 'system', 'Чат закрыт'),
        ], request_id=500, dialog_id=9, operator_name='Оператор Тестов', reaction_sec=80)])
        store.save_day(cur, {'day': '2026-11-17', 'vendor_total': 2, 'saved': 2, 'ok': True}, 448)
        assert (written, files) == (1, 1)
    with db._get_cursor() as cur:
        page = store.list_dialogs(cur)
        assert page['total'] == 1 and page['next_cursor'] is None
        item = page['items'][0]
        assert item['id'] == 9 and item['at'] == '2026-11-17T00:03:00'
        assert (item['driver_name'], item['operator_name'], item['requests'], item['files_count']) == (
            'Асхат Нурланов', 'Оператор Тестов', 1, 1)
        assert item['last_text'] == 'Фото'                     # последняя реплика водителя — фото
        opened = store.get_dialog(cur, 9, SIGNER)
        assert [m['id'] for m in opened['messages']] == [1, 2, 3, 4]
        assert [m['direction'] for m in opened['messages']] == ['in', 'out', 'in', 'system']
        assert opened['messages'][2]['files'][0]['url'] == 'https://signed/2026-11-17/3.jpg'
        request = opened['requests'][0]
        assert (request['request_id'], request['started_at'], request['ended_at'], request['tags']) == (
            500, '2026-11-16T23:57:40', '2026-11-17T00:03:00', ['регистрация', 'документы'])
        assert opened['card'] == {'assigned_name': 'Асхат', 'country': 'Казахстан', 'region': None,
                                  'comment': 'https://fleet.example/drivers/1', 'tags': [],
                                  'fields': [['Город', 'Алматы']], 'channel_phone': '77000000003'}
        summary = store.summary(cur)
        assert (summary['from'], summary['to'], summary['days'], summary['days_ok']) == (
            '2026-11-16', '2026-11-17', 2, 2)
        assert (summary['dialogs'], summary['chats'], summary['messages'], summary['files']) == (1, 1, 4, 1)
        assert summary['parks'] == [{'park': 'Jana Taxi', 'value': 'Jana Taxi', 'dialogs': 1}]
        assert [(row['day'], row['ok']) for row in summary['day_rows']] == [('2026-11-16', True), ('2026-11-17', True)]
        assert store.get_dialog(cur, 999999, SIGNER) is None


def test_dialog_keeps_every_request_and_search_points_at_the_hit(db):
    """Диалог Chat2Desk — вся история водителя в канале: обращения по порядку, служебные
    отметки без обращения — на своих местах; поиск ведёт к найденному обращению."""
    with db._get_cursor() as cur:
        store.save_chats(cur, [
            chat('r:1', [msg(1, '2026-09-02T04:00:00 UTC', text='Нужна справка о доходах', request_id=1),
                         msg(2, '2026-09-02T04:01:00 UTC', 'to_client', 'Готово', request_id=1, _who='Айгерим')],
                 request_id=1, dialog_id=50, park='Jana Taxi', driver_name='Ерлан', phone='77001112233'),
            chat('r:2', [msg(3, '2026-10-05T04:00:00 UTC', text='Где мой вывод?', request_id=2)],
                 request_id=2, dialog_id=50, park='Jana Taxi', driver_name='Ерлан', phone='77001112233'),
            chat('d:50:77:2026-09', [msg(4, '2026-09-20T03:00:00 UTC', 'system', 'Новый оператор чата',
                                        request_id=None, dialog_id=50)], dialog_id=50),
            # Диалог из одних служебных отметок в списке не нужен.
            chat('d:60:78:2026-10', [msg(5, '2026-10-02T03:00:00 UTC', 'system', 'Новый оператор чата',
                                        request_id=None, dialog_id=60, client_id=78)], dialog_id=60),
        ])
    with db._get_cursor() as cur:
        page = store.list_dialogs(cur)
        assert [(item['id'], item['requests'], item['last_text']) for item in page['items']] == [(50, 2, 'Где мой вывод?')]
        found = store.list_dialogs(cur, query='справка')
        assert found['total'] == 1
        hit = found['items'][0]
        assert hit['last_text'] == 'Готово' and hit['at'] == '2026-09-02T09:01:00'
        opened = store.get_dialog(cur, 50, SIGNER)
        assert [r['request_id'] for r in opened['requests']] == [1, 2]
        assert hit['hit_chat_id'] == opened['requests'][0]['chat_id']
        assert [m['id'] for m in opened['messages']] == [1, 2, 4, 3]       # отметка — между обращениями
        assert store.get_dialog(cur, 60, SIGNER) is None


def test_search_filters_and_pages(db):
    with db._get_cursor() as cur:
        store.save_chats(cur, [
            chat('r:1', [msg(11, '2026-09-02T04:00:00 UTC', text='Нужна справка о доходах', request_id=1,
                             dialog_id=1)], request_id=1, dialog_id=1, park='Jana Taxi', driver_name='Ерлан',
                 phone='77001112233'),
            chat('r:2', [msg(21, '2026-10-05T04:00:00 UTC', text='Где мой ВЫВОД денег?', request_id=2,
                             dialog_id=2)], request_id=2, dialog_id=2, park='Salam taxi', driver_name='Марат',
                 phone='77005556677'),
            chat('r:3', [msg(31, '2026-11-20T04:00:00 UTC', text='Спасибо', request_id=3, dialog_id=3)],
                 request_id=12345678, dialog_id=3, park='Salam taxi', driver_name='Гульнара',
                 phone='905550001122'),
        ])
    with db._get_cursor() as cur:
        def names(**kwargs):
            return [item['driver_name'] for item in store.list_dialogs(cur, **kwargs)['items']]

        assert names() == ['Гульнара', 'Марат', 'Ерлан']
        assert names(query='вывод') == ['Марат']                 # регистр и префикс слова
        assert names(query='справ дох') == ['Ерлан']             # все слова — префиксами
        assert names(query='8 700 111 22 33') == ['Ерлан']       # номер с восьмёрки
        assert names(query='5556677') == ['Марат']               # хвост номера
        assert names(query='12345678') == ['Гульнара']           # № обращения
        assert names(query='гульн') == ['Гульнара']              # имя водителя
        assert names(park='Salam taxi') == ['Гульнара', 'Марат']
        assert names(day_from=date(2026, 10, 1), day_to=date(2026, 10, 31)) == ['Марат']
        first = store.list_dialogs(cur, limit=2)
        assert first['total'] == 3 and len(first['items']) == 2 and first['next_cursor']
        rest = store.list_dialogs(cur, limit=2, cursor_value=first['next_cursor'])
        assert [i['driver_name'] for i in rest['items']] == ['Ерлан'] and rest['total'] is None
        assert rest['next_cursor'] is None
        filtered = store.list_dialogs(cur, park='Salam taxi', limit=1)
        more = store.list_dialogs(cur, park='Salam taxi', limit=1, cursor_value=filtered['next_cursor'])
        assert [filtered['items'][0]['driver_name'], more['items'][0]['driver_name']] == ['Гульнара', 'Марат']


def test_meta_is_upserted(db):
    with db._get_cursor() as cur:
        store.save_meta(cur, {'operators': [{'id': 1}], 'channels': [{'id': 3}], 'junk': 'x'})
        store.save_meta(cur, {'operators': [{'id': 1}, {'id': 2}]})
        cur.execute('SELECT key, jsonb_array_length(value) FROM c2d_archive_meta ORDER BY key')
        assert cur.fetchall() == [('channels', 1), ('operators', 2)]


def test_search_ignores_punctuation_and_yo_in_any_locale(db):
    """Кавычки, № и тире не прилипают к словам (на проде база в локали C), «ё» = «е»."""
    with db._get_cursor() as cur:
        store.save_chats(cur, [
            chat('r:1', [msg(1, '2026-10-01T04:00:00 UTC', 'to_client', 'Подключите «Яндекс Про», заявка №48213',
                         request_id=1, dialog_id=1)], request_id=1, dialog_id=1, driver_name='Алёна'),
            chat('r:2', [msg(2, '2026-10-01T05:00:00 UTC', text='Я водитель—партнёр', request_id=2, dialog_id=2)],
                 request_id=2, dialog_id=2),
        ])
    with db._get_cursor() as cur:
        def found(query):
            return store.list_dialogs(cur, query=query)['total']

        assert found('яндекс') == 1 and found('48213') == 1 and found('№48213') == 1
        assert found('партнер') == 1 and found('партнёр') == 1
        assert found('алена') == 1 and found('Алёна') == 1
        assert found('!!') == 0 and found('😊') == 0            # искать нечего — не весь архив


def test_pages_with_equal_time_and_period_by_overlap(db):
    with db._get_cursor() as cur:
        same = [chat(f'r:{i}', [msg(i, '2026-10-05T04:00:00 UTC', text='Здравствуйте', request_id=i, dialog_id=i)],
                     request_id=i, dialog_id=i) for i in range(1, 4)]
        # Начат 31.08 по отчёту, переписка в архиве — с 01.09: входит в сентябрь.
        night = chat('r:9', [msg(9, '2026-08-31T19:05:00 UTC', text='Ночью', request_id=9, dialog_id=9)],
                     request_id=9, dialog_id=9, start='2026-08-31T23:58:00')
        store.save_chats(cur, same + [night])
    with db._get_cursor() as cur:
        for kwargs in ({}, {'day_from': date(2026, 10, 5), 'day_to': date(2026, 10, 5)}):
            ids, cursor_value = [], None
            while True:
                page = store.list_dialogs(cur, cursor_value=cursor_value, limit=1, **kwargs)
                ids += [item['id'] for item in page['items']]
                cursor_value = page['next_cursor']
                if not cursor_value:
                    break
            assert len(ids) == len(set(ids)) == (4 if not kwargs else 3)
        september = store.list_dialogs(cur, day_from=date(2026, 9, 1), day_to=date(2026, 9, 30))
        assert [item['id'] for item in september['items']] == [9]
        assert store.list_dialogs(cur, day_to=date(2026, 8, 30))['total'] == 0


def test_found_message_and_filter_counts(db):
    """Найденное видно: строка списка несёт найденное сообщение, у фильтров — числа диалогов
    по паркам (при том же поиске и периоде) и по месяцам (при том же поиске и парке)."""
    with db._get_cursor() as cur:
        for day in ('2026-09-01', '2026-10-15', '2026-11-30'):
            store.save_day(cur, {'day': day, 'vendor_total': 1, 'saved': 1, 'ok': True}, 448)
        store.save_chats(cur, [
            chat('r:1', [msg(1, '2026-09-10T04:00:00 UTC', text='Добрый день', request_id=1, dialog_id=1),
                         msg(2, '2026-09-10T04:01:00 UTC', text='Нужна справка о доходах за август', request_id=1,
                             dialog_id=1)],
                 request_id=1, dialog_id=1, park='Jana Taxi', driver_name='Ерлан'),
            chat('r:2', [msg(3, '2026-10-20T04:00:00 UTC', text='Справка готова?', request_id=2, dialog_id=2)],
                 request_id=2, dialog_id=2, park='Salam taxi', driver_name='Марат'),
            chat('r:3', [msg(4, '2026-10-21T04:00:00 UTC', text='Вывод денег', request_id=3, dialog_id=3)],
                 request_id=3, dialog_id=3, park='Salam taxi', driver_name='Гульнара'),
        ])
    with db._get_cursor() as cur:
        page = store.list_dialogs(cur, query='справка')
        assert [(i['id'], i['hit_message_id'], i['hit_text']) for i in page['items']] == [
            (2, 3, 'Справка готова?'), (1, 2, 'Нужна справка о доходах за август')]
        assert page['facets']['parks'] == [{'value': 'Jana Taxi', 'dialogs': 1}, {'value': 'Salam taxi', 'dialogs': 1}]
        assert page['facets']['months'] == [{'month': '2026-09', 'dialogs': 1}, {'month': '2026-10', 'dialogs': 1},
                                            {'month': '2026-11', 'dialogs': 0}]
        # Числа парков считаются без фильтра по парку, но с периодом; месяцев — без периода, но с парком.
        october = store.list_dialogs(cur, day_from=date(2026, 10, 1), day_to=date(2026, 10, 31), park='Salam taxi')
        assert october['facets']['parks'] == [{'value': 'Salam taxi', 'dialogs': 2}]
        assert [m['dialogs'] for m in october['facets']['months']] == [0, 2, 0]
        assert [i['hit_text'] for i in october['items']] == [None, None]          # без слов — без отрывка
        assert 'facets' not in store.list_dialogs(cur, limit=1, cursor_value=store.list_dialogs(cur, limit=1)['next_cursor'])
        by_name = store.list_dialogs(cur, query='гульнара')                    # нашлось по имени, не по тексту
        assert [(i['id'], i['hit_message_id'], i['hit_text']) for i in by_name['items']] == [(3, None, None)]
