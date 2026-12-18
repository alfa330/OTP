# -*- coding: utf-8 -*-
"""«Итоги года» оператора: правила, сборка ответа, ручки и проводка.

Что сторожится:
  * сезон баннера — декабрь и январь по Алматы, тот же, что на фронте (общие примеры
    tests/fixtures/year_review_season.json);
  * «топ-N%» — только при десяти и больше коллегах с ненулевым показателем, ничьи — в
    пользу человека, ноль — без места; показываем лишь лучшую половину;
  * серия смен, любимый день недели, самый загруженный день, пороги шума темпа и
    среднего звонка;
  * образ года — по самому сильному месту; новичку без сильного места — «Новая звезда»;
  * итоги складываются из месяцев «Учёта часов» (числа совпадают с тем, что видит
    оператор), дни — из daily_hours;
  * показатели коллег считаются раз на окно кэша, журнал оценок — тоже;
  * чужие итоги — только супер-админу и админу; неверный год — 400;
  * музыка — за авторизацией, промах кэшируется на время, файла нет в репозитории;
  * чат-менеджер (13.12.2026): чаты, скорость ответа («меньше — лучше»), оценка клиентов
    взвешенно и только от 20 оценок, образы «Мастер переписки», «Молния», «Любимец клиентов»;
  * супервайзер: команда по истории групп, её работа, прослушка и разборы, качество команды,
    звезда команды, образы «Капитан», «Мотор», «Чуткое ухо», «Наставник», «Хранитель», «Опора»;
  * вид итогов выбирается по роли и модели группы;
  * раздел подключён: Blueprint с оценками и музыкой, баннер оператору и СВ в сезон, истории
    поверх портала, 3D-модели из Blender лежат рядом и лёгкие.

SQL исполняется в tests/test_year_review_postgres.py (нужен локальный Postgres).
"""

import importlib.util
import json
import re
import subprocess
import sys
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from flask import Flask
except ImportError:  # pragma: no cover
    Flask = None

from year_review import audience, queries, routes, rules, service  # noqa: E402

FIXTURE = json.loads((ROOT / 'tests' / 'fixtures' / 'year_review_season.json').read_text(encoding='utf-8'))


def almaty_date(moment):
    utc = datetime.strptime(moment, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    return (utc + timedelta(hours=5)).date()


def population(**overrides):
    base = {
        'talk': {i: 10000 + i * 1000 for i in range(1, 13)},
        'calls': {i: 5000 + i * 100 for i in range(1, 13)},
        'days': {i: 150 + i for i in range(1, 13)},
        'pace': {i: 5.0 + i * 0.1 for i in range(1, 13)},
        'avg_call': {i: 150.0 + i for i in range(1, 13)},
        'quality': {i: 80.0 + i for i in range(1, 13)},
    }
    base.update(overrides)
    return base


class SeasonAndYearTest(unittest.TestCase):
    def test_season_matches_frontend_examples(self):
        for moment, expected in FIXTURE['season']:
            self.assertEqual(rules.season_year(almaty_date(moment)), expected, moment)

    def test_default_and_parsed_year(self):
        self.assertEqual(rules.default_year(date(2026, 12, 11)), 2026)
        self.assertEqual(rules.default_year(date(2027, 1, 10)), 2026)
        self.assertEqual(rules.default_year(date(2027, 6, 1)), 2026)
        today = date(2026, 12, 11)
        self.assertEqual(rules.parse_year(None, today), 2026)
        self.assertEqual(rules.parse_year('2025', today), 2025)
        self.assertIsNone(rules.parse_year('2027', today))
        self.assertIsNone(rules.parse_year('2019', today))
        self.assertIsNone(rules.parse_year('год', today))

    def test_period_stops_today(self):
        self.assertEqual(rules.year_bounds(2026, date(2026, 12, 11)), (date(2026, 1, 1), date(2026, 12, 11)))
        self.assertEqual(rules.year_bounds(2025, date(2026, 12, 11)), (date(2025, 1, 1), date(2025, 12, 31)))

    def test_first_name_from_surname_first(self):
        self.assertEqual(rules.first_name('Арманова Айгерим Болатовна'), 'Айгерим')
        self.assertEqual(rules.first_name('Айгерим'), 'Айгерим')
        self.assertEqual(rules.first_name(''), '')


class PlaceAmongColleaguesTest(unittest.TestCase):
    def test_top_percent(self):
        values = list(range(1, 11))  # десять коллег
        self.assertEqual(rules.top_percent(10, values), 10)
        self.assertEqual(rules.top_percent(1, values), 100)
        self.assertEqual(rules.top_percent(6, values), 50)
        # ничья — в пользу человека: выше него только строго больше
        self.assertEqual(rules.top_percent(5, [5] * 10), 10)

    def test_no_place_without_colleagues_or_value(self):
        self.assertIsNone(rules.top_percent(10, list(range(1, 10))))
        self.assertIsNone(rules.top_percent(0, list(range(1, 20))))
        self.assertIsNone(rules.top_percent(None, list(range(1, 20))))
        self.assertIsNone(rules.top_percent(5, [0] * 5 + list(range(1, 9))))

    def test_only_best_half_is_shown(self):
        self.assertEqual(rules.shown_top(50), 50)
        self.assertIsNone(rules.shown_top(51))
        self.assertIsNone(rules.shown_top(None))


class DayPatternsTest(unittest.TestCase):
    def test_longest_streak(self):
        days = [date(2026, 7, d) for d in (1, 2, 3, 5, 6, 7, 8, 9, 20)]
        self.assertEqual(rules.longest_streak(days), 5)
        self.assertEqual(rules.longest_streak([]), 0)
        self.assertEqual(rules.longest_streak([date(2026, 12, 31), date(2026, 12, 31)]), 1)

    def test_favorite_weekday_and_busiest_day(self):
        days = [date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 14), date(2026, 12, 15)]
        self.assertEqual(rules.favorite_weekday(days), 0)  # пн и вт поровну — раньший
        self.assertIsNone(rules.favorite_weekday([]))
        self.assertEqual(rules.busiest_day([(date(2026, 3, 10), 90), (date(2026, 3, 9), 90), (date(2026, 1, 2), 10)]),
                         (date(2026, 3, 9), 90))
        self.assertIsNone(rules.busiest_day([(date(2026, 3, 9), 0)]))

    def test_noise_thresholds(self):
        self.assertIsNone(rules.pace(100, 10))
        self.assertAlmostEqual(rules.pace(200, 20), 10.0)
        self.assertIsNone(rules.avg_call_seconds(100, 10))
        self.assertAlmostEqual(rules.avg_call_seconds(100, 50), 120.0)


class ArchetypeTest(unittest.TestCase):
    def test_strongest_place_wins_and_order_breaks_ties(self):
        pick = rules.pick_archetype({'voice': 20, 'sprinter': 8, 'soul': None, 'marathon': 8, 'quality': 30}, False)
        self.assertEqual(pick, {'code': 'sprinter', 'top_percent': 8})

    def test_rookie_without_strong_place(self):
        self.assertEqual(rules.pick_archetype({'voice': 40}, True), {'code': 'rookie', 'top_percent': None})
        self.assertEqual(rules.pick_archetype({'voice': 10}, True), {'code': 'voice', 'top_percent': 10})

    def test_half_and_fallback(self):
        self.assertEqual(rules.pick_archetype({'marathon': 45}, False), {'code': 'marathon', 'top_percent': 45})
        self.assertEqual(rules.pick_archetype({'marathon': 70, 'voice': None}, False), {'code': 'steady', 'top_percent': None})
        self.assertEqual(rules.pick_archetype({}, False), {'code': 'steady', 'top_percent': None})


class ComposeTest(unittest.TestCase):
    PERSON = {'id': 99, 'name': 'Арманова Айгерим', 'department': 'СЗоВ', 'hire_date': date(2024, 3, 12)}

    def compose(self, **overrides):
        months = [('2026-{:02d}'.format(m), 50.0, 1000 + m, 150.0) for m in range(1, 13)]
        days = [(date(2026, 3, 9), 213, 8.0), (date(2026, 3, 10), 60, 8.0), (date(2026, 3, 11), 0, 0.0),
                (date(2026, 3, 12), 55, 7.9)]
        pop = population()
        pop['talk'][99] = 36000
        kwargs = dict(person=self.PERSON, year=2026, start=date(2026, 1, 1), end=date(2026, 12, 11), months=months,
                      days=days, quality={'count': 18, 'avg': 94.24}, population=pop)
        kwargs.update(overrides)
        return rules.compose(**kwargs)

    def test_totals_come_from_months(self):
        review = self.compose()
        self.assertTrue(review['has_data'])
        self.assertEqual(review['talk']['minutes'], 36000)  # 12 × 50 ч
        self.assertEqual(review['talk']['continuous_days'], 25.0)
        self.assertEqual(review['calls']['total'], sum(1000 + m for m in range(1, 13)))
        self.assertEqual(review['shifts']['hours'], 1800)
        self.assertEqual(review['months'][11], {'month': '2026-12', 'calls': 1012, 'talk_minutes': 3000})
        self.assertEqual(review['best_month']['month'], '2026-12')

    def test_days_and_people(self):
        review = self.compose()
        self.assertEqual(review['shifts']['days'], 3)  # день без звонков и часов — не смена
        self.assertEqual(review['shifts']['longest_streak'], 2)
        self.assertEqual(review['calls']['busiest_day'], {'date': '2026-03-09', 'calls': 213})
        self.assertEqual(review['person']['first_name'], 'Айгерим')
        self.assertEqual(review['person']['hire_date'], '2024-03-12')
        self.assertEqual(review['talk']['top_percent'], 8)  # больше всех из 13: ⌈100/13⌉
        self.assertEqual(review['archetype'], {'code': 'voice', 'top_percent': 8})
        self.assertEqual(review['quality'], {'count': 18, 'avg': 94.2, 'top_percent': 9})  # лучше всех 12: ⌈100/12⌉

    def test_quality_needs_enough_evaluations(self):
        self.assertIsNone(self.compose(quality={'count': 4, 'avg': 99.0})['quality'])
        self.assertIsNone(self.compose(quality=None)['quality'])

    def test_no_data(self):
        review = self.compose(months=[], days=[])
        self.assertFalse(review['has_data'])
        self.assertIsNone(review['archetype'])
        self.assertIsNone(review['best_month'])
        self.assertEqual(len(review['months']), 12)

    def test_months_outside_year_are_ignored(self):
        review = self.compose(months=[('2025-12', 100.0, 5000, 150.0), ('2026-01', 1.0, 10, 8.0)])
        self.assertEqual(review['calls']['total'], 10)


class FakeCursorDb:
    def __init__(self):
        self.cursors = 0

    @contextmanager
    def _get_cursor(self):
        self.cursors += 1
        yield object()


