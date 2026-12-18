# -*- coding: utf-8 -*-
"""Чей звонок станции — отдела продаж или СЗоВ (cdr/zones.py) и как его хранят (cdr/queries.py).

С переносом СЗоВ с Oktell (12.2026) на одной FreePBX два отдела. Полсотни запросов ОП читают
`cdr_touches` и об отделе не спрашивают, поэтому звонки СЗоВ ложатся в свою таблицу. Ошибка здесь
стоила бы дорого: потерянный звонок водителя ушёл бы роботу пропущенных ОП заявкой, а табло и
биллинг ОП выросли бы на полторы тысячи чужих звонков в сутки.

Номера — учебный блок 7xx555xxxx; линии берутся из самого модуля.
"""

import unittest
from datetime import date
from unittest import mock

from cdr import queries, touches as touches_mod, zones

DAY = date(2026, 12, 18)
LINE, PARK = zones.SZOV_LINES['3101']


def touch(**fields):
    base = {'linkedid': '1.1', 'phone': '7015550001', 'call_type': touches_mod.TYPE_IN, 'ext': '',
            'queue': '', 'line_number': '', 'queued_at': None, 'wait_seconds': None}
    base.update(fields)
    return base


class ZoneTests(unittest.TestCase):

    def test_queue_decides_whose_call_it_is(self):
        self.assertEqual(zones.zone_of(touch(queue='3101', ext='1001')), zones.SZOV)
        self.assertEqual(zones.zone_of(touch(queue='3010', ext='6650')), zones.OP)
        # Очередь сильнее линии: звонок на линию СЗоВ, переведённый станцией в очередь ОП, — звонок ОП.
        self.assertEqual(zones.zone_of(touch(queue='3010', line_number=LINE)), zones.OP)

    def test_op_queues_of_today_stay_with_op(self):
        """Очереди ОП на 17.12.2026: 3000–3077, 4001, 7000–7002."""
        for queue in ('3000', '3010', '3034', '3077', '4001', '7000', '7002'):
            self.assertEqual(zones.zone_of(touch(queue=queue)), zones.OP, queue)

    def test_new_szov_line_does_not_fall_into_op(self):
        # 3128 ещё не заведена: новая линия попадёт в свой отдел сразу, а не в «Касания» ОП.
        self.assertEqual(zones.zone_of(touch(queue='3128')), zones.SZOV)

    def test_without_a_queue_the_operator_decides(self):
        outgoing = touch(call_type=touches_mod.TYPE_OUT)
        self.assertEqual(zones.zone_of(dict(outgoing, ext='1001')), zones.SZOV)
        self.assertEqual(zones.zone_of(dict(outgoing, ext='939')), zones.SZOV)
        for ext in ('6650', '938', '5012', '301', ''):
            self.assertEqual(zones.zone_of(dict(outgoing, ext=ext)), zones.OP, ext)

    def test_drop_on_the_greeting_is_known_by_the_line(self):
        dropped = touch(call_type=touches_mod.TYPE_IN_BEFORE_QUEUE)
        self.assertEqual(zones.zone_of(dict(dropped, line_number=LINE)), zones.SZOV)
        self.assertEqual(zones.zone_of(dict(dropped, line_number='7' + LINE)), zones.SZOV)
        self.assertEqual(zones.zone_of(dict(dropped, line_number='7005550100')), zones.OP)

    def test_transfer_between_departments_belongs_to_who_took_it(self):
        self.assertEqual(zones.zone_of(touch(queue='3101,3010', ext='1001')), zones.SZOV)
        self.assertEqual(zones.zone_of(touch(queue='3101,3010', ext='6650')), zones.OP)

    def test_extra_numbers_come_from_the_environment(self):
        self.assertFalse(zones.is_szov_ext('2101'))
        with mock.patch.dict('os.environ', {zones.EXTRA_EXTS_ENV: '2101, 2102'}):
            self.assertTrue(zones.is_szov_ext('2101'))
            self.assertTrue(zones.is_szov_ext('2102'))
        self.assertFalse(zones.is_szov_ext('внутр'))
        self.assertFalse(zones.is_szov_ext(None))

    def test_live_call_is_split_by_the_same_rules(self):
        self.assertEqual(zones.zone_of_live({'queue': '3101', 'ringing': ['1001']}), zones.SZOV)
        self.assertEqual(zones.zone_of_live({'queue': '3010', 'ext': '6650'}), zones.OP)
        # Приветствие: ни очереди, ни оператора — видна только линия.
        self.assertEqual(zones.zone_of_live({'did': '+7' + LINE, 'ext': ''}), zones.SZOV)
        # Исходящий набирают префиксом линии.
        self.assertEqual(zones.zone_of_live({'ext': '1001', 'dial_prefix': '*9905*'}), zones.SZOV)
        self.assertEqual(zones.zone_of_live({'ext': '6650', 'dial_prefix': '4242'}), zones.OP)
        self.assertEqual(zones.zone_of_live({}), zones.OP)

    def test_every_line_has_a_park_and_one_queue(self):
        lines = [line for line, _park in zones.SZOV_LINES.values()]
        self.assertEqual(len(lines), 27)
        self.assertEqual(len(set(lines)), 27)
        self.assertTrue(all(len(line) == 10 and line.isdigit() for line in lines))
        self.assertTrue(all(park for _line, park in zones.SZOV_LINES.values()))
        self.assertTrue(set(zones.SZOV_DIAL_PREFIXES.values()) <= set(lines))

    def test_dial_codes_for_the_phone_name_the_line(self):
        # Повторная проверка 18.12.2026, «Исходящий номер»: телефон пишет линию вместо «9914*».
        lines = zones.dial_lines({'7470939729': 'Eki Dongelek'})
        self.assertEqual(len(lines), len(zones.SZOV_DIAL_PREFIXES))
        self.assertEqual([line['code'] for line in lines], sorted(zones.SZOV_DIAL_PREFIXES))
        by_code = {line['code']: line for line in lines}
        self.assertEqual(by_code['9914'], {'code': '9914', 'number': '7470939729', 'title': 'Eki Dongelek'})
        # Подписи «Биллинга» нет — парк линии.
        self.assertEqual(by_code['9905']['title'], 'Amanat')

    def test_line_and_park_of_a_call(self):
        self.assertEqual(zones.szov_line({'queue': '3101', 'line_number': ''}), (LINE, PARK))
        self.assertEqual(zones.szov_line({'queue': '', 'line_number': '7' + LINE}), (LINE, PARK))
        self.assertEqual(zones.szov_line({'queue': '', 'line_number': '7005550100'}), ('7005550100', ''))


