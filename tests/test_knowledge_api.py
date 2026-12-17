# -*- coding: utf-8 -*-
"""Ручка знаний для партнёрского ИИ (knowledge_api): ключ, парк, фрагменты, журнал.

Что здесь сторожится и почему:

* **До ключа не делается ничего.** Нет ключа, неверный, отозванный — один ответ
  401 и ни одного обращения к поиску; ключ без области «Ручка знаний» — 403;
  схема ключей не развёрнута — 503.
* **Один парк на вызов.** Фрагменты про чужой парк не отдаются; общие и «все
  парки, кроме…» — отдаются (решения владельца 29.10.2026).
* **«Данных нет» — тоже ответ**: status no_data, вопрос уходит в «Вопросы
  операторов», в журнале — строка с question_id.
* **Журнал — строкой на вызов** (partner_keys), включая плохой запрос и предел.

Сети и базы нет: поиск подменяется, курсор — двойник. Ключи, их выпуск и
админка проверяются в tests/test_partner_keys.py.
"""

import ast
import copy
import json
import sys
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from flask import Flask
except ImportError:  # pragma: no cover
    Flask = None

from knowledge_api import catalog as knowledge_catalog  # noqa: E402
from knowledge_api import parks as park_match, ranking, routes  # noqa: E402
from knowledge_api import promotions as knowledge_promotions  # noqa: E402
from knowledge_api import search as knowledge_search  # noqa: E402
from knowledge_api.routes import build_knowledge_blueprint  # noqa: E402
from partner_keys import keys  # noqa: E402
from partner_keys import scopes as partner_scopes  # noqa: E402
from tests import source_cache

BOT = source_cache.monolith_flat_path()
README = ROOT / 'README.md'
DOC = ROOT / 'docs' / 'SYNTONY_KNOWLEDGE_API.md'

SEARCH_URL = '/api/knowledge/search'
# Ключ выдуман; настоящий живёт только в журнале выпуска.
KEY = 'otpk_FAKE-key-for-tests-0123456789-abcdefghijk'
KEY_ROW = (7, 'Syntony', keys.mark(KEY), ['knowledge'], 'operator', 1,
           'СЗоВ — Служба заботы о водителях', 'szov', 3, 'Админ', None, None, 5, None, None, None)
REVOKED_ROW = KEY_ROW[:13] + ('2026-10-29T10:00:00', 3, 'Админ')
OTHER_DOOR_ROW = KEY_ROW[:3] + (['sign_links'],) + KEY_ROW[4:]
PARK_ROW = (5, 'global', 'Global', None, 'active', 11)

PARKS = [
    {'id': 1, 'slug': 'itaxi', 'name': 'iTaxi'},
    {'id': 4, 'slug': 'chestnyy-taksopark', 'name': 'Честный'},
    {'id': 5, 'slug': 'global', 'name': 'Global'},
    {'id': 8, 'slug': 'halyk', 'name': 'Халык'},
    {'id': 12, 'slug': 'jana-taksi', 'name': 'Jana такси'},
    {'id': 13, 'slug': '2dongelek', 'name': '2dongelek'},
    {'id': 14, 'slug': 'tenge-taksi', 'name': 'Тенге Такси'},
    {'id': 16, 'slug': 'nol-taksi', 'name': 'Ноль такси'},
    {'id': 17, 'slug': 'itaxi-vip', 'name': 'iTaxi VIP'},
    {'id': 19, 'slug': 'centr-registraciy-regiony', 'name': 'Центр Регистраций (Регионы)'},
]


def article_row(**extra):
    row = {'chunk_id': 4812, 'article_id': 33, 'title': 'Все акции', 'slug': 'vse-akcii',
           'heading_path': 'Акции СМЗ > ВСЕ ПАРКИ', 'text': 'Парк: Все парки; Даты: ∞.',
           'requires_ack': False, 'score': 0.31, 'similarity': 0.84, 'found_by': [0, 1],
           'historical': False, 'park_match': 'all_parks'}
    row.update(extra)
    return row


def result(status='ok', fragments=None):
    rows = [article_row()] if fragments is None else fragments
    return {
        'status': status,
        'park': None if status == 'park_not_found' else {'id': 5, 'slug': 'global', 'name': 'Global'},
        'fragments': [knowledge_search.fragment(index, row) for index, row in enumerate(rows, 1)]
        if status == 'ok' else [],
        'notes': [], 'degraded': False, 'vector_error': None, 'branches': {},
        'perimeter': {'articles': 50, 'hash': 'x', 'space_id': 11} if status in ('ok', 'no_data') else None,
        'today': '2026-11-19' if status in ('ok', 'no_data') else None,
        'filtered': {'other_park': 3, 'relevance': 2} if status == 'ok' else {},
        'kb_version': 'a1b2c3d4e5f60718' if status in ('ok', 'no_data') else None,
    }


# ── Парк во фрагменте ───────────────────────────────────────────────────────────

class ParkMatcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matcher = park_match.ParkMatcher(PARKS)

    def classify(self, text, park_id=5):
        return self.matcher.classify(park_id, text)

    def test_requested_park_named_is_kept_even_next_to_others(self):
        self.assertEqual(self.classify('Таксопарк: Global; Номер WhatsApp: 77001234567'), 'named')
        self.assertEqual(self.classify('условия в Global и iTaxi VIP одинаковые'), 'named')
        self.assertEqual(self.classify('Парк: Глобал такси; Город: Алматы'), 'named')

    def test_only_other_parks_named_is_dropped(self):
        self.assertEqual(self.classify('№: 3; Парк: Jana Алматы; Город: Алматы'), 'other')
        self.assertEqual(self.classify('Парк: Tenge Taxi; Даты: ∞'), 'other')
        self.assertEqual(self.classify('от Anytime iTaxi — цена за день'), 'other')
        self.assertEqual(self.classify('Скрипт обзвона водителей таксопарка Ноль такси'), 'other')
        self.assertEqual(self.classify('Парк: 2Донгелек; Город: все'), 'other')

    def test_all_parks_and_exclusion_lists_are_handed_over_as_they_are(self):
        self.assertEqual(self.classify('Парк: Все парки, кроме Eki Dongelek, Anytime, Ноль такси'),
                         'all_parks')
        self.assertEqual(self.classify('ПАРКИ ПАРТНЕРЫ ТАКСИ ПРО Исключение 2Донгелек'), 'all_parks')
        self.assertEqual(self.classify('Таксопарки iGroup: 17 парков'), 'all_parks')

    def test_text_without_parks_is_general(self):
        self.assertEqual(self.classify('Как включить цепочку заказов в Яндекс Про'), 'general')

    def test_everyday_words_are_not_parks_without_park_context(self):
        self.assertEqual(self.classify('честный ответ оператора'), 'general')
        self.assertEqual(self.classify('Бонус 5000 тенге за 100 поездок'), 'general')
        self.assertEqual(self.classify('Пополнение через Halyk Bank или Kaspi'), 'general')
        self.assertEqual(self.classify('регионы Казахстана'), 'general')
        self.assertEqual(self.classify('Таксопарк: Халык; Номер WhatsApp: 7700'), 'other')
        self.assertEqual(self.classify('Парк: Честный; Город: Все города'), 'other')
        self.assertEqual(self.classify('Парк: Честный; Город: Все города', park_id=4), 'named')

    def test_longer_name_wins_over_its_prefix(self):
        self.assertEqual(self.matcher.mentions('условия iTaxi VIP'), {17: 'iTaxi VIP'})
        self.assertEqual(self.matcher.mentions('условия iTaxi'), {1: 'iTaxi'})

    def test_other_parks_in_the_question_are_named_for_the_note(self):
        self.assertEqual(self.matcher.others_in(5, 'Акции Jana и Global'), ['Jana такси'])
        self.assertEqual(self.matcher.others_in(5, 'Акции Global'), [])

    def test_normalize_keeps_positions(self):
        text = 'Парк: «Global» — Алматы!'
        self.assertEqual(len(park_match.normalize(text)), len(text))

    # Разбор журнала ключа Syntony 15.12.2026 — дословные тексты кусков с прода.
    QUICK_START = ('3. Предложения для новых и неактивных водителей «Быстрый старт» После '
                   'первых 20 поездок за 3 дня водитель получает бонус 5 000 ₸. 5 000 ₸ бонус за '
                   'поездки 20 поездок за первые 3 дня Акция недоступна для парков Eki Dongelek '
                   'и Tenge.')
    TENGE_AND_WEEK = ('Условия для новых водителей Tenge Для новых водителей парка Tenge '
                      'предусмотрен бонус 2 000 ₸ автоматически после регистрации. «Неделя без '
                      'комиссии парка» Водитель может получить одну неделю без комиссии парка. '
                      'Акция недоступна для парков Eki Dongelek, Anytime и Ноль такси.')

    def test_exclusion_list_without_all_parks_words_is_for_everyone_else(self):
        """«Акция недоступна для парков Eki Dongelek и Tenge» — акция всех остальных.
        Раньше кусок уходил ровно Tenge и Eki Dongelek, а Global и iTaxi не получали."""
        verdicts = {park_id: self.classify(self.QUICK_START, park_id=park_id)
                    for park_id in (1, 5, 12, 13, 14, 16)}
        self.assertEqual(verdicts, {1: 'all_parks', 5: 'all_parks', 12: 'all_parks',
                                    13: 'named', 14: 'named', 16: 'all_parks'})
        # Исключённый парк назван — кусок ему отдаётся, и ИИ партнёра видит «недоступна».
        self.assertEqual(self.classify(self.TENGE_AND_WEEK), 'all_parks')
        self.assertEqual(self.classify(self.TENGE_AND_WEEK, park_id=16), 'named')
        self.assertEqual(self.classify('Бонус не действует для водителей Jana такси'), 'all_parks')

    def test_exclusion_ends_with_its_sentence(self):
        """«кроме» про выходные парк не исключает, а исключение в одном предложении
        не делает чужим всё остальное."""
        self.assertEqual(self.classify('Бонус водителям Jana такси, кроме выходных'), 'other')
        self.assertEqual(self.classify('Работает в Jana такси. Скидка кроме субботы.'), 'other')

    def test_archive_label_over_rows_is_not_all_parks(self):
        """У строк таблицы решает поле «Парк:», а не подпись «ВСЕ ПАРКИ АРХИВ»:
        162 архивных фрагмента за вечер ушли партнёру как all_parks."""
        rows = ('Акции СМЗ\nВСЕ ПАРКИ АРХИВ\nФОКУС ГРУППА / СПЕЦ. ПРЕДЛОЖЕНИЯ\n'
                '№: 7; Парк: Tenge Taxi; Город: Все города; Название: 100 поездок 5000 тенге\n'
                '№: 9; Парк: Jana Taxi; Город: Все города; Название: 15000 тг за 300 поездок')
        heading = 'Акции СМЗ > ВСЕ ПАРКИ АРХИВ'
        self.assertEqual(self.matcher.classify(1, rows, title='Все акции', heading=heading), 'other')
        self.assertEqual(self.matcher.classify(12, rows, title='Все акции', heading=heading),
                         'named')
        shared = rows + '\n№: 1; Парк: Все парки, где есть Платный найм; Название: 100п -5к'
        self.assertEqual(self.matcher.classify(1, shared, heading=heading), 'all_parks')
        # Строка без парка в поле — общая: кусок отдаётся.
        loose = rows + '\n№: 1; Парк: Акция к 8 Марта. Участники: женщины-водители; Даты: март'
        self.assertEqual(self.matcher.classify(1, loose, heading=heading), 'general')

    def test_title_naming_another_park_still_drops_free_text(self):
        self.assertEqual(self.matcher.classify(5, 'Здравствуйте! Предложите бонус.',
                                               title='Скрипт обзвона таксопарка Ноль такси'),
                         'other')


# ── Поиск без базы ──────────────────────────────────────────────────────────────

