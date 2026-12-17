# -*- coding: utf-8 -*-
"""Звонки СЗоВ на оценку после переноса на FreePBX (18.12.2026): «Случайный звонок», «Деление звонков», выборка ИИ.

До переноса записи отдавал только Oktell, и с его выключением супервайзеру нечего было слушать. Настоящие функции
монолита, двойники — база, станция и Oktell. Люди и номера выдуманы.

Что сторожится:
* с суток переноса звонок берётся со станции, за дни до них — из Oktell; период через перенос — сначала станция;
* выключенный Oktell не останавливает перебор людей («Из АТС») и не спрашивается на каждого заново;
* «Деление звонков» добирает со станции и без Oktell, а оператора с обеих сторон считает один раз;
* прежний Oktell остаётся источником, если линию вернули (SZOV_LINE_MOVED_ON=0).
"""
import ast
import logging
import time
import unittest
from datetime import date, datetime, timedelta

from tests import source_cache

MOVED = date(2026, 12, 18)
SZOV_ID, TEZ_ID = 1, 2


def load(names, namespace):
    tree = source_cache.tree(source_cache.monolith_flat_path())
    body = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    assert sorted(node.name for node in body) == sorted(names)
    exec(compile(ast.Module(body=body, type_ignores=[]), '<szov-calls>', 'exec'), namespace)
    return namespace


class Answer(dict):
    """Ответ Flask: монолит читает из него машинный код отказа."""

    def get_json(self, silent=False):
        return dict(self)


def refused(code, status=404):
    return Answer(error='нет', code=code), status


class RandomCallTests(unittest.TestCase):
    PERSON = {'operator_id': 7, 'operator_name': 'Линейная Анна', 'requester_id': 1, 'incoming': True,
              'outgoing': False, 'count': 1}

    def pull(self, date_from, date_to, *, station=None, oktell=None, moved=MOVED, skip_until=0.0):
        self.asked = []
        good = Answer(status='success'), 200

        def source(name, answer):
            def ask(**kwargs):
                self.asked.append((name, kwargs['date_from'], kwargs['date_to'], kwargs.get('zone')))
                self.assertEqual(kwargs['operator_id'], 7)
                return answer or good
            return ask
        self.skip = {'until': skip_until}
        ns = load({'_szov_random_call', '_ai_qa_pull_response_code'}, {
            'datetime': datetime, 'timedelta': timedelta, 'time': time, 'jsonify': lambda body: Answer(body),
            '_szov_station_first_day': lambda: moved, '_szov_oktell_skip': self.skip,
            '_SZOV_OKTELL_SKIP_SECONDS': 600.0, '_szov_line_refusal': lambda params: 'Звонки до переноса — в Oktell',
            '_cdr_random_call': source('станция', station), '_oktell_random_call': source('oktell', oktell)})
        return ns['_szov_random_call'](date_from=date_from, date_to=date_to, **self.PERSON)

    def test_days_of_the_station(self):
        self.assertEqual(self.pull('2026-12-18', '2026-12-31')[1], 200)
        self.assertEqual(self.asked, [('станция', '2026-12-18', '2026-12-31', 'szov')])
        # Пусто на станции за её же дни — это «звонков нет», а не повод идти в Oktell.
        self.assertEqual(self.pull('2026-12-20', '2026-12-31', station=refused('empty_window'))[1], 404)
        self.assertEqual(len(self.asked), 1)

    def test_days_before_the_move(self):
        self.pull('2026-12-01', '2026-12-17')
        self.assertEqual(self.asked, [('oktell', '2026-12-01', '2026-12-17', None)])
        body, status = self.pull('2026-12-01', '2026-12-17', oktell=refused('', 502))
        self.assertEqual((body['error'], status), ('Звонки до переноса — в Oktell', 502))

    def test_period_through_the_move(self):
        self.pull('2026-12-31', '2026-12-01')                       # концы перепутаны
        self.assertEqual(self.asked, [('станция', '2026-12-18', '2026-12-31', 'szov')])
        for empty in (refused('empty_window'), refused('pool_exhausted'), refused('no_sip', 400)):
            self.assertEqual(self.pull('2026-12-01', '2026-12-31', station=empty)[1], 200)
            self.assertEqual(self.asked[1:], [('oktell', '2026-12-01', '2026-12-17', None)])
        # Отказ по делу (период длиннее предела) видит человек, а не Oktell.
        self.assertEqual(self.pull('2026-12-01', '2027-02-20', station=refused('', 400))[1], 400)
        self.assertEqual(len(self.asked), 1)

    def test_dead_oktell_does_not_stop_the_search_of_another_operator(self):
        """«Из АТС» перебирает людей и останавливается на отказе АТС: пустая станция обязана быть 404."""
        body, status = self.pull('2026-12-12', '2026-12-18', station=refused('empty_window'), oktell=refused('', 502))
        self.assertEqual((status, body['code']), (404, 'empty_window'))
        self.assertIn('Oktell', body['error'])
        self.assertGreater(self.skip['until'], time.time())
        self.pull('2026-12-12', '2026-12-18', station=refused('empty_window'), skip_until=time.time() + 60)
        self.assertEqual([name for name, *_rest in self.asked], ['станция'], 'следующий человек Oktell не ждёт')

    def test_line_returned_to_oktell(self):
        self.pull('2026-12-01', '2026-12-31', moved=None)
        self.assertEqual(self.asked, [('oktell', '2026-12-01', '2026-12-31', None)])

    def test_period_is_required(self):
        self.assertEqual(self.pull(None, '2026-12-31')[1], 400)
        self.assertEqual(self.asked, [])


