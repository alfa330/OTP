# -*- coding: utf-8 -*-
"""«Почему без оператора» и парк у линии без своей очереди («Касания», владелец 09.12.2026).

Жалоба: «некоторые пропущенные звонки в выгрузке отображаются без линии и без получателя».
Разбор 02–09.12.2026 по журналу очередей станции: у всех 729 входящих без оператора станция не
звонила никому — 663 клиента положили трубку на приветствии, 66 ждали в очереди, где позвать
было некого. Линия пустовала только у 7078931501: входящего маршрута на станции у неё нет
(клиент слышит «номер не обслуживается»), а исходящий называется «саламтакси», как у
7001551199 → 3038 «Салам Такси». Владелец выбрал «подписать причину» и «парк линии всегда».

Что закреплено:
  * причина — только у входящего без оператора, и словами разбора;
  * «некого было звать» — только от 3 с ожидания: свободному очередь звонит на 0–1-й секунде;
  * линия «не доводит до очереди» — не меньше трёх входящих за окно и ни одного с очередью;
  * парк соседа по маршруту — только если все знакомые соседи называются одним парком,
    и знакомый номер своё не теряет.
"""

import unittest

from cdr import lines, no_operator, queries, touches

IN_MISSED = touches.TYPE_IN_MISSED
BEFORE = touches.TYPE_IN_BEFORE_QUEUE


def touch(**fields):
    base = {'call_type': IN_MISSED, 'result': touches.RESULT_DROPPED, 'ext': '', 'queue': '3041',
            'line_number': '7082364527', 'ivr_seconds': None, 'dial_seconds': 0, 'wait_seconds': None}
    base.update(fields)
    return base


class ReasonTests(unittest.TestCase):
    def test_hung_up_on_the_greeting_says_how_long_he_listened(self):
        """Звонок 02.12 14:48:44 на iTaxi: 29 с на приветствии, а до очереди там 30 с."""
        reason = no_operator.reason(touch(call_type=BEFORE, result=touches.RESULT_BEFORE_QUEUE,
                                          queue='3001', line_number='7470943333', ivr_seconds=29,
                                          dial_seconds=29))
        self.assertEqual(reason, 'Положил трубку на приветствии, 29 с')

    def test_greeting_seconds_fall_back_to_the_call_length(self):
        reason = no_operator.reason(touch(call_type=BEFORE, queue='', ivr_seconds=None, dial_seconds=9))
        self.assertEqual(reason, 'Положил трубку на приветствии, 9 с')

    def test_long_greeting_is_written_in_minutes(self):
        reason = no_operator.reason(touch(call_type=BEFORE, queue='', ivr_seconds=65))
        self.assertEqual(reason, 'Положил трубку на приветствии, 1:05')

    def test_greeting_without_any_seconds_is_still_named(self):
        reason = no_operator.reason(touch(call_type=BEFORE, queue='', ivr_seconds=None, dial_seconds=None))
        self.assertEqual(reason, 'Положил трубку на приветствии')

    def test_dead_line_is_named_instead_of_the_greeting(self):
        """7078931501: станция отвечает «номер не обслуживается» и кладёт трубку сама —
        «положил трубку на приветствии» было бы неправдой."""
        reason = no_operator.reason(touch(call_type=BEFORE, queue='', line_number='7078931501',
                                          ivr_seconds=5), dead=frozenset({'7078931501'}))
        self.assertEqual(reason, 'Линия не доводит до очереди — проверить маршрут на станции')

    def test_own_queue_means_the_line_does_lead_to_a_queue(self):
        """Станция назвала очередь звонка — путь есть, клиент просто не дослушал."""
        reason = no_operator.reason(touch(call_type=BEFORE, queue='3001', line_number='7078931501',
                                          ivr_seconds=12), dead=frozenset({'7078931501'}))
        self.assertEqual(reason, 'Положил трубку на приветствии, 12 с')

    def test_nobody_free_from_three_seconds_of_waiting(self):
        self.assertEqual(no_operator.reason(touch(wait_seconds=58)),
                         'Некого было звать — свободных операторов не было, ждал 58 с')
        self.assertEqual(no_operator.reason(touch(wait_seconds=3)),
                         'Некого было звать — свободных операторов не было, ждал 3 с')
        self.assertEqual(no_operator.reason(touch(wait_seconds=163)),
                         'Некого было звать — свободных операторов не было, ждал 2:43')

    def test_left_before_the_queue_could_ring_anyone(self):
        """Свободному звон начинается на 0–1-й секунде: ушёл за 0–2 с — о свободных ничего
        не известно, звать «некого» мы не знаем."""
        for wait in (0, 1, 2):
            self.assertEqual(no_operator.reason(touch(wait_seconds=wait)),
                             'Положил трубку сразу после входа в очередь, %d с' % wait, wait)

    def test_without_the_queue_journal_only_what_cdr_knows(self):
        self.assertEqual(no_operator.reason(touch(wait_seconds=None)), 'Очередь никому не звонила')

    def test_wait_as_text_from_a_driver_still_counts(self):
        self.assertEqual(no_operator.reason(touch(wait_seconds='7')),
                         'Некого было звать — свободных операторов не было, ждал 7 с')

    def test_no_reason_when_there_is_an_operator(self):
        self.assertEqual(no_operator.reason(touch(ext='6764', wait_seconds=600)), '')
        self.assertEqual(no_operator.reason(touch(call_type=BEFORE, ext='6741')), '')

    def test_no_reason_for_answered_and_outgoing(self):
        self.assertEqual(no_operator.reason(touch(call_type=touches.TYPE_IN, ext='')), '')
        self.assertEqual(no_operator.reason(touch(call_type=touches.TYPE_OUT, ext='')), '')