class SearchHelpersTests(unittest.TestCase):
    def test_private_links_are_stripped_from_fragments(self):
        text = 'Инструкция (http://192.168.88.186:3000/ru/actions) и сайт https://taxi.yandex.kz/tariff'
        cleaned = knowledge_search.clean_text(text)
        self.assertNotIn('192.168', cleaned)
        self.assertIn('https://taxi.yandex.kz/tariff', cleaned)

    def test_fragment_names_branches_and_hides_negative_chunk_ids(self):
        item = knowledge_search.fragment(1, article_row(found_by=[0, 1, 4]))
        self.assertEqual(item['found_by'], ['words', 'meaning', 'directory'])
        self.assertEqual(item['kind'], 'article')
        self.assertEqual(item['chunk_id'], 4812)
        self.assertEqual(item['park_match'], 'all_parks')
        self.assertFalse(item['outdated'])
        directory = knowledge_search.fragment(2, article_row(chunk_id=-1, source_kind='office',
                                                             office={'id': 3, 'kind': 'partner',
                                                                     'partner_label': 'Брендирование'}))
        self.assertIsNone(directory['chunk_id'])
        self.assertEqual(directory['kind'], 'office')
        self.assertEqual(directory['office']['note'], 'Партнёрская точка, не офис таксопарка')

    def test_park_reads_stay_inside_the_key_spaces(self):
        """Граница пространства — в самом SQL (страж tests/test_wiki_directory_space.py)."""
        cursor = _Cursor(park_row=None)
        self.assertIsNone(knowledge_search.resolve_park(cursor, spaces=[11], park_id=5))
        text, params = cursor.calls[-1]
        self.assertIn('space_id = ANY(%(spaces)s)', text)
        self.assertEqual(params['spaces'], [11])
        self.assertIsNone(knowledge_search.resolve_park(cursor, spaces=[], park='global'))
        text, params = cursor.calls[-1]
        self.assertIn('space_id = ANY(%(spaces)s)', text)
        self.assertEqual(params['spaces'], [-1])

    def test_journal_keeps_references_but_not_text(self):
        journal = knowledge_search.journal_fragments([knowledge_search.fragment(1, article_row())])
        self.assertEqual(journal[0]['article_id'], 33)
        self.assertNotIn('text', journal[0])

    def test_offices_pass_the_park_sieve(self):
        rows = [
            {'source_kind': 'office', 'ref_id': 1, 'text': 'свой'},
            {'source_kind': 'office', 'ref_id': 2, 'text': 'чужой'},
            {'source_kind': 'office', 'ref_id': 3, 'text': 'общий'},
            {'source_kind': 'office', 'ref_id': 4, 'text': 'для всех'},
            {'source_kind': 'city', 'ref_id': 9, 'text': 'город'},
        ]
        offices = [
            {'id': 1, 'kind': 'park', 'all_parks': False, 'parks': [{'park_id': 5}]},
            {'id': 2, 'kind': 'park', 'all_parks': False, 'parks': [{'park_id': 12}]},
            {'id': 3, 'kind': 'partner', 'partner_label': 'Брендирование', 'all_parks': False, 'parks': []},
            {'id': 4, 'kind': 'park', 'all_parks': True, 'parks': []},
        ]
        kept = knowledge_search.narrow_offices(rows, offices, {'id': 5})
        self.assertEqual([row['ref_id'] for row in kept], [1, 3, 4, 9])
        self.assertEqual([row['park_match'] for row in kept], ['named', 'general', 'named', 'general'])
        self.assertEqual(kept[1]['office'], {'id': 3, 'kind': 'partner', 'partner_label': 'Брендирование'})


# ── Сборка ответа: материал помощника оператора ─────────────────────────────────

TODAY = date(2026, 11, 19)
SZOV_KEY = {'id': 7, 'name': 'Syntony', 'otp_role': 'operator', 'department_id': 1}
GLOBAL = {'id': 5, 'slug': 'global', 'name': 'Global', 'city': None, 'status': 'active', 'space_id': 11}
PERIMETER = {'article_ids': frozenset({33, 34, 35, 36, 37}), 'section_ids': frozenset(),
             'hash': 'h', 'read_count': 9}


class _RunPatches:
    """Подмена всего, что ходит в базу и к провайдеру, вокруг knowledge_search.run.

    Сборка справочников (routes_ai.directory_rows) остаётся настоящей, если
    не подменить её отдельно (directory=…)."""

    def __init__(self, test, *, articles=(), directory=None, classifier=(), park=GLOBAL,
                 promotions=(), words=None):
        self.test = test
        self.calls = {}
        self.words = words or {}
        self.patches = [
            patch.object(knowledge_search.perimeter, 'service_context', side_effect=self.context),
            patch.object(knowledge_search.perimeter, 'spaces', return_value=[11]),
            patch.object(knowledge_search.perimeter, 'scope', return_value=PERIMETER),
            patch.object(knowledge_search, 'resolve_park', return_value=dict(park)),
            patch.object(knowledge_search, 'load_parks',
                         return_value=[dict(item, status='active', space_id=11) for item in PARKS]),
            patch.object(knowledge_search.ai_retrieve, 'search_hybrid', side_effect=self.search),
            patch.object(knowledge_search.assistant, 'classifier_rows', side_effect=self.classifier),
            patch.object(knowledge_search.park_promotions, 'load',
                         return_value=[dict(item) for item in promotions]),
            patch.object(knowledge_search.catalog, 'base_version', return_value='a1b2c3d4e5f60718'),
            patch.object(knowledge_search, 'stamp_dates'),
        ]
        if directory is not None:
            self.patches.append(patch.object(knowledge_search.assistant, 'directory_rows',
                                             side_effect=self.directory))
        self.articles, self.directory_result, self.classifier_result = (
            list(articles), directory, list(classifier))

    def context(self, cursor, *, otp_role, department_id):
        self.calls['context'] = (otp_role, department_id)
        return {'user_id': 0, 'otp_role': otp_role, 'department_id': department_id}

    def search(self, cursor, *, article_ids, query, query_vector, limit, per_article, candidates,
               min_similarity):
        self.calls['search'] = {'article_ids': article_ids, 'query': query, 'limit': limit,
                                'per_article': per_article, 'candidates': candidates,
                                'min_similarity': min_similarity}
        self.calls['search_vector'] = query_vector
        return {'rows': [dict(row) for row in self.articles], 'branches': {'lexical': 1},
                'word_scores': dict(self.words), 'degraded': False}

    def directory(self, cursor, ctx, question, space_id, **kwargs):
        self.calls['directory'] = dict(kwargs, question=question, space_id=space_id)
        return [dict(row) for row in self.directory_result]

    def classifier(self, cursor, question, article_ids, *args, **kwargs):
        self.calls['classifier'] = article_ids
        return [dict(row) for row in self.classifier_result]

    def run(self, question, **kwargs):
        for item in self.patches:
            item.start()
        try:
            kwargs.setdefault('embed', lambda _q: None)
            return knowledge_search.run(MagicMock(), key=SZOV_KEY, question=question, park_id=5,
                                        on_date=TODAY, **kwargs)
        finally:
            for item in reversed(self.patches):
                item.stop()


