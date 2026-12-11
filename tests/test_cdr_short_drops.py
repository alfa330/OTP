# -*- coding: utf-8 -*-
"""Короткий сброс — клиент ушёл из очереди раньше пяти секунд (IC-377).

Постановка СВ отдела продаж 11.12.2026: «Проверить пропущенные звонки до 5 секунд. Не учитывать
как пропущенный звонок подобные звонки. Также, чтобы в отчётности не влияла на прогресс».
Решение владельца в тот же день — «и из AR, и из SL»: такой звонок не поступил и не потерян.
Закреплено:

  * правило одно (`touches.is_short_drop`) и его SQL-двойник (`queries.SHORT_DROP_SQL`) — они
    сверяются на одних и тех же случаях на настоящем Postgres;
  * ровно пять секунд — уже не короткий; ожидание неизвестно — звонок считается, как раньше;
  * «Табло ОП» (итоги, часы, люди), «Отчёт по входу» (факт, потеряно, AR, SL) и «Количество
    звонков» отчёта по активности его не видят; «до 5 сек» в отчёте по входу — справочно;
  * «Касания» показывают его строкой со своим типом, в итоги и в «Не приняли» он не входит,
    число — отдельным полем `short_drops`; робот пропущенных передаёт его на перезвон по-прежнему;
  * «Расчёт ресурсов · Основа ОП» (владелец 11.12.2026: «расчёт ресурсов тоже исправь») — «Обзор»,
    «Звонки», разрезы и «Детализация» «Биллинга», а также ночной прогноз ОП и замер для Erlang A
    его тоже не видят.

Postgres-часть: CDR_MISSED_TEST_PORT — порт локального кластера (как у
tests/test_cdr_missed_syntony_postgres.py); своя схема со случайным именем, удаляется в конце.
Номера выдуманы.

    CDR_MISSED_TEST_PORT=5432 python -m pytest tests/test_cdr_short_drops.py
"""

import io
import os
import re
import unittest
import uuid
from datetime import date, datetime
from unittest import mock

from openpyxl import Workbook

from cdr import inbound_report as R, queries, report, touches as T
from op_wallboard import activity as A, snapshot as S

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY = '2026-12-10'
PORT = os.environ.get('CDR_MISSED_TEST_PORT')


def touch(clock='10:00:00', *, call_type=T.TYPE_IN_MISSED, wait=None, talk=0, ext='6650',
          queue='3010', result=T.RESULT_NO_ANSWER):
    """Касание в виде `queries.day_touches_compact` / `incoming_touches_compact`."""
    return {
        'call_day': DAY, 'started_at': '%s %s' % (DAY, clock), 'answered_at': '',
        'ext': ext, 'call_type': call_type, 'result': result, 'talk_seconds': talk,
        'dial_seconds': 0, 'queue': queue, 'linkedid': '', 'queued_at': '',
        'wait_seconds': wait, 'talk_measured_seconds': talk or None, 'hangup_side': '',
    }


def answered(wait, ext='6652', clock='10:00:00'):
    return touch(clock, call_type=T.TYPE_IN, wait=wait, talk=60, ext=ext, result=T.RESULT_TALK)


# (тип, разговор, ожидание) → короткий сброс? Тот же набор гоняется и через SQL.
CASES = [
    (T.TYPE_IN_MISSED, 0, 0, True),          # бросил сразу
    (T.TYPE_IN_MISSED, 0, 4, True),          # 4 с — «до 5»
    (T.TYPE_IN_MISSED, 0, 5, False),         # ровно 5 с — уже «от 5»
    (T.TYPE_IN_MISSED, 0, 120, False),
    (T.TYPE_IN_MISSED, 0, None, False),      # ожидание неизвестно (до 22.09.2026)
    (T.TYPE_IN, 60, 2, False),               # принят за 2 с — это не сброс
    (T.TYPE_IN, 0, 3, True),                 # «Входящий» без разговора — как у табло, потерян
    (T.TYPE_OUT, 0, 1, False),
    (T.TYPE_IN_BEFORE_QUEUE, 0, 2, False),   # до очереди не дошёл — у него свой тип
]