class DistributionTests(unittest.TestCase):

    def run_sync(self, *, station=None, oktell=None, moved=MOVED, skip_until=0.0, months=('2026-12',), **kwargs):
        self.asked = []

        def source(name, answer):
            def ask(**call):
                self.asked.append((name, call.get('month'), call.get('szov_from'), call.get('department_id')))
                return answer
            return ask
        self.skip = {'until': skip_until}
        ns = load({'sync_szov_evaluation_calls', '_szov_evaluation_calls_message'}, {
            'time': time, 'logging': logging, 'dt_date': date, 'OKTELL_CALL_DISTRIBUTION_DEPARTMENT_CODE': 'szov',
            '_szov_station_first_day': lambda: moved, '_szov_oktell_skip': self.skip, '_SZOV_OKTELL_SKIP_SECONDS': 600.0,
            '_szov_line_refusal': lambda params: 'с %s' % params['start_day'],
            '_call_distribution_department_id_by_code': lambda code: SZOV_ID,
            '_oktell_eval_active_months': lambda *args: list(months),
            'sync_cdr_evaluation_calls': source('станция', station or {
                'status': 'success', 'added': 3, 'operators': 2, 'audio_pending': 3, 'filled': ['Анна', 'Болат'],
                'per_month': [{'month': '2026-12'}]}),
            'sync_oktell_evaluation_calls': source('oktell', oktell or {
                'status': 'success', 'added': 5, 'operators': 2, 'audio_ready': 5, 'filled': ['Анна', 'Вера'],
                'per_month': [{'month': '2026-12'}]})})
        self.message = ns['_szov_evaluation_calls_message']
        return ns['sync_szov_evaluation_calls'](**kwargs)

    def test_month_of_the_move_takes_both_sources(self):
        result = self.run_sync()
        self.assertEqual(self.asked, [('станция', '2026-12', MOVED, None), ('oktell', '2026-12', None, None)])
        self.assertEqual((result['added'], result['audio_pending'], result['audio_ready']), (8, 3, 5))
        self.assertEqual(result['operators'], 3, 'Анна добрана с обеих сторон — человек один')
        self.assertNotIn('filled', result)
        self.assertEqual(self.message(result), 'Пул звонков на оценку добран, записи приедут со станции')

    def test_dead_oktell_keeps_what_the_station_gave(self):
        result = self.run_sync(oktell={'status': 'failed', 'error': 'HTTP 500'})
        self.assertEqual((result['status'], result['added'], result['operators']), ('success', 3, 2))
        self.assertIn('Oktell не отвечает', self.message(result))
        self.assertGreater(self.skip['until'], time.time())
        self.run_sync(skip_until=time.time() + 60)
        self.assertEqual([item[0] for item in self.asked], ['станция'])

    def test_next_month_lives_without_oktell(self):
        result = self.run_sync(months=('2027-01',))
        self.assertEqual(self.asked, [('станция', '2027-01', MOVED, None)])
        self.assertIsNone(result['oktell'])

    def test_month_before_the_move(self):
        self.assertEqual(self.run_sync(months=('2026-11',))['added'], 5)
        self.assertEqual(self.asked, [('oktell', '2026-11', None, None)])
        result = self.run_sync(months=('2026-11',), oktell={'status': 'failed', 'error': 'HTTP 500'})
        self.assertEqual((result['status'], result['error']), ('failed', 'с 2026-11-01'))

    def test_another_department_and_a_returned_line_use_oktell_only(self):
        self.run_sync(department_id=TEZ_ID)
        self.assertEqual([item[0] for item in self.asked], ['oktell'])
        self.run_sync(department_id=SZOV_ID)
        self.assertEqual([item[0] for item in self.asked], ['станция', 'oktell'])
        self.run_sync(moved=None)
        self.assertEqual([item[0] for item in self.asked], ['oktell'])

    def test_locked_run_says_so(self):
        self.assertEqual(self.run_sync(months=('2027-01',), station={'status': 'skipped', 'reason': 'locked'}),
                         {'status': 'skipped', 'reason': 'locked'})