class RunTests(unittest.TestCase):
    REGISTRATION = {'source_kind': 'registration', 'chunk_id': -3001, 'title': 'Города',
                    'heading_path': 'Рудный › Регистрация водителей', 'found_by': [4],
                    'text': 'Регистрация водителей из города Рудный, парк Global: …'}
    OFFICE = {'source_kind': 'office', 'chunk_id': -1, 'title': 'Офисы', 'ref_id': 3,
              'heading_path': 'Алматы › Офис', 'found_by': [4], 'text': 'Офис…',
              'park_match': 'general'}
    # Без park_match, как приходят из сборки: карточка встаёт после сита офисов.
    CARD = {'source_kind': 'park', 'chunk_id': -4001, 'title': 'Парки', 'heading_path': 'Global',
            'found_by': [4], 'text': 'Таксопарк «Global».\n(срок истёк 30.09.2026) акция до 30.09.2026'}
    CAR = {'source_kind': 'classifier', 'chunk_id': -2001, 'title': 'Классификатор авто',
           'heading_path': 'Toyota Camry', 'found_by': [4], 'text': 'Camry: Комфорт+ с 2019 г.'}

    def test_material_is_the_assistant_assembly_with_the_park_of_the_call(self):
        patches = _RunPatches(self, articles=[article_row()],
                              directory=[self.REGISTRATION, self.OFFICE, self.CARD],
                              classifier=[self.CAR])
        result = patches.run('Какие акции?', limit=3)
        self.assertEqual([(item['kind'], item['park_match']) for item in result['fragments']],
                         [('registration', 'named'), ('office', 'general'), ('park', 'named'),
                          ('classifier', 'general'), ('article', 'all_parks')])
        self.assertEqual([item['rank'] for item in result['fragments']], [1, 2, 3, 4, 5])
        call = patches.calls['directory']
        self.assertEqual(call['park'], {'id': 5, 'name': 'Global'})
        self.assertTrue(callable(call['narrow']))
        self.assertEqual((call['question'], call['space_id']), ('Какие акции?', 11))
        self.assertNotIn('history', call)
        self.assertEqual(result['today'], '2026-11-19')
        self.assertEqual((result['branches']['registration'], result['branches']['park'],
                          result['branches']['classifier']), (1, 1, 1))

    def test_rights_are_those_of_an_operator_of_the_key_department(self):
        """Ни статьи, ни классификатор не выходят за периметр оператора отдела
        ключа: владелец 19.11.2026 — «только для руководителей … не передавать»."""
        patches = _RunPatches(self, articles=[article_row()], directory=[], classifier=[self.CAR])
        patches.run('Какие акции?')
        self.assertEqual(patches.calls['context'], ('operator', 1))
        self.assertEqual(patches.calls['search']['article_ids'], PERIMETER['article_ids'])
        self.assertEqual(patches.calls['classifier'], PERIMETER['article_ids'])
        # Пул — без потолка на статью: потолок встаёт после сита и свежести.
        self.assertEqual((patches.calls['search']['limit'], patches.calls['search']['per_article'],
                          patches.calls['search']['candidates'],
                          patches.calls['search']['min_similarity']),
                         (knowledge_search.POOL, knowledge_search.POOL,
                          knowledge_search.CANDIDATES, ranking.CANDIDATE_FLOOR))

    def test_perimeter_is_the_assistant_one_without_master_key(self):
        source = (ROOT / 'knowledge_api' / 'perimeter.py').read_text(encoding='utf-8')
        self.assertIn('wiki_perimeter.assistant_perimeter(cursor, ctx, space_id)', source)
        self.assertNotIn('master_key=True', source)
        tree = ast.parse((ROOT / 'knowledge_api' / 'search.py').read_text(encoding='utf-8'))
        names = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
        names |= {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        # «Списки Байги» (ФИО, ВУ, доход водителей) ручка не читает ни под каким видом.
        self.assertFalse({'baiga_rows', 'baiga_assistant', 'baiga'} & names)

    def test_articles_about_other_parks_are_dropped(self):
        rows = [article_row(chunk_id=1, heading_path='Бонусы', text='№: 3; Парк: Jana Алматы; бонус'),
                article_row(chunk_id=2, heading_path='Бонусы', text='Таксопарк: Global; бонус 5000'),
                article_row(chunk_id=3, text='Как включить цепочку заказов', heading_path='Цепочка'),
                article_row(chunk_id=4, heading_path='Бонусы', text='Парк: Все парки, кроме Ноль такси'),
                article_row(chunk_id=5, heading_path='Бонусы', text='без опоры', found_by=[1],
                            similarity=0.5)]
        result = _RunPatches(self, articles=rows, directory=[]).run('бонусы')
        kept = [(item['chunk_id'], item['park_match']) for item in result['fragments']]
        self.assertEqual(kept, [(2, 'named'), (3, 'general'), (4, 'all_parks')])
        self.assertEqual(result['branches']['dropped_other_park'], 1)

    def test_freshness_is_the_assistant_rule(self):
        """Правило свежести — помощника (wiki/ai/currency.py), но недействующее ручка
        не отдаёт: архив и кусок, где прошли все сроки, выпадают; кусок, где истекла
        часть сроков, остаётся с пометкой."""
        # Куски разных статей: потолок «три на статью» здесь ни при чём.
        rows = [article_row(chunk_id=1, article_id=33, historical=True, text='Парк: Global; акция'),
                article_row(chunk_id=2, article_id=34, title='Архивные акции', text='Парк: Global'),
                article_row(chunk_id=3, article_id=35, text='Парк: Global; Даты: по 30.09.2026'),
                article_row(chunk_id=4, article_id=36, text='Парк: Global; Даты: по 30.09.2026\n'
                                                            'Парк: Global; Даты: по 31.12.2026'),
                article_row(chunk_id=5, article_id=37, text='Парк: Global; Даты: по 31.12.2026')]
        result = _RunPatches(self, articles=rows, directory=[self.CARD]).run('акции', limit=10)
        marks = {item['chunk_id'] or item['kind']: (item['outdated'], item['outdated_note'])
                 for item in result['fragments']}
        self.assertFalse({1, 2, 3} & set(marks))
        self.assertEqual(result['branches']['dropped_outdated'], 3)
        # Истекла часть сроков: фрагмент живой, пометка просит сверить даты.
        self.assertFalse(marks[4][0])
        self.assertIn('ЧАСТЬ СРОКОВ ИСТЕКЛА, последний 30.09.2026', marks[4][1])
        self.assertEqual(marks[5], (False, None))
        # Карточка парка — живые данные; истёкшую строку она помечает сама.
        self.assertEqual(marks['park'], (False, None))
        # Пометки ставит то же правило, по которому куски выпали.
        self.assertEqual(knowledge_search.fragment(1, rows[0], TODAY)['outdated_note'],
                         'АРХИВ — сведения уже не действуют')
        self.assertEqual(knowledge_search.fragment(1, rows[1], TODAY)['outdated_note'],
                         'АРХИВ — сведения уже не действуют')
        self.assertEqual(knowledge_search.fragment(1, rows[2], TODAY)['outdated_note'],
                         'СРОК ИСТЁК 30.09.2026')

    # Разбор 15.12.2026: на «бонус 5000 тенге за 20 поездок» верх выдачи занимали
    # куски «ВСЕ ПАРКИ АРХИВ», а три места статьи — архивные строки чужих парков.
    # Владелец 16.12.2026: «вытесним с данной ручки архивные, так как это же не
    # актуальные данные» — недействующее ручка не отдаёт вовсе.
    ARCHIVE = 'Акции СМЗ > ВСЕ ПАРКИ АРХИВ'
    CURRENT = 'Розыгрыши Такси.Про 2026 > Актуальные акции 2026'

    def test_archive_is_not_handed_over(self):
        rows = [article_row(chunk_id=1, heading_path=self.ARCHIVE, similarity=0.81,
                            text='№: 2; Парк: Все парки; Название: 100 поездок - 5.000тг'),
                article_row(chunk_id=2, article_id=34, heading_path='Бонусы', similarity=0.80,
                            text='Бонус 5000 за 20 поездок', title='Бонусы'),
                article_row(chunk_id=3, heading_path=self.CURRENT, similarity=0.78,
                            text='№: 1; Парк: Все таксопарки, кроме Tenge; Название: Быстрый старт')]
        result = _RunPatches(self, articles=rows, directory=[]).run('бонус 5000 за 20 поездок')
        self.assertEqual([(item['chunk_id'], item['outdated']) for item in result['fragments']],
                         [(2, False), (3, False)])
        self.assertEqual(result['branches']['dropped_outdated'], 1)

    def test_archive_is_dropped_even_for_a_question_about_the_past(self):
        """Без исключения для «была ли …»: водителю про прошлое ответит оператор."""
        rows = [article_row(chunk_id=1, heading_path=self.ARCHIVE, similarity=0.81,
                            text='№: 15; Парк: Все парки; Название: Лимонопад'),
                article_row(chunk_id=3, heading_path=self.CURRENT, similarity=0.78,
                            text='№: 1; Парк: Все парки; Название: Быстрый старт')]
        for question in ('А была ли акция Лимонопад?', 'Какие акции были раньше, в архиве?'):
            with self.subTest(question):
                result = _RunPatches(self, articles=rows, directory=[]).run(question)
                self.assertEqual([item['chunk_id'] for item in result['fragments']], [3])

    def test_only_archive_found_is_no_data(self):
        rows = [article_row(chunk_id=1, heading_path=self.ARCHIVE,
                            text='№: 15; Парк: Все парки; Название: Лимонопад')]
        result = _RunPatches(self, articles=rows, directory=[]).run('Лимонопад')
        self.assertEqual((result['status'], result['fragments']), ('no_data', []))

    def test_article_places_are_counted_after_the_sieve_and_freshness(self):
        """Впереди действующих кусков статьи — три архивных куска чужих парков и три
        общих архивных: первые выбрасывает сито, вторые — свежесть, и места статьи
        достаются действующим. Потолок — четыре (ranking.PER_ARTICLE)."""
        foreign = [article_row(chunk_id=index, heading_path=self.ARCHIVE, similarity=0.82,
                               text='№: %d; Парк: Jana Taxi; Название: 300 поездок' % index)
                   for index in (1, 2, 3)]
        shared_archive = [article_row(chunk_id=index, heading_path=self.ARCHIVE, similarity=0.81,
                                      text='№: %d; Парк: Все парки; Название: 100 поездок' % index)
                          for index in (4, 5, 6)]
        current = [article_row(chunk_id=index, heading_path=self.CURRENT, similarity=0.76,
                               text='№: %d; Парк: Все парки, кроме Tenge; Название: Быстрый старт'
                                    % index)
                   for index in (7, 8, 9, 10, 11)]
        result = _RunPatches(self, articles=foreign + shared_archive + current,
                             directory=[]).run('20 поездок 5000')
        self.assertEqual([item['chunk_id'] for item in result['fragments']], [7, 8, 9, 10])
        self.assertEqual((result['branches']['dropped_other_park'],
                          result['branches']['dropped_outdated']), (3, 3))
        self.assertEqual(result['filtered'], {'other_park': 3, 'outdated': 3, 'per_article': 1})

    def test_expired_lines_of_the_park_card_are_not_handed_over(self):
        """Строку описания с прошедшим сроком карточка помечает «(срок истёк …)»
        (park_cards._dated) — помощнику, а ручке она не нужна вовсе. Карточка
        собрана настоящим park_cards.card_text: сменится вид пометки — тест упадёт."""
        from wiki import park_cards
        text = park_cards.card_text(
            {'id': 5, 'name': 'Global', 'commission': 3,
             'description': 'Розыгрыш авто до 30.09.2026.\nВывод средств без комиссии.'},
            on_date=TODAY)
        self.assertIn('(срок истёк 30.09.2026)', text)
        card = dict(self.CARD, text=text)
        result = _RunPatches(self, articles=[], directory=[card]).run('акции global')
        handed = result['fragments'][0]['text']
        self.assertNotIn('срок истёк', handed)
        self.assertNotIn('Розыгрыш авто', handed)
        for kept in ('Таксопарк «Global».', 'Комиссия парка Global', 'Вывод средств без комиссии.'):
            self.assertIn(kept, handed)

    def test_no_fragments_is_no_data(self):
        result = _RunPatches(self, articles=[], directory=[]).run('есть ли парковка у офиса?')
        self.assertEqual((result['status'], result['fragments']), ('no_data', []))
        self.assertEqual(result['perimeter']['space_id'], 11)


class OfficeSieveTests(unittest.TestCase):
    """Сито офисов стоит ДО решения «на вопрос уже ответили офисы» (routes_ai):
    выброшенный чужой офис не должен снимать карточку парка."""

    OTHER_OFFICE = {'source_kind': 'office', 'chunk_id': -1, 'ref_id': 2, 'title': 'Офисы',
                    'heading_path': 'Алматы › Jana', 'text': 'Офис Jana', 'found_by': [4]}

    def test_foreign_office_is_dropped_before_the_card_decision(self):
        cursor = MagicMock()
        seen = {}

        def park_rows(*args, **kwargs):
            seen.update(kwargs)
            return [dict(RunTests.CARD)]

        offices = [{'id': 2, 'kind': 'park', 'all_parks': False, 'parks': [{'park_id': 12}]}]
        with patch.object(knowledge_search.assistant.wiki_registration, 'ai_rows', return_value=[]), \
             patch.object(knowledge_search.assistant.wiki_directory, 'ai_rows',
                          return_value=[dict(self.OTHER_OFFICE)]), \
             patch.object(knowledge_search.assistant.wiki_park_cards, 'ai_rows', side_effect=park_rows), \
             patch.object(knowledge_search.wiki_offices, 'list_offices', return_value=offices):
            found = knowledge_search.assistant.directory_rows(
                cursor, {}, 'где офис', 11, park={'id': 5, 'name': 'Global'},
                narrow=knowledge_search.office_sieve(cursor, 11, GLOBAL))
        self.assertEqual([row['source_kind'] for row in found], ['park'])
        self.assertEqual(seen['answered'], set())
        self.assertEqual(seen['park'], {'id': 5, 'name': 'Global'})

    def test_unreadable_offices_are_not_handed_over(self):
        cursor = MagicMock()
        rows = [dict(self.OTHER_OFFICE), dict(RunTests.REGISTRATION)]
        with patch.object(knowledge_search.wiki_offices, 'list_offices',
                          side_effect=RuntimeError('база')), \
             patch.object(knowledge_search.logging, 'exception'):
            kept = knowledge_search.office_sieve(cursor, 11, GLOBAL)(rows)
        self.assertEqual([(row['source_kind'], row['park_match']) for row in kept],
                         [('registration', 'named')])
        statements = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertIn('ROLLBACK TO SAVEPOINT knowledge_offices', statements)


class OfficeSummaryTests(unittest.TestCase):
    """Сводка «Все офисы» (вопрос про офисы без города) для парка, известного
    заранее: его офисы и общие, офисов только чужих парков нет. Нашёл сквозной
    прогон на стенде 19.11.2026: партнёру Global уходил адрес офиса Jana —
    строка сводки шла мимо сита narrow_offices."""

    OFFICES = [
        {'id': 1, 'name': 'Офис Global', 'city': 'Алматы', 'address': 'Абая, 10', 'kind': 'park',
         'all_parks': False, 'parks': [{'park_id': 5}], 'schedule': None},
        {'id': 2, 'name': 'Офис Jana', 'city': 'Алматы', 'address': 'Сейфуллина, 5', 'kind': 'park',
         'all_parks': False, 'parks': [{'park_id': 12}], 'schedule': None},
        {'id': 3, 'name': 'Общий офис', 'city': 'Астана', 'address': 'Мира, 1', 'kind': 'park',
         'all_parks': False, 'parks': [], 'schedule': None},
        {'id': 4, 'name': 'Офис всех парков', 'city': 'Шымкент', 'address': 'Тауке хана, 2',
         'kind': 'park', 'all_parks': True, 'parks': [], 'schedule': None},
    ]

    def summary(self, named_parks):
        from datetime import datetime
        from wiki import directory as wiki_directory
        rows = wiki_directory.build_ai_rows(
            wiki_directory.analyze_question('где офис?'), space={'id': 11, 'offices': True,
                                                               'cities': True},
            offices=self.OFFICES, cities=[], parks=[{'id': 5, 'name': 'Global'},
                                                    {'id': 12, 'name': 'Jana такси'}],
            day=TODAY, now=datetime(2026, 11, 19, 12, 0), named_parks=named_parks)
        self.assertEqual([row['source_kind'] for row in rows], ['offices'])
        return rows[0]['text']

    def test_partner_summary_has_no_offices_of_other_parks(self):
        text = self.summary([{'id': 5, 'name': 'Global'}])
        for name in ('Офис Global', 'Общий офис', 'Офис всех парков'):
            self.assertIn(name, text)
        self.assertNotIn('Офис Jana', text)
        self.assertNotIn('Сейфуллина', text)

    def test_assistant_summary_keeps_every_office(self):
        self.assertIn('Офис Jana', self.summary(None))


class AssistantParityTests(unittest.TestCase):
    """Тот же материал, что помощник даёт оператору (владелец 19.11.2026), — на
    настоящей сборке routes_ai.directory_rows: регистрация и «Парки» читают
    справочники тестов wiki, база подменена только на их входе."""

    @classmethod
    def setUpClass(cls):
        import test_wiki_park_cards as cards_data
        import test_wiki_registration as registration_data
        cls.cards = cards_data
        cls.registration = registration_data

    def assembled(self, question, *, park=None):
        """(строки ручки, строки помощника) на одном вопросе."""
        from wiki import directory as wiki_directory
        from wiki import park_cards, registration
        from wiki import parks as wiki_parks

        def space(_cursor, _ctx, requested, tabs=wiki_directory.DIRECTORY_TABS):
            return dict({'id': requested}, **{tab: True for tab in tabs})

        details = {key: value for key, value in self.cards.CATALOG.items() if key != 'parks'}
        with patch.object(wiki_directory, 'directory_space', side_effect=space), \
             patch.object(wiki_directory, 'ai_rows', return_value=[]), \
             patch.object(registration, 'load', return_value=self.registration.CATALOG), \
             patch.object(wiki_parks, 'list_parks', return_value=self.cards.PARKS), \
             patch.object(park_cards, 'load_details', return_value=details), \
             patch.object(park_cards.currency, 'today', return_value=self.cards.DAY):
            cursor = MagicMock()
            partner = knowledge_search.assistant.directory_rows(
                cursor, {}, question, 11, park=park,
                narrow=knowledge_search.office_sieve(cursor, 11, park))
            operator = knowledge_search.assistant.directory_rows(cursor, {}, question, 11)
        return partner, operator

    def test_registration_text_is_the_assistant_one(self):
        partner, _ = self.assembled('куда зарегистрироваться, я из рудного',
                                    park={'id': 1, 'name': 'iTaxi'})
        _, operator = self.assembled('куда зарегать водителя айтакси если он обращается с рудного')
        self.assertEqual([row['source_kind'] for row in partner], ['registration'])
        self.assertEqual(partner[0]['text'], operator[0]['text'])
        self.assertEqual(partner[0]['park_match'], 'named')
        self.assertIn('регистрировать в городе Костанай', partner[0]['text'])

    def test_park_card_text_is_the_assistant_one(self):
        partner, _ = self.assembled('какая комиссия при выводе?', park={'id': 4, 'name': 'Честный'})
        _, operator = self.assembled('какая комиссия при выводе в парке честный')
        self.assertEqual([row['source_kind'] for row in partner], ['park'])
        self.assertEqual(partner[0]['text'], operator[0]['text'])
        self.assertIn('При снятии суммы от 1000тг до 10 000тг', partner[0]['text'])

    def test_no_summary_of_all_parks_for_the_partner(self):
        partner, operator = self.assembled('комиссия всех парков', park={'id': 5, 'name': 'Global'})
        self.assertEqual(operator[0]['heading_path'], 'Все парки')
        self.assertEqual([row['heading_path'] for row in partner], ['Global'])
        self.assertNotIn('iTaxi', partner[0]['text'])


class RateLimiterTests(unittest.TestCase):
    def test_minute_window_refuses_the_extra_call_and_names_the_wait(self):
        clock = {'now': 100.0}
        limiter = routes.RateLimiter(2, clock=lambda: clock['now'])
        self.assertEqual(limiter.allow(7), (True, 0))
        self.assertEqual(limiter.allow(7), (True, 0))
        allowed, wait = limiter.allow(7)
        self.assertFalse(allowed)
        self.assertGreaterEqual(wait, 1)
        self.assertEqual(limiter.allow(8), (True, 0))  # другой ключ — своя минута
        clock['now'] += 61
        self.assertEqual(limiter.allow(7), (True, 0))


# ── Курсор-двойник и сборка ручки ───────────────────────────────────────────────

class _Cursor:
    """Помнит SQL и параметры; отвечает на то, что ручка спрашивает у базы."""

    def __init__(self, *, ready=True, key_row=KEY_ROW, park_row=PARK_ROW):
        self.calls = []
        self.ready = ready
        self.key_row = key_row
        self.park_row = park_row
        self._one = None
        self._all = []

    def execute(self, sql, params=None):
        text = ' '.join(str(sql).split())
        self.calls.append((text, params))
        self._one, self._all = None, []
        if 'to_regclass' in text:
            self._one = (self.ready,)
        elif 'FROM partner_keys k' in text and 'WHERE k.key_hash' in text:
            self._one = self.key_row if params and params[0] == keys.digest(KEY) else None
        elif 'FROM wiki_taxi_parks' in text and 'WHERE id = %(id)s' in text:
            self._one = self.park_row if params and params['id'] == 5 else None
        elif 'FROM wiki_taxi_parks' in text and 'lower(slug)' in text:
            self._one = self.park_row if params and params['value'].lower() == 'global' else None
        elif text.startswith('INSERT INTO partner_key_calls'):
            self._one = (101,)

    def fetchone(self):
        return self._one

    def fetchall(self):
        return list(self._all)

    @property
    def rowcount(self):
        return 1

    def journal(self):
        return [params for text, params in self.calls if text.startswith('INSERT INTO partner_key_calls')]

    def touched(self):
        return [params for text, params in self.calls
                if text.startswith('UPDATE partner_keys') and 'calls_count' in text]


# ── Список статей: строки, версия, двойник модуля ───────────────────────────────

PORTAL = 'https://icorehub.kz'
PLACE_COMMON = knowledge_catalog.place(8, ['Общий отдел', 'Общий сотрудник'])
PLACE_OPERATOR = knowledge_catalog.place(
    4, ['Коммерческий отдел', 'Коммерческий директор', 'СЗоВ', 'Руководитель группы',
        'Супервайзер', 'Оператор'])


def catalog_row(**extra):
    row = {'id': 33, 'slug': 'vse-akcii', 'title': 'Все акции', 'status': 'published',
           'historical': False, 'updated_at': datetime(2026, 10, 28, 10, 33, 26, 595676)}
    row.update(extra)
    return row


def catalog_item(**extra):
    places = extra.pop('places', [PLACE_COMMON])
    return knowledge_catalog.item(catalog_row(**extra), places, PORTAL)


DOCUMENT = {'version': 'v1abc', 'generated_at': '2026-12-09T15:15:33.363+05:00', 'count': 1,
            'articles': [catalog_item()]}
ARTICLE = dict(catalog_item(), text='# Акции\n\n- ✕ Не действует')


class FakeCatalog:
    """Двойник knowledge_api.catalog для ручек: что собрали, что забыли, что сверили."""

    def __init__(self, document=DOCUMENT, build_error=None, queued=1, sync_error=None,
                 article=ARTICLE, article_error=None):
        self.document = document
        self.build_error = build_error
        self.article = article
        self.article_error = article_error
        self.queued = queued
        self.sync_error = sync_error
        self.calls = []

    def build(self, cursor, *, key, portal_url):
        self.calls.append(('build', key['id'], portal_url))
        if self.build_error:
            raise self.build_error
        return self.document

    def read_article(self, cursor, article_id, *, key, portal_url):
        self.calls.append(('article', article_id, key['id'], portal_url))
        if self.article_error:
            raise self.article_error
        return self.article if self.article and article_id == self.article['id'] else None

    def forget(self, cursor, key_id, feed=knowledge_catalog.FEED):
        self.calls.append(('forget', key_id, feed))

    def sync(self, cursor, key, *, portal_url):
        self.calls.append(('sync', key['id'], portal_url))
        if self.sync_error:
            raise self.sync_error
        return self.queued


class FakePromotions:
    """Двойник knowledge_api.promotions для ручек: записи и что сверили."""

    def __init__(self, promos=()):
        self.promos = [dict(promo) for promo in promos]
        self.spaces = None
        self.calls = []

    def load(self, cursor, *, space_ids):
        self.spaces = list(space_ids)
        return self.promos

    def document(self, cursor, promos, *, day):
        items = [knowledge_promotions.item(promo, day) for promo in promos]
        return {'version': knowledge_catalog.version_of(items), 'date': day.isoformat(),
                'generated_at': '2026-12-17T15:00:00.000+05:00', 'count': len(items),
                'promotions': items}

    def sync(self, cursor, key, *, portal_url):
        self.calls.append(('sync', key['id'], portal_url))
        return 1


@unittest.skipIf(Flask is None, 'flask не установлен')
class Harness(unittest.TestCase):
    def build(self, *, ready=True, key_row=KEY_ROW, park_row=PARK_ROW, result_=None,
              raise_=None, per_minute=None, lanes=None, catalog_=None, light=None, texts=None,
              compress=False, promotions_=None):
        self.cursor = _Cursor(ready=ready, key_row=key_row, park_row=park_row)
        self.catalog = catalog_ or FakeCatalog()
        self.promotions = promotions_ or FakePromotions()
        self.searches = []
        self.escalations = []
        outcome = result() if result_ is None else result_

        def fake_search(cursor, *, key, question, park_id, park, limit, max_chars):
            self.searches.append({'key': key['id'], 'park_id': park_id, 'park': park,
                                  'question': question, 'limit': limit, 'max_chars': max_chars})
            if raise_:
                raise raise_
            return outcome

        def fake_escalate(cursor, **fields):
            self.escalations.append(fields)
            return 55

        db = MagicMock()

        @contextmanager
        def _get_cursor():
            yield self.cursor

        db._get_cursor = _get_cursor
        self.app = Flask(__name__)
        self.app.config['TESTING'] = True
        if compress:
            # Как в монолите: сжатие ставится первым и отрабатывает последним.
            from common import http_compression
            http_compression.install(self.app)
        self.app.register_blueprint(build_knowledge_blueprint(
            db=db, client_ip=lambda: '203.0.113.7', search=fake_search, environ={},
            per_minute=per_minute, lanes=lanes, escalate=fake_escalate,
            portal_url='https://icorehub.kz', catalog=self.catalog, promotions=self.promotions,
            light_per_minute=light, text_per_minute=texts))
        return self.app.test_client()

    def post(self, client, body, key=KEY):
        headers = {keys.HEADER: key} if key is not None else {}
        return client.post(SEARCH_URL, data=json.dumps(body), content_type='application/json',
                           headers=headers)


class DoorTests(Harness):
    def test_without_schema_the_door_is_closed_not_open(self):
        client = self.build(ready=False)
        response = self.post(client, {'park_id': 5, 'question': 'акции'})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()['code'], 'KNOWLEDGE_API_NOT_CONFIGURED')
        self.assertEqual(self.searches, [])

    def test_missing_wrong_and_revoked_keys_get_the_same_refusal(self):
        for key, row in ((None, KEY_ROW), ('otpk_wrong-key-of-the-right-length-0123456789', KEY_ROW),
                         (KEY, REVOKED_ROW)):
            client = self.build(key_row=row)
            response = self.post(client, {'park_id': 5, 'question': 'акции'}, key=key)
            self.assertEqual(response.status_code, 401, key)
            self.assertEqual(response.get_json(), {'error': 'Ключ не принят',
                                                   'code': 'KNOWLEDGE_API_UNAUTHORIZED'})
            self.assertEqual(self.searches, [])
            self.assertEqual(self.cursor.journal(), [])

    def test_a_key_without_this_door_is_403(self):
        client = self.build(key_row=OTHER_DOOR_ROW)
        response = self.post(client, {'park_id': 5, 'question': 'акции'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()['code'], 'KNOWLEDGE_API_FORBIDDEN')
        self.assertEqual(self.searches, [])
        self.assertEqual(client.get('/api/knowledge/ping', headers={keys.HEADER: KEY}).status_code, 403)

    def test_response_is_never_cached(self):
        client = self.build()
        response = self.post(client, {'park_id': 5, 'question': 'акции'})
        self.assertEqual(response.headers.get('Cache-Control'), 'no-store')


class RequestShapeTests(Harness):
    def test_bad_bodies_are_refused_and_journaled(self):
        client = self.build()
        cases = [
            (None, 'JSON'), ({'park_id': 5}, 'question'), ({'question': 'акции'}, 'park'),
            ({'park_id': 'five', 'question': 'акции'}, 'park_id'),
            ({'park_id': 5, 'question': 'акции', 'limit': 0}, 'limit'),
            ({'park_id': 5, 'question': 'x' * 1001}, '1000'),
            ({'park_id': 5, 'question': 'акции', 'max_chars': 6001}, 'max_chars'),
            ({'park_id': 5, 'question': 'акции', 'max_chars': 'много'}, 'max_chars'),
        ]
        for body, word in cases:
            response = client.post(SEARCH_URL, data='not json' if body is None else json.dumps(body),
                                   content_type='application/json', headers={keys.HEADER: KEY})
            self.assertEqual(response.status_code, 400, word)
            payload = response.get_json()
            self.assertEqual(payload['code'], 'KNOWLEDGE_API_BAD_REQUEST')
            self.assertIn(word, payload['error'])
            self.assertIn('request_id', payload)
        self.assertEqual(self.searches, [])
        self.assertEqual([entry['outcome'] for entry in self.cursor.journal()],
                         ['bad_request'] * len(cases))

    def test_unknown_park_is_404_and_points_to_the_list(self):
        client = self.build(result_=result('park_not_found'))
        response = self.post(client, {'park_id': 99, 'question': 'акции'})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()['code'], 'KNOWLEDGE_API_PARK_NOT_FOUND')
        self.assertEqual(self.searches[0]['park_id'], 99)
        entry = self.cursor.journal()[0]
        self.assertEqual((entry['outcome'], entry['status']), ('bad_request', 404))
        self.assertEqual(json.loads(entry['details'])['error_text'], 'park_not_found')

    def test_park_can_be_named_by_slug(self):
        client = self.build()
        response = self.post(client, {'park': 'Global', 'question': 'акции'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual((self.searches[0]['park_id'], self.searches[0]['park']), (None, 'Global'))


class AnswerTests(Harness):
    def test_fragments_are_handed_over_and_the_call_is_journaled(self):
        client = self.build()
        response = self.post(client, {'park_id': 5, 'question': ' Какие  акции? ', 'limit': 3})
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload['status'], 'ok')
        self.assertEqual(payload['park'], {'id': 5, 'slug': 'global', 'name': 'Global'})
        self.assertEqual(payload['question'], 'Какие акции?')
        self.assertEqual(payload['fragments'][0]['title'], 'Все акции')
        self.assertEqual(payload['perimeter'], {'articles': 50})
        self.assertEqual(payload['today'], '2026-11-19')
        self.assertEqual((payload['fragments'][0]['outdated'], payload['fragments'][0]['outdated_note']),
                         (False, None))
        self.assertEqual(self.searches, [{'key': 7, 'park_id': 5, 'park': None,
                                          'question': 'Какие акции?', 'limit': 3,
                                          'max_chars': knowledge_search.MAX_CHARS}])
        # Чем разбирать спорный ответ — и партнёру, и нашему журналу.
        self.assertEqual((payload['kb_version'], payload['filtered']),
                         ('a1b2c3d4e5f60718', {'other_park': 3, 'relevance': 2}))
        entry = self.cursor.journal()[0]
        self.assertEqual((entry['key'], entry['scope'], entry['endpoint'], entry['outcome'],
                          entry['status'], entry['summary'], entry['ip']),
                         (7, 'knowledge', SEARCH_URL, 'ok', 200, 'Какие акции?', '203.0.113.7'))
        details = json.loads(entry['details'])
        self.assertEqual((details['park_id'], details['park_name'], details['fragments_count']),
                         (5, 'Global', 1))
        self.assertEqual(details['fragments'][0]['article_id'], 33)
        self.assertNotIn('text', details['fragments'][0])
        self.assertEqual((details['kb_version'], details['filtered']),
                         ('a1b2c3d4e5f60718', {'other_park': 3, 'relevance': 2}))
        self.assertEqual(self.cursor.touched(), [(7,)])
        self.assertEqual(self.escalations, [])

    def test_no_data_goes_to_the_supervisors_and_says_so(self):
        client = self.build(result_=result('no_data'))
        response = self.post(client, {'park_id': 5, 'question': 'Есть ли парковка у офиса?'})
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload['status'], 'no_data')
        self.assertEqual(payload['fragments'], [])
        self.assertEqual(payload['message'], 'Данных нет')
        self.assertTrue(payload['question_logged'])
        self.assertEqual(self.escalations, [{
            'key_id': 7, 'key_name': 'Syntony', 'department_id': 1, 'space_id': 11,
            'park_id': 5, 'park_name': 'Global', 'question': 'Есть ли парковка у офиса?'}])
        entry = self.cursor.journal()[0]
        self.assertEqual(entry['outcome'], 'no_data')
        self.assertEqual(json.loads(entry['details'])['question_id'], 55)

    def test_an_archived_park_is_403(self):
        client = self.build(result_=result('park_unavailable'))
        response = self.post(client, {'park_id': 5, 'question': 'акции'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()['code'], 'KNOWLEDGE_API_PARK_UNAVAILABLE')
        self.assertEqual(self.cursor.journal()[0]['outcome'], 'park_unavailable')

    def test_a_broken_search_is_500_and_still_journaled(self):
        client = self.build(raise_=RuntimeError('провайдер лёг'))
        response = self.post(client, {'park_id': 5, 'question': 'акции'})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json()['code'], 'KNOWLEDGE_API_FAILED')
        self.assertNotIn('провайдер', response.get_data(as_text=True))
        entry = self.cursor.journal()[0]
        self.assertEqual(entry['outcome'], 'error')
        self.assertEqual(json.loads(entry['details'])['error_text'], 'RuntimeError')


