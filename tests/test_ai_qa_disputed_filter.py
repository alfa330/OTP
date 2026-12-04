"""«Спорные» в очереди ревью «ИИ-оценки» (IC-351).

Владелец 04.12.2026: «переключаешь на спорное, потом можно ввести процент
уверенности, ниже которого будут выходить результаты». Отбор — то же правило, что
ставит строке очереди метку «Спорное» (review_reasons → lowconf), только с порогом
на выбор: хотя бы один критерий, оценённый по тексту разговора, с уверенностью ИИ
не выше порога. Сервер отбирает в SQL (итоги дня считаются отдельным запросом с тем
же WHERE), метку ставит Python — поэтому их сверяем на одних и тех же карточках.

Сверка SQL с Python на настоящем Postgres — по желанию: AI_QA_DISPUTED_PG_PORT
(хост 127.0.0.1, пользователь PGUSER или postgres, пароль PGPASSWORD). Запрос не
трогает ни одной таблицы: карточка подставляется значением, база — служебная postgres.
"""
import itertools
import json
import os
import unittest

from call_qa import api, config
from call_qa.review import queue as review_queue

TRANSCRIPT = 'transcript'


def _crit(conf, source=TRANSCRIPT, ai='Correct'):
    return {'idx': 1, 'source': source, 'ai': ai, 'conf': conf, 'is_critical': False}


class NormaliseTests(unittest.TestCase):
    def test_disputed_without_number_takes_the_mark_threshold(self):
        self.assertEqual(api.normalise_list_filters({'disputed': 'yes'}), {'conf_max': 60})
        self.assertEqual(review_queue.disputed_ceiling_pct(), round(config.REVIEW_MODEL_CONF * 100))

    def test_number_is_clamped_to_zero_and_the_mark(self):
        cases = {'45': 45, '44.9': 44, 45: 45, '75': 60, '-5': 0, '0': 0, ' 50 ': 50}
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(
                    api.normalise_list_filters({'disputed': 'yes', 'conf_max': raw}),
                    {'conf_max': expected})

    def test_threshold_without_disputed_selects_nothing(self):
        # Панель шлёт порог только вместе с «Спорными»; одинокий порог — не отбор.
        self.assertEqual(api.normalise_list_filters({'conf_max': '45'}), {})
        self.assertEqual(api.normalise_list_filters({'disputed': '', 'conf_max': ''}), {})
        self.assertEqual(api.normalise_list_filters({'disputed': 'all'}), {})

    def test_garbage_is_400_not_a_silently_dropped_filter(self):
        for raw in ({'disputed': 'maybe'}, {'disputed': 'yes', 'conf_max': 'abc'},
                    {'disputed': 'yes', 'conf_max': 'inf'}, {'disputed': 'yes', 'conf_max': 'nan'},
                    {'conf_max': 'abc'}):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    api.normalise_list_filters(raw)


class PredicateTests(unittest.TestCase):
    def test_threshold_goes_into_sql_as_a_parameter(self):
        sql, params = api._list_filters_predicate(None, {'conf_max': 45})
        self.assertIn('jsonb_array_elements', sql)
        self.assertIn("crit->>'source' = 'transcript'", sql)
        self.assertIn('* 100 <= %s', sql)
        self.assertEqual(params, (45,))

    def test_no_threshold_no_condition(self):
        sql, params = api._list_filters_predicate(None, {'score_min': 10})
        self.assertNotIn('jsonb_array_elements', sql)
        self.assertEqual(params, (10,))

    def test_zero_is_a_threshold_not_an_absent_filter(self):
        sql, params = api._list_filters_predicate(None, {'conf_max': 0})
        self.assertIn('jsonb_array_elements', sql)
        self.assertEqual(params, (0,))

    def test_route_reads_both_keys_from_the_query_string(self):
        from tests import source_cache
        source = source_cache.read('bot_schedule2.py')
        reader = source[source.index('def _ai_qa_list_filters'):source.index('def api_ai_qa_filter_options')]
        for key in ("'disputed'", "'conf_max'"):
            self.assertIn(key, reader)


