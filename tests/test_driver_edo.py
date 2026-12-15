# -*- coding: utf-8 -*-
"""Ручка «ЭДО водителя» для ИИ партнёра (driver_edo/, partner_keys, область driver_edo).

Запрос Syntony 14.12.2026, слово владельца 15.12.2026. Тесты чистые: ни базы, ни сети (настоящая база —
tests/test_driver_edo_postgres.py). Сторожится:

* статус месяца: ждёт подписи хотя бы один документ — «ждёт водителя»; «подписан» — только когда подписано всё;
* чей месяц: документы в Sapar сильнее даты; месяц до перехода — у прежнего провайдера; «не знаем» — null, а не
  «не на Sapar»;
* молчание источника — не ошибка: refresh failed и последние известные статусы, ответ в срок;
* «водителя нет» говорим, только когда это сказали и CRM, и Sapar;
* вход: ключ с областью, одна форма ответа, пределы, в журнале и логе — только четыре цифры ИИН;
* тестовые водители отвечают без источников и выдержат смену месяца.

ИИН выдуманы: дата рождения — в будущем.
"""

import json
import logging
import pathlib
import threading
import time
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from unittest import mock
from unittest.mock import MagicMock

from flask import Flask

from dial_list.activation_sources import SourceError
from driver_edo import routes, rules, samples, service, sources
from partner_keys import keys, scopes
from sign_links import iin as iin_rules

ROOT = pathlib.Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 15, 9, 30, tzinfo=timezone.utc)          # 14:30 по Алматы
NOV, OCT, SEP = date(2026, 11, 1), date(2026, 10, 1), date(2026, 9, 1)
IIN = '301231500103'                                              # по форме верный, не из тестовых водителей
AGO = NOW - timedelta(days=2)


def doc(status, signed=None):
    return {'Status': status, 'DocSignDateByDriver': signed, 'DriverFio': 'Тестов Тест', 'Sum': 1000}


WAITS = [doc('Подписано', '2026-12-05T04:00:00'), doc('НаПодписанииУВодителя')]
ALL_SIGNED = [doc('Подписано', '2026-12-05T04:00:00'), doc('Подписано', '2026-12-08T20:30:00.123')]


def entry(status, signed_at=None, checked_at=NOW):
    return {'status': status, 'signed_at': signed_at, 'checked_at': checked_at}


def info(provider='Sapar', since=None, previous=None, checked_at=NOW, since_read=True):
    return rules.provider_of([{'provider': provider, 'since': since, 'since_read': since_read,
                               'checked_at': checked_at, 'previous': previous}])


class MonthTests(unittest.TestCase):
    def test_three_closed_months_newest_first(self):
        self.assertEqual(rules.closed_months(NOW), [NOV, OCT, SEP])
        # Месяц меняется по Алматы: 31 декабря 19:30 UTC — там уже январь.
        self.assertEqual(rules.closed_months(datetime(2026, 12, 31, 19, 30, tzinfo=timezone.utc))[0], date(2026, 12, 1))
        self.assertEqual(rules.closed_months(datetime(2026, 2, 1, tzinfo=timezone.utc)),
                         [date(2026, 1, 1), date(2025, 12, 1), date(2025, 11, 1)])

    def test_one_unsigned_document_means_the_driver_has_something_to_sign(self):
        for documents, expected in (
                (ALL_SIGNED, 'signed'), (WAITS, 'waiting_driver'),
                ([doc('Подписано'), doc('НаПодписанииУЯндекса')], 'waiting_yandex'),
                ([doc('ИдетСохранениеФайла')], 'waiting_yandex'),
                ([doc('НеСформировано'), doc('НаПодписанииУВодителя')], 'waiting_driver'),
                ([doc('Подписано'), doc('НеСформировано')], 'not_created'),
                ([doc('Подписано'), doc('СрокПодписанияИстек')], 'expired'),
                ([doc('Подписано'), doc('Rejected')], 'rejected'), ([doc('Cancelled')], 'rejected'),
                ([doc('НовоеСлово')], 'not_signed'), ([], 'no_edo_record')):
            self.assertEqual(rules.act_status(documents), expected, documents)

    def test_the_date_is_the_last_signature_in_almaty(self):
        # 8 декабря 20:30 UTC — в Алматы уже 9-е.
        self.assertEqual(rules.act_entry(ALL_SIGNED, NOW), entry('signed', '2026-12-09'))
        # У «НаПодписанииУЯндекса» Sapar пишет время по Алматы (signing.LOCAL_TIME_STATUSES).
        self.assertEqual(rules.act_entry([doc('НаПодписанииУЯндекса', '2026-12-08T23:30:00')], NOW),
                         entry('waiting_yandex', '2026-12-08'))
        self.assertEqual(rules.act_entry([doc('Подписано')], NOW), entry('signed', None))
        # Время одной из подписей неизвестно — даты нет: последней могла быть как раз она.
        self.assertEqual(rules.act_entry(ALL_SIGNED + [doc('Подписано')], NOW), entry('signed', None))
        self.assertEqual(rules.act_entry(WAITS, NOW), entry('waiting_driver', None))