class DailySampleTests(unittest.TestCase):
    """Ежедневная выборка «ИИ-оценки» берёт день целиком из одного источника."""

    def test_source_is_chosen_by_the_day(self):
        asked = []
        ns = load({'_ai_qa_sample_szov_candidates', '_ai_qa_sample_szov_import'}, {
            '_szov_station_first_day': lambda: MOVED,
            '_ai_qa_sample_cdr_candidates': lambda day, szov=False: asked.append(('станция', szov)) or [],
            '_ai_qa_sample_oktell_candidates': lambda day: asked.append(('oktell', None)) or [],
            '_ai_qa_sample_cdr_import': lambda candidate: 'заказ мосту',
            '_ai_qa_sample_oktell_import': lambda candidate: 'скачана'})
        ns['_ai_qa_sample_szov_candidates'](MOVED)
        ns['_ai_qa_sample_szov_candidates'](MOVED - timedelta(days=1))
        self.assertEqual(asked, [('станция', True), ('oktell', None)])
        self.assertEqual(ns['_ai_qa_sample_szov_import']({'row': {'recording_url': 'http://x/q-3101.wav'}}), 'заказ мосту')
        self.assertEqual(ns['_ai_qa_sample_szov_import']({'row': {'dt_raw': '17.12.2026 10:00'}}), 'скачана')

    def test_recording_of_a_station_call_is_awaited_from_the_bridge(self):
        ns = load({'_ai_qa_sample_pbx_audio_state'}, {
            'db': type('Db', (), {'get_imported_call_audio': staticmethod(
                lambda item: {1: {'notes': 'aiqa:auto:cdr'}, 2: {'notes': 'aiqa:auto:oktell'}}[item])}),
            '_ai_qa_sample_cdr_audio_state': lambda item: 'заказ мосту',
            '_ensure_imported_call_audio': lambda item, rec: None})
        self.assertEqual(ns['_ai_qa_sample_pbx_audio_state'](1), 'заказ мосту')
        self.assertNotEqual(ns['_ai_qa_sample_pbx_audio_state'](2), 'заказ мосту')


class WiringTests(unittest.TestCase):

    def test_every_entry_goes_through_the_station(self):
        source = source_cache.read(source_cache.monolith_flat_path())
        self.assertIn("lambda: sync_szov_evaluation_calls(triggered_by='scheduler-after-status')", source)
        self.assertNotIn("lambda: sync_oktell_evaluation_calls(", source)
        self.assertEqual(source.count('= _oktell_random_call(') + source.count('return _oktell_random_call('), 1,
                         'мимо станции в Oktell ходит только обёртка СЗоВ')
        self.assertIn('candidates=_ai_qa_sample_szov_candidates', source)


if __name__ == '__main__':
    unittest.main()
