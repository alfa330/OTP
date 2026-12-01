"""Архив Chat2Desk в Excel, книга на месяц (scripts/chat2desk_archive.py, SZOV-16)."""

import importlib.util
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from io import BytesIO
from unittest import mock
from zipfile import ZipFile

from openpyxl import load_workbook

_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     'scripts', 'chat2desk_archive.py')
_spec = importlib.util.spec_from_file_location('chat2desk_archive', _PATH)
archive = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(archive)

DAY = date(2026, 11, 17)
STORAGE = 'https://storage-02.chat2desk.kz/'


def _utc(almaty):
    """Время Алматы -> строка вендора в UTC."""
    return (almaty - timedelta(hours=5)).strftime('%Y-%m-%dT%H:%M:%S UTC')


def _stream(count, first_id=1000, start=datetime(2026, 11, 16, 23, 0), step_minutes=1):
    return [{'id': first_id + i, 'created': _utc(start + timedelta(minutes=step_minutes * i)),
             'type': 'from_client', 'request_id': 7, 'client_id': 5, 'channel_id': 3, 'text': str(i)}
            for i in range(count)]


class FakeApi:
    """Вендор в миниатюре: даты дают первую страницу и total, start_id листает вперёд."""

    def __init__(self, stream, ignore_start_id=False):
        self.stream = stream
        self.calls = 0
        self.ignore_start_id = ignore_start_id

    def get(self, path, params):
        self.calls += 1
        assert path == '/v1/messages'
        if 'start_date' in params:
            # finish_date у вендора включительный (замер 30.11.2026 на 17.11).
            start = datetime.strptime(params['start_date'], '%d-%m-%Y')
            end = datetime.strptime(params['finish_date'], '%d-%m-%Y') + timedelta(days=1)
            window = [m for m in self.stream
                      if start <= archive.c2d._parse_created(m['created']) < end]
            return {'data': window[:params['limit']], 'meta': {'total': len(window)}}
        assert 'start_date' not in params and 'finish_date' not in params
        start_id = 0 if self.ignore_start_id else params['start_id']
        rows = [m for m in self.stream if m['id'] >= start_id]
        return {'data': rows[:params['limit']]}


class FetchDayMessagesTests(unittest.TestCase):
    def test_walks_whole_day_and_cuts_both_edges(self):
        # 23:00 накануне … ~11:40 послезавтра: сутки — ровно 1440 сообщений из 2200.
        api = FakeApi(_stream(2200))
        messages, total = archive.fetch_day_messages(api, DAY)
        self.assertEqual(total, 1440)
        self.assertEqual(len(messages), 1440)
        self.assertEqual(archive.c2d._parse_created(messages[0]['created']), datetime(2026, 11, 17, 0, 0))
        self.assertEqual(archive.c2d._parse_created(messages[-1]['created']), datetime(2026, 11, 17, 23, 59))
        # Страница с датами + обход start_id до первой страницы за концом суток.
        self.assertEqual(api.calls, 1 + 7)

    def test_small_day_is_one_call(self):
        api = FakeApi(_stream(50, start=datetime(2026, 11, 17, 10, 0)))
        messages, total = archive.fetch_day_messages(api, DAY)
        self.assertEqual((len(messages), total, api.calls), (50, 50, 1))

    def test_start_id_that_does_not_advance_is_an_error(self):
        api = FakeApi(_stream(2200), ignore_start_id=True)
        with self.assertRaises(RuntimeError):
            archive.fetch_day_messages(api, DAY)


class FieldTests(unittest.TestCase):
    def test_stats_time_naive_is_local_and_utc_is_shifted(self):
        self.assertEqual(archive.stats_time('2026-11-17 10:15:00'), datetime(2026, 11, 17, 10, 15))
        self.assertEqual(archive.stats_time('2026-11-17T05:15:00Z'), datetime(2026, 11, 17, 10, 15))
        self.assertIsNone(archive.stats_time(''))

    def test_whatsapp_identifier_takes_assigned_phone(self):
        self.assertEqual(archive.driver_phone({'phone': '77001234567'}), '77001234567')
        self.assertEqual(archive.driver_phone({'phone': '[wa_gupshup] KZ.1000000000000001',
                                               'assigned_phone': '+7 700 123 45 67'}), '77001234567')

    def test_same_file_in_photo_and_attachments_is_one_link(self):
        msg = {'photo': 'companies/x/1.jpg',
               'attachments': [{'name': '1.jpg', 'link': STORAGE + 'companies/x/1.jpg'},
                               {'name': 'act.pdf', 'link': STORAGE + 'companies/x/2.pdf'}]}
        self.assertEqual(archive.attachment_links(msg), [
            ('фото', STORAGE + 'companies/x/1.jpg'), ('act.pdf', STORAGE + 'companies/x/2.pdf')])

    def test_raw_values_flatten_without_json(self):
        self.assertIsNone(archive.raw_cell([]))
        self.assertEqual(archive.raw_cell(0), 0)
        self.assertEqual(archive.raw_cell({'lat': 43.2, 'lon': 76.9}), 'lat=43.2; lon=76.9')
        self.assertEqual(archive.raw_cell([{'name': 'a.jpg', 'link': 'L'}]), 'name=a.jpg; link=L')

    def test_text_over_cell_limit_goes_on(self):
        head, rest = archive.split_text('я' * (archive.EXCEL_TEXT_LIMIT + 5))
        self.assertEqual((len(head), rest), (archive.EXCEL_TEXT_LIMIT, 'яяяяя'))

    def test_days_text_folds_ranges(self):
        days = [date(2026, 11, d) for d in (1, 2, 3, 5, 17)]
        self.assertEqual(archive._days_text(days), '1–3, 5, 17.11')