class ProviderTests(unittest.TestCase):
    def acts(self, entries, provider):
        return [(act['month'], act['provider'], act['status']) for act in rules.acts([NOV, OCT, SEP], entries, provider)]

    def test_the_example_of_the_partner(self):
        # «Перешёл на Sapar 1 ноября. АВР за ноябрь ждёт подписи, октябрь и сентябрь — у прежнего».
        entries = {NOV: entry('waiting_driver'), OCT: entry('no_edo_record'), SEP: entry('no_edo_record')}
        self.assertEqual(self.acts(entries, info(since=date(2026, 11, 1))), [
            ('2026-11', 'sapar', 'waiting_driver'), ('2026-10', 'previous', None), ('2026-09', 'previous', None)])

    def test_the_month_of_the_switch_belongs_to_sapar(self):
        entries = {month: entry('no_edo_record') for month in (NOV, OCT, SEP)}
        self.assertEqual(self.acts(entries, info(since=date(2026, 10, 20))), [
            ('2026-11', 'sapar', 'no_edo_record'), ('2026-10', 'sapar', 'no_edo_record'), ('2026-09', 'previous', None)])
        self.assertEqual(self.acts(entries, info(since=date(2026, 12, 1)))[0], ('2026-11', 'previous', None))

    def test_documents_in_sapar_are_stronger_than_the_date(self):
        entries = {NOV: entry('signed'), OCT: entry('signed'), SEP: entry('no_edo_record')}
        self.assertEqual(self.acts(entries, info(since=date(2026, 11, 10)))[1], ('2026-10', 'sapar', 'signed'))
        self.assertEqual(self.acts(entries, info('ЦНТ'))[0], ('2026-11', 'sapar', 'signed'))

    def test_not_on_sapar_is_not_the_same_as_unknown(self):
        entries = {month: entry('no_edo_record') for month in (NOV, OCT, SEP)}
        self.assertEqual({act[1:] for act in self.acts(entries, info('ЦНТ'))}, {('previous', None)})
        self.assertEqual({act[1:] for act in self.acts(entries, None)}, {(None, 'no_edo_record')})
        # У сотрудника парка провайдера нет вовсе — «прежнего» тоже.
        self.assertEqual({act[1:] for act in self.acts(entries, info(''))}, {(None, 'no_edo_record')})
        # На Sapar, но даты в карточке нет: раньше первого документа в Sapar не гадаем.
        entries[OCT] = entry('signed')
        self.assertEqual([act[1] for act in self.acts(entries, info())], ['sapar', 'sapar', None])
        self.assertEqual(rules.driver(None), {'on_sapar': None, 'sapar_since': None, 'previous_provider': None,
                                              'provider_checked_at': None})

    def test_a_month_sapar_did_not_answer_has_no_status(self):
        self.assertEqual(self.acts({OCT: entry('signed')}, info(since=date(2026, 10, 1))), [
            ('2026-11', 'sapar', None), ('2026-10', 'sapar', 'signed'), ('2026-09', 'previous', None)])

    def test_provider_is_the_latest_card_and_remembers_the_previous_one(self):
        cards = [{'provider': 'ЦНТ', 'since': None, 'since_read': False, 'checked_at': AGO, 'previous': None},
                 {'provider': 'Sapar', 'since': date(2026, 12, 5), 'since_read': True, 'checked_at': NOW, 'previous': None}]
        found = rules.provider_of(cards)
        self.assertEqual((found['on_sapar'], found['since'], found['previous']), (True, date(2026, 12, 5), 'ЦНТ'))
        self.assertEqual(info(previous='Payda')['previous'], 'Payda')
        self.assertIsNone(info()['previous'])
        # Не на Sapar: «прежний» — тот, у кого он сейчас; дату выбора чужого провайдера за переход не выдаём.
        other = info('Payda', since=date(2026, 10, 1))
        self.assertEqual((other['on_sapar'], other['since'], other['previous']), (False, None, 'Payda'))
        # Пустая карточка сотрудника парка не стирает провайдера с другого аккаунта.
        cards.append({'provider': '', 'since': None, 'since_read': True, 'checked_at': NOW + timedelta(1), 'previous': None})
        self.assertEqual(rules.provider_of(cards)['name'], 'Sapar')
        self.assertIsNone(rules.provider_of([]))

    def test_when_the_card_is_asked_again(self):
        fresh = rules.provider_is_fresh
        self.assertFalse(fresh(None, NOW, refresh=False))
        self.assertTrue(fresh(info(checked_at=AGO), NOW, refresh=True))
        self.assertFalse(fresh(info(checked_at=NOW - timedelta(days=8)), NOW, refresh=False))
        # Дату из карточки ещё не читали (записи до 10.12.2026).
        self.assertFalse(fresh(info(checked_at=NOW, since_read=False), NOW, refresh=False))
        # Кто не на Sapar, мог перейти сегодня.
        hour = NOW - timedelta(hours=1)
        self.assertTrue(fresh(info('ЦНТ', checked_at=hour), NOW, refresh=False))
        self.assertFalse(fresh(info('ЦНТ', checked_at=hour), NOW, refresh=True))