class LimitTests(Harness):
    def test_the_minute_limit_answers_429_with_retry_after(self):
        client = self.build(per_minute=1)
        self.assertEqual(self.post(client, {'park_id': 5, 'question': 'акции'}).status_code, 200)
        response = self.post(client, {'park_id': 5, 'question': 'акции'})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.get_json()['code'], 'KNOWLEDGE_API_LIMIT')
        self.assertTrue(int(response.headers['Retry-After']) >= 1)
        self.assertEqual(len(self.searches), 1)
        self.assertEqual([entry['outcome'] for entry in self.cursor.journal()], ['ok', 'limit'])


class PingTests(Harness):
    def test_ping_names_the_key_and_its_rights(self):
        client = self.build()
        response = client.get('/api/knowledge/ping', headers={keys.HEADER: KEY})
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload['key'], 'Syntony')
        self.assertEqual(payload['acts_as']['department_code'], 'szov')
        self.assertEqual(payload['limits']['max_question_chars'], routes.MAX_QUESTION_CHARS)

    def test_ping_without_key_is_401(self):
        client = self.build()
        self.assertEqual(client.get('/api/knowledge/ping').status_code, 401)


# ── Список статей: строка, версия, разница ──────────────────────────────────────

class CatalogItemTests(unittest.TestCase):
    def test_published_article_has_a_portal_link_almaty_time_and_no_parks(self):
        item = catalog_item()
        self.assertEqual(set(item), {'id', 'title', 'sections', 'url', 'updated_at', 'status',
                                     'historical', 'parks'})
        self.assertEqual(item['url'], 'https://icorehub.kz/?view=wiki&article=vse-akcii')
        self.assertEqual(item['updated_at'], '2026-10-28T10:33:26+05:00')
        self.assertEqual((item['status'], item['historical'], item['parks']), ('published', False, None))

    def test_withdrawn_article_keeps_its_status_and_has_no_link(self):
        for status in ('archived', 'expired'):
            item = catalog_item(status=status)
            self.assertEqual((item['status'], item['url']), (status, None), status)

    def test_link_is_built_from_the_portal_root_and_quotes_the_slug(self):
        self.assertEqual(knowledge_catalog.article_url('https://icorehub.kz/', 'smz_info'),
                         'https://icorehub.kz/?view=wiki&article=smz_info')
        url = knowledge_catalog.article_url(PORTAL, 'все-акции&view=admin')
        self.assertTrue(url.startswith('https://icorehub.kz/?view=wiki&article=%D0%B2'), url)
        self.assertNotIn('&view=admin', url)
        self.assertIn('%26view%3Dadmin', url)
        self.assertIsNone(knowledge_catalog.article_url('', 'smz_info'))
        self.assertIsNone(knowledge_catalog.article_url(PORTAL, ''))

    def test_only_current_articles_are_in_the_handle(self):
        """Владелец 16.12.2026: архива в ручке нет ни в одной двери — снятые и
        архивные статьи не попадают ни в список, ни в текст (catalog.current)."""
        current = knowledge_catalog.current
        self.assertTrue(current(catalog_row()))
        self.assertFalse(current(catalog_row(status='archived')))
        self.assertFalse(current(catalog_row(status='expired')))
        self.assertFalse(current(catalog_row(status='draft')))
        self.assertFalse(current(catalog_row(historical=True)))
        self.assertFalse(current(catalog_row(title='Архивные акции TEZ')))
        self.assertTrue(current(catalog_row(title='Как убрать статью в архив')))

    def test_historical_by_the_editor_flag_or_by_a_label_in_the_title(self):
        self.assertTrue(catalog_item(historical=True)['historical'])
        self.assertTrue(catalog_item(title='Архивные акции TEZ')['historical'])
        # «убрать в архив» — действие, а не ярлык: правило то же, что у фрагментов поиска.
        self.assertFalse(catalog_item(title='Как убрать статью в архив')['historical'])
        self.assertFalse(catalog_item(title='Информация по СМЗ')['historical'])

    def test_place_names_the_top_section_and_the_article_section(self):
        self.assertEqual(PLACE_OPERATOR, {
            'id': 4, 'section': 'Коммерческий отдел', 'subsection': 'Оператор',
            'path': ['Коммерческий отдел', 'Коммерческий директор', 'СЗоВ', 'Руководитель группы',
                     'Супервайзер', 'Оператор']})
        self.assertEqual(knowledge_catalog.place(10, ['Общий отдел']),
                         {'id': 10, 'section': 'Общий отдел', 'subsection': None, 'path': ['Общий отдел']})
        self.assertEqual(knowledge_catalog.place(10, None),
                         {'id': 10, 'section': None, 'subsection': None, 'path': []})

    def test_places_are_sorted_so_the_same_article_looks_the_same(self):
        one = catalog_item(places=[PLACE_COMMON, PLACE_OPERATOR])
        two = catalog_item(places=[PLACE_OPERATOR, PLACE_COMMON])
        self.assertEqual(one, two)
        self.assertEqual([place['id'] for place in one['sections']], [4, 8])

    def test_time_is_almaty_whatever_comes_from_the_driver(self):
        self.assertEqual(knowledge_catalog.iso(datetime(2026, 12, 9, 5, 0, 7, 900000, tzinfo=timezone.utc)),
                         '2026-12-09T10:00:07+05:00')
        self.assertIsNone(knowledge_catalog.iso(None))


