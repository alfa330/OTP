# -*- coding: utf-8 -*-
"""Звонки, не дошедшие до очереди: видны в «Касаниях» строками, но ни в одном итоге.

Клиент позвонил и положил трубку на приветствии (у Jana оно 16 с) — оператору звонок не
поступал. Станция пишет такой звонок «Отвеченным» (ответил автоинформатор), `dst = 's'`,
без записи и без плеча агента; склейка касаний его раньше не брала вовсе, и отдел продаж
не находил в разделе звонков, которые видел в CDR станции (24.09.2026, два звонка по 3–4 с
на номер Jana).

Решение владельца 24.09.2026: в «Касаниях» показывать как «не дошедших до очереди», в
«Сделках» — нет. Закреплено:

  * обычные касания от этого не меняются ни на одно поле — строка приветствия к звонку,
    дошедшему до очереди, не подмешивается (на начале и числе плеч стоит «Табло ОП»);
  * у такого звонка нет разговора, хотя станция пишет ANSWERED и billsec в секунды;
  * «Касаний», «Клиентов», «Операторы», «По дням», разрезы и табло их не считают, число —
    отдельным полем `before_queue`;
  * в режим «Сделки» они не попадают.

Номера клиентов учебные (7XX555XXXX).
"""

import inspect
import unittest
from datetime import date, datetime

from openpyxl import Workbook

from cdr import lead_queries, queries, report, touches as T

CLIENT = '+77015550001'


def row(**kwargs):
    base = {
        'calldate': '2026-09-24T20:02:13', 'src': '', 'dst': '', 'clid': '',
        'did': '', 'duration': 0, 'billsec': 0, 'disposition': 'NO ANSWER',
        'dcontext': '', 'uniqueid': '1.1', 'linkedid': '1.1',
        'recordingfile': '', 'recording_url': None, 'channel': '', 'dstchannel': '',
    }
    base.update(kwargs)
    return base


def greeting(**over):
    """Строка ровно как на скриншоте CDR станции: 4 секунды на приветствии Jana."""
    base = dict(src=CLIENT, dst='s', did='+77001223322', dcontext='app-announcement-54',
                channel='PJSIP/+77001223322_jana-000abcd1', disposition='ANSWERED',
                billsec=4, duration=4)
    base.update(over)
    return row(**base)


def queue_call(**over):
    base = dict(src=CLIENT, dst='3034', did='+77001223322', dcontext='ext-queues',
                channel='PJSIP/+77001223322_jana-000abcd1',
                dstchannel='Local/6687@from-queue-00059980;1', disposition='ANSWERED',
                billsec=120, duration=140, calldate='2026-09-24T20:02:29')
    base.update(over)
    return row(**base)


class ParseTests(unittest.TestCase):
    def test_greeting_row_is_a_call_before_the_queue(self):
        self.assertEqual(T.parse_before_queue(greeting()), '7015550001')
        self.assertIsNone(T.parse_row(greeting()), 'обычным касанием она не становится')

    def test_menu_and_unknown_did_count_too(self):
        for context in ('ivr-5', 'from-pstn'):
            self.assertEqual(T.parse_before_queue(greeting(dcontext=context)), '7015550001')

    def test_rows_that_are_not_a_client_on_the_greeting_are_ignored(self):
        for bad in (greeting(dst='3034'),                                  # это уже очередь
                    greeting(recordingfile='in-7001223322-7015550001-1.wav'),  # есть запись
                    greeting(dstchannel='PJSIP/6687-000667a8'),           # есть агент
                    greeting(src='6650'),                                  # звонит сотрудник
                    greeting(src='anonymous')):                            # номера нет
            self.assertIsNone(T.parse_before_queue(bad), bad)


