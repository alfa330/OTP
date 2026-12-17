# -*- coding: utf-8 -*-
"""Вариант Б по разбору Syntony (17.12.2026): фильтр парков, порядок, закрытое, акции.

Что здесь сторожится и почему:

* **Общая инструкция с оговоркой про Ноль такси — общая.** «Пополнение через Kaspi»
  не дошло ни на один из 847 вопросов других парков из-за строки «5,5 % — Ноль такси».
  Обратное тоже: скрипт розыгрыша iTaxi другим паркам не уходит.
* **Пароли и списки людей не отдаются**, даже если оператору статья открыта.
* **Порядок — одна оценка**, хвост режется по отрыву, а не добивается до восьми.
* **Акции — все и только действующие**; заметка оператору наружу не выходит.

Сети и базы нет: SQL справочника и ручка на живой схеме — в
tests/test_knowledge_promotions_postgres.py. Акции, парки и номера выдуманы.
"""

import json
import sys
import threading
import time
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from knowledge_api import parks as park_match  # noqa: E402
from knowledge_api import perimeter, private, promotions, ranking  # noqa: E402
from knowledge_api import search as knowledge_search  # noqa: E402
from partner_keys import keys  # noqa: E402
from tests.test_knowledge_api import (  # noqa: E402
    GLOBAL, KEY, OTHER_DOOR_ROW, PARKS, TODAY, FakePromotions, Harness, _RunPatches, article_row)
from wiki import promotions as wiki_promotions  # noqa: E402

PROMOTIONS_URL = '/api/knowledge/promotions'


def promo(promo_id=1, title='Быстрый старт (новички)', **extra):
    """Запись, какой её отдаёт wiki.parks.list_promotions."""
    row = {
        'id': promo_id, 'title': title, 'description': None, 'content': '', 'banner_file_id': None,
        'starts_at': datetime(2026, 8, 1), 'ends_at': None, 'status': 'active',
        'parks_mode': 'except', 'picked_park_ids': [13, 14], 'park_ids': [1, 4, 5, 8, 12, 16, 17, 19],
        'city_ids': [], 'cities': [], 'audience': ['new'], 'profiles': [],
        'condition': 'Первые 20 поездок за 3 дня от подключения к акции', 'reward_amount': 5000,
        'reward_text': None, 'how_to_join': 'Подключает оператор', 'combinable_group': 'новичок',
        'driver_text_ru': None, 'driver_text_kk': None, 'operator_notes': 'CRM → Акции → Подключение',
        'updated_at': datetime(2026, 12, 17, 14, 48, 5), 'updated_by_name': 'Админ',
        'state': 'running', 'is_running': True,
    }
    row.update(extra)
    return row


MARATHON = promo(2, 'iPhone-марафон', parks_mode='only', picked_park_ids=[5], park_ids=[5], audience=[],
                 profiles=['driver'], condition='15 заказов — один купон', reward_amount=None,
                 reward_text='промокоды каждую неделю', ends_at=datetime(2026, 12, 30, 23, 59, 59))
BAIGA = promo(3, 'Мото Байга', audience=[], profiles=['courier_foot', 'courier_moto'],
              condition='Больше всех заказов за неделю', reward_amount=None, reward_text='призы недели')


# ── Фильтр парков ────────────────────────────────────────────────────────────

class CommonInstructionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matcher = park_match.ParkMatcher(PARKS)

    def verdict(self, text, park_id=1, **extra):
        return self.matcher.classify(park_id, text, **extra)

    def test_a_special_case_of_nol_taksi_does_not_hide_the_common_instruction(self):
        kaspi = ('Пополнение баланса через Kaspi\nТранспорт → Такси → название парка\n'
                 '3,5% (с 14.12)\n5,5%\nпополнение Ноль такси')
        fees = ('Комиссии за вывод\nЧерез Такси Про: 50 ₸ или 0,5%\nПарк «Ноль такси»\n'
                'Через Такси Про: 500 ₸ или 5%')
        for text in (kaspi, fees):
            self.assertEqual(self.verdict(text, title='Транзакции', heading='Вывод средств'), 'general')
            self.assertEqual(self.verdict(text, park_id=16, title='Транзакции'), 'named')

    def test_a_fragment_about_another_park_stays_hidden(self):
        """Чужим делают название, путь заголовков и первая строка — и любой другой парк в теле."""
        graph = 'Период: 17.12–30.12; Время: 00:00–16:00'
        self.assertEqual(self.verdict(graph, heading='График > Парк «Ноль такси»'), 'other')
        self.assertEqual(self.verdict(graph, title='Выплаты: парк Ноль такси'), 'other')
        self.assertEqual(self.verdict('Парк «Ноль такси»\n' + graph), 'other')
        script = 'Проверка\n— Вы работаете у нас в iTaxi? У нас идёт розыгрыш iPhone'
        self.assertEqual(self.verdict(script, park_id=5, title='Скрипт звонка победителю'), 'other')
        self.assertEqual(self.verdict(script, park_id=1, title='Скрипт звонка победителю'), 'named')

    def test_names_of_systems_are_not_parks(self):
        for text in ('Обращение в iTaxi Sapar отправляется после проверок',
                     'Раздел «Акции» в CRM iTaxi', 'Условия — в Instagram iTaxi и itaxi.kazakhstan',
                     'уточняете через канал “Itaxi Вопрос/Ответы”'):
            with self.subTest(text):
                self.assertEqual(self.verdict(text, park_id=5), 'general')
        self.assertEqual(self.verdict('Водитель работает в парке iTaxi', park_id=5), 'other')

    def test_kazakh_new_is_not_the_park_jana(self):
        question = 'Жаңа такси жүргізушісі тіркелгенде қандай бонус бар?'
        self.assertEqual(self.matcher.others_in(1, question), [])
        self.assertEqual(self.verdict('Жаңа такси жүргізушілеріне бонус'), 'general')
        self.assertEqual(self.matcher.others_in(1, 'Жаңа такси паркінің комиссиясы'), ['Jana такси'])
        self.assertEqual(self.matcher.others_in(1, 'комиссия в Jana taxi'), ['Jana такси'])

    def test_a_park_outside_the_directory_answers_only_when_asked_about(self):
        text = 'Заказы водитель выполняет в парке Anytime'
        self.assertEqual(self.verdict(text, title='Работа в таксопарке Anytime'), 'other')
        self.assertEqual(self.verdict(text, title='Работа в таксопарке Anytime',
                                      question='Работает ли наш парк с Anytime?'), 'general')
        # Свой парк из справочника такой поблажки не получает: ответ — за один парк.
        self.assertEqual(self.verdict('Бонус в Global', question='А что в Global?'), 'other')

    def test_who_takes_part_is_the_park_field_too(self):
        row = 'Акция: Забирай 2000; Кто участвует: Tenge taxi. Все города; Суть акции: 2 000 ₸'
        self.assertEqual(self.verdict(row), 'other')
        self.assertEqual(self.verdict(row, park_id=14), 'named')
        self.assertEqual(self.verdict('Кто участвует: Все парки, кроме Eki Dongelek; Суть: 5 000 ₸'),
                         'all_parks')
        # Графа сильнее поблажки парку со своими условиями: строка — только про него.
        self.assertEqual(self.verdict('Доступные акции\nАкция: Ноль; Кто участвует: Ноль такси; Суть: 0 %'),
                         'other')


# ── Пароли и списки людей ────────────────────────────────────────────────────

DRIVER = '%032x'
IIN = '9905%08d'


class PrivateTests(unittest.TestCase):
    def setUp(self):
        private._known.clear()
        self.addCleanup(private._known.clear)

    def test_the_value_of_a_password_closes_the_article(self):
        for text in ('Почта: ofis@example.kz Пароль q7#fd2!kx9 Почта для таблиц',
                     'Список стандартных паролей: 1) r4tt921w0zz 2) lm2x8abcd55h',
                     'Логин: kassa Пароль: 48151623', 'password = Qwe12345'):
            with self.subTest(text[:20]):
                self.assertEqual(private.reason(text), private.CREDENTIALS)

    def test_talking_about_passwords_is_not_a_password(self):
        for text in ('Нажмите «Подписать» и введите пароль к ЭЦП. После ввода пароля дождитесь',
                     'Введите логин и пароль от портала iCORE и нажмите «Войти»',
                     'Коды, пароли и PIN-код никому сообщать нельзя', 'Забыт PIN-код или пароль',
                     'Пароль — не короче 8 знаков'):
            with self.subTest(text[:30]):
                self.assertIsNone(private.reason(text))

    def test_a_list_of_people_closes_the_article_and_a_sample_is_masked(self):
        winners = '\n'.join('ФИО; ID водителя: %s; Промокод: 1234567' % (DRIVER % n) for n in range(40))
        self.assertEqual(private.reason(winners), private.PEOPLE)
        self.assertEqual(private.reason(' '.join(IIN % n for n in range(5))), private.PEOPLE)
        sample = 'Образец: ИИН: %s ID: %s Парк: Ноль такси' % (IIN % 7, DRIVER % 11)
        self.assertIsNone(private.reason(sample))
        self.assertEqual(private.mask(sample), 'Образец: ИИН: <скрыто> ID: <скрыто> Парк: Ноль такси')

    def test_company_numbers_phones_and_park_ids_are_left_alone(self):
        text = ('БИН 200440012345, телефон +996700123456, '
                'https://fleet.yandex.kz/?park_id=%s, заказ 123456789012345' % (DRIVER % 5))
        self.assertEqual(private.mask(text), text)
        self.assertIsNone(private.reason(text))

    def test_closed_articles_are_read_once_until_the_text_changes(self):
        texts = {1: 'Пароль: abc12345', 2: 'Как снять смену'}
        dates = {1: datetime(2026, 12, 1), 2: datetime(2026, 12, 1)}
        asked = []

        class Cursor:
            def execute(self, sql, params):
                ids = params['ids']
                if 'content_plain' in sql:
                    asked.append(ids)
                    self.rows = [(i, texts[i]) for i in ids]
                else:
                    self.rows = [(i, dates[i]) for i in ids if i in dates]

            def fetchall(self):
                return self.rows

        cursor = Cursor()
        self.assertEqual(private.closed_articles(cursor, [1, 2]), {1})
        self.assertEqual(private.closed_articles(cursor, [1, 2]), {1})
        self.assertEqual(asked, [[1, 2]])
        texts[1], dates[1] = 'Пароль меняет администратор', datetime(2026, 12, 17)
        self.assertEqual(private.closed_articles(cursor, [1, 2]), set())
        self.assertEqual(asked, [[1, 2], [1]])
        self.assertEqual(private.closed_articles(cursor, []), set())

    def test_the_perimeter_of_the_key_is_without_them(self):
        """Вычитание — в периметре: оно одно на поиск, список и текст статьи."""
        found = {'article_ids': frozenset({3, 1, 2}), 'section_ids': frozenset({9}), 'hash': 'h',
                 'read_count': 5}
        with patch.object(perimeter.wiki_perimeter, 'assistant_perimeter', return_value=found), \
                patch.object(perimeter.private, 'closed_articles', return_value={2}):
            scope = perimeter.scope(MagicMock(), {}, 11)
        self.assertEqual((scope['article_ids'], scope['private'], scope['hash']), ([1, 3], 1, 'h'))

    def test_fragments_hide_personal_numbers(self):
        item = knowledge_search.fragment(1, article_row(text='Образец заполнения ИИН: %s' % (IIN % 3)))
        self.assertEqual(item['text'], 'Образец заполнения ИИН: <скрыто>')