def _messages():
    created = datetime(2026, 11, 17, 9, 30)
    return [
        {'id': 1, 'created': _utc(created), 'type': 'from_client', 'request_id': 7,
         'client_id': 5, 'channel_id': 3, 'text': '=)', 'photo': 'companies/x/1.jpg',
         'attachments': [{'name': '1.jpg', 'link': STORAGE + 'companies/x/1.jpg'}],
         'remote_id': 'wamid.A', 'status': 'seen', 'read': 1, 'ai_tips': None},
        {'id': 2, 'created': _utc(created + timedelta(minutes=1)), 'type': 'to_client',
         'operator_id': 9, 'request_id': 7, 'client_id': 5, 'channel_id': 3, 'text': '87001234567',
         'recipient_status': 'read', 'new_vendor_field': 'x'},
        {'id': 3, 'created': _utc(created + timedelta(minutes=2)), 'type': 'comment',
         'operator_id': 9, 'request_id': 7, 'client_id': 5, 'channel_id': 3, 'text': 'передала'},
        {'id': 4, 'created': _utc(created + timedelta(minutes=3)), 'type': None,
         'request_id': 7, 'client_id': 5, 'channel_id': 3, 'text': 'Оцените'},
        {'id': 5, 'created': _utc(created + timedelta(minutes=5)), 'type': 'from_client',
         'request_id': 8, 'client_id': 6, 'channel_id': 3, 'text': 'второй чат'},
    ]


STATS = [{'request_id': 7, 'client_id': 5, 'client_name': 'unknown', 'phone': '77001234567',
          'operator_name': 'Оператор Один', 'request_start': '2026-11-17 09:30:00',
          'reaction_time': 60, 'request_start_mode': 'client', 'rating_scale_score': None},
         {'request_id': 8, 'client_id': 6, 'client_name': 'Иван', 'phone': '77001112233',
          'request_start': '2026-11-17 09:35:00'}]


def _month_book(messages):
    """(поток книги, открытая книга) ноября по сообщениям-образцам."""
    stats = {row['request_id']: row for row in STATS}
    chats = archive.assemble(messages, stats, {}, {9: 'Оператор Один'}, {3: 'Парк'})
    stream = archive.build_month_workbook(
        2026, 11, chats, {DAY: {'ok': True, 'saved': len(messages), 'vendor_total': len(messages)}},
        operators_rows=[{'id': 9, 'first_name': 'Оператор', 'last_name': 'Один', 'email': 'o@x',
                         'avatar': 'a.png'}],
        channels_rows=[{'id': 3, 'name': 'Парк', 'phone': '77000000003', 'transports': ['wa']}],
        file_target=lambda msg, i, n, url: archive.file_relpath(msg['day'], msg['id'], i, n, url),
        files_count=1, files_bytes=1000)
    return stream, load_workbook(BytesIO(stream.getvalue()))