class CatalogVersionTests(unittest.TestCase):
    def test_same_list_same_version_any_change_new_version(self):
        articles = [catalog_item(), catalog_item(id=34, slug='smz', title='Информация по СМЗ')]
        version = knowledge_catalog.version_of(articles)
        self.assertEqual(version, knowledge_catalog.version_of(copy.deepcopy(articles)))
        self.assertEqual(len(version), 32)
        for field, value in (('title', 'Все акции 2026'), ('status', 'archived'),
                             ('updated_at', '2026-12-09T10:00:00+05:00'), ('historical', True),
                             ('sections', [PLACE_OPERATOR]), ('url', None)):
            changed = copy.deepcopy(articles)
            changed[0][field] = value
            self.assertNotEqual(knowledge_catalog.version_of(changed), version, field)

    def test_changes_name_added_updated_and_removed_articles(self):
        first = catalog_item()
        second = catalog_item(id=34, slug='smz', title='Информация по СМЗ')
        third = catalog_item(id=35, slug='rating', title='Рейтинг')
        known = knowledge_catalog.digests([first, second, third])
        current = knowledge_catalog.digests([first, dict(second, status='archived', url=None),
                                             catalog_item(id=40, slug='new', title='Новая')])
        self.assertEqual(knowledge_catalog.changes(known, current),
                         {'added': [40], 'updated': [34], 'removed': [35]})

    def test_first_list_is_all_added(self):
        current = knowledge_catalog.digests([catalog_item(id=40), catalog_item(id=7), catalog_item(id=33)])
        self.assertEqual(knowledge_catalog.changes(None, current),
                         {'added': [7, 33, 40], 'updated': [], 'removed': []})