class _Store:
    """Двойник store и кеша карточек: состояние водителя в памяти."""

    def __init__(self, months=None, accounts=None, accounts_checked_at=None, cards=()):
        self.state = {'months': dict(months or {}), 'accounts': accounts, 'accounts_checked_at': accounts_checked_at}
        self.cards = {number: card for number, card in enumerate(cards)}
        self.saved_cards = []

    def patch(self):
        return [
            mock.patch.object(service.store, 'load',
                              lambda cursor, iin: dict(self.state, months=dict(self.state['months']))),
            mock.patch.object(service.store, 'touch', lambda cursor, iin: None),
            mock.patch.object(service.store, 'save_months',
                              lambda cursor, iin, entries: self.state['months'].update(entries)),
            mock.patch.object(service.store, 'save_accounts', self._accounts),
            mock.patch.object(service.store, 'load_cards',
                              lambda cursor, accounts: list(self.cards.values()) if accounts else []),
            mock.patch.object(service.edm_queries, 'save_card_providers', self._card)]

    def _accounts(self, cursor, iin, accounts):
        self.state.update(accounts=accounts, accounts_checked_at=NOW)

    def _card(self, cursor, rows):
        for driver_id, park_id, name, since in rows:
            self.saved_cards.append((driver_id, park_id, name, since))
            self.cards[driver_id] = {'provider': name, 'since': date.fromisoformat(since) if since else None,
                                     'since_read': True, 'checked_at': NOW, 'previous': None}


