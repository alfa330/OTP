# -*- coding: utf-8 -*-
"""Дополнительные номера водителя (задача #469, п. 5): как ответы TEZ APP по нескольким номерам одного водителя
сводятся в один — на основной номер (common/driver_phones.py). Без базы и сети."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import driver_phones  # noqa: E402

T0 = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)


def at(days):
    return T0 + timedelta(days=days)


class MergeAnswersTests(unittest.TestCase):
    def test_order_from_an_extra_number_counts_for_the_driver(self):
        """«Если водитель выполняет заказы с любого из привязанных номеров» — первый заказ месяца берётся с любого."""
        answers = {'77010000001': {'month': None, 'last_before': None, 'registered': None},
                   '77050000002': {'month': at(3), 'last_before': None, 'registered': at(-400)}}
        merged = driver_phones.merge_answers(answers, {'77010000001': ['77050000002']})
        self.assertEqual(set(merged), {'77010000001'})          # доп. номер отдельной строкой не остаётся
        self.assertEqual(merged['77010000001']['month'], at(3))
        self.assertEqual(merged['77010000001']['registered'], at(-400))
        self.assertEqual(merged['77010000001']['month_phone'], '77050000002')

    def test_earliest_order_and_latest_work_before_the_month(self):
        answers = {'77010000001': {'month': at(5), 'last_before': at(-40), 'registered': at(-100), 'last_order': at(5)},
                   '77050000002': {'month': at(2), 'last_before': at(-10), 'registered': at(-300), 'last_order': at(9)}}
        merged = driver_phones.merge_answers(answers, {'77010000001': ['77050000002']})['77010000001']
        # Первый заказ — самый ранний; работал до месяца — самый поздний (правило «спал 30 дней» не обмануть вторым
        # номером); регистрация — самая ранняя; последняя поездка — самая поздняя.
        self.assertEqual((merged['month'], merged['last_before'], merged['registered'], merged['last_order']),
                         (at(2), at(-10), at(-300), at(9)))
        self.assertNotIn('month_phone', driver_phones.merge_answers(
            {'77010000001': {'month': at(1)}, '77050000002': {'month': at(4)}}, {'77010000001': ['77050000002']})[
            '77010000001'])

    def test_unanswered_numbers_and_unknown_fields(self):
        # TEZ APP не ответил по основному — водитель по доп. номеру; не ответил ни по одному — водителя нет.
        merged = driver_phones.merge_answers({'77050000002': {'month': at(1), 'account_known': True}},
                                             {'77010000001': ['77050000002']})
        self.assertEqual(merged['77010000001']['month'], at(1))
        self.assertIs(merged['77010000001']['account_known'], True)
        self.assertEqual(driver_phones.merge_answers({}, {'77010000001': ['77050000002']}), {})
        # Поле, которого нет ни в одном ответе, не появляется (пропажа поля у TEZ APP — не «пусто»).
        merged = driver_phones.merge_answers({'77010000001': {'month': None}, '77050000002': {'month': None}},
                                             {'77010000001': ['77050000002']})['77010000001']
        self.assertEqual(merged, {'month': None})
        # account_known: хоть по одному номеру ответ про аккаунт был.
        merged = driver_phones.merge_answers({'77010000001': {'account_known': False},
                                              '77050000002': {'account_known': True}},
                                             {'77010000001': ['77050000002']})['77010000001']
        self.assertIs(merged['account_known'], True)

    def test_drivers_without_extras_pass_as_they_are(self):
        answers = {'77010000009': {'month': at(1)}, '77010000001': {'month': None}}
        merged = driver_phones.merge_answers(answers, {})
        self.assertEqual(merged, answers)
        self.assertIsNot(merged['77010000009'], answers['77010000009'])   # копия: ответ клиента не портим

    def test_phones_to_ask(self):
        self.assertEqual(driver_phones.phones_with_extras(['77010000001', '77010000002'],
                                                          {'77010000001': ['77050000002', '77050000003'],
                                                           '77010000002': ['77050000002']}),
                         ['77010000001', '77050000002', '77050000003', '77010000002'])
        self.assertEqual(driver_phones.phones_with_extras([], {'x': ['y']}), [])

    def test_mixed_timezones_do_not_crash(self):
        naive = datetime(2026, 11, 3, 10, 0)
        merged = driver_phones.merge_answers({'77010000001': {'month': naive}, '77050000002': {'month': at(1)}},
                                             {'77010000001': ['77050000002']})
        self.assertIn(merged['77010000001']['month'], (naive, at(1)))


class TezPipelineTests(unittest.TestCase):
    """База успешек: TEZ APP спрашивается по всем номерам, ответ сводится на основной."""

    def test_fetch_first_orders_asks_every_number_and_merges(self):
        from tez import lead_service
        db = mock.Mock()
        db.get_tez_extra_phones.return_value = {'77010000001': ['77050000002']}
        client = mock.Mock()
        client.fetch_first_orders.return_value = {'77010000001': {'month': None}, '77050000002': {'month': at(2)},
                                                  '77010000009': {'month': None}}
        result = lead_service._fetch_first_orders(db, client, ['77010000001', '77010000009'], 2026, 11)
        client.fetch_first_orders.assert_called_once_with(['77010000001', '77050000002', '77010000009'],
                                                          month='2026-11')
        db.get_tez_extra_phones.assert_called_once_with(['77010000001', '77010000009'], 2026, 11)
        self.assertEqual(result['77010000001']['month'], at(2))
        self.assertNotIn('77050000002', result)

    def test_extras_failure_falls_back_to_main_numbers(self):
        from tez import lead_service
        db = mock.Mock()
        db.get_tez_extra_phones.side_effect = RuntimeError('база недоступна')
        client = mock.Mock()
        client.fetch_first_orders.return_value = {'77010000001': {'month': None}}
        self.assertEqual(lead_service._fetch_first_orders(db, client, ['77010000001'], 2026, 11),
                         {'77010000001': {'month': None}})
        client.fetch_first_orders.assert_called_once_with(['77010000001'], month='2026-11')

    def test_every_tez_app_call_of_the_pipeline_goes_through_the_merge(self):
        import inspect
        from tez import lead_service
        src = inspect.getsource(lead_service)
        self.assertEqual(src.count('first_orders_client.fetch_first_orders('), 1)   # только в _fetch_first_orders
        for fn in (lead_service.check_batch_already_working, lead_service.sync_first_orders,
                   lead_service.sync_carry_first_orders):
            self.assertIn('_fetch_first_orders(db, first_orders_client, phones, year, month)', inspect.getsource(fn))


if __name__ == '__main__':
    unittest.main()