class PredicateTests(unittest.TestCase):
    def test_cases(self):
        for call_type, talk, wait, expected in CASES:
            item = {'call_type': call_type, 'talk_seconds': talk, 'wait_seconds': wait}
            self.assertEqual(T.is_short_drop(item), expected, (call_type, talk, wait))

    def test_empty_and_garbage_wait_is_unknown(self):
        for wait in ('', 'abc'):
            self.assertFalse(T.is_short_drop({'call_type': T.TYPE_IN_MISSED, 'wait_seconds': wait}))
        self.assertTrue(T.is_short_drop({'call_type': T.TYPE_IN_MISSED, 'wait_seconds': '3'}))

    def test_type_name_follows_the_threshold(self):
        self.assertEqual(T.SHORT_DROP_SECONDS, 5)
        self.assertEqual(T.TYPE_IN_SHORT_DROP, 'Входящий (сброс до 5 с)')
        # Колонка cdr_touches.call_type — VARCHAR(32): тип не хранится, но ограничение то же.
        self.assertLessEqual(len(T.TYPE_IN_SHORT_DROP), 32)

    def test_front_uses_the_same_type_name(self):
        with io.open(os.path.join(ROOT, 'src', 'components', 'cdr', 'touchMeta.js'),
                     encoding='utf-8') as handle:
            source = handle.read()
        found = re.search(r"export const TYPE_IN_SHORT_DROP = '([^']+)';", source)
        self.assertIsNotNone(found)
        self.assertEqual(found.group(1), T.TYPE_IN_SHORT_DROP)

    def test_inbound_report_threshold_is_the_same(self):
        self.assertEqual(R.DROP_WAIT_SECONDS, T.SHORT_DROP_SECONDS)


def day_touches():
    return [
        answered(3), answered(10), answered(25), answered(2),
        # Три коротких сброса: два на 6650 (один «Клиент сбросил»), один на 6651.
        touch(wait=0, result=T.RESULT_CLIENT_HUNG_UP),
        touch(wait=4),
        touch(wait=2, ext='6651', result=T.RESULT_BUSY),
        # Брошены после 5 с — потери, как раньше.
        touch(wait=5), touch(wait=40),
        # Ожидание неизвестно — потеря, как раньше.
        touch(wait=None, ext='6651', result=T.RESULT_BUSY),
        touch(call_type=T.TYPE_OUT, talk=30, ext='6650', result=T.RESULT_TALK, queue=''),
    ]


class WallboardTests(unittest.TestCase):
    def setUp(self):
        self.parts = S.aggregate(day_touches(), sl_seconds=20)
        self.totals = self.parts['totals']

    def test_totals_leave_them_out_of_ar_and_sl(self):
        self.assertEqual((self.totals['arrived'], self.totals['answered'], self.totals['missed']),
                         (7, 4, 3))
        self.assertAlmostEqual(self.totals['ar'], 3 / 7)
        # SL: в срок три из четырёх принятых, принятых четыре из семи поступивших.
        self.assertAlmostEqual(self.totals['sl'], 3 / 7)
        # Ожидание ушедших — по измеренным потерям (5 и 40 с), без коротких сбросов.
        self.assertEqual(self.totals['avg_abandon_wait_seconds'], 22)
        self.assertEqual(self.totals['outgoing'], 1)

    def test_hour_counts_like_the_day(self):
        hour = self.parts['hourly'][10]
        self.assertEqual((hour['arrived'], hour['missed']), (7, 3))
        self.assertAlmostEqual(hour['ar'], self.totals['ar'])

    def test_operator_is_not_charged(self):
        by_ext = self.parts['by_ext']
        self.assertEqual(by_ext['6650']['missed'], 2)        # 5 и 40 с, без 0 и 4 с
        self.assertEqual(by_ext['6650']['calls'], 3)         # две потери и исходящий
        self.assertEqual(by_ext['6651']['missed'], 1)        # только с неизвестным ожиданием
        self.assertEqual(by_ext['6651']['calls'], 1)

    def test_only_short_drops_mean_no_calls(self):
        parts = S.aggregate([touch(wait=1), touch(wait=3, ext='6651')])
        self.assertEqual((parts['totals']['arrived'], parts['totals']['missed']), (0, 0))
        self.assertIsNone(parts['totals']['ar'])
        self.assertEqual(parts['by_ext'], {})