class _SyncCursor:
    """Отвечает на запросы sync: замок ключа, что ключ получал, запись состояния."""

    def __init__(self, state=None):
        self.state = state
        self.calls = []
        self._one = None

    def execute(self, sql, params=None):
        text = ' '.join(str(sql).split())
        self.calls.append((text, params))
        self._one = self.state if text.startswith('SELECT version, items FROM partner_feed_state') else None

    def fetchone(self):
        return self._one

    def texts(self):
        return [text for text, _params in self.calls]


class CatalogSyncTests(unittest.TestCase):
    KEY = {'id': 7, 'name': 'Syntony', 'mark': 'ab12cd34', 'otp_role': 'operator', 'department_id': 1}

    def run_sync(self, *, state=None, document=DOCUMENT, queued=1):
        cursor = _SyncCursor(state)
        published = []

        def fake_publish(cursor_, scope, event, payload, *, key_id=None):
            published.append({'scope': scope, 'event': event, 'payload': payload, 'key_id': key_id})
            return queued

        builds = []

        def fake_build(cursor_, *, key, portal_url):
            builds.append((key['id'], portal_url))
            return copy.deepcopy(document)

        with patch.object(knowledge_catalog.partner_webhooks, 'publish_with_cursor', fake_publish):
            result = knowledge_catalog.sync(cursor, self.KEY, portal_url=PORTAL, build_list=fake_build)
        return result, cursor, published, builds

    def test_first_sync_sends_the_whole_list_and_remembers_it(self):
        result, cursor, published, builds = self.run_sync()
        self.assertEqual(result, 1)
        self.assertEqual(builds, [(7, PORTAL)])
        # Замок ключа — первым запросом, до чтения того, что ключ получал.
        self.assertTrue(cursor.texts()[0].startswith('SELECT pg_advisory_xact_lock(hashtext(%s), %s)'))
        self.assertEqual(cursor.calls[0][1], ('knowledge-catalog', 7))
        self.assertEqual(len(published), 1)
        event = published[0]
        self.assertEqual((event['scope'], event['event'], event['key_id']),
                         ('knowledge', 'articles.changed', 7))
        self.assertEqual(event['payload']['articles'], DOCUMENT['articles'])
        self.assertEqual(event['payload']['version'], 'v1abc')
        self.assertEqual(event['payload']['generated_at'], DOCUMENT['generated_at'])
        self.assertEqual(event['payload']['changes'], {'added': [33], 'updated': [], 'removed': []})
        saved = [params for text, params in cursor.calls if text.startswith('INSERT INTO partner_feed_state')]
        self.assertEqual(len(saved), 1)
        self.assertEqual((saved[0]['key'], saved[0]['feed'], saved[0]['version']),
                         (7, 'knowledge.articles', 'v1abc'))
        self.assertEqual(json.loads(saved[0]['items']), knowledge_catalog.digests(DOCUMENT['articles']))

    def test_same_version_sends_nothing(self):
        state = ('v1abc', knowledge_catalog.digests(DOCUMENT['articles']))
        result, cursor, published, _builds = self.run_sync(state=state)
        self.assertEqual((result, published), (0, []))
        self.assertFalse(any(text.startswith('INSERT INTO partner_feed_state') for text in cursor.texts()))
        self.assertTrue(any(text.startswith('UPDATE partner_feed_state SET checked_at') for text in cursor.texts()))

    def test_changed_list_is_sent_whole_with_what_changed(self):
        old = catalog_item(title='Акции')
        gone = catalog_item(id=9, slug='salam', title='Salam Taxi (СТ)')
        state = ('v0old', knowledge_catalog.digests([old, gone]))
        result, _cursor, published, _builds = self.run_sync(state=state)
        self.assertEqual(result, 1)
        self.assertEqual(published[0]['payload']['changes'], {'added': [], 'updated': [33], 'removed': [9]})
        self.assertEqual(published[0]['payload']['count'], 1)

    def test_nobody_to_send_to_means_nothing_is_remembered(self):
        result, cursor, published, _builds = self.run_sync(queued=0)
        self.assertEqual(result, 0)
        self.assertEqual(len(published), 1)
        self.assertFalse(any(text.startswith('INSERT INTO partner_feed_state') for text in cursor.texts()))

    def test_forget_drops_only_this_key_and_feed(self):
        cursor = _SyncCursor()
        knowledge_catalog.forget(cursor, 7)
        self.assertEqual(cursor.calls, [('DELETE FROM partner_feed_state WHERE key_id = %s AND feed = %s',
                                         (7, 'knowledge.articles'))])


class CatalogWatchTests(unittest.TestCase):
    def test_each_subscribed_key_is_synced_on_its_own_and_delivery_is_woken(self):
        db = MagicMock()

        @contextmanager
        def _get_cursor():
            yield object()

        db._get_cursor = _get_cursor
        keys_ = [{'id': 1, 'mark': 'a'}, {'id': 2, 'mark': 'b'}, {'id': 3, 'mark': 'c'}]
        synced = []

        def fake_sync(cursor, key, *, portal_url, build_list=None, **feed):
            synced.append((key['id'], portal_url))
            if key['id'] == 2:
                raise RuntimeError('периметр не посчитан')
            return 1

        woken = []
        with patch.object(knowledge_catalog, 'subscribed_keys', lambda cursor, event: keys_), \
                patch.object(knowledge_catalog, 'sync', fake_sync), \
                patch.object(knowledge_catalog.partner_webhooks, 'wake', lambda: woken.append(1)), \
                self.assertLogs(knowledge_catalog.log, level='ERROR'):
            queued = knowledge_catalog.watch(db, portal_url=PORTAL)
        self.assertEqual(queued, 2)
        self.assertEqual(synced, [(1, PORTAL), (2, PORTAL), (3, PORTAL)])
        self.assertEqual(woken, [1])

    def test_nothing_changed_nothing_woken(self):
        db = MagicMock()

        @contextmanager
        def _get_cursor():
            yield object()

        db._get_cursor = _get_cursor
        woken = []
        with patch.object(knowledge_catalog, 'subscribed_keys', lambda cursor, event: [{'id': 1}]), \
                patch.object(knowledge_catalog, 'sync', lambda *a, **k: 0), \
                patch.object(knowledge_catalog.partner_webhooks, 'wake', lambda: woken.append(1)):
            self.assertEqual(knowledge_catalog.watch(db, portal_url=PORTAL), 0)
        self.assertEqual(woken, [])

    def test_subscribed_keys_are_only_live_keys_with_the_door_and_the_event(self):
        cursor = _SyncCursor()
        cursor.fetchall = lambda: [(7, 'Syntony', 'ab12cd34', 'operator', 1)]
        self.assertEqual(knowledge_catalog.subscribed_keys(cursor), [
            {'id': 7, 'name': 'Syntony', 'mark': 'ab12cd34', 'otp_role': 'operator', 'department_id': 1}])
        text, params = cursor.calls[0]
        for clause in ('w.enabled', 'k.revoked_at IS NULL', '%(scope)s = ANY(k.scopes)',
                       '((%(default)s AND cardinality(w.events) = 0) OR %(event)s = ANY(w.events))'):
            self.assertIn(clause, text)
        self.assertEqual(params, {'scope': 'knowledge', 'event': 'articles.changed', 'default': True})

    def test_a_subscription_without_events_does_not_get_the_promotions(self):
        """Приёмник Syntony подписан без списка событий и ждёт статьи: список акций
        он принял бы за пустой список статей. Новое событие — только по имени."""
        cursor = _SyncCursor()
        cursor.fetchall = lambda: []
        knowledge_catalog.subscribed_keys(cursor, knowledge_promotions.EVENT_CHANGED)
        self.assertEqual(cursor.calls[0][1], {'scope': 'knowledge', 'event': 'promotions.changed',
                                              'default': False})


# ── Ручки списка и подписки ─────────────────────────────────────────────────────

ARTICLES_URL = '/api/knowledge/articles'
HOOK_URL = '/api/knowledge/webhook'


class ArticlesRouteTests(Harness):
    def get(self, client, key=KEY, **headers):
        if key is not None:
            headers[keys.HEADER] = key
        return client.get(ARTICLES_URL, headers=headers)

    def test_the_list_needs_the_key_and_the_door(self):
        client = self.build()
        self.assertEqual(self.get(client, key=None).status_code, 401)
        client = self.build(key_row=OTHER_DOOR_ROW)
        self.assertEqual(self.get(client).status_code, 403)
        self.assertEqual(self.catalog.calls, [])

    def test_the_list_comes_whole_with_its_version_in_etag(self):
        client = self.build()
        response = self.get(client)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), DOCUMENT)
        self.assertEqual(response.headers['ETag'], '"v1abc"')
        self.assertEqual(response.headers['Cache-Control'], 'private, no-cache')
        self.assertEqual(self.catalog.calls, [('build', 7, PORTAL)])
        entry = self.cursor.journal()[0]
        self.assertEqual((entry['scope'], entry['endpoint'], entry['outcome'], entry['status'], entry['summary']),
                         ('knowledge', ARTICLES_URL, 'ok', 200, 'список статей: 1'))
        self.assertEqual(json.loads(entry['details']), {'version': 'v1abc', 'count': 1})

    def test_same_version_is_304_without_a_body(self):
        for header, etag in (('"v1abc"', '"v1abc"'), ('W/"v1abc"', '"v1abc"'),
                             ('"zzz", "v1abc"', '"v1abc"'), ('*', '"v1abc"'),
                             ('"v1abc-gzip"', '"v1abc-gzip"')):
            client = self.build()
            response = self.get(client, **{'If-None-Match': header})
            self.assertEqual(response.status_code, 304, header)
            self.assertEqual(response.get_data(), b'', header)
            self.assertEqual(response.headers['ETag'], etag, header)
            entry = self.cursor.journal()[0]
            self.assertEqual((entry['outcome'], entry['status']), ('not_modified', 304))
        client = self.build()
        self.assertEqual(self.get(client, **{'If-None-Match': '"v0old"'}).status_code, 200)

    def test_a_gzip_client_gets_304_with_the_tag_it_was_given(self):
        # Общий слой сжатия монолита меняет метку сжатого ответа на «…-gzip»
        # (common/http_compression.py); клиент возвращает именно её.
        big = dict(DOCUMENT, count=30, articles=[catalog_item(id=index, slug='a%d' % index,
                                                              title='Статья %d' % index)
                                                 for index in range(1, 31)])
        client = self.build(catalog_=FakeCatalog(document=big), compress=True)
        first = self.get(client, **{'Accept-Encoding': 'gzip'})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers['Content-Encoding'], 'gzip')
        self.assertEqual(first.headers['ETag'], '"v1abc-gzip"')
        again = self.get(client, **{'Accept-Encoding': 'gzip', 'If-None-Match': first.headers['ETag']})
        self.assertEqual(again.status_code, 304)
        self.assertEqual(again.headers['ETag'], '"v1abc-gzip"')
        self.assertNotIn('Content-Encoding', again.headers)
        plain = self.get(client)
        self.assertEqual((plain.status_code, plain.headers['ETag']), (200, '"v1abc"'))
        self.assertEqual(plain.get_json(), big)

    def test_a_broken_list_is_500_and_journaled(self):
        client = self.build(catalog_=FakeCatalog(build_error=RuntimeError('периметр')))
        response = self.get(client)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json()['code'], 'KNOWLEDGE_API_FAILED')
        self.assertNotIn('периметр', response.get_data(as_text=True))
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(self.cursor.journal()[0]['outcome'], 'error')

    def test_the_list_has_its_own_limit_apart_from_search(self):
        client = self.build(light=1)
        self.assertEqual(self.get(client).status_code, 200)
        response = self.get(client)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.get_json()['code'], 'KNOWLEDGE_API_LIMIT')
        self.assertTrue(int(response.headers['Retry-After']) >= 1)
        # Поиск ИИ партнёра список не съедает.
        self.assertEqual(self.post(client, {'park_id': 5, 'question': 'акции'}).status_code, 200)

    def test_etag_matching_rules(self):
        self.assertEqual(routes.etag_matches('"v1"', 'v1'), 'v1')
        self.assertEqual(routes.etag_matches(' W/"v1" ', 'v1'), 'v1')
        self.assertEqual(routes.etag_matches('"v1-gzip"', 'v1'), 'v1-gzip')
        self.assertEqual(routes.etag_matches('"v0", W/"v1-gzip"', 'v1'), 'v1-gzip')
        self.assertIsNone(routes.etag_matches('', 'v1'))
        self.assertIsNone(routes.etag_matches(None, 'v1'))
        self.assertIsNone(routes.etag_matches('"v10"', 'v1'))
        self.assertIsNone(routes.etag_matches('"v1-br"', 'v1'))
        self.assertIsNone(routes.etag_matches('""', 'v1'))