class DeadLineTests(unittest.TestCase):
    def test_line_whose_calls_never_reach_a_queue(self):
        rows = [('7078931501', '', 90), ('7470943333', '3001', 230), ('7470943333', '', 147)]
        self.assertEqual(no_operator.dead_lines(rows), frozenset({'7078931501'}))

    def test_one_call_reaching_a_queue_clears_the_line(self):
        self.assertEqual(no_operator.dead_lines([('7001551199', '', 40), ('7001551199', '3038', 1)]),
                         frozenset())

    def test_too_few_calls_do_not_condemn_a_line(self):
        self.assertEqual(no_operator.dead_lines([('7470939682', '', 2)]), frozenset())
        self.assertEqual(no_operator.dead_lines([('7470939682', '', 3)]), frozenset({'7470939682'}))

    def test_counts_add_up_over_rows(self):
        self.assertEqual(no_operator.dead_lines([('7470939682', '', 1), ('7470939682', '', 2)]),
                         frozenset({'7470939682'}))

    def test_rows_without_a_number_are_skipped(self):
        self.assertEqual(no_operator.dead_lines([('', '', 50), (None, '', 50)]), frozenset())


class BorrowRouteParkTests(unittest.TestCase):
    KNOWN = {'7001551199': '3038', '7470942013': '3000', '7470942014': '3004',
             '7470943333': '3001', '7475777778': '3010', '7082364527': '3041'}

    def test_number_without_a_queue_takes_its_route_neighbour_park(self):
        names = {'7001551199': 'саламтакси', '7078931501': 'саламтакси'}
        known = lines.borrow_route_parks(self.KNOWN, names)
        self.assertEqual(known['7078931501'], '3038')
        self.assertEqual(lines.park({'call_type': BEFORE, 'queue': '', 'line_number': '7078931501'},
                                    known), 'Салам Такси')

    def test_route_name_compared_without_case_and_spaces(self):
        names = {'7001551199': 'Салам  Такси ', '7078931501': 'салам такси'}
        self.assertEqual(lines.borrow_route_parks(self.KNOWN, names)['7078931501'], '3038')

    def test_route_shared_by_different_parks_names_nothing(self):
        """«RSS Marketing» на станции — четыре номера четырёх парков."""
        names = {'7470942013': 'RSS Marketing', '7470942014': 'RSS Marketing',
                 '7470942016': 'RSS Marketing'}
        self.assertNotIn('7470942016', lines.borrow_route_parks(self.KNOWN, names))

    def test_two_queues_of_one_park_are_not_a_conflict(self):
        """3010 и 3037 — оба «Центр регистрации»: парк один, берётся меньшая очередь."""
        known = dict(self.KNOWN, **{'7075486624': '3037'})
        names = {'7475777778': 'reg', '7075486624': 'reg', '7000000001': 'reg'}
        borrowed = lines.borrow_route_parks(known, names)
        self.assertEqual(borrowed['7000000001'], '3010')
        # Знакомый номер группы своё не теряет, даже когда очередь у соседа меньше.
        self.assertEqual(borrowed['7075486624'], '3037')

    def test_known_number_keeps_its_own_queue(self):
        names = {'7470943333': 'op os', '7082364527': 'op os'}
        known = lines.borrow_route_parks(self.KNOWN, names)
        self.assertEqual(known['7470943333'], '3001')
        self.assertEqual(known['7082364527'], '3041')

    def test_nameless_routes_are_not_a_group(self):
        """Восемь маршрутов станции без имени ведут в четыре разных парка."""
        names = {'7001551199': '', '7078931501': ''}
        self.assertNotIn('7078931501', lines.borrow_route_parks(self.KNOWN, names))

    def test_route_without_known_neighbours_names_nothing(self):
        self.assertNotIn('7470939682', lines.borrow_route_parks(self.KNOWN, {'7470939682': 'jana hh'}))

    def test_input_map_is_not_changed(self):
        known = dict(self.KNOWN)
        lines.borrow_route_parks(known, {'7001551199': 'саламтакси', '7078931501': 'саламтакси'})
        self.assertEqual(known, self.KNOWN)

    def test_rows_without_a_queue_do_not_become_parks(self):
        """line_queue_rows отдаёт и не дошедших до очереди — парка они не дают."""
        self.assertEqual(lines.line_queues([('7078931501', '', 90), ('7001551199', '3038', 9)]),
                         {'7001551199': '3038'})