class InboundReportTests(unittest.TestCase):
    def test_fact_lost_and_ar_without_them(self):
        table = R.day_tables(day_touches(), date(2026, 12, 10), date(2026, 12, 10))[0]
        row = next(item for item in table['rows'] if item['queue'] == '3010')
        self.assertEqual((row['fact'], row['answered'], row['lost']), (7, 4, 3))
        self.assertAlmostEqual(row['ar'], 3 / 7)
        self.assertEqual((row['drops_short'], row['drops_long']), (3, 2))
        # Табло и отчёт считают одно и то же.
        totals = S.aggregate(day_touches())['totals']
        self.assertEqual((row['fact'], row['lost'], row['sl']),
                         (totals['arrived'], totals['missed'], totals['sl']))

    def test_queue_with_only_short_drops_shows_just_them(self):
        stats = R._stats([touch(wait=1), touch(wait=3)], 20)
        self.assertEqual(stats['drops_short'], 2)
        for key in ('fact', 'answered', 'lost', 'ar', 'drops_long', 'aht', 'sl'):
            self.assertIsNone(stats[key], key)

    def test_no_calls_is_still_blank(self):
        self.assertIsNone(R._stats([], 20)['drops_short'])


class ActivityTests(unittest.TestCase):
    def test_short_drop_is_not_an_operator_call(self):
        self.assertFalse(A.counted_call(touch(wait=2, result=T.RESULT_BUSY), 'osnova'))
        self.assertTrue(A.counted_call(touch(wait=7, result=T.RESULT_BUSY), 'osnova'))
        self.assertTrue(A.counted_call(touch(wait=None, result=T.RESULT_BUSY), 'osnova'))
        self.assertEqual(A.call_columns(day_touches(), 'osnova')['calls'],
                         # 4 принятых + 2 потери у 6650 + 1 у 6651 + исходящий; «Клиент сбросил»
                         # среди них нет — он короткий и не считался и раньше.
                         4 + 2 + 1 + 1)


class SummaryTwinTests(unittest.TestCase):
    def test_python_summary_keeps_them_apart(self):
        rows = [dict(item, phone='70155500%02d' % index, has_recording=False)
                for index, item in enumerate(day_touches())]
        summary = T.summarize(rows)
        self.assertEqual(summary['short_drops'], 3)
        self.assertEqual(summary['total'], len(rows) - 3)
        self.assertEqual((summary['incoming'], summary['incoming_missed']), (4, 3))
        self.assertEqual(summary['phones'], len(rows) - 3)


class QueryShapeTests(unittest.TestCase):
    """Без базы: что каждое место раздела видит правило. Сама база — в PostgresTests."""

    def test_counted_and_filter_use_the_twin(self):
        self.assertIn(queries.SHORT_DROP_SQL, queries.COUNTED_SQL)
        self.assertIn(queries.CALL_TYPE_SQL, queries._FILTER_SQL)
        self.assertIn(queries.CALL_TYPE_SQL, queries._COLUMNS)

    def test_params_name_the_rule(self):
        params = queries._params(date(2026, 12, 10), date(2026, 12, 10), {})
        self.assertEqual(params['short_drop_seconds'], T.SHORT_DROP_SECONDS)
        self.assertEqual(params['short_drop_type'], T.TYPE_IN_SHORT_DROP)
        self.assertEqual((params['in_type'], params['in_missed_type']), (T.TYPE_IN, T.TYPE_IN_MISSED))

    def test_sql_parses(self):
        try:
            import pglast
        except ImportError:  # pragma: no cover
            self.skipTest('pglast не установлен')

        def parse(sql):
            text = re.sub(r'%\((\w+)\)s', "'1'", sql).replace('%s', "'1'").replace('%%', '%')
            return pglast.parse_sql(text)
        parse('SELECT ' + queries._COLUMNS + queries._MISSED_COLUMNS + queries._FILTER_SQL)
        parse('SELECT COUNT(*) ' + queries._FILTER_SQL + queries.COUNTED_SQL)