class NoHeadsMixin:
    """Итоги руководителя (15.12.2026) — своя ветка build_review: в этих тестах человек ничем не руководит."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(queries, 'load_headed_departments', return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)


class ServiceCacheTest(NoHeadsMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        service.reset_cache()

    def tearDown(self):
        service.reset_cache()

    def test_population_and_journal_once_per_window(self):
        db = FakeCursorDb()
        clock = mock.Mock(return_value=100.0)
        quality_loader = mock.Mock(return_value={'operators': {7: {'count': 9, 'avg_score': 91.0}}})
        pop = {'talk': {7: 1000}, 'calls': {7: 500}, 'hours': {7: 100.0}, 'days': {7: 50}}
        with mock.patch.object(queries, 'load_person', return_value={'id': 7, 'name': 'Тест Оператор', 'role': 'operator',
                                                                     'hire_date': None, 'department': ''}), \
                mock.patch.object(queries, 'load_months', return_value=[('2026-05', 10.0, 500, 100.0)]), \
                mock.patch.object(queries, 'load_days', return_value=[(date(2026, 5, 4), 50, 8.0)]), \
                mock.patch.object(queries, 'load_operator_model', return_value='operator'), \
                mock.patch.object(queries, 'load_chat_days', return_value=[]), \
                mock.patch.object(queries, 'load_population', side_effect=lambda *a: {k: dict(v) for k, v in pop.items()}) as load_pop:
            first = service.build_review(db, person_id=7, year=2026, today=date(2026, 12, 11),
                                         quality_loader=quality_loader, clock=clock)
            second = service.build_review(db, person_id=7, year=2026, today=date(2026, 12, 11),
                                          quality_loader=quality_loader, clock=clock)
            clock.return_value = 100.0 + service.POPULATION_TTL_SECONDS + 1
            service.build_review(db, person_id=7, year=2026, today=date(2026, 12, 11),
                                 quality_loader=quality_loader, clock=clock)
        self.assertEqual(first, second)
        self.assertEqual(load_pop.call_count, 2)
        self.assertEqual(quality_loader.call_count, 2)
        self.assertEqual(first['quality'], {'count': 9, 'avg': 91.0, 'top_percent': None})
        # журнал читается за весь день конца периода
        start, end = quality_loader.call_args[0]
        self.assertEqual((start, end), (datetime(2026, 1, 1), datetime(2026, 12, 11, 23, 59, 59, 999999)))

    def test_journal_failure_does_not_break_review(self):
        db = FakeCursorDb()
        broken = mock.Mock(side_effect=RuntimeError('журнал лежит'))
        with mock.patch.object(queries, 'load_person', return_value={'id': 7, 'name': 'Тест', 'role': 'operator',
                                                                     'hire_date': None, 'department': ''}), \
                mock.patch.object(queries, 'load_months', return_value=[]), \
                mock.patch.object(queries, 'load_days', return_value=[]), \
                mock.patch.object(queries, 'load_operator_model', return_value='operator'), \
                mock.patch.object(queries, 'load_chat_days', return_value=[]), \
                mock.patch.object(queries, 'load_population', return_value={'talk': {}, 'calls': {}, 'hours': {}, 'days': {}}):
            review = service.build_review(db, person_id=7, year=2026, today=date(2026, 12, 11), quality_loader=broken)
        self.assertFalse(review['has_data'])

    def test_unknown_person(self):
        with mock.patch.object(queries, 'load_person', return_value=None):
            with self.assertRaises(service.YearReviewError) as caught:
                service.build_review(FakeCursorDb(), person_id=5, year=2026, today=date(2026, 12, 11))
        self.assertEqual(caught.exception.status, 404)


@unittest.skipIf(Flask is None, 'flask не установлен')
class RoutesTest(unittest.TestCase):
    def make_client(self, requester_id=7, role='operator', music=None):
        app = Flask(__name__)
        db = FakeCursorDb()
        self.music_loader = mock.Mock(return_value=music)
        self.music_saver = mock.Mock()
        self.clock = mock.Mock(return_value=1000.0)
        app.register_blueprint(routes.build_year_review_blueprint(
            db=db,
            require_api_key=lambda fn: fn,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (requester_id, None, None),
            music_loader=self.music_loader,
            music_saver=self.music_saver,
            today=lambda: date(2026, 12, 11),
            clock=self.clock,
        ))
        self.role = role
        return app.test_client()

    def person(self, cursor, user_id):
        return {'id': user_id, 'name': 'Человек', 'role': self.role, 'hire_date': None, 'department': ''}

    SZOV = {'id': 7, 'department': 'szov', 'role': 'operator'}

    def test_own_review(self):
        client = self.make_client()
        with mock.patch.object(service, 'availability', return_value=(self.SZOV, None)) as available, \
                mock.patch.object(service, 'build_review', return_value={'year': 2026, 'has_data': True}) as build:
            response = client.get('/api/year_review')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {'year': 2026, 'has_data': True, 'season_year': 2026, 'preview': False})
        self.assertEqual(build.call_args.kwargs['person_id'], 7)
        self.assertEqual(build.call_args.kwargs['year'], 2026)
        self.assertEqual(build.call_args.kwargs['department'], 'szov')
        self.assertEqual(available.call_args[0][1:], (7, date(2026, 12, 11)))

    def test_own_review_only_when_shown(self):
        # Владелец 14.12.2026: итоги — СВ СЗоВ и ОП и операторам их групп, показ включает админ, он же скрывает.
        for reason in ('season', 'audience', 'disabled', 'hidden'):
            client = self.make_client()
            entry = None if reason in ('season', 'audience') else self.SZOV
            with mock.patch.object(service, 'availability', return_value=(entry, reason)), \
                    mock.patch.object(service, 'build_review') as build:
                response = client.get('/api/year_review')
            self.assertEqual(response.status_code, 404, reason)
            self.assertEqual(response.get_json()['code'], 'YEAR_REVIEW_NOT_AVAILABLE', reason)
            build.assert_not_called()

    def test_foreign_review_only_for_admins(self):
        client = self.make_client(role='operator')
        with mock.patch.object(queries, 'load_person', side_effect=self.person), \
                mock.patch.object(service, 'build_review') as build:
            response = client.get('/api/year_review?operator_id=8')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()['code'], 'YEAR_REVIEW_FORBIDDEN')
        build.assert_not_called()

        # Владелец 15.12.2026: настройки и чужие итоги — только суперадминам.
        client = self.make_client(role='admin')
        with mock.patch.object(queries, 'load_person', side_effect=self.person), \
                mock.patch.object(service, 'build_review') as build:
            self.assertEqual(client.get('/api/year_review?operator_id=8').status_code, 403)
        build.assert_not_called()
        for role in ('super_admin', 'superadmin'):
            client = self.make_client(role=role)
            # Суперадмин смотрит итоги любого — и того, кому показ выключен или скрыт: проверить перед показом.
            with mock.patch.object(queries, 'load_person', side_effect=self.person), \
                    mock.patch.object(service, 'availability') as available, \
                    mock.patch.object(service, 'audience_entry', return_value={'id': 8, 'department': 'op'}), \
                    mock.patch.object(service, 'build_review', return_value={'year': 2026}) as build:
                response = client.get('/api/year_review?operator_id=8')
            self.assertEqual(response.status_code, 200, role)
            self.assertEqual(build.call_args.kwargs['person_id'], 8)
            self.assertEqual(build.call_args.kwargs['department'], 'op')
            self.assertTrue(response.get_json()['preview'])
            available.assert_not_called()

    def test_own_id_needs_no_rights_and_bad_input(self):
        client = self.make_client()
        with mock.patch.object(service, 'availability', return_value=(self.SZOV, None)), \
                mock.patch.object(service, 'build_review', return_value={'year': 2026}):
            self.assertEqual(client.get('/api/year_review?operator_id=7').status_code, 200)
        self.assertEqual(client.get('/api/year_review?operator_id=abc').get_json()['code'], 'YEAR_REVIEW_BAD_OPERATOR')
        self.assertEqual(client.get('/api/year_review?year=2019').get_json()['code'], 'YEAR_REVIEW_BAD_YEAR')
        self.assertEqual(client.get('/api/year_review?year=2027').status_code, 400)

    def test_audience_only_for_admins(self):
        listing = {'year': 2026, 'enabled': False, 'people': [], 'counts': {}}
        expected = dict(listing, music=False)
        for role, status in (('operator', 403), ('sv', 403), ('admin', 403), ('super_admin', 200)):
            client = self.make_client(role=role)
            with mock.patch.object(queries, 'load_person', side_effect=self.person), \
                    mock.patch.object(service, 'load_audience', return_value=listing) as load, \
                    mock.patch.object(queries, 'save_enabled') as save_enabled, \
                    mock.patch.object(queries, 'save_hidden') as save_hidden:
                got = client.get('/api/year_review/audience')
                switched = client.post('/api/year_review/audience/settings', json={'enabled': True})
                hidden = client.post('/api/year_review/audience/41', json={'hidden': True})
            self.assertEqual((got.status_code, switched.status_code, hidden.status_code), (status,) * 3, role)
            if status == 403:
                self.assertEqual(got.get_json()['code'], 'YEAR_REVIEW_FORBIDDEN')
                load.assert_not_called()
                save_enabled.assert_not_called()
                save_hidden.assert_not_called()
                continue
            self.assertEqual(got.get_json(), expected)
            self.assertEqual(load.call_args[0][1], date(2026, 12, 11))
            self.assertEqual(switched.get_json(), {'year': 2026, 'enabled': True})
            self.assertEqual(save_enabled.call_args[0][1:], (2026, True, 7))
            self.assertEqual(hidden.get_json(), {'year': 2026, 'id': 41, 'hidden': True})
            self.assertEqual(save_hidden.call_args[0][1:], (2026, 41, True, 7))

    def test_audience_switches_validate_input(self):
        client = self.make_client(role='super_admin')
        with mock.patch.object(queries, 'load_person', side_effect=self.person), \
                mock.patch.object(queries, 'save_enabled') as save_enabled, \
                mock.patch.object(queries, 'save_hidden') as save_hidden:
            self.assertEqual(client.post('/api/year_review/audience/settings', json={'enabled': 'да'}).get_json()['code'],
                             'YEAR_REVIEW_BAD_ENABLED')
            self.assertEqual(client.post('/api/year_review/audience/41', json={}).get_json()['code'], 'YEAR_REVIEW_BAD_HIDDEN')
        save_enabled.assert_not_called()
        save_hidden.assert_not_called()
        with mock.patch.object(queries, 'load_person', side_effect=lambda cursor, user_id: self.person(cursor, user_id)
                               if user_id == 7 else None), \
                mock.patch.object(queries, 'save_hidden') as save_hidden:
            response = client.post('/api/year_review/audience/999', json={'hidden': False})
        self.assertEqual(response.status_code, 404)
        save_hidden.assert_not_called()

    def test_lookup_and_show_switch(self):
        client = self.make_client(role='super_admin')
        found = [{'id': 9, 'name': 'Азанов Сабыр', 'reason': 'Глава отдела «Тез КЦ» — итоги руководителей только у СЗоВ и ОП'}]
        with mock.patch.object(queries, 'load_person', side_effect=self.person), \
                mock.patch.object(service, 'lookup', return_value=found) as lookup, \
                mock.patch.object(service, 'set_person_show', return_value={'show': True, 'included': True}) as switch:
            got = client.get('/api/year_review/audience/lookup?q=Азан')
            shown = client.post('/api/year_review/audience/9', json={'show': True, 'hidden': False})
        self.assertEqual(got.get_json(), {'people': found})
        self.assertEqual(lookup.call_args[0][1:], (date(2026, 12, 11), 'Азан'))
        self.assertEqual(shown.get_json(), {'show': True, 'included': True})
        self.assertEqual(switch.call_args[0][1:], (date(2026, 12, 11), 9, True, 7))
        client = self.make_client(role='sv')
        with mock.patch.object(queries, 'load_person', side_effect=self.person), \
                mock.patch.object(service, 'lookup') as lookup:
            self.assertEqual(client.get('/api/year_review/audience/lookup?q=Азан').status_code, 403)
        lookup.assert_not_called()

    M4A = b'\x00\x00\x00\x18ftypM4A ' + b'\x00' * (routes.MUSIC_MIN_BYTES + 100)
    MP3 = b'ID3\x04\x00' + b'\x00' * (routes.MUSIC_MIN_BYTES + 100)

    def upload(self, client, data, name='music.m4a'):
        import io
        return client.post('/api/year_review/music', data={'file': (io.BytesIO(data), name)},
                           content_type='multipart/form-data')

    def test_music_upload_by_admin_is_served_at_once(self):
        # Владелец 15.12.2026: «нужно добавить музыку» — файл кладёт админ во вкладке, ключи хранилища — у сервера.
        for role in ('operator', 'admin'):
            client = self.make_client(role=role, music=None)
            with mock.patch.object(queries, 'load_person', side_effect=self.person):
                self.assertEqual(self.upload(client, self.M4A).status_code, 403, role)
            self.music_saver.assert_not_called()

        client = self.make_client(role='super_admin', music=None)
        with mock.patch.object(queries, 'load_person', side_effect=self.person):
            self.assertEqual(client.get('/api/year_review/music').status_code, 404)  # промах запомнен
            self.assertEqual(self.upload(client, b'tiny').get_json()['code'], 'YEAR_REVIEW_MUSIC_EMPTY')
            self.assertEqual(self.upload(client, b'<html>' + b'x' * routes.MUSIC_MIN_BYTES).get_json()['code'],
                             'YEAR_REVIEW_MUSIC_TYPE')
            big = self.upload(client, b'\x00\x00\x00\x18ftyp' + b'\x00' * (routes.MUSIC_MAX_BYTES + 1))
            self.assertEqual((big.status_code, big.get_json()['code']), (413, 'YEAR_REVIEW_MUSIC_TOO_BIG'))
            self.music_saver.assert_not_called()
            done = self.upload(client, self.M4A)
            self.assertEqual(done.get_json(), {'music': True, 'size': len(self.M4A), 'type': 'audio/mp4'})
            self.music_saver.assert_called_once_with(self.M4A, 'audio/mp4')
            served = client.get('/api/year_review/music')  # сразу, без ожидания промаха
            self.assertEqual((served.status_code, served.mimetype, served.data), (200, 'audio/mp4', self.M4A))
            self.upload(client, self.MP3, 'music.mp3')
            self.assertEqual(client.get('/api/year_review/music').mimetype, 'audio/mpeg')
        self.assertEqual(self.music_loader.call_count, 1)

    def test_music_save_failure_and_no_storage(self):
        client = self.make_client(role='super_admin')
        self.music_saver.side_effect = RuntimeError('бакет недоступен')
        with mock.patch.object(queries, 'load_person', side_effect=self.person):
            failed = self.upload(client, self.M4A)
        self.assertEqual((failed.status_code, failed.get_json()['code']), (500, 'YEAR_REVIEW_MUSIC_SAVE_FAILED'))
        self.assertEqual(client.get('/api/year_review/music').status_code, 404)

    def test_audience_listing_tells_if_music_is_there(self):
        for music, expected in ((None, False), (self.M4A, True)):
            client = self.make_client(role='super_admin', music=music)
            with mock.patch.object(queries, 'load_person', side_effect=self.person), \
                    mock.patch.object(service, 'load_audience', return_value={'people': []}):
                self.assertEqual(client.get('/api/year_review/audience').get_json()['music'], expected)

    def test_music_served_and_miss_cached(self):
        client = self.make_client(music=b'\x00\x00\x00\x18ftypM4A ')
        response = client.get('/api/year_review/music')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, 'audio/mp4')
        self.assertIn('private', response.headers['Cache-Control'])
        client.get('/api/year_review/music')
        self.assertEqual(self.music_loader.call_count, 1)

        client = self.make_client(music=None)
        self.assertEqual(client.get('/api/year_review/music').status_code, 404)
        client.get('/api/year_review/music')
        self.assertEqual(self.music_loader.call_count, 1)  # промах помнится
        self.clock.return_value = 1000.0 + routes.MUSIC_MISS_TTL_SECONDS + 1
        client.get('/api/year_review/music')
        self.assertEqual(self.music_loader.call_count, 2)


class KindAndHelpersTest(unittest.TestCase):
    def test_kind_by_role_and_group_model(self):
        self.assertEqual(rules.review_kind('sv', 'operator'), 'sv')
        self.assertEqual(rules.review_kind('supervisor', None), 'sv')
        self.assertEqual(rules.review_kind('operator', 'chat_manager'), 'chat')
        self.assertEqual(rules.review_kind('operator', 'tez_op'), 'operator')
        self.assertEqual(rules.review_kind('operator', None), 'operator')

    def test_lower_is_better_place(self):
        values = [20, 30, 40, 50, 60, 70, 80, 90, 100, 110]
        self.assertEqual(rules.top_percent_low(20, values), 10)
        self.assertEqual(rules.top_percent_low(110, values), 100)
        self.assertIsNone(rules.top_percent_low(30, values[:9]))
        self.assertIsNone(rules.top_percent_low(0, values))

    def test_chat_rating_weighted_like_hours(self):
        avg, count = rules.chat_rating([(48.0, 10, 4.8), (None, None, 4.0), (0, 0, None)])
        self.assertEqual(count, 11)
        self.assertAlmostEqual(avg, 52.0 / 11)
        self.assertEqual(rules.chat_rating([]), (None, 0))

    def test_initials_and_fallbacks(self):
        self.assertEqual(rules.initials('Арманова Айгерим'), 'АА')
        self.assertEqual(rules.initials('бекова'), 'Б')
        self.assertEqual(rules.pick_from({}, rules.SV_ARCHETYPE_ORDER, False, 'pillar'), {'code': 'pillar', 'top_percent': None})
        self.assertEqual(rules.pick_from({'mentor': 9, 'captain': 9}, rules.SV_ARCHETYPE_ORDER, False, 'pillar'),
                         {'code': 'captain', 'top_percent': 9})


class ComposeChatTest(unittest.TestCase):
    PERSON = {'id': 41, 'name': 'Ибраева Жанель', 'department': 'СЗоВ', 'hire_date': date(2024, 6, 1)}

    def population(self):
        return {
            'chats': {i: 8000 + i * 100 for i in range(1, 12)},
            'response': {i: 30.0 + i * 5 for i in range(1, 12)},
            'rating': {i: 4.5 + i * 0.02 for i in range(1, 12)},
            'days': {i: 150 + i for i in range(1, 12)},
        }

    def test_totals_speed_rating_and_place(self):
        days = [(date(2026, 3, 9), 171, 200.0, 41, 4.88, 22.0), (date(2026, 3, 10), 60, None, None, 4.9, 26.0),
                (date(2026, 5, 4), 55, 50.0, 10, 5.0, None)]
        review = rules.compose_chat(person=self.PERSON, year=2026, start=date(2026, 1, 1), end=date(2026, 12, 11),
                                    chat_days=days, work_days=[(date(2026, 3, 11), 0, 8.0)], line_hours=24.0,
                                    population=self.population())
        self.assertEqual(review['kind'], 'chat')
        self.assertEqual(review['chats']['total'], 286)
        self.assertEqual(review['chats']['busiest_day'], {'date': '2026-03-09', 'chats': 171})
        self.assertEqual(review['shifts']['days'], 4)
        self.assertEqual(review['response']['avg_seconds'], 24)  # среднее дневных средних
        self.assertEqual(review['response']['top_percent'], 10)  # быстрее всех 11 коллег: ⌈100/11⌉
        self.assertEqual(review['rating']['count'], 52)
        self.assertEqual(review['rating']['scale'], 5)
        self.assertAlmostEqual(review['rating']['avg'], round((200.0 + 4.9 + 50.0) / 52, 2))
        self.assertEqual(review['months'][2], {'month': '2026-03', 'chats': 231})
        self.assertEqual(review['best_month']['month'], '2026-03')
        self.assertEqual(review['archetype'], {'code': 'lightning', 'top_percent': 10})  # «Любимец» тоже 10 — порядок

    def test_messages_since_first_day_with_data(self):
        days = [(date(2026, 3, 9), 100, None, None, None, 30.0), (date(2026, 9, 2), 60, None, None, None, 30.0),
                (date(2026, 9, 3), 40, None, None, None, 30.0)]
        review = rules.compose_chat(person=self.PERSON, year=2026, start=date(2026, 1, 1), end=date(2026, 12, 11),
                                    chat_days=days, work_days=[], line_hours=0, population=self.population(),
                                    messages_by_day={date(2026, 9, 2): 600, date(2026, 9, 3): 300, date(2026, 9, 4): 0})
        # До сентября данных о сообщениях нет — «в каждом чате» считается по чатам с 2 сентября, а не за год.
        self.assertEqual(review['messages'], {'total': 900, 'since': '2026-09-02', 'per_chat': 9, 'busiest_day': '2026-09-02'})
        self.assertIsNone(rules.compose_chat(person=self.PERSON, year=2026, start=date(2026, 1, 1), end=date(2026, 12, 11),
                                             chat_days=days, work_days=[], line_hours=0, population=self.population())['messages'])

    def test_rating_needs_twenty_ratings_and_no_chats_no_data(self):
        days = [(date(2026, 3, 9), 50, 45.0, 9, 5.0, 30.0)]
        review = rules.compose_chat(person=self.PERSON, year=2026, start=date(2026, 1, 1), end=date(2026, 12, 11),
                                    chat_days=days, work_days=[], line_hours=0, population=self.population())
        self.assertIsNone(review['rating'])
        empty = rules.compose_chat(person=self.PERSON, year=2026, start=date(2026, 1, 1), end=date(2026, 12, 11),
                                   chat_days=[], work_days=[], line_hours=0, population=self.population())
        self.assertFalse(empty['has_data'])
        self.assertIsNone(empty['archetype'])
        self.assertIsNone(empty['response'])


class ComposeSvTest(unittest.TestCase):
    PERSON = {'id': 31, 'name': 'Сапарбеков Тимур', 'department': 'СЗоВ', 'hire_date': date(2023, 5, 15)}

    def compose(self, **overrides):
        kwargs = dict(
            person=self.PERSON, year=2026, start=date(2026, 1, 1), end=date(2026, 12, 11),
            team_days=[(date(2026, 1, 5), 30.0, 900, 0), (date(2026, 7, 6), 40.0, 1200, 15)],
            members=[(1, 'Арманова Айгерим', 3000, 700, 0, True), (2, 'Бекенов Ерлан', 2000, 900, 0, True),
                     (3, 'Ушедший Сотрудник', 500, 100, 0, False)],
            evaluations={'count': 146, 'calls': 122, 'chats': 24, 'avg': 91.56, 'listened_seconds': 132840.0,
                         'linked_calls': 110, 'longest_seconds': 2830.0, 'chat_messages': 512},
            feedbacks={'count': 52, 'minutes': 1765.0},
            team_quality={'count': 302, 'avg': 90.46},
            population={'team_size': {i: i for i in range(1, 11)}, 'kinds': {i: 'calls' for i in range(1, 11)},
                        'contacts_calls': {i: i * 100 for i in range(1, 11)}, 'contacts_chats': {},
                        'evaluations_calls': {i: i * 10 for i in range(1, 11)}, 'evaluations_chats': {},
                        'feedbacks': {i: i for i in range(1, 11)}, 'team_quality': {i: 85.0 + i for i in range(1, 11)}},
        )
        kwargs.update(overrides)
        return rules.compose_sv(**kwargs)

    def test_calls_supervisor_has_no_chats(self):
        review = self.compose()
        self.assertEqual((review['kind'], review['sv_kind']), ('sv', 'calls'))
        self.assertEqual((review['team']['size'], review['team']['current']), (3, 2))
        self.assertEqual(review['team']['minutes'], 4200)
        self.assertEqual(review['team']['calls'], 2100)
        self.assertNotIn('chats', review['team'])
        self.assertEqual(review['team']['initials'], ['АА', 'ЕБ', 'СУ'])
        self.assertEqual(review['months'][6], {'month': '2026-07', 'calls': 1200, 'talk_minutes': 2400})
        self.assertEqual(review['best_month']['month'], '2026-07')
        # Оценки — только звонки: 122 из 146, без сообщений чатов.
        self.assertEqual(review['evaluations'], {
            'count': 122, 'avg': 91.6, 'listened_minutes': 2214,
            'listened_complete': True,  # длительность известна у 110 из 122 звонков — больше 80 %
            'longest_minutes': 47, 'top_percent': 10,  # лучший из 10
        })
        self.assertEqual(review['feedbacks'], {'count': 52, 'minutes': 1765, 'top_percent': 10})
        self.assertEqual(review['team_quality']['avg'], 90.5)
        self.assertEqual(review['star'], {'name': 'Арманова Айгерим', 'first_name': 'Айгерим', 'metric': 'minutes', 'value': 3000})
        self.assertEqual(review['archetype']['code'], 'engine')  # 2115 обращений больше всех; порядок: капитан → мотор

    def test_listening_time_is_partial_when_links_are_missing(self):
        review = self.compose(evaluations={'count': 10, 'calls': 10, 'chats': 0, 'avg': 90.0, 'avg_calls': 90.0, 'listened_seconds': 1800.0,
                                           'linked_calls': 5, 'longest_seconds': 600.0, 'chat_messages': 0})
        self.assertFalse(review['evaluations']['listened_complete'])
        self.assertEqual(review['evaluations']['listened_minutes'], 30)

    def test_chats_supervisor_has_no_calls(self):
        review = self.compose(
            sv_kind='chats', team_days=[(date(2026, 5, 4), 0.0, 0, 300), (date(2026, 9, 2), 0.0, 0, 240)],
            members=[(5, 'Ибраева Жанель', 0, 0, 900, True), (6, 'Сейткали Аружан', 0, 0, 400, True)],
            evaluations={'count': 30, 'calls': 4, 'chats': 26, 'avg': 89.0, 'avg_calls': 95.0, 'avg_chats': 88.04,
                         'listened_seconds': 900.0, 'linked_calls': 4, 'longest_seconds': 400.0, 'chat_messages': 580},
            team_chat={'rating': 4.811, 'rating_count': 2100, 'response': 41.4},
            team_messages={date(2026, 9, 2): 2000, date(2026, 11, 30): 1500, date(2026, 12, 1): 0},
            population={'team_size': {1: 2}, 'kinds': {1: 'chats', 2: 'calls'}, 'contacts_chats': {1: 9000}, 'contacts_calls': {2: 99999},
                        'evaluations_calls': {2: 500}, 'evaluations_chats': {1: 10}, 'feedbacks': {}, 'team_quality': {}},
        )
        self.assertEqual(review['sv_kind'], 'chats')
        team = review['team']
        self.assertEqual(team['chats'], 540)
        self.assertEqual(team['messages'], {'total': 3500, 'since': '2026-09-02'})
        self.assertEqual(team['rating'], {'avg': 4.81, 'count': 2100, 'scale': 5})
        self.assertEqual(team['response_seconds'], 41)
        for key in ('minutes', 'calls', 'continuous_days'):
            self.assertNotIn(key, team)
        self.assertEqual(review['evaluations'], {'count': 26, 'avg': 88.0, 'top_percent': None, 'chat_messages': 580})
        self.assertEqual(review['months'][4], {'month': '2026-05', 'chats': 300})
        self.assertEqual(review['star'], {'name': 'Ибраева Жанель', 'first_name': 'Жанель', 'metric': 'chats', 'value': 900})

    def test_chat_population_compares_like_with_like(self):
        population = {'kinds': {1: 'chats', 2: 'calls', 3: 'chats'}, 'contacts_chats': {1: 10, 3: 30}, 'contacts_calls': {2: 999},
                      'evaluations_calls': {2: 50, 1: 7}, 'evaluations_chats': {1: 20, 3: 5}}
        self.assertEqual(sorted(rules.sv_population_values(population, 'contacts', 'chats')), [10, 30])
        self.assertEqual(sorted(rules.sv_population_values(population, 'evaluations', 'calls')), [5, 20, 50])

    def test_chat_team_star_and_fallback(self):
        review = self.compose(sv_kind='chats', team_days=[], members=[(5, 'Ибраева Жанель', 0, 0, 900, True)],
                              evaluations={'count': 0, 'avg': None}, feedbacks={'count': 0, 'minutes': 0},
                              team_quality=None, population={})
        self.assertEqual(review['star']['metric'], 'chats')
        self.assertIsNone(review['evaluations'])
        self.assertIsNone(review['feedbacks'])
        self.assertIsNone(review['team']['messages'])
        self.assertIsNone(review['team']['rating'])
        self.assertEqual(review['archetype'], {'code': 'pillar', 'top_percent': None})
        nobody = self.compose(team_days=[], members=[], evaluations={'count': 0}, feedbacks={'count': 0},
                              team_quality=None, population={})
        self.assertFalse(nobody['has_data'])


class ServiceKindTest(NoHeadsMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        service.reset_cache()

    def tearDown(self):
        service.reset_cache()

    def test_supervisor_and_chat_dispatch(self):
        db = FakeCursorDb()
        sv = {'id': 31, 'name': 'Сапарбеков Тимур', 'role': 'sv', 'hire_date': None, 'department': ''}
        with mock.patch.object(queries, 'load_person', return_value=sv), \
                mock.patch.object(queries, 'load_team_days', return_value=[(date(2026, 2, 2), 1.0, 30, 0)]), \
                mock.patch.object(queries, 'load_team_members', return_value=[(1, 'Арманова Айгерим', 60, 30, 0, True)]), \
                mock.patch.object(queries, 'load_evaluations_by', return_value={'count': 3, 'avg': 90.0}), \
                mock.patch.object(queries, 'load_feedbacks_by', return_value={'count': 1, 'minutes': 30.0}), \
                mock.patch.object(queries, 'load_sv_population', return_value={'team_size': {31: 1}, 'contacts': {}, 'evaluations': {},
                                                                              'feedbacks': {}, 'members': {31: {1}}}), \
                mock.patch.object(queries, 'load_sv_kind', return_value='calls'), \
                mock.patch.object(queries, 'load_team_chat_stats') as team_chat, \
                mock.patch.object(queries, 'load_operator_model') as model:
            review = service.build_review(db, person_id=31, year=2026, today=date(2026, 12, 11),
                                          quality_loader=lambda a, b: {'operators': {1: {'count': 6, 'avg_score': 92.0}}})
        model.assert_not_called()
        team_chat.assert_not_called()  # у СВ по звонкам чаты не читаются вовсе
        self.assertEqual((review['kind'], review['sv_kind']), ('sv', 'calls'))
        self.assertEqual(review['team_quality'], {'count': 6, 'avg': 92.0, 'top_percent': None})

        chat = {'id': 41, 'name': 'Ибраева Жанель', 'role': 'operator', 'hire_date': None, 'department': ''}
        with mock.patch.object(queries, 'load_person', return_value=chat), \
                mock.patch.object(queries, 'load_operator_model', return_value=None), \
                mock.patch.object(queries, 'load_months', return_value=[]), \
                mock.patch.object(queries, 'load_chat_days', return_value=[(date(2026, 4, 1), 50, None, None, None, 30.0)]), \
                mock.patch.object(queries, 'load_days', return_value=[]), \
                mock.patch.object(queries, 'load_chat_messages', return_value={date(2026, 4, 1): 410}), \
                mock.patch.object(queries, 'load_chat_population', return_value={'chats': {41: 50}, 'response': {41: 30.0},
                                                                                'rating': {}, 'rating_count': {}, 'days': {41: 1}}):
            review = service.build_review(db, person_id=41, year=2026, today=date(2026, 12, 11))
        self.assertEqual(review['kind'], 'chat')  # без групп: чаты есть, звонков нет
        self.assertEqual(review['chats']['total'], 50)
        self.assertEqual(review['messages'], {'total': 410, 'since': '2026-04-01', 'per_chat': 8, 'busiest_day': '2026-04-01'})

    def test_team_quality_weighted(self):
        quality = {1: {'count': 10, 'avg': 90.0}, 2: {'count': 30, 'avg': 80.0}, 3: {'count': 0, 'avg': 99.0}}
        self.assertEqual(service.team_quality([1, 2, 3, 4], quality), {'count': 40, 'avg': 82.5})
        self.assertIsNone(service.team_quality([4], quality))


class WiringTest(unittest.TestCase):
    def test_pixel_models_match_generator_and_replace_3d(self):
        # 14.12.2026 «без 3д с пиксельными моделями»: данные — ровно вывод scripts/year_review/pixel_models.py.
        path = ROOT / 'scripts' / 'year_review' / 'pixel_models.py'
        spec = importlib.util.spec_from_file_location('year_review_pixel_models', path)
        generator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(generator)
        data = generator.build()
        stored = (ROOT / 'src' / 'components' / 'year_review' / 'pixelArtData.js').read_text(encoding='utf-8')
        self.assertEqual(stored, generator.dump(data))
        for name in ('headset', 'handset', 'trophy', 'spheres', 'chat', 'team', 'stopwatch'):
            self.assertIn(name, data['models'])
        self.assertEqual(sorted(data['digit']['glyphs']), list('0123456789'))
        folder = ROOT / 'src' / 'components' / 'year_review'
        for name in ('YearReviewSlides.jsx', 'YearReviewBanner.jsx', 'YearReviewStories.jsx'):
            self.assertNotIn('assets/3d/', (folder / name).read_text(encoding='utf-8'), name)
        # Владелец 14.12.2026: «делаем пиксельный вариант» — картинок 3D в поставке нет.
        self.assertFalse((folder / 'assets' / '3d').exists())

    def test_audience_tab_for_admins_in_events(self):
        # Владелец 14.12.2026: «сделай список у кого отображается, так же возможность им их отключать».
        events = (ROOT / 'src' / 'components' / 'events' / 'EventsView.jsx').read_text(encoding='utf-8')
        self.assertIn("React.lazy(() => import('../year_review/YearReviewAudience'))", events)
        self.assertIn("{ value: 'year_review', label: 'Итоги года' }", events)
        self.assertIn('YEAR_REVIEW_ADMIN_ROLES.has(', events)
        # Только суперадмины (владелец 15.12.2026).
        self.assertIn("const YEAR_REVIEW_ADMIN_ROLES = new Set(['super_admin', 'superadmin', 'super-admin', 'super admin']);", events)
        self.assertEqual(rules.PREVIEW_ROLES, frozenset({'super_admin', 'superadmin', 'super-admin', 'super admin'}))
        self.assertIn('yearReviewSeason() !== null', events)
        app = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')
        self.assertEqual(app.count('onOpenYearReview={openYearReviewOf}'), app.count('<EventsView\n'))
        schema = (ROOT / 'db' / 'schema.py').read_text(encoding='utf-8')
        self.assertIn('self._init_year_review_schema_tx(cursor)', schema)
        self.assertIn('from year_review.schema import init_year_review_schema', schema)

    def test_blueprint_registered_with_journal_and_music(self):
        source = (ROOT / 'bot_schedule2.py').read_text(encoding='utf-8')
        self.assertIn('from year_review.routes import build_year_review_blueprint', source)
        block = source[source.index('build_year_review_blueprint(\n'):][:700]
        self.assertIn('quality_loader=lambda start, end: db.get_average_scores_for_period(start, end)', block)
        self.assertIn('music_loader=lambda: _year_review_music_bytes()', block)
        self.assertIn('music_saver=lambda data, content_type: _year_review_music_save(data, content_type)', block)
        saver = source[source.index('def _year_review_music_save('):][:900]
        self.assertIn("os.getenv('YEAR_REVIEW_MUSIC_FILE')", saver)
        self.assertIn('blob(YEAR_REVIEW_MUSIC_BLOB)', saver)
        self.assertIn('upload_from_string(data, content_type=content_type)', saver)
        self.assertIn("YEAR_REVIEW_MUSIC_BLOB = 'year_review/music.m4a'", source)

    def test_app_shows_banner_to_operator_in_season_and_stories_on_top(self):
        app = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')
        self.assertIn("import('./components/year_review/YearReviewStories')", app)
        self.assertIn("import('./components/year_review/YearReviewBanner')", app)
        # Кому баннер — решает сервер (15.12.2026: включённый вручную тренер или глава тоже его видит).
        self.assertIn("view === 'hours' && user && yearReviewSeason() !== null", app)
        self.assertIn("view === 'profile' && user && yearReviewSeason() !== null", app)
        self.assertEqual(app.count('<YearReviewBanner'), 3)
        # СВ после входа попадает в «Журнал оценок» — полоса над ним, журнал ниже на её высоту.
        # Полоса — всем, кому итоги положены (15.12.2026: руководитель тоже); кому — решает сервер.
        self.assertIn("isCallEvaluationView && user && yearReviewSeason() !== null", app)
        self.assertIn("yearReviewStripShown && isCallEvaluationView ? 'calc(100vh - 24px - 76px)'", app)
        self.assertIn('{user && yearReviewRequest.open && (', app)
        self.assertIn("params.get('year_review_operator')", app)

    def test_app_passes_viewer_to_every_year_review_mount(self):
        # 14.12.2026: выход не перезагружает страницу — без id вошедшего кэш отдавал итоги прошлой учётки.
        app = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')
        mounts = [part.split('/>', 1)[0] for part in re.split(r'<YearReview(?:Banner|Stories)\b', app)[1:]]
        self.assertEqual(len(mounts), 4)
        for mount in mounts:
            self.assertIn('viewerId={user.id}', mount)

    def test_music_is_not_in_repository(self):
        try:
            tracked = subprocess.run(['git', 'ls-files'], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest('git недоступен')
        audio = [path for path in tracked.splitlines()
                 if 'year_review' in path and path.rsplit('.', 1)[-1].lower() in ('m4a', 'mp3', 'aac', 'wav', 'ogg')]
        self.assertEqual(audio, [])


if __name__ == '__main__':
    unittest.main()


class AudienceTest(unittest.TestCase):
    """Владелец 14.12.2026: «у супервайзеров СЗоВ и ОП, так же для их операторов в группах; тренерам, стажёрам и
    руководителям это не нужно; Тез КЦ и остальным не нужно подключать»."""

    USERS = [
        {'id': 1, 'name': 'Сапарбеков Тимур', 'role': 'sv', 'department_code': 'szov'},
        {'id': 2, 'name': 'Арманова Айгерим', 'role': 'operator', 'department_code': 'szov'},
        {'id': 3, 'name': 'Ибраева Жанель', 'role': 'operator', 'department_code': 'szov'},
        {'id': 4, 'name': 'Оспанов Ержан', 'role': 'supervisor', 'department_code': 'op'},
        {'id': 5, 'name': 'Кайратов Асет', 'role': 'operator', 'department_code': 'op'},
        {'id': 6, 'name': 'Бекова Дана', 'role': 'operator', 'department_code': 'op'},
        {'id': 7, 'name': 'Глава Отдела', 'role': 'sv', 'department_code': 'szov'},       # глава — руководитель
        {'id': 8, 'name': 'Стажёр Новый', 'role': 'trainee', 'department_code': 'szov'},  # роль стажёра
        {'id': 9, 'name': 'Тренер Опытный', 'role': 'trainer', 'department_code': 'szov'},
        {'id': 10, 'name': 'Тезов СВ', 'role': 'sv', 'department_code': 'tez'},          # Тез КЦ
        {'id': 11, 'name': 'Безгруппы Оператор', 'role': 'operator', 'department_code': 'szov'},
        {'id': 12, 'name': 'Карточкабез Отдела', 'role': 'sv', 'department_code': None},  # ведёт группу ОП
        {'id': 13, 'name': 'Админов Админ', 'role': 'admin', 'department_code': 'szov'},
    ]
    MEMBERSHIPS = [
        {'user_id': 1, 'kind': 'sv', 'group_id': 101, 'group_name': 'Линия 1', 'model': 'operator', 'department_code': 'szov'},
        {'user_id': 2, 'kind': 'operator', 'group_id': 101, 'group_name': 'Линия 1', 'model': 'operator',
         'department_code': 'szov'},
        {'user_id': 3, 'kind': 'operator', 'group_id': 102, 'group_name': 'Чаты', 'model': 'chat_manager',
         'department_code': 'szov'},
        {'user_id': 5, 'kind': 'operator', 'group_id': 201, 'group_name': 'Основа', 'model': 'op_osnova',
         'department_code': 'op'},
        {'user_id': 6, 'kind': 'operator', 'group_id': 202, 'group_name': 'Верификаторы', 'model': 'op_verificator',
         'department_code': 'op'},
        {'user_id': 7, 'kind': 'sv', 'group_id': 103, 'group_name': 'Линия 2', 'model': 'operator', 'department_code': 'szov'},
        {'user_id': 8, 'kind': 'operator', 'group_id': 101, 'group_name': 'Линия 1', 'model': 'operator',
         'department_code': 'szov'},
        {'user_id': 9, 'kind': 'operator', 'group_id': 101, 'group_name': 'Линия 1', 'model': 'operator',
         'department_code': 'szov'},
        {'user_id': 12, 'kind': 'sv', 'group_id': 203, 'group_name': 'Поток', 'model': 'op_potok', 'department_code': 'op'},
    ]

    def test_rule(self):
        people = audience.build_audience(self.USERS, self.MEMBERSHIPS, heads={7})
        # СЗоВ, потом ОП; в отделе СВ раньше операторов; дальше по ФИО.
        self.assertEqual([person['id'] for person in people], [1, 2, 3, 12, 4, 6, 5])
        by_id = {person['id']: person for person in people}
        self.assertEqual(by_id[1]['title'], 'Супервайзер')
        self.assertEqual(by_id[1]['groups'], ['Линия 1'])
        self.assertEqual(by_id[3]['title'], 'Чат-менеджер')
        self.assertEqual(by_id[2]['title'], 'Оператор')
        self.assertEqual(by_id[6]['title'], 'Верификатор')
        self.assertEqual((by_id[4]['department'], by_id[4]['groups']), ('op', []))  # СВ ОП по карточке, без групп
        self.assertEqual((by_id[12]['department'], by_id[12]['department_label']), ('op', 'ОП'))  # по группе
        self.assertEqual(by_id[5]['role'], 'operator')
        for missing in (7, 8, 9, 10, 11, 13):
            self.assertNotIn(missing, by_id)

    def test_operator_takes_department_of_group(self):
        users = [{'id': 21, 'name': 'Переведённый', 'role': 'operator', 'department_code': 'tez'}]
        memberships = [{'user_id': 21, 'kind': 'operator', 'group_id': 1, 'group_name': 'Основа', 'model': 'op_osnova',
                        'department_code': 'op'}]
        self.assertEqual(audience.build_audience(users, memberships, set())[0]['department'], 'op')

    def test_summary(self):
        people = audience.build_audience(self.USERS, self.MEMBERSHIPS, heads={7})
        counts = audience.summarize(people, hidden={2, 4, 999})
        self.assertEqual(counts, {'total': 7, 'shown': 5, 'hidden': 2, 'heads': 0, 'sv': 2, 'operators': 3,
                                  'by_department': {'szov': 2, 'op': 3}})


class AvailabilityTest(unittest.TestCase):
    ENTRY = {'id': 7, 'department': 'szov'}

    def check(self, today, entry, enabled, hidden, included=frozenset()):
        with mock.patch.object(service, 'audience_entry', return_value=entry), \
                mock.patch.object(queries, 'load_show_state', return_value=(enabled, hidden)), \
                mock.patch.object(queries, 'load_included', return_value=set(included)), \
                mock.patch.object(service, '_manual_entries', return_value=[{'id': 7, 'department': 'tez', 'manual': True}]):
            return service.availability(FakeCursorDb(), 7, today)

    def test_reasons(self):
        season = date(2026, 12, 14)
        self.assertEqual(self.check(date(2026, 6, 1), self.ENTRY, True, set()), (None, 'season'))
        self.assertEqual(self.check(season, None, True, set()), (None, 'audience'))
        self.assertEqual(self.check(season, self.ENTRY, False, set()), (self.ENTRY, 'disabled'))
        self.assertEqual(self.check(season, self.ENTRY, True, {7}), (self.ENTRY, 'hidden'))
        self.assertEqual(self.check(season, self.ENTRY, True, {8}), (self.ENTRY, None))
        # Не по правилу, но включён вручную (владелец 15.12.2026) — показ и скрытие действуют так же.
        manual = {'id': 7, 'department': 'tez', 'manual': True}
        self.assertEqual(self.check(season, None, True, set(), included={7}), (manual, None))
        self.assertEqual(self.check(season, None, False, set(), included={7}), (manual, 'disabled'))
        self.assertEqual(self.check(season, None, True, set(), included={8}), (None, 'audience'))

    def test_missing_tables_mean_not_shown(self):
        with mock.patch.object(service, 'audience_entry', return_value=self.ENTRY), \
                mock.patch.object(queries, 'load_show_state', side_effect=RuntimeError('нет таблицы')):
            self.assertEqual(service.availability(FakeCursorDb(), 7, date(2026, 12, 14)), (self.ENTRY, 'disabled'))

    def test_listing_marks_hidden(self):
        users = [{'id': 1, 'name': 'Б', 'role': 'sv', 'department_code': 'szov'},
                 {'id': 2, 'name': 'А', 'role': 'sv', 'department_code': 'op'}]
        with mock.patch.object(queries, 'load_audience_inputs', return_value=(users, [], set())), \
                mock.patch.object(queries, 'load_show_state', return_value=(True, {2})), \
                mock.patch.object(queries, 'load_included', return_value=set()):
            listing = service.load_audience(FakeCursorDb(), date(2026, 12, 14))
        self.assertEqual((listing['year'], listing['enabled']), (2026, True))
        self.assertEqual([(person['id'], person['hidden']) for person in listing['people']], [(1, False), (2, True)])
        self.assertEqual(listing['counts']['shown'], 1)


class OpCallsTest(NoHeadsMixin, unittest.TestCase):
    """Звонки ОП — из «Касаний» (владелец 14.12.2026: «да можешь добавить»)."""

    def test_months_and_days_mix_touches_with_hours(self):
        per_day = {date(2026, 10, 5): (30, 3600), date(2026, 11, 2): (10, 1800)}
        months = [('2026-03', 5.0, 99, 120.0), ('2026-10', 0.0, 0, 150.0)]
        self.assertEqual(service._op_months(months, per_day),
                         [('2026-03', 0.0, 0, 120.0), ('2026-10', 1.0, 30, 150.0), ('2026-11', 0.5, 10, 0.0)])
        days = [(date(2026, 3, 2), 7, 8.0), (date(2026, 10, 5), 0, 8.0)]
        self.assertEqual(service._op_days(days, per_day),
                         [(date(2026, 3, 2), 0, 8.0), (date(2026, 10, 5), 30, 8.0), (date(2026, 11, 2), 10, 0.0)])

    def test_team_counts_only_days_in_group(self):
        touches = {'асетов асет': {date(2026, 10, 1): (5, 600), date(2026, 11, 1): (7, 1200)},
                   'данова дана': {date(2026, 10, 1): (3, 360)}}
        members = [(5, 'Асетов  Асет', 0, 0, 0, True), (6, 'Данова Дана', 0, 0, 0, False), (9, 'Без Звонков', 0, 0, 0, True)]
        intervals = {5: [(date(2026, 10, 15), date(2026, 12, 14))], 6: [(date(2026, 1, 1), date(2026, 10, 1))]}
        days, team = service._op_team(members, intervals, touches)
        self.assertEqual(days, [(date(2026, 10, 1), 0.1, 3, 0), (date(2026, 11, 1), 1200 / 3600.0, 7, 0)])
        self.assertEqual(team, [(5, 'Асетов  Асет', 20, 7, 0, True), (6, 'Данова Дана', 6, 3, 0, False),
                                (9, 'Без Звонков', 0, 0, 0, True)])

    def test_compose_marks_since_and_paces_by_period(self):
        person = {'id': 5, 'name': 'Асетов Асет', 'department': 'ОП', 'hire_date': date(2024, 2, 1)}
        review = rules.compose(
            person=person, year=2026, start=date(2026, 1, 1), end=date(2026, 12, 14),
            months=[('2026-10', 10.0, 300, 160.0)], days=[(date(2026, 10, 5), 300, 8.0)], quality=None,
            population={}, calls_since=date(2026, 10, 1), pace_hours=60.0,
        )
        self.assertEqual(review['calls']['since'], '2026-10-01')
        self.assertEqual(review['talk']['since'], '2026-10-01')
        self.assertEqual(review['calls']['per_hour'], 5.0)  # 300 звонков за 60 часов периода, а не за 160 года

        review = rules.compose(
            person=person, year=2026, start=date(2026, 1, 1), end=date(2026, 12, 14),
            months=[('2026-03', 0.0, 0, 160.0), ('2026-10', 10.0, 300, 160.0)],
            days=[(date(2026, 3, 2), 0, 8.0), (date(2026, 3, 3), 0, 8.0), (date(2026, 10, 5), 200, 8.0),
                  (date(2026, 10, 6), 100, 8.0)],
            quality=None, population={}, calls_since=date(2026, 10, 1), pace_hours=60.0,
        )
        self.assertEqual(review['shifts']['days'], 4)
        self.assertEqual(review['calls']['per_shift'], 150)  # 300 звонков за 2 смены с 01.10, а не за 4 года

    def test_shifts_without_calls_are_a_review(self):
        person = {'id': 6, 'name': 'Данова Дана', 'department': 'ОП', 'hire_date': None}
        review = rules.compose(
            person=person, year=2026, start=date(2026, 1, 1), end=date(2026, 12, 14),
            months=[('2026-11', 0.0, 0, 150.0)], days=[(date(2026, 11, 3), 0, 8.0), (date(2026, 11, 4), 0, 8.0)],
            quality=None, population={},
        )
        self.assertTrue(review['has_data'])
        self.assertEqual(review['shifts']['days'], 2)
        self.assertIsNone(review['calls']['since'])

    def test_build_review_op_operator_uses_touches(self):
        service.reset_cache()
        person = {'id': 5, 'name': 'Асетов Асет', 'role': 'operator', 'hire_date': date(2024, 2, 1), 'department': 'ОП'}
        touches = (date(2026, 10, 1), {'асетов асет': {date(2026, 10, 6): (40, 4800), date(2026, 11, 3): (20, 1200)}})
        population = {'talk': {5: 100}, 'calls': {5: 60}, 'hours': {5: 16.0}, 'days': {5: 2}}
        with mock.patch.object(queries, 'load_person', return_value=person), \
                mock.patch.object(queries, 'load_months', return_value=[('2026-10', 3.0, 99, 80.0)]), \
                mock.patch.object(queries, 'load_days', return_value=[(date(2026, 10, 6), 99, 8.0)]), \
                mock.patch.object(queries, 'load_operator_model', return_value='op_osnova'), \
                mock.patch.object(queries, 'load_chat_days', return_value=[]), \
                mock.patch.object(queries, 'load_touch_table', return_value=touches), \
                mock.patch.object(queries, 'load_hours_by_operator', return_value={5: 24.0}), \
                mock.patch.object(service, '_verifier_chats', return_value=(date(2026, 9, 1), {})) as verifier_chats, \
                mock.patch.object(service, '_op_population', return_value=population) as op_population, \
                mock.patch.object(queries, 'load_population') as szov_population:
            review = service.build_review(FakeCursorDb(), person_id=5, year=2026, today=date(2026, 12, 14),
                                          department='op')
        service.reset_cache()
        szov_population.assert_not_called()
        op_population.assert_called_once()
        verifier_chats.assert_called_once()
        self.assertEqual(review['chats'], {'total': 0, 'since': None, 'per_shift': None, 'top_percent': None,
                                           'busiest_day': None})  # чатов нет — и подписи «с 1 сентября» нет
        self.assertEqual(review['calls']['total'], 60)
        self.assertEqual(review['calls']['since'], '2026-10-01')
        self.assertEqual(review['talk']['minutes'], 100)
        self.assertEqual(review['calls']['per_hour'], 2.5)  # 60 звонков / 24 часа с 01.10, а не 80 часов октября
        self.assertEqual(review['shifts']['days'], 2)


class ExplainTest(unittest.TestCase):
    """Почему человека нет в списке (владелец 15.12.2026: «почему у супервайзера … его нету?» → «да сделай»)."""

    def explain(self, role='sv', status='working', department_code='szov', department_name='СЗоВ — Служба заботы о водителях',
                memberships=(), headed=()):
        user = {'id': 9, 'name': 'Человек', 'role': role, 'status': status, 'department_code': department_code,
                'department_name': department_name}
        return audience.explain(user, list(memberships), list(headed))

    def test_reasons(self):
        self.assertEqual(self.explain(status='fired'), 'Уволен')
        # Глава СЗоВ или ОП — в правиле (свои итоги руководителя); причина — только у глав других отделов.
        self.assertEqual(self.explain(headed=['Тез КЦ']), 'Глава отдела «Тез КЦ» — итоги руководителей только у СЗоВ и ОП')
        self.assertEqual(self.explain(headed=['Фронт офисы — Алматы']),
                         'Глава отдела «Фронт офисы» — итоги руководителей только у СЗоВ и ОП')
        self.assertEqual(self.explain(role='trainer'), 'Тренер — итоги только супервайзерам и операторам')
        self.assertEqual(self.explain(role='trainee'), 'Стажёр — итоги только супервайзерам и операторам')
        self.assertEqual(self.explain(role='admin'), 'Админ — итоги только супервайзерам и операторам')
        tez_group = {'kind': 'sv', 'group_name': 'Тез линия', 'model': 'tez_line', 'department_code': 'tez',
                     'department_name': 'Тез КЦ'}
        self.assertEqual(self.explain(department_code='tez', department_name='Тез КЦ', memberships=[tez_group]),
                         'Отдел «Тез КЦ», ведёт «Тез линия» (Тез КЦ) — итоги только СЗоВ и ОП')
        self.assertEqual(self.explain(department_code=None, department_name=''),
                         'Отдел «не указан», групп СЗоВ и ОП сейчас не ведёт')
        self.assertIsNone(self.explain())  # СВ СЗоВ — в правиле
        operator_tez = dict(tez_group, kind='operator')
        self.assertEqual(self.explain(role='operator', memberships=[operator_tez]),
                         'В группе «Тез линия» (Тез КЦ) — итоги только СЗоВ и ОП')
        self.assertEqual(self.explain(role='operator'), 'Сейчас не состоит ни в одной группе')
        szov_group = dict(operator_tez, group_name='Линия', department_code='szov')
        self.assertIsNone(self.explain(role='operator', memberships=[szov_group]))

    def test_manual_entry(self):
        user = {'id': 9, 'name': 'Азанов Сабыр', 'role': 'sv', 'status': 'working', 'department_code': 'op',
                'department_name': 'Отдел продаж'}
        entry = audience.manual_entry(user, [], 'Глава отдела «Тез КЦ» — итоги руководителей только у СЗоВ и ОП')
        self.assertEqual((entry['department'], entry['department_label'], entry['title'], entry['manual']),
                         ('op', 'ОП', 'Супервайзер', True))
        tez = audience.manual_entry(dict(user, role='operator', department_code='tez', department_name='Тез КЦ'),
                                    [{'kind': 'operator', 'group_name': 'Тез линия', 'model': 'tez_line',
                                      'department_code': 'tez', 'department_name': 'Тез КЦ'}], 'причина')
        self.assertEqual((tez['department'], tez['department_label'], tez['groups']), ('other', 'Тез КЦ', ['Тез линия']))
        trainer = audience.manual_entry(dict(user, role='trainer'), [], 'причина')
        self.assertEqual(trainer['title'], 'Тренер')


class PersonSwitchTest(unittest.TestCase):
    def test_rule_person_is_hidden_and_others_included(self):
        for in_rule, show, hidden, included in ((True, False, True, False), (True, True, False, False),
                                                (False, True, False, True), (False, False, False, False)):
            with mock.patch.object(service, 'audience_entry', return_value={'id': 5} if in_rule else None), \
                    mock.patch.object(queries, 'save_hidden') as save_hidden, \
                    mock.patch.object(queries, 'save_included') as save_included:
                result = service.set_person_show(FakeCursorDb(), date(2026, 12, 15), 5, show, 1)
            self.assertEqual((result['hidden'], result['included'], result['in_rule']), (hidden, included, in_rule))
            self.assertEqual(save_hidden.call_args[0][1:4], (2026, 5, hidden))
            self.assertEqual(save_included.call_args[0][1:4], (2026, 5, included))

    def test_lookup_needs_two_letters(self):
        with mock.patch.object(queries, 'load_people') as load:
            self.assertEqual(service.lookup(FakeCursorDb(), date(2026, 12, 15), ' а '), [])
        load.assert_not_called()


class HeadReviewTest(unittest.TestCase):
    """Итоги руководителя СЗоВ или ОП (владелец 15.12.2026: «отдельно для Ару и Абдраман Зарины»)."""

    PERSON = {'id': 70, 'name': 'Абдраман Зарина', 'department': 'ОП', 'hire_date': date(2022, 1, 10)}

    def compose(self, **overrides):
        args = dict(
            person=self.PERSON, year=2026, start=date(2026, 1, 1), end=date(2026, 12, 15),
            departments=[{'code': 'op', 'name': 'Отдел продаж'}],
            days=[(date(2026, 10, 6), 10.0, 300, 0, 160.0, 20), (date(2026, 11, 3), 5.0, 150, 0, 80.0, 10)],
            operators=[(1, 'Асетов Нурлан', date(2026, 5, 4), True, 600, 300, 0),
                       (2, 'Кайратова Мира', date(2024, 2, 1), True, 300, 150, 0),
                       (3, 'Бекова Дана', date(2025, 8, 18), False, 0, 0, 0)],
            supervisors=[(9, 'Оспанов Ержан', True)],
            quality={'count': 40, 'avg': 88.2}, chat_stats={}, feedbacks={'count': 12, 'minutes': 360},
            best_team={'name': 'Оспанов Ержан', 'first_name': 'Ержан', 'avg': 91.5, 'count': 40},
            calls_since=date(2026, 10, 1),
        )
        args.update(overrides)
        return rules.compose_head(**args)

    def test_department_numbers(self):
        review = self.compose()
        self.assertEqual((review['kind'], review['department_label']), ('head', 'ОП'))
        self.assertEqual(review['team'], {'people': 3, 'current': 2, 'newcomers': 1, 'supervisors': 1,
                                          'initials': ['НА', 'ДБ', 'МК']})  # имя, потом фамилия — как у коллег СВ
        self.assertEqual((review['talk']['minutes'], review['calls']['total']), (900, 450))
        self.assertEqual((review['talk']['since'], review['calls']['since']), ('2026-10-01', '2026-10-01'))
        self.assertIsNone(review['best_month'])  # звонки ОП — не за весь год
        self.assertIsNone(review['chats'])
        self.assertEqual(review['hours'], {'total': 240, 'shifts': 30})
        self.assertEqual(review['busiest_day'], {'date': '2026-10-06', 'contacts': 300, 'calls': 300, 'chats': 0})
        self.assertEqual(review['quality'], {'count': 40, 'avg': 88.2})
        self.assertEqual(review['feedbacks'], {'count': 12, 'minutes': 360})
        self.assertEqual(review['star'], {'name': 'Асетов Нурлан', 'first_name': 'Нурлан', 'metric': 'minutes', 'value': 600})
        self.assertIsNone(review['chat_star'])
        self.assertEqual(review['archetype']['code'], 'dept_captain')

    def test_archetype_by_own_numbers(self):
        self.assertEqual(rules.pick_head_archetype(100, 10, {'count': 500, 'avg': 92.0}), 'dept_quality')
        self.assertEqual(rules.pick_head_archetype(20, 6, {'count': 500, 'avg': 85.0}), 'dept_growth')
        self.assertEqual(rules.pick_head_archetype(100, 6, None), 'dept_captain')  # 6 из 100 — не приток
        self.assertEqual(rules.pick_head_archetype(10, 4, None), 'dept_captain')   # меньше пяти новичков

    def test_szov_full_year_with_chats(self):
        review = self.compose(
            departments=[{'code': 'szov', 'name': 'СЗоВ — Служба заботы о водителях'}], calls_since=None,
            days=[(date(2026, 3, 9), 4.0, 120, 150, 15.5, 2), (date(2026, 7, 1), 1.0, 40, 10, 8.0, 1)],
            operators=[(1, 'Голосова Айгерим', None, True, 240, 120, 0), (2, 'Чатова Жанель', None, True, 0, 0, 160)],
            chat_stats={'rating': 4.8, 'rating_count': 30, 'response': 31.4},
        )
        self.assertEqual(review['department_label'], 'СЗоВ')
        self.assertEqual(review['chats'], {'total': 160, 'since': None, 'rating': {'avg': 4.8, 'count': 30, 'scale': 5},
                                           'response_seconds': 31})
        self.assertEqual(review['best_month']['month'], '2026-03')
        self.assertEqual(review['chat_star']['name'], 'Чатова Жанель')
        self.assertIsNone(review['talk']['since'])

    def test_heads_in_audience(self):
        users = [{'id': 7, 'name': 'Ару', 'role': 'admin', 'department_code': 'szov'},
                 {'id': 8, 'name': 'Абдраман Зарина', 'role': 'sv', 'department_code': 'op'},
                 {'id': 10, 'name': 'Глава Тез', 'role': 'sv', 'department_code': 'tez'}]
        people = audience.build_audience(users, [], {7: ['szov'], 8: ['op'], 10: ['tez']})
        self.assertEqual([(person['id'], person['role'], person['title'], person['department']) for person in people],
                         [(7, 'head', 'Руководитель отдела', 'szov'), (8, 'head', 'Руководитель отдела', 'op')])
        both = audience.build_audience(users[:1], [], {7: ['szov', 'op']})
        self.assertEqual(both[0]['department_label'], 'СЗоВ и ОП')
        self.assertEqual(audience.summarize(people, set())['heads'], 2)


class VerifierChatsTest(NoHeadsMixin, unittest.TestCase):
    """Чаты верификаторов ОП (владелец 18.12.2026: у верификатора в итогах «не все данные … проверь по сообщениям»):
    до 18.12 итоги верификатора были только из смен и оценок, а его чаты — «Воронка ОП» (Wazzup, с 01.09.2026) и «Учёт
    часов» (Syntony, с 17.11.2026) — не читались нигде."""

    PERSON = {'id': 241, 'name': 'Верификаторова Адия', 'department': 'Отдел продаж', 'hire_date': date(2026, 2, 11)}

    def setUp(self):
        super().setUp()
        service.reset_cache()
        self.addCleanup(service.reset_cache)

    def compose(self, **overrides):
        chat_days = {date(2026, 9, 19): 40, date(2026, 10, 14): 120, date(2026, 10, 15): 90, date(2026, 11, 18): 25,
                     date(2025, 12, 30): 999}  # прошлый год не в счёт
        days = [(date(2026, 10, 14), 0, 8.0), (date(2026, 10, 16), 0, 6.0), (date(2026, 12, 3), 0, 0.9)]
        pop = population(chats={i: 1000 * i for i in range(1, 16)})
        kwargs = dict(person=self.PERSON, year=2026, start=date(2026, 1, 1), end=date(2026, 12, 18), months=[],
                      days=days, quality={'count': 50, 'avg': 95.9}, population=pop, calls_since=date(2026, 3, 1),
                      chat_days=chat_days, chats_since=date(2026, 9, 1))
        kwargs.update(overrides)
        return rules.compose(**kwargs)

    def test_chats_block_and_shifts_with_chat_days(self):
        review = self.compose()
        self.assertTrue(review['has_data'])
        self.assertEqual(review['chats']['total'], 275)
        self.assertEqual(review['chats']['since'], '2026-09-01')
        self.assertEqual(review['chats']['busiest_day'], {'date': '2026-10-14', 'chats': 120})
        # Смены — дни с часами и дни с чатами вместе: 19.09, 14.10, 15.10, 16.10, 18.11, 03.12.
        self.assertEqual(review['shifts']['days'], 6)
        self.assertEqual(review['chats']['per_shift'], 46)  # 275 / 6
        self.assertEqual(review['shifts']['longest_streak'], 3)
        # Раньше первых суток чатов смен нет — «с 1 сентября», а не «за год».
        self.assertEqual(review['shifts']['since'], '2026-09-01')
        # 275 чатов против 1 000–15 000 у пятнадцати верификаторов — не в лучшей половине.
        self.assertIsNone(review['chats']['top_percent'])
        self.assertEqual(review['calls']['total'], 0)

    def test_place_among_verifiers_and_archetype(self):
        review = self.compose(chat_days={date(2026, 10, day): 1000 for day in range(1, 21)})  # 20 000 — больше всех
        self.assertEqual(review['chats']['top_percent'], 7)  # ⌈100 / 15⌉
        self.assertEqual(review['archetype'], {'code': 'chat_master', 'top_percent': 7})
        self.assertIn('chat_master', rules.ARCHETYPE_ORDER)

    def test_shifts_before_chats_keep_year(self):
        review = self.compose(days=[(date(2026, 3, 2), 0, 8.0)])
        self.assertIsNone(review['shifts']['since'])  # смена в марте — значит, смены портал знает за год
        self.assertEqual(review['chats']['since'], '2026-09-01')

    def test_without_chats_nothing_changes(self):
        review = self.compose(chat_days={}, chats_since=None)
        self.assertEqual(review['chats'], {'total': 0, 'since': None, 'per_shift': None, 'top_percent': None,
                                           'busiest_day': None})
        self.assertEqual(review['shifts']['days'], 3)
        self.assertIsNone(review['shifts']['since'])
        only_chats = self.compose(days=[], quality=None)
        self.assertTrue(only_chats['has_data'])
        self.assertEqual(only_chats['shifts']['days'], 4)

    def test_data_since(self):
        start = date(2026, 1, 1)
        self.assertEqual(service.data_since(date(2026, 9, 1), start, date(2026, 2, 11)), date(2026, 9, 1))
        self.assertIsNone(service.data_since(date(2026, 9, 1), start, date(2026, 10, 2)))  # нанята позже — её чаты все
        self.assertIsNone(service.data_since(date(2025, 9, 1), start, None))  # 2027-й: данные с начала года
        self.assertIsNone(service.data_since(None, start, None))

    def test_syntony_boundary_follows_verifier_wallboard(self):
        from syntony_chats import verifiers
        with mock.patch.object(verifiers, 'source_enabled', return_value=True), \
                mock.patch.object(verifiers, 'first_day', return_value=date(2026, 11, 17)):
            self.assertEqual(service.verifier_syntony_from(), date(2026, 11, 17))
        with mock.patch.object(verifiers, 'source_enabled', return_value=False):
            self.assertIsNone(service.verifier_syntony_from())  # откат на Wazzup — все сутки из «Воронки ОП»

    def test_verifier_chats_cached_per_window(self):
        clock = mock.Mock(return_value=10.0)
        with mock.patch.object(service, 'verifier_syntony_from', return_value=date(2026, 11, 17)), \
                mock.patch.object(queries, 'load_verifier_chats_start', return_value=date(2026, 9, 1)) as first, \
                mock.patch.object(queries, 'load_verifier_chats', return_value={241: {date(2026, 9, 19): 40}}) as load:
            one = service._verifier_chats(object(), date(2026, 1, 1), date(2026, 12, 18), clock)
            two = service._verifier_chats(object(), date(2026, 1, 1), date(2026, 12, 18), clock)
        self.assertEqual(one, (date(2026, 9, 1), {241: {date(2026, 9, 19): 40}}))
        self.assertEqual(one, two)
        self.assertEqual((first.call_count, load.call_count), (1, 1))
        self.assertEqual(load.call_args[0][1:], (date(2026, 1, 1), date(2026, 12, 18), date(2026, 11, 17)))

    def test_op_population_counts_verifiers(self):
        users = [{'id': 241, 'name': 'Верификаторова Адия', 'role': 'operator', 'department_code': 'op'},
                 {'id': 5, 'name': 'Асетов Асет', 'role': 'operator', 'department_code': 'op'},
                 {'id': 9, 'name': 'Молчанов Тихон', 'role': 'operator', 'department_code': 'op'}]
        memberships = [{'user_id': uid, 'kind': 'operator', 'group_id': 13, 'group_name': 'Верификаторы',
                        'model': 'op_verificator', 'department_code': 'op'} for uid in (241, 9)]
        memberships.append({'user_id': 5, 'kind': 'operator', 'group_id': 36, 'group_name': 'Основа', 'model': 'op_osnova',
                            'department_code': 'op'})
        touches = {'асетов асет': {date(2026, 10, 1): (5, 600)}}
        chats = {241: {date(2026, 9, 19): 40, date(2026, 10, 1): 60}, 777: {date(2026, 9, 2): 10}}  # 777 уволен
        with mock.patch.object(queries, 'load_audience_inputs', return_value=(users, memberships, {})), \
                mock.patch.object(queries, 'load_hours_by_operator', return_value={5: 8.0}), \
                mock.patch.object(queries, 'load_work_days', return_value={241: {date(2026, 10, 1), date(2026, 10, 2)}}) as work:
            pop = service._op_population(object(), date(2026, 12, 18), date(2026, 1, 1), date(2026, 12, 18),
                                         date(2026, 3, 1), touches, chats)
        self.assertEqual(pop['chats'], {241: 100, 777: 10})  # «топ по чатам» — среди всех верификаторов года
        self.assertEqual(pop['days'], {5: 1, 241: 3})          # 19.09 (чаты), 01.10 (часы и чаты), 02.10 (часы)
        self.assertEqual(work.call_args[0][1], [5, 241])       # без звонков и чатов человек в смены коллег не идёт
        self.assertEqual(set(pop['talk']), {5})

    def test_build_review_verifier_gets_chats_since_first_day(self):
        person = dict(self.PERSON, role='operator')
        chats = {241: {date(2026, 10, 14): 120, date(2026, 11, 18): 25}}
        population = {'talk': {}, 'calls': {}, 'hours': {}, 'days': {241: 2}, 'chats': {241: 145}}
        with mock.patch.object(queries, 'load_person', return_value=person), \
                mock.patch.object(queries, 'load_months', return_value=[]), \
                mock.patch.object(queries, 'load_days', return_value=[(date(2026, 10, 14), 0, 8.0)]), \
                mock.patch.object(queries, 'load_operator_model', return_value='op_verificator'), \
                mock.patch.object(queries, 'load_chat_days', return_value=[]), \
                mock.patch.object(queries, 'load_touch_table', return_value=(date(2026, 3, 1), {})), \
                mock.patch.object(queries, 'load_hours_by_operator', return_value={}), \
                mock.patch.object(service, '_verifier_chats', return_value=(date(2026, 9, 1), chats)), \
                mock.patch.object(service, '_op_population', return_value=population) as op_population:
            review = service.build_review(FakeCursorDb(), person_id=241, year=2026, today=date(2026, 12, 18),
                                          department='op')
            self.assertIs(op_population.call_args[0][6], chats)  # коллеги — с теми же чатами
        self.assertEqual(review['kind'], 'operator')
        self.assertEqual(review['chats']['total'], 145)
        self.assertEqual(review['chats']['since'], '2026-09-01')
        self.assertEqual(review['shifts']['days'], 2)
        # Нанятому после 1 сентября подпись не нужна: его чаты все.
        service.reset_cache()
        late = dict(person, hire_date=date(2026, 9, 10))
        with mock.patch.object(queries, 'load_person', return_value=late), \
                mock.patch.object(queries, 'load_months', return_value=[]), \
                mock.patch.object(queries, 'load_days', return_value=[]), \
                mock.patch.object(queries, 'load_operator_model', return_value='op_verificator'), \
                mock.patch.object(queries, 'load_chat_days', return_value=[]), \
                mock.patch.object(queries, 'load_touch_table', return_value=(date(2026, 3, 1), {})), \
                mock.patch.object(queries, 'load_hours_by_operator', return_value={}), \
                mock.patch.object(service, '_verifier_chats', return_value=(date(2026, 9, 1), chats)), \
                mock.patch.object(service, '_op_population', return_value=population):
            review = service.build_review(FakeCursorDb(), person_id=241, year=2026, today=date(2026, 12, 18),
                                          department='op')
        self.assertIsNone(review['chats']['since'])
        self.assertIsNone(review['shifts']['since'])

    def test_szov_operator_does_not_read_verifier_chats(self):
        person = {'id': 7, 'name': 'Голосова Айгерим', 'role': 'operator', 'hire_date': None, 'department': 'СЗоВ'}
        with mock.patch.object(queries, 'load_person', return_value=person), \
                mock.patch.object(queries, 'load_months', return_value=[('2026-05', 10.0, 500, 100.0)]), \
                mock.patch.object(queries, 'load_days', return_value=[(date(2026, 5, 4), 50, 8.0)]), \
                mock.patch.object(queries, 'load_operator_model', return_value='operator'), \
                mock.patch.object(queries, 'load_chat_days', return_value=[]), \
                mock.patch.object(service, '_verifier_chats') as verifier_chats, \
                mock.patch.object(queries, 'load_population', return_value={'talk': {}, 'calls': {}, 'hours': {}, 'days': {}}):
            review = service.build_review(FakeCursorDb(), person_id=7, year=2026, today=date(2026, 12, 18),
                                          department='szov')
        verifier_chats.assert_not_called()
        self.assertEqual(review['chats']['total'], 0)

    def test_head_of_op_gets_department_chats(self):
        rows = [(date(2026, 10, 1), 2.0, 50, 0, 16.0, 2)]
        people = [(241, 'Верификаторова Адия', date(2026, 2, 11), True, 0, 0, 0),
                  (5, 'Асетов Асет', None, True, 120, 50, 0)]
        chats = {241: {date(2026, 10, 1): 60, date(2026, 9, 19): 40}, 888: {date(2026, 9, 19): 7}}  # 888 — не в отделе
        out_rows, out_people = service._with_verifier_chats(rows, people, chats)
        self.assertEqual(out_rows, [(date(2026, 10, 1), 2.0, 50, 60, 16.0, 2), (date(2026, 9, 19), 0.0, 0, 40, 0.0, 0)])
        self.assertEqual([item[6] for item in out_people], [100, 0])
        review = rules.compose_head(
            person={'id': 70, 'name': 'Отделова Зарина', 'department': 'ОП', 'hire_date': None}, year=2026,
            start=date(2026, 1, 1), end=date(2026, 12, 18), departments=[{'code': 'op', 'name': 'Отдел продаж'}],
            days=sorted(out_rows), operators=out_people, supervisors=[], quality=None, chat_stats={}, feedbacks={},
            calls_since=date(2026, 3, 1), chats_since=date(2026, 9, 1))
        self.assertEqual(review['chats'], {'total': 100, 'since': '2026-09-01', 'rating': None, 'response_seconds': None})
        self.assertEqual(review['chat_star']['name'], 'Верификаторова Адия')