class BuildTests(unittest.TestCase):
    def test_greeting_alone_becomes_a_touch_without_an_operator(self):
        touches = T.build_touches([greeting()])
        self.assertEqual(len(touches), 1)
        touch = touches[0]
        self.assertEqual(touch['call_type'], T.TYPE_IN_BEFORE_QUEUE)
        self.assertEqual(touch['result'], T.RESULT_BEFORE_QUEUE)
        self.assertEqual((touch['ext'], touch['queue'], touch['recording_url']), ('', '', ''))
        self.assertEqual(touch['started_at'], '2026-09-24 20:02:13')
        self.assertEqual(touch['dial_seconds'], 4)
        self.assertEqual(touch['line_number'], '7001223322')

    def test_answered_by_the_greeting_is_not_a_conversation(self):
        """ANSWERED и billsec 4 — это ответ автоинформатора, а не человека."""
        touch = T.build_touches([greeting(billsec=18, duration=18)])[0]
        self.assertEqual(touch['talk_seconds'], 0)
        self.assertNotEqual(touch['result'], T.RESULT_TALK)

    def test_call_that_reached_the_queue_is_untouched_by_its_greeting_row(self):
        with_greeting = T.build_touches([greeting(), queue_call()])
        without = T.build_touches([queue_call()])
        self.assertEqual(with_greeting, without)
        self.assertEqual(with_greeting[0]['call_type'], T.TYPE_IN)

    def test_two_greeting_rows_of_one_call_are_one_touch(self):
        touches = T.build_touches([greeting(), greeting(calldate='2026-09-24T20:02:15',
                                                        uniqueid='1.2')])
        self.assertEqual(len(touches), 1)
        self.assertEqual(touches[0]['legs'], 2)
        self.assertEqual(touches[0]['started_at'], '2026-09-24 20:02:13')

    def test_phone_filter_applies_to_them_as_well(self):
        self.assertEqual(T.build_touches([greeting()], phones={'7995550009'}), [])
        self.assertEqual(len(T.build_touches([greeting()], phones={'7015550001'})), 1)

    def test_summary_keeps_them_apart(self):
        touches = T.build_touches([greeting(), greeting(linkedid='2.2', src='+77025550002'),
                                   queue_call(linkedid='3.3')])
        summary = T.summarize(touches)
        self.assertEqual((summary['total'], summary['before_queue']), (1, 2))
        self.assertEqual(summary['phones'], 1)
        self.assertEqual(summary['incoming'], 1)


class QueryTests(unittest.TestCase):
    """SQL здесь не исполнить — сверяется, что каждое место, где раздел считает, их
    исключает, а строки таблицы — нет. На боевой схеме те же запросы прогнаны на
    сутках 23.09.2026 с подставленными 69 такими звонками: итоги не сдвинулись."""

    def test_table_and_file_list_them(self):
        for name in ('count_touches', 'select_touches', 'iter_touches'):
            self.assertNotIn('COUNTED_SQL', inspect.getsource(getattr(queries, name)), name)

    def test_every_aggregate_leaves_them_out(self):
        for name in ('operator_stats', 'daily_stats', 'breakdown'):
            self.assertIn('COUNTED_SQL', inspect.getsource(getattr(queries, name)), name)
        # Следом за ними из итогов уходят и сбросы до 5 с (IC-377, tests/test_cdr_short_drops.py).
        self.assertTrue(queries.COUNTED_SQL.strip().startswith(
            'AND t.call_type <> %(before_queue_type)s AND NOT '), queries.COUNTED_SQL)

    def test_summary_counts_them_separately(self):
        class Cursor:
            def execute(self, sql, params):
                self.sql, self.params = ' '.join(sql.split()), params

            def fetchone(self):
                return None
        cursor = Cursor()
        summary = queries.summary(cursor, date(2026, 9, 24), date(2026, 9, 24))
        self.assertIn('SELECT COUNT(*) FILTER (WHERE t.call_type <> %(before_queue_type)s AND NOT ',
                      cursor.sql)
        self.assertIn('COUNT(DISTINCT t.phone) FILTER (WHERE t.call_type <> %(before_queue_type)s '
                      'AND NOT ', cursor.sql)
        self.assertIn('COUNT(*) FILTER (WHERE t.call_type = %(before_queue_type)s)', cursor.sql)
        self.assertIn("'before_queue': int(row[9])", inspect.getsource(queries.summary))
        self.assertEqual(summary['before_queue'], 0)
        self.assertEqual(cursor.params['before_queue_type'], T.TYPE_IN_BEFORE_QUEUE)

    def test_wallboard_does_not_see_them(self):
        source = ' '.join(inspect.getsource(queries.day_touches_compact).split())
        self.assertIn('WHERE call_day = %s AND call_type <> %s', source)
        self.assertIn('TYPE_IN_BEFORE_QUEUE', source)

    def test_deals_do_not_get_them(self):
        self.assertIn('t.call_type <> %(before_queue_type)s', lead_queries._TOUCH_SQL)

        class Cursor:
            def execute(self, sql, params):
                self.params = params

            def fetchall(self):
                return []
        cursor = Cursor()
        lead_queries.select_touches_for_phones(cursor, ['7015550001'], date(2026, 9, 24),
                                               date(2026, 9, 24))
        self.assertEqual(cursor.params['before_queue_type'], T.TYPE_IN_BEFORE_QUEUE)

    def test_greeting_length_shows_in_the_ivr_column(self):
        line = (datetime(2026, 9, 24, 20, 2, 13), None, '7015550001', '', T.TYPE_IN_BEFORE_QUEUE,
                T.RESULT_BEFORE_QUEUE, 0, 4, '', None, '1790348533.1', 1, None, None, None, '',
                '7001223322')
        touch = queries._row_to_touch(line)
        self.assertEqual(touch['ivr_seconds'], 4)
        self.assertIsNone(touch['wait_seconds'])