class NoOperatorReasonTests(unittest.TestCase):
    """Строка «Касаний» без оператора объясняет почему — и у сброса до 5 с тоже: тип строки у
    него свой (CALL_TYPE_SQL), а «номер не определён» на его месте владелец уже называл
    ошибкой (09.12.2026)."""

    def test_short_drop_without_operator_keeps_its_reason(self):
        from cdr import no_operator
        self.assertEqual(no_operator.reason({'call_type': T.TYPE_IN_SHORT_DROP, 'wait_seconds': 1}),
                         '%s, 1 с' % no_operator.LEFT_AT_ONCE)
        self.assertEqual(no_operator.reason({'call_type': T.TYPE_IN_SHORT_DROP, 'wait_seconds': 4}),
                         '%s, ждал 4 с' % no_operator.NOBODY_FREE)
        self.assertEqual(no_operator.reason({'call_type': T.TYPE_IN_SHORT_DROP, 'ext': '6650',
                                             'wait_seconds': 2}), '')


class ExportTests(unittest.TestCase):
    def test_context_and_summary_name_them(self):
        book = Workbook(write_only=True)
        report._fill_context(book.create_sheet('Контекст'), '2026-12-10', '2026-12-10',
                             {'total': 2000, 'talks': 900, 'before_queue': 69, 'short_drops': 41},
                             datetime(2026, 12, 10, 21, 0), 'Админ', '', {})
        report._fill_summary(book.create_sheet('Сводка'),
                             {'total': 2000, 'before_queue': 69, 'short_drops': 41}, [], [], [])
        stream = io.BytesIO()
        book.save(stream)
        from openpyxl import load_workbook
        loaded = load_workbook(io.BytesIO(stream.getvalue()))
        cells = {str(c.value) for ws in loaded.worksheets for r in ws.iter_rows() for c in r
                 if c.value is not None}
        self.assertIn('Сбросили в очереди раньше 5 с (в счёт касаний не входят)', cells)
        self.assertIn('Сбросили в очереди раньше 5 с (не входят в касания)', cells)
        self.assertIn('41', cells)


class ResourceOsnovaShapeTests(unittest.TestCase):
    """«Расчёт ресурсов · Основа ОП» и ночной прогноз ОП берут то же правило — без Postgres."""

    def test_literal_twin_is_the_same_rule_with_values(self):
        literal = queries.SHORT_DROP_LITERAL_SQL
        # Вписывается в запросы с позиционными параметрами: ни одного «%» в тексте.
        self.assertNotIn('%', literal)
        self.assertIn("t.call_type IN ('Входящий', 'Входящий (не приняли)')", literal)
        self.assertIn('t.wait_seconds < 5)', literal)

    def test_every_touches_query_of_the_billing_drops_them(self):
        with open(os.path.join(ROOT, 'resource_fte', 'op_billing.py'), encoding='utf-8') as fh:
            source = fh.read()
        self.assertEqual(source.count('FROM cdr_touches t'), 4)
        self.assertEqual(source.count('{_NOT_SHORT_DROP_SQL}'), source.count('FROM cdr_touches t'))
        self.assertEqual(source.count('**_SHORT_DROP_PARAMS'), 5)   # у «Детализации» два вызова

    def test_osnova_hours_and_nightly_forecast_drop_them(self):
        from resource_fte import forecast_engine as F, op_osnova as O

        class Cursor:
            def __init__(self):
                self.sql, self.rows = [], []

            def execute(self, sql, params=None):
                self.sql.append(sql)
                closed = 'FROM cdr_sync_days' in sql and 'JOIN' not in sql
                self.rows = [(date(2026, 12, 10),)] if closed else []

            def fetchall(self):
                return self.rows

        cursor = Cursor()
        with mock.patch.object(O, '_not_test_sql', return_value=''):
            O.OpData(cursor, date(2026, 12, 1), date(2026, 12, 10), [], date(2026, 12, 11))
        inbound = next(sql for sql in cursor.sql if "t.queue <> ''" in sql)
        self.assertIn(queries.SHORT_DROP_LITERAL_SQL, inbound)
        self.assertIn(queries.SHORT_DROP_LITERAL_SQL, F.volume_sql('op'))
        self.assertNotIn(queries.SHORT_DROP_LITERAL_SQL, F.volume_sql('tez'))

    def test_billing_export_says_so(self):
        with open(os.path.join(ROOT, 'bot_schedule2.py'), encoding='utf-8') as fh:
            source = fh.read()
        self.assertIn('Сброс в очереди раньше 5 секунд звонком не считается', source)