class _Cursor:
    def __init__(self, results):
        self.results = list(results)
        self.sql = []

    def execute(self, sql, params=None):
        self.sql.append(sql)

    def fetchone(self):
        return self.results.pop(0)

    def fetchall(self):
        return self.results.pop(0)


class QueryTests(unittest.TestCase):
    def test_line_rows_keep_calls_that_did_not_reach_a_queue(self):
        cursor = _Cursor([[('7078931501', '', 90), ('7001551199', '3038', 9)]])
        rows = queries.line_queue_rows(cursor, None)
        self.assertEqual(rows, [('7078931501', '', 90), ('7001551199', '3038', 9)])
        self.assertNotIn("queue <> ''", cursor.sql[0])
        self.assertIn("call_type <> 'Исходящий'", cursor.sql[0])

    def test_station_line_names_from_the_connector_report(self):
        report = {'1501': {'name': 'саламтакси', 'number': '7078931501'},
                  '1199': {'name': 'саламтакси', 'number': '+77001551199'},
                  '4242': {'name': '', 'number': '7009214242'},
                  'bad': 'не словарь'}
        cursor = _Cursor([(True,), (report,)])
        self.assertEqual(queries.station_line_names(cursor),
                         {'7078931501': 'саламтакси', '7001551199': 'саламтакси'})

    def test_station_line_names_read_json_text(self):
        cursor = _Cursor([(True,), ('{"1501": {"name": "саламтакси", "number": "7078931501"}}',)])
        self.assertEqual(queries.station_line_names(cursor), {'7078931501': 'саламтакси'})

    def test_no_connector_table_means_no_names(self):
        cursor = _Cursor([(False,)])
        self.assertEqual(queries.station_line_names(cursor), {})
        self.assertEqual(len(cursor.sql), 1)

    def test_no_connector_report_means_no_names(self):
        self.assertEqual(queries.station_line_names(_Cursor([(True,), None])), {})
        self.assertEqual(queries.station_line_names(_Cursor([(True,), (None,)])), {})
        self.assertEqual(queries.station_line_names(_Cursor([(True,), ('не json',)])), {})


if __name__ == '__main__':
    unittest.main()