def menu_to_nowhere(**over):
    """Кнопка «2» меню линии Dongelek (28.09.2026): набор 2030 через транк на другую машину,
    канала назначения нет — маршрут не соединил ни одного звонка с 17.05.2025."""
    base = dict(src=CLIENT, dst='2030', did='+77003241500', dcontext='from-internal',
                channel='PJSIP/77003241500_Dongelek_OTP-00069990', disposition='ANSWERED',
                billsec=41, duration=41, calldate='2026-09-25T17:40:13')
    base.update(over)
    return row(**base)


class ReachedNobodyTests(unittest.TestCase):
    """Входящий, ни одно плечо которого не дошло ни до очереди, ни до человека, — тоже «не
    дошёл до очереди», хотя `parse_row` строку принимает (по записи или по набранному номеру).

    До 28.09.2026 такие звонки числились «не приняли», будто оператор их пропустил: 49 за
    19.08–28.09, из них 30 — мёртвая кнопка «2» меню Dongelek."""

    def test_menu_that_dials_nowhere_did_not_reach_the_queue(self):
        touch = T.build_touches([menu_to_nowhere()])[0]
        self.assertEqual(touch['call_type'], T.TYPE_IN_BEFORE_QUEUE)
        self.assertEqual(touch['result'], T.RESULT_BEFORE_QUEUE)
        self.assertEqual((touch['ext'], touch['queue'], touch['talk_seconds']), ('', '', 0))
        self.assertEqual(touch['dial_seconds'], 41)
        self.assertEqual(touch['line_number'], '7003241500')

    def test_recorded_announcement_did_not_reach_the_queue(self):
        """Объявление «Тенге Такси» станция записывает (`in-…`), и по имени файла строка
        проходит в `parse_row` — но дальше приветствия звонок не ушёл."""
        announcement = greeting(dcontext='app-announcement-55', did='77470957683',
                                channel='PJSIP/7470957683-0006b27d', billsec=7, duration=7,
                                recordingfile='in-77470957683-%s-20260927-165652-1.1.wav'
                                % CLIENT)
        self.assertIsNotNone(T.parse_row(announcement))
        touch = T.build_touches([announcement])[0]
        self.assertEqual(touch['call_type'], T.TYPE_IN_BEFORE_QUEUE)

    def test_call_on_a_personal_number_that_rang_the_operator_stays_missed(self):
        touch = T.build_touches([menu_to_nowhere(dst='6650', dcontext='from-did-direct',
                                                 dstchannel='PJSIP/6650-000667a8',
                                                 disposition='NO ANSWER', billsec=0)])[0]
        self.assertEqual(touch['call_type'], T.TYPE_IN_MISSED)
        self.assertEqual(touch['ext'], '6650')

    def test_call_abandoned_in_the_queue_stays_missed(self):
        """Строка брошенного в очереди: без агента, но с очередью — «не приняли». Вошёл ли он
        в очередь, решает журнал (queue_facts.never_entered), а не склейка."""
        touch = T.build_touches([queue_call(dstchannel='', billsec=102, duration=102)])[0]
        self.assertEqual(touch['call_type'], T.TYPE_IN_MISSED)
        self.assertEqual(touch['queue'], '3034')

    def test_queue_timeout_shown_by_its_blackhole_row_reached_the_queue(self):
        """12.09.2026 01:23: десять минут в очереди 3001, таймаут, `app-blackhole` — и станция
        показала звонок этой строкой. Очереди в ней нет, но запись `q-3001-…` пишет только
        очередь: звонок до неё дошёл."""
        timeout = row(src=CLIENT, dst='hangup', did='+77470943333', dcontext='app-blackhole',
                      channel='PJSIP/77470943333_itaxi_OS-0005a33e', disposition='ANSWERED',
                      billsec=625, duration=625, calldate='2026-09-12T01:23:54',
                      recordingfile='q-3001-%s-20260912-012354-1.1.wav' % CLIENT)
        touch = T.build_touches([timeout])[0]
        self.assertEqual(touch['call_type'], T.TYPE_IN_MISSED)
        # Сам файл `q-3001-…` на сервере — 44 байта (проверено 03.10.2026): без соединения
        # станция пишет пустой WAV, и ссылки у непринятого нет.
        self.assertEqual(touch['recording_url'], '')

    def test_own_recording_is_kept_and_a_substituted_one_is_not(self):
        """Объявление станция записывает — ссылка остаётся. У строки приветствия файла нет, а
        ссылку станция подставляет по номеру клиента — это был бы чужой звонок."""
        announcement = greeting(dcontext='app-announcement-55', did='77470957683',
                                recordingfile='in-77470957683-%s-20260927-165652-1.1.wav' % CLIENT)
        self.assertIn('in-77470957683-', T.build_touches([announcement])[0]['recording_url'])
        substituted = greeting(recording_url='http://192.168.88.251/recordings/2026/09/24/'
                                             'external-6687-77015550001-20260924-200229-9.9.wav')
        self.assertEqual(T.build_touches([substituted])[0]['recording_url'], '')

    def test_outgoing_is_never_affected(self):
        touch = T.build_touches([row(src='6650', dst='4242*77015550021', disposition='NO ANSWER',
                                     duration=20)])[0]
        self.assertEqual(touch['call_type'], T.TYPE_OUT)


class ExportTests(unittest.TestCase):
    def test_context_and_summary_name_them_apart(self):
        book = Workbook(write_only=True)
        sheet = book.create_sheet('Контекст')
        report._fill_context(sheet, '2026-09-24', '2026-09-24',
                             {'total': 2000, 'talks': 900, 'before_queue': 69},
                             datetime(2026, 9, 24, 21, 0), 'Админ', '', {})
        summary = book.create_sheet('Сводка')
        report._fill_summary(summary, {'total': 2000, 'before_queue': 69}, [], [], [])
        # write-only лист не читается обратно — сохраняем книгу и читаем её целиком.
        from io import BytesIO
        from openpyxl import load_workbook
        stream = BytesIO()
        book.save(stream)
        loaded = load_workbook(BytesIO(stream.getvalue()))
        cells = {str(c.value) for ws in loaded.worksheets for r in ws.iter_rows() for c in r
                 if c.value is not None}
        self.assertIn('Не дошли до очереди (в счёт касаний не входят)', cells)
        self.assertIn('Не дошли до очереди (не входят в касания)', cells)
        self.assertIn('69', cells)


if __name__ == '__main__':
    unittest.main()