@unittest.skipUnless(PORT, 'нужен локальный PostgreSQL (CDR_MISSED_TEST_PORT)')
class PostgresTests(unittest.TestCase):
    """Настоящие запросы раздела на своей схеме: правило в SQL совпадает с Python на тех же
    случаях, а итоги, фильтр, разрезы и сырьё отчёта по входу ведут себя, как задумано."""

    PHONE = '701555%04d'

    @classmethod
    def setUpClass(cls):
        import psycopg2
        from cdr import schema

        cls.schema_name = 'cdr_short_%s' % uuid.uuid4().hex[:10]
        cls.conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres',
                                    dbname='postgres')
        cls.conn.autocommit = True
        cur = cls.conn.cursor()
        cur.execute('CREATE SCHEMA %s' % cls.schema_name)
        cur.execute('SET search_path TO %s' % cls.schema_name)
        cur.execute("SET client_encoding TO 'UTF8'")
        cur.execute('CREATE TABLE test_phone_numbers (phone_key TEXT PRIMARY KEY)')
        schema.init_cdr_schema(cur)
        cls.cur = cur
        cls.expected = {}
        for index, (call_type, talk, wait, short) in enumerate(CASES):
            linkedid = 'case.%d' % index
            cls._insert(linkedid, cls.PHONE % index, call_type, talk, wait,
                        ext='66%02d' % index if call_type != T.TYPE_IN_BEFORE_QUEUE else '')
            cls.expected[linkedid] = T.TYPE_IN_SHORT_DROP if short else call_type
        # Короткий сброс, который робот передал в Syntony, — передача считается, как раньше.
        cur.execute("""
            INSERT INTO cdr_missed_leads (linkedid, phone, call_day, started_at, status, crm,
                                          syntony_sent_at)
            VALUES ('case.0', %s, %s, %s, 'created', 'syntony', NOW())
        """, (cls.PHONE % 0, DAY, '%s 10:00:00' % DAY))
        # «Основа ОП» и ночной прогноз читают только закрытые сутки.
        cur.execute("INSERT INTO cdr_sync_days (day, status, complete) VALUES (%s, 'done', TRUE)", (DAY,))

    @classmethod
    def _insert(cls, linkedid, phone, call_type, talk, wait, ext=''):
        cls.cur.execute("""
            INSERT INTO cdr_touches (linkedid, phone, call_day, started_at, ext, call_type, result,
                                     talk_seconds, queue, wait_seconds)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (linkedid, phone, DAY, '%s 10:00:00' % DAY, ext, call_type,
              T.RESULT_TALK if talk else T.RESULT_NO_ANSWER, talk,
              '' if call_type in (T.TYPE_OUT, T.TYPE_IN_BEFORE_QUEUE) else '3010', wait))

    @classmethod
    def tearDownClass(cls):
        cls.cur.execute('DROP SCHEMA %s CASCADE' % cls.schema_name)
        cls.conn.close()

    def test_sql_twin_matches_python_on_every_case(self):
        rows = queries.select_touches(self.cur, date(2026, 12, 10), date(2026, 12, 10), limit=100)
        self.assertEqual({row['linkedid']: row['call_type'] for row in rows}, self.expected)

    def test_type_filter_splits_not_accepted_and_short_drops(self):
        day = date(2026, 12, 10)
        missed = queries.select_touches(self.cur, day, day, {'call_type': T.TYPE_IN_MISSED})
        short = queries.select_touches(self.cur, day, day, {'call_type': T.TYPE_IN_SHORT_DROP})
        self.assertEqual(sorted(row['linkedid'] for row in missed), ['case.2', 'case.3', 'case.4'])
        self.assertEqual(sorted(row['linkedid'] for row in short), ['case.0', 'case.1', 'case.6'])
        self.assertEqual(queries.count_touches(self.cur, day, day, {'call_type': T.TYPE_IN_SHORT_DROP}), 3)

    def test_summary_counts_them_apart(self):
        day = date(2026, 12, 10)
        summary = queries.summary(self.cur, day, day)
        self.assertEqual(summary['short_drops'], 3)
        self.assertEqual(summary['before_queue'], 1)
        # Девять строк: три коротких сброса и один «до очереди» — вне итогов.
        self.assertEqual(summary['total'], 5)
        self.assertEqual((summary['incoming'], summary['incoming_missed'], summary['outgoing']),
                         (1, 3, 1))
        self.assertEqual(summary['phones'], 5)
        self.assertEqual(summary['operators'], 5)
        # Робот передал короткий сброс в Syntony — подпись «в Syntony» его видит.
        self.assertEqual(summary['syntony_transferred'], 1)

    def test_operators_days_and_breakdowns_skip_them(self):
        day = date(2026, 12, 10)
        by_ext = queries.operator_stats(self.cur, day, day)
        self.assertEqual(sorted(row['ext'] for row in by_ext), ['6602', '6603', '6604', '6605', '6607'])
        self.assertEqual(queries.daily_stats(self.cur, day, day)[0]['touches'], 5)
        by_type = dict(queries.breakdown(self.cur, day, day, 'call_type'))
        self.assertEqual(by_type, {T.TYPE_IN_MISSED: 3, T.TYPE_IN: 1, T.TYPE_OUT: 1})

    def test_inbound_report_reads_them_and_counts_them_apart(self):
        day = date(2026, 12, 10)
        rows = queries.incoming_touches_compact(self.cur, day, day)
        self.assertEqual(len(rows), 7)   # входящие с очередью: и короткие, и нет
        table = R.day_tables(rows, day, day)[0]
        row = next(item for item in table['rows'] if item['queue'] == '3010')
        self.assertEqual((row['fact'], row['answered'], row['lost']), (4, 1, 3))
        self.assertEqual(row['drops_short'], 3)

    # ── «Расчёт ресурсов · Основа ОП» и ночной прогноз ОП ─────────────────────────────────

    def test_osnova_billing_cuts_skip_them(self):
        from resource_fte import op_billing as B
        day = date(2026, 12, 10)
        rows = B.report_rows(self.cur, day, day, 0, 1439, 20, 'hour')
        self.assertEqual(len(rows), 1)
        row = rows[0]
        # До очереди дошли семь, три из них — короткие сбросы: поступило 4, обслужен 1,
        # потеряно 3; сброс на приветствии — своей колонкой, как раньше.
        self.assertEqual((row['arrived'], row['served'], row['served_sl'], row['greet_drop']), (4, 1, 1, 1))
        # Ожидание потерянных — только ждавших от 5 с: 5 + 120 (у третьего ожидание неизвестно).
        self.assertEqual(row['wait_lost_seconds'], 125)

    def test_osnova_detail_and_hour_waits_skip_them(self):
        from resource_fte import op_billing as B
        day = date(2026, 12, 10)
        detail = B.detail_export_rows(self.cur, day, day, 0, 1439)
        # Сумма строк «Детализации» сходится с разрезом: 4 дошедших + 1 сброс на приветствии.
        self.assertEqual(len(detail), 5)
        self.assertEqual(sum(item['queue_drop'] for item in detail), 3)
        self.assertEqual(sum(item['ivr_drop'] for item in detail), 1)
        extras = B.day_hour_extras(self.cur, day)
        # «Входящий» без разговора за 3 с — короткий сброс, в ожидание принятых не идёт.
        self.assertEqual((extras[10]['wait_count'], extras[10]['greeting']), (1.0, 1.0))

    def test_osnova_hours_skip_them(self):
        from resource_fte import op_osnova as O
        day = date(2026, 12, 10)
        data = O.OpData(self.cur, day, day, [], date(2026, 12, 11))
        hour = data.inbound[day][10]
        self.assertEqual((hour['offered'], hour['answered'], hour['lost'], hour['lost_waited']),
                         (4.0, 1.0, 3.0, 2.0))
        self.assertEqual(hour['wait_lost_seconds'], 125.0)

    def test_nightly_forecast_volume_and_measure_skip_them(self):
        from resource_fte import forecast_engine as F
        day = date(2026, 12, 10)
        self.cur.execute(F.volume_sql('op', F._not_test_sql(self.cur, 't.phone')), (day, day))
        self.assertEqual(self.cur.fetchall(), [(day, 4, 1)])
        measured = F.measure_params_from_portal(self.cur, 'op', day)
        self.assertEqual((measured['answered'], measured['lost']), (1, 3))


if __name__ == '__main__':
    unittest.main()