# ── Порядок и отбор ──────────────────────────────────────────────────────────

def rows_of(*pairs):
    return [{'chunk_id': index, 'article_id': index, 'similarity': similarity, 'score': score,
             'text': 'текст %d' % index} for index, (similarity, score) in enumerate(pairs, 1)]


class RankingTests(unittest.TestCase):
    def ids(self, rows):
        return [row['chunk_id'] for row in rows]

    def test_words_settle_a_tie_but_do_not_overrule_the_meaning(self):
        rated = ranking.rate(rows_of((0.80, 0), (0.795, 9.0), (0.77, 18.0)))
        # 0.795 со словами обходит 0.80 без них, а 0.77 с лучшими словами — нет: длинный
        # скрипт, где слова вопроса просто встречаются чаще, ответа не вытесняет.
        self.assertEqual(self.ids(rated), [2, 1, 3])
        self.assertTrue(all(0 <= row['relevance'] <= 1 for row in rated))

    def test_the_tail_is_cut_by_distance_not_filled_up_to_the_limit(self):
        rows = ranking.rate(rows_of((0.85, 0), (0.84, 0), (0.83, 0), (0.82, 0), (0.81, 0), (0.76, 0), (0.70, 0)))
        kept, dropped = ranking.select(rows, limit=8, max_chars=6000)
        self.assertEqual((self.ids(kept), dropped), ([1, 2, 3, 4, 5], {'relevance': 2}))

    def test_a_strong_first_fragment_does_not_cut_the_rest_of_the_answer(self):
        """17.12.2026, свежий вопрос из журнала: «как пополнить баланс: способы, где раздел» —
        при сильном первом куске «Способы пополнения» отрезались, ответ приходил из одного."""
        rows = ranking.rate(rows_of((0.86, 0), (0.77, 0), (0.76, 0), (0.68, 0)))
        kept, dropped = ranking.select(rows, limit=8, max_chars=6000)
        # До пяти кусков отрыв вдвое больше — но не любой: 0.68 о другом.
        self.assertEqual((self.ids(kept), dropped), ([1, 2, 3], {'relevance': 1}))

    def test_without_the_vector_nothing_is_cut_by_distance(self):
        rows = ranking.rate([dict(row, similarity=None) for row in rows_of((0, 9.0), (0, 1.0))])
        self.assertEqual(self.ids(ranking.select(rows, limit=8, max_chars=6000)[0]), [1, 2])

    def test_a_fragment_without_a_vector_yet_takes_part(self):
        rows = rows_of((0.66, 0), (None, 5.0))
        self.assertEqual(self.ids(ranking.select(ranking.rate(rows), limit=8, max_chars=6000)[0]), [1, 2])

    def test_a_thing_named_by_its_name_stands_with_the_best(self):
        rows = rows_of((0.85, 0), (0.61, 0))
        rows[1]['title_hit'] = True
        self.assertEqual(self.ids(ranking.select(ranking.rate(rows), limit=8, max_chars=6000)[0]), [1, 2])

    def test_limits_repeats_and_size(self):
        rows = rows_of(*[(0.8, 0)] * 9)
        rows[1]['text'] = ' Текст  1 '                  # тот же текст, что у первого
        for row in rows[2:]:
            row['article_id'] = 3
        kept, dropped = ranking.select(ranking.rate(rows), limit=8, max_chars=6000)
        self.assertEqual((self.ids(kept), dropped),
                         ([1, 3, 4, 5, 6], {'duplicate': 1, 'per_article': 3}))
        big = rows_of((0.8, 0), (0.79, 0), (0.78, 0))
        for row, size in zip(big, (7000, 10, 10)):
            row['text'] = 'ф' * size + str(row['chunk_id'])
        # Лучший отдаётся, даже если один длиннее предела; остальным места уже нет.
        kept, dropped = ranking.select(ranking.rate(big), limit=8, max_chars=6000)
        self.assertEqual((self.ids(kept), dropped), ([1], {'size': 2}))

    def test_nothing_found_is_nothing(self):
        self.assertEqual(ranking.select(ranking.rate([]), limit=8, max_chars=6000), ([], {}))