class MonthWorkbookTests(unittest.TestCase):
    def setUp(self):
        self.stream, self.book = _month_book(_messages())

    def test_sheets(self):
        self.assertEqual(self.book.sheetnames, ['О выгрузке', 'Чаты', 'Переписка', 'Операторы', 'Каналы'])

    def test_toc_row_per_chat_opens_its_block(self):
        sheet = self.book['Чаты']
        head = [c.value for c in sheet[1]]
        rows = [dict(zip(head, [c.value for c in r])) for r in sheet.iter_rows(min_row=2)]
        self.assertEqual([r['Сообщений'] for r in rows], [4, 1])
        self.assertEqual(rows[0]['Начало'], datetime(2026, 11, 17, 9, 30))
        self.assertEqual(rows[0]['Телефон'], '77001234567')
        for empty in ('Оценка', 'Отзыв'):
            self.assertNotIn(empty, head)
        links = [sheet.cell(row=r, column=head.index('Переписка') + 1).hyperlink.location for r in (2, 3)]
        # Шапка листа — строка 1; первый чат: заголовок 2 + 4 сообщения; второй — с 7-й.
        self.assertEqual(links, ["'Переписка'!A2", "'Переписка'!A7"])
        self.assertEqual(rows[0]['request_start_mode'], 'client')   # сырое поле — в свёрнутой части

    def test_conversation_blocks(self):
        sheet = self.book['Переписка']
        head = [c.value for c in sheet[1]]
        self.assertEqual(head[:4], ['Время', 'Кто', 'Текст', 'Файл'])
        title = sheet.cell(row=2, column=3)
        self.assertTrue(title.font.bold)
        self.assertEqual(title.value,
                         'водитель без имени · 77001234567 · оператор Оператор Один · первый ответ 0:01:00')
        who = [sheet.cell(row=r, column=2).value for r in range(3, 7)]
        self.assertEqual(who, ['Водитель', 'Оператор Один', 'Заметка: Оператор Один', 'Автоответ'])
        self.assertEqual(sheet.cell(row=3, column=3).value, '=)')          # не формула
        self.assertEqual(sheet.cell(row=3, column=4).hyperlink.target, 'files/2026-11-17/1.jpg')
        self.assertTrue(sheet.cell(row=5, column=3).font.italic)          # заметка
        self.assertEqual(sheet.cell(row=6, column=3).font.color.rgb, '00808080')  # автоответ — серым
        self.assertEqual(sheet.cell(row=7, column=2).value, 'Парк')       # заголовок второго чата

    def test_every_vendor_field_is_kept_folded(self):
        sheet = self.book['Переписка']
        head = [c.value for c in sheet[1]]
        for key in ('id', 'request_id', 'type', 'remote_id', 'status', 'read', 'recipient_status',
                    'photo', 'attachments', 'new_vendor_field'):
            self.assertIn(key, head)
            letter = sheet.cell(row=1, column=head.index(key) + 1).column_letter
            self.assertEqual(sheet.column_dimensions[letter].outlineLevel, 1)
            self.assertTrue(sheet.column_dimensions[letter].hidden)
        self.assertNotIn('ai_tips', head)             # пустое во всех строках — колонки нет
        operators_head = [c.value for c in self.book['Операторы'][1]]
        self.assertEqual(operators_head[:2], ['Оператор', 'Почта'])
        self.assertIn('avatar', operators_head)

    def test_about_and_number_warning(self):
        about = {a: b for a, b in self.book['О выгрузке'].iter_rows(values_only=True)}
        self.assertEqual(about['Период'], 'ноябрь 2026, сутки по Алматы: 17.11')
        self.assertIn('все сутки сошлись', about['Сообщений'])
        self.assertEqual(about['Файлы'], '1 файлов (0 МБ) в папке files рядом с книгой, как есть, '
                                         'без пережатия; «Файл» открывает их')
        with ZipFile(BytesIO(self.stream.getvalue())) as packed:
            for number in (2, 3, 4, 5):
                self.assertIn(b'numberStoredAsText', packed.read(f'xl/worksheets/sheet{number}.xml'))


class SeveralFilesInMessageTests(unittest.TestCase):
    """Оператор шлёт несколько скриншотов одним сообщением (9 таких за сентябрь–ноябрь):
    каждый файл открывается из своей строки, а не только первый."""

    def test_every_file_opens_from_its_own_row(self):
        messages = _messages()
        messages[1].update(photo='companies/x/2a.png', attachments=[
            {'name': '2a.png', 'link': STORAGE + 'companies/x/2a.png'},
            {'name': 'f00d_name_aW1hZ2UucG5n_.png', 'link': STORAGE + 'companies/x/2b.png'},
            {'name': 'scan.pdf', 'link': STORAGE + 'companies/x/2c.pdf'}])
        _stream, book = _month_book(messages)
        conv = book['Переписка']

        def row(number):
            link = conv.cell(row=number, column=4).hyperlink
            return (conv.cell(row=number, column=2).value, conv.cell(row=number, column=3).value,
                    conv.cell(row=number, column=4).value, link.target if link else None)

        self.assertEqual([row(n) for n in (4, 5, 6)], [
            ('Оператор Один', '87001234567', 'фото +2', 'files/2026-11-17/2_1.png'),
            (None, 'ещё вложение 2 из 3', 'фото', 'files/2026-11-17/2_2.png'),
            (None, 'ещё вложение 3 из 3', 'PDF', 'files/2026-11-17/2_3.pdf')])
        self.assertEqual(row(7)[0], 'Заметка: Оператор Один')      # дальше — следующее сообщение
        # Блок первого чата стал на 2 строки длиннее — «Открыть» второго ведёт на сдвинутый заголовок.
        toc = book['Чаты']
        column = [c.value for c in toc[1]].index('Переписка') + 1
        self.assertEqual(toc.cell(row=3, column=column).hyperlink.location, "'Переписка'!A9")
        self.assertEqual(conv.cell(row=9, column=2).value, 'Парк')
        self.assertEqual(toc.cell(row=2, column=[c.value for c in toc[1]].index('Сообщений') + 1).value, 4)