class ArticleTextRouteTests(Harness):
    """GET /api/knowledge/articles/{id}: та же статья, что в списке, и её текст."""

    def get(self, client, article_id=33, key=KEY, **headers):
        if key is not None:
            headers[keys.HEADER] = key
        return client.get('%s/%s' % (ARTICLES_URL, article_id), headers=headers)

    def test_the_text_needs_the_key_and_the_door(self):
        client = self.build()
        self.assertEqual(self.get(client, key=None).status_code, 401)
        client = self.build(key_row=OTHER_DOOR_ROW)
        self.assertEqual(self.get(client).status_code, 403)
        self.assertEqual(self.catalog.calls, [])

    def test_the_article_is_the_list_entry_plus_its_text(self):
        client = self.build()
        response = self.get(client)
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body.pop('text'), '# Акции\n\n- ✕ Не действует')
        self.assertEqual(body, DOCUMENT['articles'][0])
        self.assertEqual(response.headers['Cache-Control'], 'private, no-cache')
        self.assertEqual(self.catalog.calls, [('article', 33, 7, PORTAL)])
        entry = self.cursor.journal()[0]
        self.assertEqual((entry['scope'], entry['endpoint'], entry['outcome'], entry['status'], entry['summary']),
                         ('knowledge', ARTICLES_URL + '/33', 'ok', 200, 'текст статьи «Все акции»'))
        # В журнале — какая статья и сколько знаков, не сам текст.
        self.assertEqual(json.loads(entry['details']), {'article_id': 33, 'chars': len(ARTICLE['text'])})

    def test_the_same_text_is_304_and_a_changed_one_is_sent(self):
        client = self.build()
        etag = self.get(client).headers['ETag']
        again = self.get(client, **{'If-None-Match': etag})
        self.assertEqual((again.status_code, again.get_data(), again.headers['ETag']), (304, b'', etag))
        self.assertEqual((self.cursor.journal()[1]['outcome'], self.cursor.journal()[1]['status']),
                         ('not_modified', 304))
        self.catalog.article = dict(ARTICLE, text='# Акции\n\nНовый текст')
        changed = self.get(client, **{'If-None-Match': etag})
        self.assertEqual((changed.status_code, changed.get_json()['text']), (200, '# Акции\n\nНовый текст'))
        self.assertNotEqual(changed.headers['ETag'], etag)

    def test_a_gzip_client_gets_304_with_the_tag_it_was_given(self):
        client = self.build(catalog_=FakeCatalog(article=dict(ARTICLE, text='Шаг. ' * 500)), compress=True)
        first = self.get(client, **{'Accept-Encoding': 'gzip'})
        self.assertEqual(first.headers['Content-Encoding'], 'gzip')
        again = self.get(client, **{'Accept-Encoding': 'gzip', 'If-None-Match': first.headers['ETag']})
        self.assertEqual(again.status_code, 304)

    def test_missing_closed_and_not_a_number_are_one_404(self):
        for article_id in (34, '999999999999999999999', 'vse-akcii', '-1', '%C2%B2'):
            client = self.build()
            response = self.get(client, article_id)
            self.assertEqual(response.status_code, 404, article_id)
            self.assertEqual(response.get_json(), {'error': 'Статьи нет или она закрыта оператору',
                                                   'code': 'KNOWLEDGE_API_ARTICLE_NOT_FOUND'}, article_id)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            entry = self.cursor.journal()[0]
            self.assertEqual((entry['outcome'], entry['status']), ('bad_request', 404), article_id)

    def test_a_broken_text_is_500_and_journaled(self):
        client = self.build(catalog_=FakeCatalog(article_error=RuntimeError('разметка')))
        response = self.get(client)
        self.assertEqual((response.status_code, response.get_json()['code']), (500, 'KNOWLEDGE_API_FAILED'))
        self.assertNotIn('разметка', response.get_data(as_text=True))
        self.assertEqual(self.cursor.journal()[0]['outcome'], 'error')

    def test_texts_have_their_own_limit(self):
        client = self.build(texts=1, light=1)
        self.assertEqual(self.get(client).status_code, 200)
        response = self.get(client)
        self.assertEqual((response.status_code, response.get_json()['code']), (429, 'KNOWLEDGE_API_LIMIT'))
        self.assertTrue(int(response.headers['Retry-After']) >= 1)
        # Ни список, ни поиск первая загрузка текстов не закрывает.
        self.assertEqual(client.get(ARTICLES_URL, headers={keys.HEADER: KEY}).status_code, 200)
        self.assertEqual(self.post(client, {'park_id': 5, 'question': 'акции'}).status_code, 200)


class _Hooks:
    """Двойник подписок partner_keys.webhooks: что сохранили, сняли и отправили."""

    def __init__(self, existing=None, publish_count=1):
        self.subscription = existing
        self.publish_count = publish_count
        self.saved = []
        self.deleted = []
        self.published = []
        self.woken = 0

    def patch(self):
        hooks = routes.partner_webhooks
        return patch.multiple(
            hooks, get_subscription=self.get_subscription, delivery_stats=self.delivery_stats,
            upsert_subscription=self.upsert_subscription, delete_subscription=self.delete_subscription,
            recent_deliveries=self.recent_deliveries, publish=self.publish, wake=self.wake)

    def get_subscription(self, cursor, key_id, scope):
        return self.subscription

    def delivery_stats(self, cursor, webhook_id):
        return {'ready': 0, 'done': 2, 'failed': 0}

    def upsert_subscription(self, cursor, key_id, scope, *, url, secret, events):
        self.saved.append({'key_id': key_id, 'scope': scope, 'url': url, 'secret': secret,
                           'events': list(events)})
        self.subscription = {'id': 3, 'url': url, 'events': list(events), 'enabled': True,
                             'created_at': '2026-12-09T15:00:00', 'updated_at': '2026-12-09T15:00:00',
                             'last_delivered_at': None, 'last_error': None, 'last_error_at': None,
                             'failures_in_row': 0}
        return self.subscription

    def delete_subscription(self, cursor, key_id, scope):
        self.deleted.append((key_id, scope))
        existed, self.subscription = self.subscription is not None, None
        return existed

    def recent_deliveries(self, cursor, webhook_id, limit=50):
        return [{'id': 1, 'event': 'articles.changed', 'state': 'done'}]

    def publish(self, db, scope, event, payload, *, key_id=None):
        self.published.append({'scope': scope, 'event': event, 'payload': payload, 'key_id': key_id})
        return self.publish_count

    def wake(self):
        self.woken += 1


SUBSCRIPTION = {'id': 3, 'url': 'https://api.syntony.example/icore/articles', 'events': [],
                'enabled': True, 'created_at': '2026-12-09T15:00:00', 'updated_at': '2026-12-09T15:00:00',
                'last_delivered_at': None, 'last_error': None, 'last_error_at': None, 'failures_in_row': 0}


class WebhookRouteTests(Harness):
    def put(self, client, body, key=KEY):
        return client.put(HOOK_URL, data=json.dumps(body) if body is not None else 'not json',
                          content_type='application/json', headers={keys.HEADER: key})

    def test_subscribing_forgets_what_was_sent_and_queues_the_whole_list_now(self):
        hooks = _Hooks()
        client = self.build()
        with hooks.patch():
            response = self.put(client, {'url': 'https://api.syntony.example/icore/articles'})
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload['status'], 'saved')
        self.assertTrue(payload['secret'])
        self.assertEqual(payload['subscription']['events'], ['articles.changed'])
        self.assertEqual(payload['signature']['header'], 'X-Partner-Signature')
        self.assertEqual(hooks.saved, [{'key_id': 7, 'scope': 'knowledge',
                                        'url': 'https://api.syntony.example/icore/articles',
                                        'secret': payload['secret'], 'events': []}])
        self.assertEqual(self.catalog.calls, [('forget', 7, 'knowledge.articles'),
                                              ('forget', 7, 'knowledge.promotions'), ('sync', 7, PORTAL)])
        self.assertEqual(self.promotions.calls, [])      # о нём не просили — не шлём
        self.assertEqual(hooks.woken, 1)
        entry = self.cursor.journal()[0]
        self.assertEqual((entry['endpoint'], entry['outcome'], entry['status']), (HOOK_URL, 'ok', 200))
        self.assertTrue(json.loads(entry['details'])['first_list_queued'])

    def test_own_secret_is_kept_and_not_echoed(self):
        hooks = _Hooks()
        client = self.build()
        with hooks.patch():
            response = self.put(client, {'url': 'https://api.syntony.example/hook',
                                         'secret': 'syntony-secret-0123456789'})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('secret', response.get_json())
        self.assertEqual(hooks.saved[0]['secret'], 'syntony-secret-0123456789')

    def test_bad_subscriptions_are_400_and_nothing_is_saved_or_sent(self):
        hooks = _Hooks()
        client = self.build()
        cases = [None, {'url': 'http://api.syntony.example/hook'}, {'url': ''},
                 {'url': 'https://api.syntony.example/hook', 'secret': 'short'},
                 {'url': 'https://api.syntony.example/hook', 'events': ['message.sent']}]
        with hooks.patch():
            for body in cases:
                response = self.put(client, body)
                self.assertEqual(response.status_code, 400, body)
                self.assertEqual(response.get_json()['code'], 'KNOWLEDGE_API_BAD_REQUEST')
        self.assertEqual(hooks.saved, [])
        self.assertEqual(self.catalog.calls, [])

    def test_a_failed_first_list_does_not_fail_the_subscription(self):
        hooks = _Hooks()
        client = self.build(catalog_=FakeCatalog(sync_error=RuntimeError('база')))
        with hooks.patch():
            response = self.put(client, {'url': 'https://api.syntony.example/hook'})
        self.assertEqual(response.status_code, 200)
        # Отметка «что получал» уже стёрта — список пришлёт сторож.
        self.assertEqual(self.catalog.calls, [('forget', 7, 'knowledge.articles'),
                                              ('forget', 7, 'knowledge.promotions'), ('sync', 7, PORTAL)])
        self.assertEqual(hooks.woken, 0)
        self.assertFalse(json.loads(self.cursor.journal()[0]['details'])['first_list_queued'])

    def test_get_shows_the_subscription_with_counters_and_the_signature(self):
        hooks = _Hooks(existing=dict(SUBSCRIPTION))
        client = self.build()
        with hooks.patch():
            response = client.get(HOOK_URL, headers={keys.HEADER: KEY})
        payload = response.get_json()
        # events — на что можно подписаться, subscription.events — на что подписан.
        self.assertEqual(payload['events'], ['articles.changed', 'promotions.changed'])
        self.assertEqual(payload['subscription']['deliveries'], {'ready': 0, 'done': 2, 'failed': 0})
        self.assertEqual(payload['subscription']['events'], ['articles.changed'])
        self.assertNotIn('secret', payload['subscription'])

    def test_named_events_bring_both_lists_at_once(self):
        hooks = _Hooks()
        client = self.build()
        with hooks.patch():
            response = self.put(client, {'url': 'https://api.syntony.example/hook',
                                         'events': ['articles.changed', 'promotions.changed']})
        self.assertEqual(response.get_json()['subscription']['events'],
                         ['articles.changed', 'promotions.changed'])
        self.assertIn(('sync', 7, PORTAL), self.catalog.calls)
        self.assertEqual(self.promotions.calls, [('sync', 7, PORTAL)])
        # Сбой одного списка не отнимает другой.
        client = self.build(catalog_=FakeCatalog(sync_error=RuntimeError('база')))
        with hooks.patch():
            self.put(client, {'url': 'https://api.syntony.example/hook',
                              'events': ['articles.changed', 'promotions.changed']})
        self.assertEqual(self.promotions.calls, [('sync', 7, PORTAL)])

    def test_delete_without_subscription_is_404(self):
        hooks = _Hooks()
        client = self.build()
        with hooks.patch():
            response = client.delete(HOOK_URL, headers={keys.HEADER: KEY})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()['code'], 'KNOWLEDGE_API_NO_SUBSCRIPTION')
        hooks = _Hooks(existing=dict(SUBSCRIPTION))
        with hooks.patch():
            response = client.delete(HOOK_URL, headers={keys.HEADER: KEY})
        self.assertEqual(response.get_json(), {'status': 'deleted'})
        self.assertEqual(hooks.deleted, [(7, 'knowledge')])

    def test_test_event_needs_a_live_subscription(self):
        client = self.build()
        with _Hooks().patch():
            response = client.post(HOOK_URL + '/test', headers={keys.HEADER: KEY})
        self.assertEqual(response.get_json()['code'], 'KNOWLEDGE_API_NO_SUBSCRIPTION')
        hooks = _Hooks(existing=dict(SUBSCRIPTION), publish_count=0)
        with hooks.patch():
            response = client.post(HOOK_URL + '/test', headers={keys.HEADER: KEY})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 'KNOWLEDGE_API_SUBSCRIPTION_DISABLED')
        hooks = _Hooks(existing=dict(SUBSCRIPTION))
        with hooks.patch():
            response = client.post(HOOK_URL + '/test', headers={keys.HEADER: KEY})
        self.assertEqual(response.get_json(), {'status': 'queued', 'event': 'ping'})
        self.assertEqual((hooks.published[0]['scope'], hooks.published[0]['event'], hooks.published[0]['key_id']),
                         ('knowledge', 'ping', 7))

    def test_deliveries_need_a_subscription(self):
        client = self.build()
        with _Hooks().patch():
            self.assertEqual(client.get(HOOK_URL + '/deliveries', headers={keys.HEADER: KEY}).status_code, 404)
        with _Hooks(existing=dict(SUBSCRIPTION)).patch():
            response = client.get(HOOK_URL + '/deliveries?limit=5', headers={keys.HEADER: KEY})
        self.assertEqual(response.get_json()['deliveries'][0]['event'], 'articles.changed')

    def test_subscription_doors_need_the_key(self):
        client = self.build(key_row=OTHER_DOOR_ROW)
        with _Hooks().patch():
            for method in ('get', 'put', 'delete'):
                self.assertEqual(getattr(client, method)(HOOK_URL, headers={keys.HEADER: KEY}).status_code, 403)
            self.assertEqual(client.post(HOOK_URL + '/test', headers={keys.HEADER: KEY}).status_code, 403)
        self.assertEqual(self.catalog.calls, [])