# ── Справочник: поля и текст ─────────────────────────────────────────────────

class PromotionFieldsTests(unittest.TestCase):
    def test_dates_cover_whole_days(self):
        fields, problem = wiki_promotions.clean({'starts_at': '2026-12-01', 'ends_at': '2026-12-30'})
        self.assertIsNone(problem)
        self.assertEqual(fields, {'starts_at': '2026-12-01 00:00:00', 'ends_at': '2026-12-30 23:59:59'})
        self.assertEqual(wiki_promotions.clean({'ends_at': ''})[0], {'ends_at': None})
        self.assertIn('ГГГГ-ММ-ДД', wiki_promotions.clean({'ends_at': '30.12.2026'})[1])

    def test_only_sent_keys_come_back(self):
        fields, _ = wiki_promotions.clean({'title': '  Быстрый   старт ', 'reward_amount': '5 000'})
        self.assertEqual(fields, {'title': 'Быстрый старт', 'reward_amount': 5000})

    def test_wrong_values_are_refused_in_words(self):
        for data, word in (({'title': ' '}, 'название'), ({'audience': ['все']}, 'Кому'),
                           ({'profiles': 'driver'}, 'Кому'), ({'reward_amount': 'много'}, 'Сумма'),
                           ({'reward_amount': True}, 'Сумма'), ({'parks_mode': 'some'}, 'парки'),
                           ({'condition': 'ф' * 501}, 'Условие')):
            with self.subTest(data=str(data)[:40]):
                fields, problem = wiki_promotions.clean(data)
                self.assertIsNone(fields)
                self.assertIn(word, problem)

    def test_the_same_choice_is_stored_the_same_way(self):
        fields, _ = wiki_promotions.clean({'profiles': ['courier_moto', 'driver', 'driver']})
        self.assertEqual(fields['profiles'], ['driver', 'courier_moto'])

    def test_what_a_record_lacks(self):
        self.assertIsNone(wiki_promotions.issue(promo()))
        for extra, word in (({'condition': None}, 'Условие'), ({'reward_amount': None}, 'награду'),
                            ({'picked_park_ids': []}, 'парки'),
                            ({'ends_at': datetime(2026, 7, 1)}, 'раньше')):
            with self.subTest(extra=extra):
                self.assertIn(word, wiki_promotions.issue(promo(**extra)))
        self.assertIsNone(wiki_promotions.issue(promo(parks_mode='all', picked_park_ids=[])))
        # Убрать в архив можно и недописанную запись.
        self.assertIsNone(wiki_promotions.issue(promo(condition=None, status='archived')))

    def test_the_record_reads_line_by_line_and_keeps_the_inner_note(self):
        text = '\n'.join(wiki_promotions.lines(promo(description='День подключения — первый.')))
        self.assertEqual(text.split('\n'), [
            'Акция «Быстрый старт (новички)».',
            'Условие: Первые 20 поездок за 3 дня от подключения к акции.', 'Награда: 5 000 ₸.',
            'Срок действия: с 01.08.2026.', 'Кому: новые.', 'Как подключиться: Подключает оператор.',
            'Важно: День подключения — первый.'])
        self.assertNotIn('CRM', text)
        self.assertIn('Города: Алматы.', wiki_promotions.lines(promo(cities=['Алматы'])))

    def test_the_short_form_drops_only_the_details(self):
        record = promo(description='День подключения — первый.', cities=['Алматы'])
        full, brief = wiki_promotions.lines(record), wiki_promotions.lines(record, brief=True)
        self.assertEqual([line for line in full if line not in brief],
                         ['Как подключиться: Подключает оператор.', 'Важно: День подключения — первый.'])
        self.assertEqual([line for line in full if line in brief], brief)

    def test_the_vocabulary_is_the_one_the_form_shows(self):
        vocabulary = wiki_promotions.vocabulary()
        self.assertEqual([item['value'] for item in vocabulary['profiles']], list(promotions.PROFILES))
        self.assertEqual([item['value'] for item in vocabulary['audience']], list(promotions.AUDIENCE))


# ── Отбор и фрагменты к вопросу ──────────────────────────────────────────────