class ServiceTests(unittest.TestCase):
    ACCOUNTS = [('a' * 32, 'p' * 32), ('b' * 32, 'p' * 32), ('c' * 32, 'p' * 32)]

    def look(self, *, documents=None, accounts=ACCOUNTS, cards=None, stored=None, refresh=True, budget=5.0):
        self.store = stored or _Store()
        self.asked, self.carded = [], []

        def fetch(iin, month):
            self.asked.append(month)
            found = (documents or {}).get(month, [])
            if isinstance(found, Exception):
                raise found
            return found() if callable(found) else found

        crm, cabinet = MagicMock(), MagicMock()
        crm.accounts.side_effect = accounts if isinstance(accounts, Exception) else lambda iin: accounts
        answers = cards if cards is not None else {'a' * 32: ('Sapar', '2026-11-01')}

        def card(park_id, driver_id):
            self.carded.append(driver_id)
            found = answers if isinstance(answers, Exception) else answers.get(driver_id)
            if isinstance(found, Exception):
                raise found
            return found

        cabinet.card.side_effect = card
        db = MagicMock()

        @contextmanager
        def _get_cursor():
            yield object()

        db._get_cursor = _get_cursor
        for patch in self.store.patch():
            patch.start()
            self.addCleanup(patch.stop)
        self.crm = crm
        return service.DriverEdo(db, documents=fetch, crm=crm, cabinet=cabinet, now=lambda: NOW,
                                 budget=budget).look(IIN, refresh=refresh)

    def test_refresh_asks_sapar_now_and_answers_in_the_contract_shape(self):
        answer = self.look(documents={NOV: WAITS})
        self.assertEqual(answer, {
            'status': 'ok', 'refresh': 'done', 'refreshed_at': '2026-12-15T14:30:00+05:00',
            'driver': {'on_sapar': True, 'sapar_since': '2026-11-01', 'previous_provider': None,
                       'provider_checked_at': '2026-12-15T14:30:00+05:00'},
            'acts': [{'month': '2026-11', 'provider': 'sapar', 'status': 'waiting_driver', 'signed_at': None},
                     {'month': '2026-10', 'provider': 'previous', 'status': None, 'signed_at': None},
                     {'month': '2026-09', 'provider': 'previous', 'status': None, 'signed_at': None}]})
        self.assertEqual(sorted(self.asked), [SEP, OCT, NOV])
        self.assertEqual(self.store.saved_cards, [('a' * 32, 'p' * 32, 'Sapar', '2026-11-01')])
        # Ни ФИО, ни сумм: в ответе только договорные поля.
        self.assertNotIn('Тестов', json.dumps(answer, ensure_ascii=False))

    def test_without_refresh_the_last_known_statuses_are_enough(self):
        known = {month: entry('signed', '2026-12-01', AGO) for month in (NOV, OCT, SEP)}
        answer = self.look(refresh=False, stored=_Store(known))
        self.assertEqual((answer['refresh'], answer['refreshed_at']), ('skipped', '2026-12-13T14:30:00+05:00'))
        self.assertEqual(self.asked, [])
        # Первый вопрос о водителе или новый закрытый месяц: показать нечего — спрашиваем.
        answer = self.look(refresh=False, stored=_Store({OCT: entry('signed', checked_at=AGO)}), documents={NOV: WAITS})
        self.assertEqual((answer['refresh'], len(self.asked)), ('done', 3))

    def test_silent_sapar_means_failed_and_the_last_known_statuses(self):
        known = {NOV: entry('waiting_driver', None, AGO), OCT: entry('signed', '2026-11-10', AGO),
                 SEP: entry('signed', '2026-10-10', AGO)}
        silent = {month: SourceError('сеть') for month in (NOV, OCT, SEP)}
        answer = self.look(documents=silent, stored=_Store(known))
        self.assertEqual((answer['status'], answer['refresh'], answer['refreshed_at']),
                         ('ok', 'failed', '2026-12-13T14:30:00+05:00'))
        self.assertEqual([act['status'] for act in answer['acts']], ['waiting_driver', 'signed', 'signed'])
        # Ответили не все месяцы: это тоже failed, но ответившие — свежие, а срок — по самому давнему.
        answer = self.look(documents={NOV: ALL_SIGNED, OCT: SourceError('сеть'), SEP: []}, stored=_Store(known))
        self.assertEqual((answer['refresh'], answer['refreshed_at'], answer['acts'][0]['status']),
                         ('failed', '2026-12-13T14:30:00+05:00', 'signed'))
        # Совсем ничего не знаем — «повторить позже», а не «документов нет».
        answer = self.look(documents=silent)
        self.assertEqual(answer, {'status': 'error', 'refresh': 'failed', 'refreshed_at': None, 'driver': None, 'acts': []})

    def test_the_answer_is_given_in_time_whoever_is_slow(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        started = time.monotonic()
        with self.assertLogs('driver_edo.service', logging.WARNING) as logs:
            answer = self.look(documents={NOV: lambda: gate.wait(10) and []}, budget=0.4,
                               stored=_Store({NOV: entry('waiting_driver', checked_at=AGO)}))
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual((answer['refresh'], answer['acts'][0]['status']), ('failed', 'waiting_driver'))
        self.assertNotIn(IIN, '\n'.join(logs.output))

    def test_not_found_needs_both_crm_and_sapar(self):
        answer = self.look(accounts=[])
        self.assertEqual((answer['status'], answer['refresh'], answer['driver'], answer['acts']),
                         ('not_found', 'done', None, []))
        # В CRM нет, а документы в Sapar есть — водитель настоящий.
        self.assertEqual(self.look(accounts=[], documents={OCT: ALL_SIGNED})['status'], 'ok')
        # CRM молчит: «нет» сказать некому.
        answer = self.look(accounts=SourceError('CRM'))
        self.assertEqual((answer['status'], answer['driver']['on_sapar']), ('ok', None))
        self.assertEqual({act['provider'] for act in answer['acts']}, {None})
        # Прежнее «водителя нет» без нового ответа CRM — тоже не ответ.
        old = _Store(accounts=[], accounts_checked_at=NOW - timedelta(days=1))
        self.assertEqual(self.look(accounts=SourceError('CRM'), stored=old)['status'], 'ok')

    def test_the_card_is_asked_only_when_needed(self):
        known = {'provider': 'Sapar', 'since': date(2026, 10, 5), 'since_read': True, 'checked_at': AGO, 'previous': 'ЦНТ'}
        fresh = _Store(accounts=self.ACCOUNTS, accounts_checked_at=AGO, cards=[known])
        answer = self.look(stored=fresh)
        self.assertEqual((self.carded, self.crm.accounts.call_count), ([], 0))
        self.assertEqual((answer['driver']['sapar_since'], answer['driver']['previous_provider']), ('2026-10-05', 'ЦНТ'))

    def test_the_second_account_helps_when_the_first_has_no_card_or_no_provider(self):
        for first in (None, ('', '')):
            answer = self.look(cards={'a' * 32: first, 'b' * 32: ('Sapar', '2026-09-03')})
            self.assertEqual((self.carded, answer['driver']['sapar_since']), (['a' * 32, 'b' * 32], '2026-09-03'))
        # Но не весь список: лимит карточек у кабинета общий с выгрузками.
        self.look(cards={})
        self.assertEqual(len(self.carded), service.CARDS_PER_QUESTION)

    def test_a_silent_cabinet_leaves_what_the_cache_knows(self):
        old = {'provider': 'ЦНТ', 'since': None, 'since_read': True, 'checked_at': NOW - timedelta(days=3), 'previous': None}
        answer = self.look(cards=SourceError('429'), stored=_Store(cards=[old]))
        self.assertEqual((answer['status'], answer['driver']['on_sapar'], answer['driver']['previous_provider'],
                          answer['driver']['provider_checked_at']), ('ok', False, 'ЦНТ', '2026-12-12T14:30:00+05:00'))
        answer = self.look(cards=SourceError('429'))
        self.assertIsNone(answer['driver']['on_sapar'])


class SourceTests(unittest.TestCase):
    def test_sapar_silence_is_not_an_empty_list(self):
        with mock.patch.object(sources.sapar, 'driver_documents', return_value={
                'ok': False, 'yandex': [], 'park': [], 'error': 'таймаут', 'systemic': True}):
            with self.assertRaises(SourceError):
                sources.documents(IIN, NOV)
        with mock.patch.object(sources.sapar, 'driver_documents', return_value={
                'ok': True, 'yandex': WAITS, 'park': [doc('Signed')], 'error': None, 'systemic': False}) as call:
            self.assertEqual(sources.documents(IIN, NOV), WAITS)
        self.assertEqual(call.call_args.args, (IIN, 11, 2026))

    def test_accounts_are_ordered_by_who_can_have_a_provider(self):
        def account(number, **extra):
            return dict({'account_id': str(number) * 32, 'yandex_park_id': 'P' * 32, 'work_status': 'working',
                         'employment_type': 'selfemployed', 'is_archive': False, 'last_order_at': None}, **extra)
        crm = sources.Crm(config={'token': 't', 'url': 'https://crm.example.kz/api/partners/driver-info'})
        rows = [account(1, employment_type='park_employee', last_order_at='2026-12-14 10:00:00'),
                account(2, is_archive=True), account(3, last_order_at='2026-11-01 10:00:00'),
                account(4, last_order_at='2026-12-01 10:00:00'), account(5, yandex_park_id=None)]
        with mock.patch.object(crm, '_post', return_value={'accounts': rows}) as call:
            self.assertEqual([one[0][0] for one in crm.accounts(IIN)], ['4', '3', '2', '1'])
        self.assertEqual(call.call_args.args[:2], ('driver-search', {'iin': IIN}))
        with mock.patch.object(crm, '_post', return_value={'accounts': []}):
            self.assertEqual(crm.accounts(IIN), [])

    def test_the_crm_answer_is_read_wrapped_and_bare_but_never_guessed(self):
        found = {'accounts': [{'account_id': 'A' * 32, 'yandex_park_id': 'B' * 32}], 'drivers': []}

        def crm(status, payload):
            session = MagicMock()
            session.post.return_value.status_code = status
            session.post.return_value.json.return_value = payload
            return sources.Crm(config={'token': 't', 'url': 'https://crm.example.kz/api/partners/driver-info'}, session=session)
        for payload in ({'data': found}, found):
            client = crm(200, payload)
            self.assertEqual(client.accounts(IIN), [('a' * 32, 'b' * 32)])
            self.assertEqual(client._session.post.call_args.args[0], 'https://crm.example.kz/api/partners/driver-search')
        self.assertEqual(crm(404, {}).accounts(IIN), [])
        # Отказ и незнакомый ответ — «не узнали», а не «водителя нет».
        for status, payload in ((200, {'message': 'ok'}), (200, ['?']), (200, {'data': {'accounts': None}}), (429, {}),
                                (500, {}), (422, {})):
            with self.assertRaises(SourceError, msg=(status, payload)):
                crm(status, payload).accounts(IIN)

    def test_a_crm_answer_without_accounts_is_an_error(self):
        crm = sources.Crm(config={'token': 't', 'url': 'https://crm.example.kz/api/partners/driver-info'})
        with mock.patch.object(crm, '_post', return_value={'message': 'ok'}), self.assertRaises(SourceError):
            crm.accounts(IIN)

    def test_the_card_gives_the_provider_and_the_day_it_was_chosen(self):
        client = MagicMock()
        cabinet = sources.Cabinet(MagicMock(), make_client=lambda: client)
        client.driver_card.return_value = {'edm_provider': 'Sapar', 'edm_provider_changed_at': '2026-12-05'}
        self.assertEqual(cabinet.card('park', 'driver'), ('Sapar', '2026-12-05'))
        client.driver_card.return_value = None
        self.assertIsNone(cabinet.card('park', 'driver'))
        from fleet_edm.client import FleetAccessDenied, FleetError
        client.driver_card.side_effect = FleetAccessDenied('403')
        self.assertIsNone(cabinet.card('park', 'driver'))
        client.driver_card.side_effect = FleetError('429 Too Many Requests')
        with self.assertRaises(SourceError):
            cabinet.card('park', 'driver')

    def test_the_client_does_not_wait_out_the_cabinet(self):
        client = sources.Cabinet(MagicMock())._connect({'cookies': {'a': 'b'}, 'user_agent': 'ua'})
        self.assertTrue(client.THROTTLE_SPENDS_ATTEMPT)
        self.assertLessEqual(client._timeout, service.BUDGET_SEC)


KEY = 'otpk_' + 'k' * 40
URL = '/api/edo/external/driver'


class RouteTests(unittest.TestCase):
    KEY_ROW = {'id': 7, 'name': 'Syntony', 'mark': 'abcd1234', 'scopes': ['driver_edo']}

    def build(self, *, status='ok', look=None, **options):
        self.calls, self.notes = [], []

        def fake_look(iin, *, refresh):
            self.calls.append((iin, refresh))
            if isinstance(look, Exception):
                raise look
            if look is not None:
                return look(iin, refresh=refresh)
            return {'status': 'ok', 'refresh': 'done', 'refreshed_at': None, 'driver': rules.driver(None),
                    'acts': [{'month': '2026-11', 'provider': 'sapar', 'status': 'signed', 'signed_at': None},
                             {'month': '2026-10', 'provider': 'previous', 'status': None, 'signed_at': None}]}

        def lookup(db, value, *, scope):
            return (status, self.KEY_ROW) if value == KEY and scope == 'driver_edo' else ('unknown', None)

        for patch in (mock.patch.object(routes.partner_auth, 'lookup', lookup),
                      mock.patch.object(routes.partner_journal, 'record',
                                        lambda db, key, **fields: self.notes.append(fields))):
            patch.start()
            self.addCleanup(patch.stop)
        app = Flask(__name__)
        app.register_blueprint(routes.build_driver_edo_blueprint(
            db=MagicMock(), client_ip=lambda: '203.0.113.7', look=fake_look, environ={}, now=lambda: NOW, **options))
        return app.test_client()

    def post(self, client, body, key=KEY):
        data = body if isinstance(body, (str, bytes)) else json.dumps(body)
        return client.post(URL, data=data, content_type='application/json', headers={keys.HEADER: key} if key else {})

    def test_the_door_opens_only_with_the_key_and_the_scope(self):
        client = self.build()
        for key in (None, 'otpk_chuzhoy'):
            response = self.post(client, {'iin': IIN}, key=key)
            self.assertEqual((response.status_code, response.get_json()['code']), (401, 'EDO_API_UNAUTHORIZED'))
        for status, code, name in (('no_scope', 403, 'EDO_API_FORBIDDEN'), ('not_ready', 503, 'EDO_API_NOT_CONFIGURED'),
                                   ('revoked', 401, 'EDO_API_UNAUTHORIZED')):
            response = self.post(self.build(status=status), {'iin': IIN})
            self.assertEqual((response.status_code, response.get_json()['code']), (code, name))
        self.assertEqual((self.calls, self.notes), ([], []))

    def test_the_answer_is_the_service_answer_with_a_request_number(self):
        client = self.build()
        response = self.post(client, {'iin': '301231 500 103', 'refresh': True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(self.calls, [(IIN, True)])
        body = response.get_json()
        self.assertEqual(body['request_id'], self.notes[0]['request_id'])
        self.assertEqual((body['status'], body['refresh'], len(body['acts'])), ('ok', 'done', 2))
        self.post(client, {'iin': IIN})
        self.assertEqual(self.calls[-1], (IIN, False))

    def test_the_journal_and_the_log_never_carry_the_whole_iin(self):
        client = self.build()
        self.post(client, {'iin': IIN, 'refresh': True})
        note = self.notes[0]
        self.assertEqual((note['scope'], note['endpoint'], note['outcome'], note['http_status'], note['ip']),
                         ('driver_edo', URL, 'ok', 200, '203.0.113.7'))
        self.assertEqual(note['summary'], 'ЭДО водителя …0103: 2026-11 подписан, 2026-10 у прежнего провайдера')
        self.post(client, {'iin': samples.SAPAR_SILENT, 'refresh': True})
        self.assertTrue(self.notes[1]['summary'].endswith('Sapar ответил не полностью — остальное прежнее'))
        client = self.build(look=RuntimeError('сбой'))
        with self.assertLogs(level=logging.ERROR) as logs:
            response = self.post(client, {'iin': IIN})
        self.assertEqual((response.status_code, response.get_json()['code']), (500, 'EDO_API_FAILED'))
        self.assertEqual(self.notes[0]['outcome'], 'error')
        self.assertNotIn(IIN, json.dumps([note] + self.notes, ensure_ascii=False, default=str) + '\n'.join(logs.output))

    def test_not_an_iin_is_an_answer_not_an_error(self):
        client = self.build()
        for value, reason in (('', 'empty'), ('30123150010', 'length'), ('301231500104', 'checksum'),
                              ('30123150010x', 'digits'), ([1], 'empty'), (None, 'empty'), (True, 'empty')):
            response = self.post(client, {'iin': value})
            body = response.get_json()
            self.assertEqual((response.status_code, body['status'], body['reason'], body['driver'], body['acts']),
                             (200, 'invalid', reason, None, []), value)
            self.assertTrue(body['message'])
        self.assertEqual(self.calls, [])
        self.assertEqual({note['outcome'] for note in self.notes}, {'bad_request'})

    def test_a_leading_zero_lost_by_a_number_is_returned(self):
        client = self.build()
        base = next(value for value in ('0501015%04d' % n for n in range(1, 50)) if iin_rules._checksum(value) is not None)
        iin = base + str(iin_rules._checksum(base))
        self.post(client, {'iin': int(iin)})
        self.assertEqual(self.calls, [(iin, False)])

    def test_bad_requests(self):
        client = self.build()
        for body in ('не json'.encode(), '[]', '{}', {'iin': IIN, 'refresh': 'да'}, {'iin': IIN, 'refresh': 1},
                     '{"iin": "%s"}' % ('1' * 5000)):
            response = self.post(client, body)
            self.assertEqual((response.status_code, response.get_json()['code']), (400, 'EDO_API_BAD_REQUEST'), body)
        self.assertEqual(self.calls, [])

    def test_the_minute_limit(self):
        client = self.build(per_minute=1)
        self.assertEqual(self.post(client, {'iin': IIN}).status_code, 200)
        response = self.post(client, {'iin': IIN})
        self.assertEqual((response.status_code, response.get_json()['code']), (429, 'EDO_API_LIMIT'))
        self.assertTrue(int(response.headers['Retry-After']) >= 1)
        self.assertEqual(self.notes[-1]['outcome'], 'limit')

    def test_the_last_lane_is_busy_while_asked_and_free_afterwards(self):
        inside = []

        def nested(iin, *, refresh):
            # Второй вопрос приходит, пока идёт первый: место одно, и ждать его нельзя.
            inside.append(self.post(client, {'iin': IIN}).get_json()['code'])
            return service.empty('error', 'failed')

        client = self.build(look=nested, lanes=1)
        for _attempt in range(2):
            self.assertEqual(self.post(client, {'iin': IIN}).get_json()['status'], 'error')
        self.assertEqual(inside, ['EDO_API_BUSY', 'EDO_API_BUSY'])


    def test_sample_drivers_do_not_touch_the_service(self):
        client = self.build()
        body = self.post(client, {'iin': samples.WAITING, 'refresh': True}).get_json()
        self.assertEqual((body['test'], body['driver']['sapar_since'], self.calls), (True, '2026-11-01', []))
        self.assertTrue(self.notes[0]['details']['test'])


class SampleTests(unittest.TestCase):
    def test_sample_drivers_are_valid_iins_of_people_who_do_not_exist(self):
        for iin in samples.TITLES:
            self.assertTrue(iin_rules.is_valid(iin), iin)
            self.assertEqual((iin[:6], iin[6]), ('301231', '5'), iin)      # родится 31.12.2030

    def test_known_answers(self):
        def shown(iin, refresh):
            answer = samples.answer(iin, refresh=refresh, now=NOW)
            self.assertTrue(answer['test'])
            return answer['status'], answer['refresh'], [(act['provider'], act['status']) for act in answer['acts']]
        before = [('previous', None), ('previous', None)]
        self.assertEqual(shown(samples.NOT_FOUND, True), ('not_found', 'done', []))
        self.assertEqual(shown(samples.WAITING, True), ('ok', 'done', [('sapar', 'waiting_driver')] + before))
        self.assertEqual(shown(samples.SIGNS_ON_REFRESH, False), ('ok', 'skipped', [('sapar', 'waiting_driver')] + before))
        self.assertEqual(shown(samples.SIGNS_ON_REFRESH, True), ('ok', 'done', [('sapar', 'signed')] + before))
        self.assertEqual(shown(samples.NOT_ON_SAPAR, True), ('ok', 'done', [('previous', None)] + before))
        self.assertEqual(shown(samples.SAPAR_SILENT, True), ('ok', 'failed', [('sapar', 'waiting_driver')] + before))
        self.assertEqual(shown(samples.EXPIRED, True),
                         ('ok', 'done', [('sapar', 'expired'), ('sapar', 'signed'), ('sapar', 'signed')]))
        self.assertIsNone(samples.answer(IIN, refresh=True, now=NOW))

    def test_samples_have_the_same_shape_as_a_real_answer(self):
        real = service.empty('ok')
        for iin in samples.TITLES:
            for refresh in (True, False):
                answer = samples.answer(iin, refresh=refresh, now=NOW)
                self.assertEqual(set(answer) - {'test'}, set(real), iin)
                for act in answer['acts']:
                    self.assertEqual(set(act), {'month', 'provider', 'status', 'signed_at'})
                    self.assertEqual(act['signed_at'] is not None, act['status'] == 'signed', act)


class WiringTests(unittest.TestCase):
    def test_the_scope_is_a_switch_of_its_own(self):
        scope = scopes.BY_CODE['driver_edo']
        self.assertEqual((scope.title, scope.endpoints, scope.header), ('ЭДО водителя', ('POST ' + URL,), 'X-Api-Key'))

    def test_the_portal_registers_the_door_without_the_session(self):
        bot = (ROOT / 'bot_schedule2.py').read_text(encoding='utf-8-sig')
        start = bot.index('build_driver_edo_blueprint(db=db')
        call = bot[start:bot.index('\n', start)]
        self.assertIn('client_ip=_client_ip', call)
        self.assertNotIn('require_api_key', call)
        schema = (ROOT / 'db' / 'schema.py').read_text(encoding='utf-8')
        self.assertIn('self._init_driver_edo_schema_tx(cursor)', schema)
        retention = bot[bot.index('def _partner_keys_retention('):bot.index('async def run_partner_keys_retention_async')]
        self.assertIn('driver_edo_store.cleanup(cursor)', retention)

    def test_the_partner_document_is_the_whole_contract(self):
        doc = (ROOT / 'docs' / 'SYNTONY_DRIVER_EDO_API.md').read_text(encoding='utf-8')
        for token in (URL, keys.HEADER, 'refresh', 'request_id', 'Retry-After', 'EDO_API_BAD_REQUEST',
                      'EDO_API_UNAUTHORIZED', 'EDO_API_FORBIDDEN', 'EDO_API_LIMIT', 'EDO_API_BUSY', 'EDO_API_FAILED',
                      'EDO_API_NOT_CONFIGURED'):
            self.assertIn(token, doc, token)
        for status in rules.STATUSES + ('ok', 'not_found', 'invalid', 'error', 'done', 'skipped', 'failed',
                                        'sapar', 'previous'):
            self.assertIn('`%s`' % status, doc, status)
        for field in rules.driver(None):
            self.assertIn('`driver.%s`' % field, doc, field)
        for iin in samples.TITLES:
            self.assertIn('`%s`' % iin, doc, iin)
        for reason in iin_rules.ERRORS:
            self.assertIn('`%s`' % reason, doc, reason)
        self.assertIn('%d вызовов в минуту' % routes.DEFAULT_PER_MINUTE, doc)
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        for token in (URL, 'docs/SYNTONY_DRIVER_EDO_API.md', 'EDO_API_PER_MINUTE', 'EDO_API_LANES', 'driver_edo_states'):
            self.assertIn(token, readme, token)


if __name__ == '__main__':
    unittest.main()
