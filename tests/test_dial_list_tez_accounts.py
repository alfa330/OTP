# -*- coding: utf-8 -*-
"""Переход «Профиль» в админку TEZ APP у автообзвона Тез (задача #469, п. 4): какой аккаунт номера открывать,
как он хранится в driver_id и какая получается ссылка. Без базы и сети; прогон на настоящем PostgreSQL —
в tests/test_dial_list_tez_postgres.py (test_tez_app_account_*)."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dial_list import service as dial_service  # noqa: E402
from dial_list import driver_accounts  # noqa: E402


def acc(kind, tez_id, matched='phone', deleted=False):
    return {'kind': kind, 'tez_id': tez_id, 'matched_by': matched,
            'deleted_at': '2026-10-01T10:00:00' if deleted else None}


class PickAccountTests(unittest.TestCase):
    def test_driver_with_this_number_wins_over_a_client_on_the_same_number(self):
        # TEZ APP отдаёт клиента первым — водитель всё равно главнее: база автообзвона — водители.
        self.assertEqual(driver_accounts.pick_account([acc('client', 9), acc('driver', 123)]), ('driver', 123))

    def test_live_account_wins_over_a_deleted_one(self):
        self.assertEqual(driver_accounts.pick_account([acc('driver', 1, deleted=True), acc('driver', 2)]),
                         ('driver', 2))
        self.assertEqual(driver_accounts.pick_account([acc('client', 5, deleted=True), acc('client', 6)]),
                         ('client', 6))

    def test_deleted_driver_still_beats_a_client(self):
        self.assertEqual(driver_accounts.pick_account([acc('client', 6), acc('driver', 1, deleted=True)]),
                         ('driver', 1))

    def test_only_a_client_on_the_number_opens_the_client(self):
        self.assertEqual(driver_accounts.pick_account([acc('client', 456)]), ('client', 456))

    def test_driver_who_changed_the_number_is_the_last_resort(self):
        self.assertEqual(driver_accounts.pick_account([acc('driver', 77, matched='previous_phone')]), ('driver', 77))
        self.assertEqual(driver_accounts.pick_account([acc('driver', 77, matched='previous_phone'), acc('client', 5)]),
                         ('client', 5))

    def test_found_by_id_garbage_and_empty_answers_open_nothing(self):
        for accounts in ([], None, [acc('driver', 5, matched='id')], [acc('driver', 0)], [acc('driver', 'x')],
                         [acc('passenger', 5)], ['строка'], [acc('client', 5, matched='previous_phone')]):
            with self.subTest(accounts=accounts):
                self.assertIsNone(driver_accounts.pick_account(accounts))

    def test_among_equals_the_order_of_tez_app_is_kept(self):
        self.assertEqual(driver_accounts.pick_account([acc('driver', 30), acc('driver', 10)]), ('driver', 30))


class StoredIdAndLinkTests(unittest.TestCase):
    def test_encode_decode_round_trip(self):
        self.assertEqual(driver_accounts.encode('driver', 123), '123')
        self.assertEqual(driver_accounts.encode('client', 456), 'client:456')
        self.assertEqual(driver_accounts.decode('123'), ('driver', 123))
        self.assertEqual(driver_accounts.decode(' client:456 '), ('client', 456))
        for bad in ('', None, '0', '-5', 'client:', 'client:x', '0f1e2d3c4b5a69788796a5b4c3d2e1f0', '12a',
                    'client:0'):
            with self.subTest(bad=bad):
                self.assertIsNone(driver_accounts.decode(bad))
        self.assertEqual(driver_accounts.encode('driver', 0), '')
        self.assertEqual(driver_accounts.encode('client', None), '')

    def test_link_goes_to_the_admin_of_tez_app_without_any_env(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('TEZ_ADMIN_URL', None)
            os.environ.pop(dial_service.DRIVER_URL_TEMPLATE_ENV, None)
            # Новая админка TEZ APP (владелец, 18.12.2026) — та же ссылка, что у карточки клиента.
            self.assertEqual(dial_service.driver_profile_url('123'), 'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A123&view=overview')
            self.assertEqual(dial_service.driver_profile_url('client:456'),
                             'https://tez-admin.tezapp.org/#/passengers?detail=passenger%3A456&view=overview')
            # ID Яндекса «Активации» (32 hex) и пустое — без ссылки, как раньше.
            self.assertEqual(dial_service.driver_profile_url('0f1e2d3c4b5a69788796a5b4c3d2e1f0'), '')
            self.assertEqual(dial_service.driver_profile_url(''), '')

    def test_admin_address_and_old_template_from_env(self):
        env = {'TEZ_ADMIN_URL': 'https://admin.example.kz/', dial_service.DRIVER_URL_TEMPLATE_ENV: ''}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(dial_service.driver_profile_url('7'),
                             'https://admin.example.kz/#/show-driver?detail=driver%3A7&view=overview')
        env[dial_service.DRIVER_URL_TEMPLATE_ENV] = 'https://old.example.kz/d/{driver_id}?x=1'
        with mock.patch.dict(os.environ, env):
            # Прежний шаблон — водителю; у клиента шаблона не было — адрес админки.
            self.assertEqual(dial_service.driver_profile_url('7'), 'https://old.example.kz/d/7?x=1')
            self.assertEqual(dial_service.driver_profile_url('client:8'),
                             'https://admin.example.kz/#/passengers?detail=passenger%3A8&view=overview')
        # Прежняя админка в окружении не мешает: ссылки всё равно в новую.
        with mock.patch.dict(os.environ, {'TEZ_ADMIN_URL': 'https://admin.tezapp.org',
                                          dial_service.DRIVER_URL_TEMPLATE_ENV: ''}):
            self.assertEqual(dial_service.driver_profile_url('9'), 'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A9&view=overview')


class ResolverQueueTests(unittest.TestCase):
    def test_not_configured_resolver_does_nothing(self):
        resolver = driver_accounts.AccountResolver(db=None, lookup=None)
        self.assertFalse(resolver.configured())
        self.assertFalse(resolver.prioritize(['a']))
        self.assertEqual(resolver.run()['stopped'], 'not_configured')
        broken = driver_accounts.AccountResolver(db=None, lookup=lambda p: {}, configured=mock.Mock(side_effect=OSError))
        self.assertFalse(broken.configured())

    def test_priority_request_does_not_walk_the_whole_base(self):
        resolver = driver_accounts.AccountResolver(db=None, lookup=lambda p: {}, configured=lambda: True)
        calls = []
        resolver.run = lambda reason='', full=True: calls.append(full)
        resolver._executor = mock.Mock(submit=lambda fn, *a: fn(*a))
        resolver.prioritize(['a', 'b'])
        resolver.request('планировщик')
        self.assertEqual(calls, [False, True])
        self.assertEqual(resolver._priority, ['a', 'b'])

    def test_priority_queue_is_bounded_and_deduplicated(self):
        resolver = driver_accounts.AccountResolver(db=None, lookup=lambda p: {}, configured=lambda: True)
        resolver.request = lambda reason='', full=True: True
        resolver.prioritize(['x', 'x', 'y'])
        resolver.prioritize(['y', 'z'])
        self.assertEqual(resolver._priority, ['x', 'y', 'z'])
        resolver.prioritize([str(i) for i in range(driver_accounts.PRIORITY_MAX + 50)])
        self.assertEqual(len(resolver._priority), driver_accounts.PRIORITY_MAX)


class ServiceWiringTests(unittest.TestCase):
    def test_scheduled_trip_check_also_requests_the_account_search(self):
        svc = dial_service.DialListService(db=None)
        svc.account_resolver = mock.Mock()
        svc.trip_checker = mock.Mock()
        svc.request_trip_check('планировщик')
        svc.account_resolver.request.assert_called_once_with('планировщик')
        svc.trip_checker.request.assert_called_once_with('планировщик')
        # Сбой постановки поиска аккаунтов не мешает проверке поездок.
        svc.account_resolver.request.side_effect = RuntimeError('нет потока')
        svc.request_trip_check('загрузка базы')
        svc.trip_checker.request.assert_called_with('загрузка базы')

    def test_issue_and_call_put_their_drivers_first(self):
        import inspect
        issue = inspect.getsource(dial_service.DialListService._precheck_trips)
        call = inspect.getsource(dial_service.DialListService._precheck_call_trips)
        self.assertIn('self._prioritize_accounts(ids)', issue)
        self.assertIn('self._prioritize_accounts([str(row[0])], reason="звонок")', call)
        svc = dial_service.DialListService(db=None)
        svc.account_resolver = mock.Mock()
        svc._prioritize_accounts(['a'], reason='звонок')
        svc.account_resolver.prioritize.assert_called_once_with(['a'], reason='звонок')
        svc.account_resolver.prioritize.side_effect = RuntimeError('нет потока')
        svc._prioritize_accounts(['b'])   # не бросает: выдача и звонок идут как обычно


if __name__ == '__main__':
    unittest.main()