class PromotionRowsTests(unittest.TestCase):
    PROMOS = [BAIGA, MARATHON, promo()]

    def names(self, question, promos=None):
        return [row['heading_path'] for row in promotions.rows(promos or self.PROMOS, question)]

    def test_a_question_about_promotions_brings_every_record(self):
        for question in ('Какие акции сейчас действуют?', 'есть ли бонус новичку', 'Қандай науқан бар?',
                         'какие розыгрыши', 'сыйақы бар ма'):
            with self.subTest(question):
                self.assertEqual(len(self.names(question)), 3)

    def test_the_asked_one_comes_first(self):
        for question in ('Бонус 20 поездок 5000 тысяч?', 'акция 5к за 20 заказов', 'бонус 5 тыс за 20',
                         '20 заказ орындағанға 5 мың теңге бонус', 'акция 5 000 ₸'):
            with self.subTest(question):
                self.assertEqual(self.names(question)[0], 'Быстрый старт (новички)')
        self.assertEqual(self.names('какие условия акции про айфон, iPhone?')[0], 'iPhone-марафон')

    def test_sums_are_read_the_way_people_write_them(self):
        two = [promo(1, 'Первая', condition='Регистрация', reward_amount=2000),
               promo(2, 'Вторая', condition='Регистрация', reward_amount=5000)]
        for question, first in (('бонус 5к', 'Вторая'), ('бонус 5 тыс', 'Вторая'), ('бонус 5 мың', 'Вторая'),
                                ('бонус 5 000', 'Вторая'), ('бонус 5000 тысяч', 'Вторая'),
                                ('бонус 2к', 'Первая'), ('бонус 2 тысячи', 'Первая')):
            with self.subTest(question):
                self.assertEqual(self.names(question, two)[0], first)
        # Порядок записей на ответ не влияет: он от суммы, а не от номера.
        self.assertEqual(self.names('бонус 2к', two[::-1])[0], 'Первая')

    def test_a_question_naming_one_brings_only_it(self):
        self.assertEqual(self.names('Как участвовать в марафоне?'), ['iPhone-марафон'])
        self.assertEqual(self.names('условия байги для мото'), ['Мото Байга'])
        self.assertEqual(self.names('что такое быстрый старт'), ['Быстрый старт (новички)'])
        friend = [promo(7, 'Приведи друга'), promo(8, 'Неделя без комиссии парка')]
        self.assertEqual(self.names('привёл друга, когда придут деньги', friend), ['Приведи друга'])
        self.assertEqual(self.names('как получить неделю без комиссии', friend), ['Неделя без комиссии парка'])

    def test_everyday_words_of_a_title_do_not_name_it(self):
        promos = [promo(4, 'Розыгрыш Hyundai Elantra'), promo(5, 'Розыгрыш электровелосипедов'),
                  promo(6, 'Алтын купон'), promo(7, 'Приведи друга'), promo(8, 'Забирай 2000 тенге'), BAIGA,
                  MARATHON]
        for question in ('Фотоконтроль, Hyundai Elantra, Алматы', 'электронный документооборот в приложении',
                         'удаление аккаунта: другая работа', 'вывел 900 тенге', 'купон не активируется',
                         'перейти на мото-аккаунт', 'приложение на iPhone не открывается'):
            with self.subTest(question):
                names = self.names(question, promos)
                self.assertEqual([name for name in names if name != 'Розыгрыш Hyundai Elantra'], [])

    def test_other_questions_bring_none(self):
        for question in ('Как вывести деньги на карту?', 'признаки блокировки', 'Где офис в Алматы?',
                         'заявка на регистрацию нового водителя', 'акционерное общество'):
            with self.subTest(question):
                self.assertEqual(self.names(question), [])

    def test_a_row_carries_the_record(self):
        row = promotions.rows([MARATHON], 'марафон')[0]
        self.assertEqual((row['record_id'], row['source_kind'], row['park_match'], row['valid_to']),
                         (2, 'promotion', 'named', date(2026, 12, 30)))
        item = knowledge_search.fragment(1, row, TODAY)
        self.assertEqual((item['kind'], item['record_id'], item['valid_from'], item['valid_to']),
                         ('promotion', 2, '2026-08-01', '2026-12-30'))
        self.assertEqual((item['updated_at'], item['outdated'], item['found_by']),
                         ('2026-12-17T14:48:05+05:00', False, ['directory']))
        self.assertEqual(promotions.rows([promo()], 'акция')[0]['park_match'], 'all_parks')

    def shortened(self, notes, room):
        """[краткая ли] по записям с такими «Важно» — после того, как их уместили в room."""
        rows = promotions.rows([promo(n, 'Акция %d' % n, description='ф' * size)
                                for n, size in enumerate(notes, 1)], 'акция')
        promotions.shorten(rows, room)
        for row in rows:
            self.assertEqual('Важно:' in row['text'], not row.get('brief'))
        return [bool(row.get('brief')) for row in rows], sum(len(row['text']) for row in rows)

    def test_records_are_shortened_to_fit_and_none_is_lost(self):
        self.assertEqual(self.shortened((100, 100, 100), 6000)[0], [False, False, False])
        # Вторая не влезает целиком, а третья, покороче, — влезает.
        flags, size = self.shortened((1000, 1000, 100), 2000)
        self.assertEqual(flags, [False, True, False])
        self.assertLessEqual(size, 2000)
        # Места нет вовсе: ближайшая к вопросу всё равно целиком, и список полный.
        self.assertEqual(self.shortened((1000, 1000, 100), 0)[0], [False, True, True])
        self.assertEqual(self.shortened((1000,), -500)[0], [False])
        promotions.shorten([], 100)

    def test_the_answer_tells_a_shortened_record_from_a_whole_one(self):
        rows = promotions.rows([promo(1, 'Первая'), promo(2, 'Вторая', description='ф' * 900)], 'акция')
        promotions.shorten(rows, 600)
        items = [knowledge_search.fragment(n, row, TODAY) for n, row in enumerate(rows, 1)]
        self.assertEqual([item['brief'] for item in items], [False, True])
        self.assertNotIn('brief_text', items[1])
        self.assertNotIn('brief', knowledge_search.fragment(1, article_row(), TODAY))

    def test_a_past_date_in_the_note_does_not_expire_the_record(self):
        row = promotions.rows([promo(description='Розыгрыш перенесён, приём до 16.11.2026')], 'акция')[0]
        item = knowledge_search.fragment(1, row, TODAY)
        self.assertEqual((item['outdated'], item['outdated_note']), (False, None))