class StorageTests(unittest.TestCase):
    """Сутки и живое приращение моста раскладываются по таблицам отделов."""

    def setUp(self):
        self.calls = []
        for name in ('replace_day_touches', 'upsert_touches', 'delete_touches'):
            def record(cursor, day, rows, table='cdr_touches', _name=name):
                self.calls.append((_name, table, [row.get('linkedid') for row in rows]))
                return len(rows)
            patcher = mock.patch.object(queries, name, record)
            patcher.start()
            self.addCleanup(patcher.stop)

    ROWS = [touch(linkedid='op.1', queue='3010', queued_at='x'), touch(linkedid='sz.1', queue='3101', queued_at='x')]

    def test_a_day_rewrites_both_tables(self):
        """Обе — всегда: звонок, который утром лежал у ОП без очереди, после перечитки уйдёт к СЗоВ,
        и сутки ОП обязаны его потерять."""
        stored = queries.store_day(None, DAY, self.ROWS)
        self.assertEqual(stored, {zones.OP: 1, zones.SZOV: 1})
        self.assertEqual(self.calls, [('replace_day_touches', 'cdr_touches', ['op.1']),
                                      ('replace_day_touches', 'cdr_touches_szov', ['sz.1'])])
        self.calls.clear()
        queries.store_day(None, DAY, [self.ROWS[0]])
        self.assertIn(('replace_day_touches', 'cdr_touches_szov', []), self.calls)

    def test_a_live_call_leaves_the_other_department(self):
        queries.store_live(None, DAY, [self.ROWS[1]])
        self.assertEqual(self.calls, [('upsert_touches', 'cdr_touches_szov', ['sz.1']),
                                      ('delete_touches', 'cdr_touches', ['sz.1'])])

    def test_removed_calls_are_removed_everywhere(self):
        queries.delete_everywhere(None, DAY, [{'linkedid': '9.9', 'phone': '7015550009'}])
        self.assertEqual([call[1] for call in self.calls], ['cdr_touches', 'cdr_touches_szov'])

    def test_unknown_table_is_refused(self):
        """Имя таблицы склеивается с SQL — со стороны оно прийти не может."""
        for name in ('users', 'cdr_touches; DROP TABLE users'):
            with self.assertRaises(ValueError):
                queries._insert_sql(name)


class GreetingDropTests(unittest.TestCase):
    """У очередей СЗоВ приветствие — часть самой очереди: брошенный на нём звонок приходит уже с
    номером очереди и выглядит непринятым. Потерянным он не считается — как у Oktell."""

    def test_no_entry_means_the_client_never_reached_the_queue(self):
        row = queries.szov_touch(touch(call_type=touches_mod.TYPE_IN_MISSED, queue='3101'))
        self.assertEqual(row['call_type'], touches_mod.TYPE_IN_BEFORE_QUEUE)
        self.assertEqual(row['result'], touches_mod.RESULT_BEFORE_QUEUE)
        self.assertEqual(row['queue'], '3101', 'очередь остаётся: по ней виден парк')

    def test_a_client_who_waited_is_lost(self):
        for fields in ({'queued_at': '2026-12-18 10:00:05'}, {'wait_seconds': 0}, {'wait_seconds': 7}):
            row = queries.szov_touch(touch(call_type=touches_mod.TYPE_IN_MISSED, queue='3101', **fields))
            self.assertEqual(row['call_type'], touches_mod.TYPE_IN_MISSED, fields)

    def test_answered_calls_are_never_touched(self):
        row = touch(queue='3101')
        self.assertIs(queries.szov_touch(row), row)


if __name__ == '__main__':
    unittest.main()