class BuildMonthFromCacheTests(unittest.TestCase):
    def test_month_book_is_built_from_cache_without_api(self):
        with tempfile.TemporaryDirectory() as root:
            cache = archive.Cache(os.path.join(root, 'cache'))
            cache.save('day-2026-11-17', {'day': '2026-11-17', 'vendor_total': 5, 'saved': 5, 'ok': True,
                                          'report_days': ['2026-11-17'], 'messages': _messages()})
            cache.save('stats-2026-11-17', STATS)
            cache.save('operators', [{'id': 9, 'first_name': 'Оператор', 'last_name': 'Один'}])
            cache.save('channels', [{'id': 3, 'name': 'Парк'}])
            out = os.path.join(root, 'out')
            os.makedirs(os.path.join(out, '2026-11', 'files', '2026-11-17'))
            with open(os.path.join(out, '2026-11', 'files', '2026-11-17', '1.jpg'), 'wb') as handle:
                handle.write(b'jpeg')
            path, summary = archive.Archiver(None, out, cache).build_month(2026, 11)
            self.assertTrue(path.endswith(os.path.join('2026-11', 'Chat2Desk ноябрь 2026.xlsx')))
            self.assertEqual((summary['chats'], summary['messages'], summary['files']), (2, 5, 1))
            sheet = load_workbook(path)['Переписка']
            self.assertEqual(sheet.cell(row=3, column=4).hyperlink.target, 'files/2026-11-17/1.jpg')


class DirectoryRefreshTests(unittest.TestCase):
    """01.12.2026 Chat2Desk после переезда СЗоВ отдал пустой список каналов — сохранённый
    справочник не должен от этого пустеть."""

    class _DirectoryApi:
        def __init__(self, operators, channels):
            self.answers = {'/v1/operators': operators, '/v1/channels': channels}
            self.calls = 0

        def get(self, path, params):
            self.calls += 1
            rows = self.answers[path] if params.get('offset', 0) == 0 else []
            return {'data': rows, 'meta': {'total': len(rows)}}

    def test_empty_or_partial_answer_keeps_saved_rows(self):
        with tempfile.TemporaryDirectory() as root:
            cache = archive.Cache(root)
            cache.save('operators', [{'id': 1, 'first_name': 'Старый'}])
            cache.save('channels', [{'id': 3, 'name': 'Jana Taxi'}, {'id': 4, 'name': 'Халык'}])
            api = self._DirectoryApi(operators=[{'id': 1, 'first_name': 'Новое имя'}, {'id': 2, 'first_name': 'Второй'}],
                                     channels=[])
            operators, channels = archive.Archiver(api, root, cache).directories(refresh=True)
            self.assertEqual([c['name'] for c in channels], ['Jana Taxi', 'Халык'])
            self.assertEqual([o['first_name'] for o in operators], ['Новое имя', 'Второй'])
            self.assertEqual([c['name'] for c in cache.load('channels')], ['Jana Taxi', 'Халык'])


class _Response:
    def __init__(self, body, status=200, length=None):
        self.body, self.status_code = body, status
        self.headers = {'Content-Length': str(len(body) if length is None else length)}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_content(self, _size):
        yield self.body


class _Session:
    def __init__(self, responses):
        self.responses, self.calls = responses, 0

    def get(self, url, **_kw):
        self.calls += 1
        return self.responses[url]


class DownloadFilesTests(unittest.TestCase):
    def test_downloads_skips_existing_and_reports_broken(self):
        pairs = [('u1', 'files/d/1.jpg'), ('u2', 'files/d/2.jpg'), ('u3', 'files/d/3.jpg')]
        with tempfile.TemporaryDirectory() as base:
            os.makedirs(os.path.join(base, 'files/d'))
            with open(os.path.join(base, 'files/d/3.jpg'), 'wb') as handle:
                handle.write(b'old')
            session = _Session({'u1': _Response(b'abc'), 'u2': _Response(b'ab', length=9)})
            with mock.patch.object(archive.time, 'sleep', lambda _s: None):
                done, size = archive.download_files(pairs, base, session=session, attempts=2)
            self.assertEqual(done, {'files/d/1.jpg', 'files/d/3.jpg'})
            self.assertEqual(size, 6)
            self.assertFalse(os.path.exists(os.path.join(base, 'files/d/2.jpg')))


if __name__ == '__main__':
    unittest.main()