class PromotionFilterTests(unittest.TestCase):
    def test_empty_means_everyone(self):
        self.assertTrue(promotions.fits(promo(), park_id=5, city='Тараз', profiles=['cargo']))
        self.assertFalse(promotions.fits(promo(), park_id=14))
        self.assertFalse(promotions.fits(promo(), audience=['active']))
        self.assertTrue(promotions.fits(BAIGA, audience=['active'], profiles=['driver', 'courier_moto']))
        self.assertFalse(promotions.fits(BAIGA, profiles=['driver']))

    def test_the_city_is_a_name_or_a_number(self):
        almaty = promo(cities=['Алматы'], city_ids=[7])
        for city, expected in (('алматы', True), ('7', True), ('Астана', False), ('8', False), (None, True)):
            with self.subTest(city=city):
                self.assertEqual(promotions.fits(almaty, city=city), expected)

    def test_a_record_whose_parks_are_all_archived_is_for_nobody(self):
        """Пустой parks_included партнёр прочёл бы как «все парки»."""
        self.assertFalse(promotions.fits(promo(parks_mode='only', picked_park_ids=[99], park_ids=[])))

    def test_the_last_day_is_included(self):
        for day, expected in ((date(2026, 7, 31), False), (date(2026, 12, 30), True),
                              (date(2026, 12, 31), False)):
            self.assertEqual(promotions.runs_on(MARATHON, day), expected)

    def test_codes_accept_the_partner_spelling(self):
        self.assertEqual(promotions.codes('new_driver, returning', promotions.AUDIENCE),
                         (['new', 'returning'], None))
        self.assertIn('courier_auto', promotions.codes('courier', promotions.PROFILES)[1])
        self.assertEqual(promotions.codes('', promotions.PROFILES), ([], None))

    def test_the_item_is_the_contract_without_the_inner_note(self):
        item = promotions.item(promo(), TODAY)
        self.assertEqual((item['parks_included'], item['parks_excluded']), ([], [13, 14]))
        self.assertEqual((item['name'], item['reward_amount'], item['valid_from'], item['valid_to']),
                         ('Быстрый старт (новички)', 5000, '2026-08-01', None))
        self.assertEqual(promotions.item(MARATHON, TODAY)['parks_included'], [5])
        self.assertEqual(promotions.item(promo(starts_at=datetime(2026, 11, 20)), TODAY)['status'], 'planned')
        self.assertNotIn('operator_notes', item)
        self.assertNotIn('CRM', json.dumps(item, ensure_ascii=False))


# ── Поиск целиком ────────────────────────────────────────────────────────────