# ── Проводка ────────────────────────────────────────────────────────────────────

class WiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bot = BOT.read_text(encoding='utf-8-sig')

    def test_the_external_entry_is_registered_without_the_session_decorator(self):
        start = self.bot.index('build_knowledge_blueprint(')
        call = self.bot[start:self.bot.index('))', start)]
        self.assertIn('db=db', call)
        self.assertIn('client_ip=_client_ip', call)
        self.assertIn('portal_url=TASK_WEB_APP_BASE_URL', call)
        self.assertNotIn('require_api_key', call)

    def test_the_list_watch_runs_every_minute_with_the_portal_address(self):
        start = self.bot.index('def _knowledge_catalog_watch(')
        body = self.bot[start:self.bot.index('async def run_knowledge_catalog_watch_async', start)]
        self.assertIn('for source in (knowledge_catalog, knowledge_promotions):', body)
        self.assertIn('source.watch(db, portal_url=TASK_WEB_APP_BASE_URL)', body)
        job = self.bot.index("id='knowledge_catalog_watch'")
        block = self.bot[self.bot.rindex('scheduler.add_job(', 0, job):job]
        self.assertIn('run_knowledge_catalog_watch_async', block)
        self.assertIn("CronTrigger(minute='*'", block)
        self.assertEqual(self.bot.count("id='knowledge_catalog_watch'"), 1)

    def test_what_the_partner_got_lives_in_its_own_table(self):
        from partner_keys import schema as partner_schema
        ddl = '\n'.join(partner_schema._STATEMENTS)
        self.assertIn('CREATE TABLE IF NOT EXISTS partner_feed_state', ddl)
        self.assertIn('REFERENCES partner_keys(id) ON DELETE CASCADE', ddl)
        self.assertIn('PRIMARY KEY (key_id, feed)', ddl)

    def test_the_keys_tab_names_the_new_doors(self):
        endpoints = partner_scopes.BY_CODE['knowledge'].endpoints
        self.assertIn('GET /api/knowledge/articles', endpoints)
        self.assertIn('GET /api/knowledge/articles/{id}', endpoints)
        self.assertIn('GET /api/knowledge/promotions', endpoints)
        self.assertIn('GET|PUT|DELETE /api/knowledge/webhook', endpoints)

    def test_the_partner_document_and_the_readme_name_the_contract(self):
        doc = DOC.read_text(encoding='utf-8')
        readme = README.read_text(encoding='utf-8')
        for token in (SEARCH_URL, '/api/knowledge/parks', '/api/knowledge/ping', keys.HEADER,
                      'no_data', 'park_match', 'all_parks', 'KNOWLEDGE_API_UNAUTHORIZED',
                      'KNOWLEDGE_API_PARK_NOT_FOUND', 'KNOWLEDGE_API_LIMIT', 'Retry-After'):
            self.assertIn(token, doc, token)
        for token in (SEARCH_URL, keys.HEADER, 'KNOWLEDGE_API_PER_MINUTE', 'KNOWLEDGE_API_LANES',
                      'docs/SYNTONY_KNOWLEDGE_API.md'):
            self.assertIn(token, readme, token)
        for kind in ('article', 'park', 'office', 'offices', 'city', 'cities', 'classifier',
                     'registration'):
            self.assertIn('`%s`' % kind, doc, kind)
        for token in ('outdated_note', '`today`', 'Версия 1.6', '`relevance`', '`kb_version`', '`filtered`',
                      '`max_chars`', '`promotion`', '`brief`'):
            self.assertIn(token, doc, token)
        for name in knowledge_search.FOUND_BY.values():
            self.assertIn('`%s`' % name, doc, name)
        # Причины отсева партнёр узнаёт только отсюда.
        for name in ('other_park', 'outdated', 'relevance', 'duplicate', 'per_article', 'limit', 'size'):
            self.assertIn('`%s`' % name, doc, name)

    def test_the_partner_document_names_the_promotions_contract(self):
        from tests.test_knowledge_promotions import promo
        doc = DOC.read_text(encoding='utf-8')
        section = doc[doc.index('## Акции'):doc.index('## Поиск')]
        for field in knowledge_promotions.item(promo(), date(2026, 12, 17)):
            self.assertIn('`%s`' % field, section, field)
            self.assertIn('"%s":' % field, section, field)
        for code in knowledge_promotions.AUDIENCE + knowledge_promotions.PROFILES \
                + tuple(knowledge_promotions.ALIASES)[:1]:
            self.assertIn('`%s`' % code, section, code)
        for token in ('/api/knowledge/promotions?park_id=', 'promotions.changed', 'X-Partner-Event', '304'):
            self.assertIn(token, section, token)
        self.assertIn('/api/knowledge/promotions', README.read_text(encoding='utf-8'))

    def test_the_partner_document_names_the_list_contract(self):
        doc = DOC.read_text(encoding='utf-8')
        for token in (ARTICLES_URL, HOOK_URL, HOOK_URL + '/test', HOOK_URL + '/deliveries',
                      'articles.changed', 'If-None-Match', 'ETag', '304', 'X-Partner-Signature',
                      'X-Partner-Timestamp', 'Idempotency-Key', 'KNOWLEDGE_API_NO_SUBSCRIPTION',
                      'KNOWLEDGE_API_SUBSCRIPTION_DISABLED', 'KNOWLEDGE_API_FORBIDDEN',
                      '"changes"', '`added`', '`updated`', '`removed`', '`archived`', '`expired`',
                      '`published`'):
            self.assertIn(token, doc, token)
        # Каждое поле строки списка и документа описано в таблице.
        for field in list(catalog_item()) + ['version', 'generated_at']:
            self.assertIn('| `%s` |' % field, doc, field)
        for field in PLACE_COMMON:
            self.assertIn('`%s`' % field, doc, field)
        readme = README.read_text(encoding='utf-8')
        for token in (ARTICLES_URL, 'articles.changed', 'partner_feed_state', 'knowledge_catalog_watch'):
            self.assertIn(token, readme, token)

    def test_the_partner_document_names_the_text_contract(self):
        from wiki import markdown_export
        doc = DOC.read_text(encoding='utf-8')
        section = doc[doc.index('## Текст статьи'):doc.index('## Свежий список без опроса')]
        # Условные знаки текста партнёр узнаёт только отсюда.
        for token in (ARTICLES_URL + '/338', '| `text` |', 'KNOWLEDGE_API_ARTICLE_NOT_FOUND', 'changes.updated',
                      'If-None-Match', '`- %s …`' % markdown_export.CHECK, '`- %s …`' % markdown_export.CROSS,
                      '[Изображение: подпись]', '[Видео, 1:23]', '[Кнопка «…»]'):
            self.assertIn(token, section, token)
        self.assertIn('%d вызовов в минуту' % routes.TEXT_PER_MINUTE, doc)
        self.assertIn('| 404 | `KNOWLEDGE_API_ARTICLE_NOT_FOUND` |', doc)
        self.assertIn(ARTICLES_URL + '/{id}', README.read_text(encoding='utf-8'))

    def test_partner_questions_have_a_source_and_a_park_in_the_queue(self):
        from wiki import questions as wiki_questions
        for key in ('source', 'source_label', 'park_name', 'asked_count'):
            self.assertIn(key, wiki_questions._ROW_KEYS)
        wiki_schema = (ROOT / 'wiki' / 'schema.py').read_text(encoding='utf-8')
        for column in ("source VARCHAR(16) NOT NULL DEFAULT 'assistant'", 'source_label VARCHAR(120)',
                       'park_id INTEGER', 'park_name VARCHAR(255)', 'asked_count INTEGER NOT NULL DEFAULT 1',
                       'ALTER COLUMN asker_id DROP NOT NULL'):
            self.assertIn(column, wiki_schema, column)
        jsx = (ROOT / 'src' / 'components' / 'wiki' / 'WikiQuestions.jsx').read_text(encoding='utf-8')
        self.assertIn("item.source === 'api'", jsx)
        sources = (ROOT / 'notifications' / 'sources.py').read_text(encoding='utf-8')
        self.assertIn('COALESCE(asker.name, q.source_label)', sources)

    def test_the_sessions_section_shows_the_keys_tab_to_the_super_admin_only(self):
        app = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')
        self.assertIn('canManageKeys={isSuperAdmin}', app)
        self.assertIn("{ value: 'keys', label: 'Ключи' }", app)


if __name__ == '__main__':
    unittest.main()