# Карточки для сверки правил: источники, пограничные значения и сломанные формы.
CARDS = [
    [],
    [_crit(None)],
    [_crit(0.95), _crit(0.9)],
    [_crit(0.6)],
    [_crit(0.6000000000000001)],
    [_crit(0.55), _crit(0.9)],
    [_crit(0.5, ai='Incorrect')],
    [_crit(0.45, ai='N/A')],
    [_crit(0.4)],
    [_crit(0.3)],
    [_crit(0)],
    [_crit(1)],
    [_crit(0.65), _crit(0.7)],
    [_crit(0.3, source='system_api'), _crit(0.9)],   # не по тексту — не в счёт
    [_crit(0.2, source='manual')],
    [_crit(None, source='system_api'), _crit(0.55)],
    [_crit(0.599)],
    [_crit(0.601)],
]
THRESHOLDS = (0, 30, 40, 45, 50, 55, 60)


class RuleParityTests(unittest.TestCase):
    def test_at_the_mark_threshold_filter_equals_the_mark(self):
        ceiling = review_queue.disputed_ceiling_pct()
        for criteria in CARDS:
            with self.subTest(criteria=criteria):
                self.assertEqual(review_queue.is_disputed(criteria, ceiling),
                                 'lowconf' in review_queue.review_reasons(criteria))

    def test_lower_threshold_only_narrows(self):
        for criteria in CARDS:
            hits = [review_queue.is_disputed(criteria, t) for t in THRESHOLDS]
            # Порог ниже — отбор у́же: однажды попав, разговор остаётся и при пороге выше.
            self.assertEqual(hits, sorted(hits), criteria)

    def test_boundary_is_inclusive_like_the_mark(self):
        self.assertTrue(review_queue.is_disputed([_crit(0.55)], 55))
        self.assertFalse(review_queue.is_disputed([_crit(0.55)], 50))
        self.assertTrue(review_queue.is_disputed([_crit(0.6)], 60))
        self.assertFalse(review_queue.is_disputed([_crit(0.6000000000000001)], 60))


PG_PORT = os.environ.get('AI_QA_DISPUTED_PG_PORT')


@unittest.skipUnless(PG_PORT, 'needs local PostgreSQL (AI_QA_DISPUTED_PG_PORT)')
class SqlMatchesPythonTests(unittest.TestCase):
    """Тот же _DISPUTED_SQL, что уходит в очередь, на карточке-значении: алиас rc тот же."""

    @classmethod
    def setUpClass(cls):
        import psycopg2
        cls.conn = psycopg2.connect(host='127.0.0.1', port=int(PG_PORT), dbname='postgres',
                                    user=os.environ.get('PGUSER', 'postgres'),
                                    password=os.environ.get('PGPASSWORD'))
        cls.conn.set_session(readonly=True, autocommit=True)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def _sql_hit(self, payload, threshold):
        with self.conn.cursor() as cur:
            cur.execute("SELECT EXISTS (SELECT 1 FROM (SELECT %s::jsonb AS payload) rc WHERE TRUE"
                        + api._DISPUTED_SQL + ")", (json.dumps(payload), threshold))
            return cur.fetchone()[0]

    def test_sql_and_python_agree_on_every_card_and_threshold(self):
        for criteria, threshold in itertools.product(CARDS, THRESHOLDS):
            with self.subTest(criteria=criteria, threshold=threshold):
                self.assertEqual(self._sql_hit({'criteria': criteria}, threshold),
                                 review_queue.is_disputed(criteria, threshold))

    def test_broken_card_shapes_do_not_break_the_query(self):
        # Как у _CRITERIA_FOR_REASONS: не массив — критериев нет, а не ошибка запроса.
        for payload in ({}, {'criteria': None}, {'criteria': {'idx': 1}}, {'criteria': 'x'},
                        {'criteria': [{'source': 'transcript', 'conf': 'высокая'}]},
                        {'criteria': [{'source': 'transcript', 'conf': True}]}):
            with self.subTest(payload=payload):
                self.assertFalse(self._sql_hit(payload, 60))


if __name__ == '__main__':
    unittest.main()