class RunWithPromotionsTests(unittest.TestCase):
    def test_promotions_stand_first_and_the_card_comes_without_them(self):
        card = {'source_kind': 'park', 'chunk_id': -1, 'title': 'Парки', 'heading_path': 'Global',
                'found_by': [4], 'text': 'Таксопарк «Global».'}
        patches = _RunPatches(self, articles=[article_row()], directory=[card],
                              promotions=[promo(), MARATHON, promo(4, 'Только Tenge', parks_mode='only',
                                                                  picked_park_ids=[14], park_ids=[14])])
        result = patches.run('Какая комиссия парка и какие акции действуют?')
        self.assertEqual([item['kind'] for item in result['fragments']],
                         ['promotion', 'promotion', 'park', 'article'])
        self.assertIs(patches.calls['directory']['promotions'], False)
        self.assertEqual(result['branches']['promotion'], 2)
        self.assertEqual(result['kb_version'], 'a1b2c3d4e5f60718')

    def test_a_question_only_about_promotions_does_without_the_card(self):
        card = {'source_kind': 'park', 'chunk_id': -1, 'title': 'Парки', 'heading_path': 'Global',
                'found_by': [4], 'text': 'Таксопарк «Global».'}
        kinds = [item['kind'] for item in _RunPatches(
            self, articles=[], directory=[card], promotions=[promo()]).run('Какие акции?')['fragments']]
        self.assertEqual(kinds, ['promotion'])
        # Записей нет — карточка остаётся: без неё ответа не было бы вовсе.
        kinds = [item['kind'] for item in _RunPatches(
            self, articles=[], directory=[card]).run('Какие акции?')['fragments']]
        self.assertEqual(kinds, ['park'])

    def test_notes_tell_a_neighbour_park_from_a_stranger(self):
        run = _RunPatches(self, articles=[], directory=[]).run
        self.assertEqual(run('А в Jana какие офисы?')['notes'],
                         ['В вопросе назван другой таксопарк (Jana такси); ответ ограничен парком «Global».'])
        notes = run('Работает ли парк с Anytime?')['notes']
        self.assertEqual(len(notes), 1)
        self.assertIn('Anytime — отдельный таксопарк', notes[0])

    def test_a_record_not_started_or_over_is_not_handed_over(self):
        early = promo(5, 'Новогодняя', starts_at=datetime(2026, 12, 25))
        over = promo(6, 'Осенняя', ends_at=datetime(2026, 11, 18, 23, 59, 59))
        result = _RunPatches(self, articles=[], directory=[], promotions=[early, over]).run('какие акции?')
        self.assertEqual((result['status'], result['fragments']), ('no_data', []))

    ROWS = [article_row(chunk_id=n, article_id=n, text=('текст %d ' % n) + 'ы' * 1000) for n in range(1, 9)]

    def sizes(self, result, kind):
        return [len(item['text']) for item in result['fragments'] if item['kind'] == kind]

    def test_articles_keep_their_share_next_to_a_long_directory(self):
        card = {'source_kind': 'park', 'chunk_id': -1, 'title': 'Парки', 'heading_path': 'Global',
                'found_by': [4], 'text': 'ф' * 5000}
        sizes = self.sizes(_RunPatches(self, articles=self.ROWS, directory=[card]).run(
            'Какая комиссия парка?'), 'article')
        self.assertEqual(len(sizes), 2)
        self.assertLessEqual(sum(sizes), knowledge_search.MIN_ARTICLE_CHARS)

    def test_many_promotions_next_to_the_card_fit_the_limit_and_all_stay(self):
        """17.12.2026 на стенде: десять акций и карточка парка давали 7 498 знаков при
        пределе 6 000 — в каждом третьем вопросе про акции."""
        card = {'source_kind': 'park', 'chunk_id': -1, 'title': 'Парки', 'heading_path': 'Global',
                'found_by': [4], 'text': 'ф' * 1200}
        promos = [promo(n, 'Акция %d' % n, description='ы' * 300) for n in range(1, 10)]
        result = _RunPatches(self, articles=self.ROWS, directory=[card], promotions=promos).run(
            'Какая комиссия парка и какие акции действуют?')
        records = [item for item in result['fragments'] if item['kind'] == 'promotion']
        self.assertEqual(len(records), 9)
        self.assertEqual((records[0]['brief'], records[-1]['brief']), (False, True))
        self.assertLessEqual(sum(len(item['text']) for item in result['fragments']), knowledge_search.MAX_CHARS)
        self.assertTrue(self.sizes(result, 'article'))
        # Без карточки те же записи влезают целиком: сокращать их незачем.
        alone = _RunPatches(self, articles=self.ROWS, directory=[], promotions=promos[:5]).run('Какие акции?')
        self.assertEqual([item['brief'] for item in alone['fragments'] if item['kind'] == 'promotion'], [False] * 5)

    def test_a_broken_directory_does_not_take_the_articles_away(self):
        patches = _RunPatches(self, articles=[article_row()], directory=[])
        patches.patches = [item for item in patches.patches if item.attribute != 'load']
        with patch.object(knowledge_search.park_promotions, 'load', side_effect=RuntimeError('нет колонки')), \
                self.assertLogs(level='ERROR'):
            result = patches.run('акции')
        self.assertEqual([item['kind'] for item in result['fragments']], ['article'])

    def test_weak_resemblance_alone_is_no_answer(self):
        """Порог «есть ли ответ вообще» — помощника (answer.STRICT_FLOOR): похожее на 0.66
        и без единого слова вопроса — это «данных нет», а не материал."""
        weak = article_row(similarity=0.66, score=None, found_by=[1])
        self.assertEqual(_RunPatches(self, articles=[weak], directory=[]).run('погода')['status'], 'no_data')
        named = dict(weak, found_by=[0, 1])
        self.assertEqual(_RunPatches(self, articles=[named], directory=[]).run('цепочка')['status'], 'ok')

    def test_a_slow_vector_is_not_waited_for_until_the_partner_hangs_up(self):
        """16–17.12.2026: 50 вызовов из 4 102 партнёр оборвал на 15-й секунде — ждали Google."""
        gate = threading.Event()
        self.addCleanup(gate.set)

        def slow(question):
            gate.wait(5)
            return [0.1] * 3

        row = article_row(score=9.0, found_by=[0], similarity=None)
        patches = _RunPatches(self, articles=[row], directory=[])
        started = time.monotonic()
        with patch.object(knowledge_search, 'VECTOR_SECONDS', 0.05), self.assertLogs(level='WARNING'):
            result = patches.run('цепочка', embed=slow)
        self.assertLess(time.monotonic() - started, 2)
        self.assertIsNone(patches.calls['search_vector'])
        self.assertEqual((result['status'], result['vector_error']), ('ok', 'не посчитан за 0.05 с'))

    def test_the_vector_is_counted_once_and_handed_to_the_search(self):
        asked = []
        patches = _RunPatches(self, articles=[article_row()], directory=[])
        result = patches.run('цепочка', embed=lambda question: asked.append(question) or [0.5])
        self.assertEqual((asked, patches.calls['search_vector'], result['vector_error']),
                         (['цепочка'], [0.5], None))

    def test_a_failed_similarity_does_not_take_the_answer_away(self):
        rows = [article_row(chunk_id=1, article_id=1, text='первый', similarity=0.80),
                article_row(chunk_id=2, article_id=2, text='второй', similarity=None, found_by=[0])]
        found = {'rows': rows, 'word_scores': {1: 1.0, 2: 9.0}}
        cursor = MagicMock()
        with patch.object(knowledge_search.ai_retrieve, 'similarities', return_value={2: 0.79}):
            scored = knowledge_search.with_scores(cursor, found, [0.1])
        self.assertEqual([(row['score'], row['similarity']) for row in scored], [(1.0, 0.80), (9.0, 0.79)])
        with patch.object(knowledge_search.ai_retrieve, 'similarities', side_effect=RuntimeError('нет вектора')), \
                self.assertLogs(level='ERROR'):
            scored = knowledge_search.with_scores(cursor, found, [0.1])
        self.assertEqual([row['similarity'] for row in scored], [0.80, None])
        self.assertIn('ROLLBACK TO SAVEPOINT knowledge_similarity',
                      [call.args[0] for call in cursor.execute.call_args_list])

    def test_the_word_score_reaches_fragments_found_by_meaning(self):
        rows = [article_row(chunk_id=1, article_id=1, text='первый', similarity=0.80, score=None),
                article_row(chunk_id=2, article_id=2, text='второй', similarity=0.79, score=None)]
        result = _RunPatches(self, articles=rows, directory=[], words={2: 7.5}).run('цепочка заказов')
        self.assertEqual([(item['chunk_id'], item['score']) for item in result['fragments']],
                         [(2, 7.5), (1, None)])


class PromotionsRouteTests(Harness):
    def get(self, client, query='', key=KEY, **headers):
        if key is not None:
            headers[keys.HEADER] = key
        return client.get(PROMOTIONS_URL + query, headers=headers)

    def setUp(self):
        today = patch.object(promotions.ai_currency, 'today', return_value=TODAY)
        today.start()
        self.addCleanup(today.stop)

    def client_with(self, *promos, **kwargs):
        return self.build(promotions_=FakePromotions(promos or (promo(), MARATHON, BAIGA)), **kwargs)

    def test_the_park_gets_all_its_running_promotions_at_once(self):
        client = self.client_with(promo(), MARATHON, BAIGA, promo(9, 'Прошлая', ends_at=datetime(2026, 11, 1)),
                                  promo(8, 'Чужая', parks_mode='only', picked_park_ids=[14], park_ids=[14]))
        response = self.get(client, '?park_id=5')
        payload = response.get_json()
        self.assertEqual((response.status_code, payload['status'], payload['date']), (200, 'ok', '2026-11-19'))
        self.assertEqual(payload['park'], {'id': 5, 'slug': 'global', 'name': 'Global'})
        self.assertEqual([item['id'] for item in payload['promotions']], [1, 2, 3])
        self.assertEqual(self.promotions.spaces, [GLOBAL['space_id']])
        entry = self.cursor.journal()[0]
        self.assertEqual((entry['endpoint'], entry['outcome'], entry['summary']),
                         (PROMOTIONS_URL, 'ok', 'акции парка «Global»: 3'))

    def test_the_filters_narrow_the_list(self):
        client = self.client_with()
        for query, expected in (('?park_id=5&audience=new_driver', [1, 2, 3]),
                                ('?park_id=5&audience=active', [2, 3]), ('?park_id=5&profile=driver', [1, 2]),
                                ('?park_id=5&date=2026-12-31', [1, 3]), ('', [1, 2, 3])):
            with self.subTest(query):
                payload = self.get(client, query).get_json()
                self.assertEqual([item['id'] for item in payload['promotions']], expected)

    def test_bad_filters_are_400_in_words(self):
        client = self.client_with()
        for query, word in (('?date=2026-11-18', 'прошедших'), ('?date=завтра', 'ГГГГ-ММ-ДД'),
                            ('?park_id=global', 'park_id'), ('?audience=все', 'audience'),
                            ('?profile=bus', 'profile')):
            with self.subTest(query):
                response = self.get(client, query)
                self.assertEqual(response.status_code, 400)
                self.assertIn(word, response.get_json()['error'])

    def test_no_promotions_is_an_empty_list_not_an_error(self):
        client = self.client_with(promo(8, 'Чужая', parks_mode='only', picked_park_ids=[14], park_ids=[14]))
        payload = self.get(client, '?park_id=5').get_json()
        self.assertEqual((payload['status'], payload['count'], payload['promotions']), ('ok', 0, []))
        self.assertEqual(self.escalations, [])

    def test_unknown_and_archived_parks(self):
        self.assertEqual(self.get(self.client_with(), '?park_id=99').get_json()['code'],
                         'KNOWLEDGE_API_PARK_NOT_FOUND')
        client = self.client_with(park_row=(5, 'global', 'Global', None, 'archived', 11))
        response = self.get(client, '?park_id=5')
        self.assertEqual((response.status_code, response.get_json()['code']),
                         (403, 'KNOWLEDGE_API_PARK_UNAVAILABLE'))

    def test_the_same_version_is_304(self):
        client = self.client_with()
        etag = self.get(client, '?park_id=5').headers['ETag']
        response = self.get(client, '?park_id=5', **{'If-None-Match': etag})
        self.assertEqual((response.status_code, response.data), (304, b''))
        self.assertEqual([entry['outcome'] for entry in self.cursor.journal()], ['ok', 'not_modified'])

    def test_the_door_needs_the_key_and_the_scope(self):
        self.assertEqual(self.get(self.client_with(), key=None).status_code, 401)
        self.assertEqual(self.get(self.client_with(key_row=OTHER_DOOR_ROW)).status_code, 403)


if __name__ == '__main__':
    unittest.main()
