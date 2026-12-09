# -*- coding: utf-8 -*-
"""«Тайный Санта»: правила, жеребьёвка, права, ручки и проводка раздела.

Что сторожится:
  * имя тянется только из своего отдела, не своё и не своей второй учётки;
  * жеребьёвка по одному замыкается в цепочку при любом порядке прихода людей
    (симуляция тысяч порядков, и с дублем учётки);
  * ушедший из игры дарящий освобождает своего подопечного; ушедший
    подопечный — повод вытянуть другое имя, а не молчаливая подмена;
  * повторное «Вытянуть имя» не тянет второй раз;
  * ошибка жеребьёвки откатывает всё, что успели записать (GC пар);
  * пожелание: чистка совпадает с фронтом на общих примерах, предел один;
  * ход игры 02.12.2026: сроки главы и стадия по ним; вступление — подпись
    условий и пожелание одной транзакцией, пожелание потом не меняется; после
    срока вступить нельзя; тянут и выпадают только вступившие и только с дня
    жеребьёвки; в этот день — строка колокола и сообщение бота (одно на отдел);
  * отделы включает только супер-админ, сроки ставит глава своего отдела,
    пары видят глава группы и супер-админ, участникам — никто;
  * пары, заданные главой СЗоВ (04.12.2026): только он, только после сроков и
    суммы и до дня жеребьёвки, только среди вступивших; заданное выпадает,
    остальные тянут мимо заданных имён, цепочка замыкается при любом порядке
    и составе; для участника — обычная жеребьёвка;
  * пожелание участника (07.12.2026) меняют только владелец портала и Руслан —
    у того, кто в игре отдела и уже написал его; Санта видит новое, в учёте —
    «изменено» с тем, кто поменял; сам участник своё по-прежнему не меняет;
  * «Принёс подарок» (07.12.2026) отмечают руководитель СЗоВ, владелец портала и
    Руслан — у того, кто вытянул имя, отметка живёт на паре; видят её и выгружают
    учёт СЗоВ в Excel руководитель и все супер-админы; в файле — все из учёта,
    вступили они или нет;
  * раздел подключён: схема, Blueprint, флаг профиля, пункт меню, колокол,
    фоновое задание и гарды.

SQL исполняется в tests/test_secret_santa_postgres.py (нужен локальный Postgres).
"""

import copy
import io
import json
import random
import re
import struct
import sys
import unittest
from contextlib import contextmanager
from datetime import date, datetime, time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from flask import Flask
except ImportError:  # pragma: no cover
    Flask = None

from secret_santa import access, queries, report, routes, rules, schema, service  # noqa: E402
from tests import source_cache  # noqa: E402

APP_JSX = ROOT / 'src' / 'App.jsx'
MODEL_JS = ROOT / 'src' / 'components' / 'secret_santa' / 'santaModel.js'
SCENE_JS = ROOT / 'src' / 'components' / 'secret_santa' / 'santaScene.js'
BLENDER_PY = ROOT / 'scripts' / 'secret_santa' / 'santa_models.py'
MODELS_DIR = ROOT / 'public' / 'models' / 'secret-santa'
FIXTURE = ROOT / 'tests' / 'fixtures' / 'secret_santa_wishes.json'
DATABASE_PY = source_cache.database_flat_path()
BOT_PY = source_cache.monolith_flat_path()

SEASON = 2026


def _read(path):
    return Path(path).read_text(encoding='utf-8-sig')


# ─────────────────────────────────────────────────────────────────────────────
# Правила
# ─────────────────────────────────────────────────────────────────────────────

class SeasonTests(unittest.TestCase):
    def test_january_belongs_to_previous_season(self):
        self.assertEqual(rules.season_for(date(2026, 11, 24)), 2026)
        self.assertEqual(rules.season_for(date(2026, 12, 31)), 2026)
        self.assertEqual(rules.season_for(date(2027, 1, 20)), 2026)
        self.assertEqual(rules.season_for(date(2027, 2, 1)), 2027)

    def test_new_year_follows_season(self):
        self.assertEqual(rules.new_year_of(2026), 2027)


class WishTests(unittest.TestCase):
    def test_shared_examples_match_frontend(self):
        data = json.loads(_read(FIXTURE))
        for text, expected in data['clean']:
            self.assertEqual(rules.clean_wish(text), expected, ascii(text))
        for text, length in data['length']:
            self.assertEqual(len(rules.clean_wish(text)), length)

    def test_validate_rejects_empty_and_long(self):
        with self.assertRaises(rules.WishError) as empty:
            rules.validate_wish('  \n ')
        self.assertEqual(empty.exception.code, 'SANTA_WISH_EMPTY')
        with self.assertRaises(rules.WishError) as long_:
            rules.validate_wish('я' * (rules.WISH_MAX_LENGTH + 1))
        self.assertEqual(long_.exception.code, 'SANTA_WISH_TOO_LONG')
        self.assertEqual(rules.validate_wish('  Книга '), 'Книга')
        self.assertEqual(len(rules.validate_wish('я' * rules.WISH_MAX_LENGTH)), rules.WISH_MAX_LENGTH)

    def test_limit_is_one_number_in_python_js_and_ddl(self):
        js = re.search(r'export const WISH_MAX_LENGTH = (\d+);', _read(MODEL_JS))
        self.assertEqual(int(js.group(1)), rules.WISH_MAX_LENGTH)
        ddl = '\n'.join(schema._STATEMENTS)
        self.assertIn('char_length(wish) BETWEEN 1 AND %d' % rules.WISH_MAX_LENGTH, ddl)

    def test_playing_statuses(self):
        for status in ('working', 'sick_leave', 'annual_leave', ' Working '):
            self.assertTrue(rules.is_playing_status(status), status)
        for status in ('fired', 'dismissal', 'bs', 'unpaid_leave', None, ''):
            self.assertFalse(rules.is_playing_status(status), status)

    def test_person_key_ignores_case_yo_and_spaces(self):
        self.assertEqual(rules.person_key('  Ёлкина   Анна '), rules.person_key('елкина анна'))
        self.assertNotEqual(rules.person_key('Анна Иванова'), rules.person_key('Анна Петрова'))


def _members(n, dup=()):
    members = {i: {'id': i, 'name': 'Сотрудник %d' % i, 'key': 'k%d' % i, 'joined': True}
               for i in range(1, n + 1)}
    for a, b in dup:
        members[b]['key'] = members[a]['key']
    return members


def _draw_one(members, pairs, giver, rng):
    candidates, left, received = service.draw_inputs(members, pairs)
    return rules.choose_receiver(giver_id=giver, giver_key=members[giver]['key'], candidates=candidates,
                                 givers_left=left, received=received, rng=rng)


class ChooseReceiverTests(unittest.TestCase):
    def _play(self, members, order, rng, pairs=None):
        """Тянут по очереди order; pairs — уже вытянутые (продолжаем их)."""
        pairs = list(pairs or [])
        for giver in order:
            receiver = _draw_one(members, pairs, giver, rng)
            if receiver is None:
                return None
            self.assertNotEqual(receiver, giver)
            self.assertNotEqual(members[receiver]['key'], members[giver]['key'])
            self.assertNotIn(receiver, [r for _g, r in pairs])
            pairs.append((giver, receiver))
        return pairs

    def test_chain_always_closes_for_any_arrival_order(self):
        for n in range(2, 11):
            for seed in range(400):
                rng = random.Random(seed * 31 + n)
                members = _members(n)
                order = list(members)
                rng.shuffle(order)
                pairs = self._play(members, order, rng)
                self.assertIsNotNone(pairs, 'тупик: n=%d seed=%d' % (n, seed))
                self.assertEqual(sorted(r for _g, r in pairs), sorted(members))

    def test_second_account_of_the_same_person_is_never_drawn(self):
        for n in range(4, 10):
            for seed in range(300):
                rng = random.Random(seed + 1000 * n)
                members = _members(n, dup=[(1, 2)])
                order = list(members)
                rng.shuffle(order)
                pairs = self._play(members, order, rng)
                self.assertIsNotNone(pairs, 'тупик с дублем: n=%d seed=%d' % (n, seed))

    def test_two_duplicate_people(self):
        for seed in range(300):
            rng = random.Random(seed)
            members = _members(7, dup=[(1, 2), (3, 4)])
            order = list(members)
            rng.shuffle(order)
            self.assertIsNotNone(self._play(members, order, rng), seed)

    def test_two_people_give_to_each_other(self):
        members = _members(2)
        pairs = self._play(members, [2, 1], random.Random(1))
        self.assertEqual(sorted(pairs), [(1, 2), (2, 1)])

    def test_redraw_after_departed_receiver_never_dead_ends(self):
        """Подопечный ушёл; коллеги тянут, потом дарящий тянет другое имя — тупика нет."""
        for seed in range(500):
            rng = random.Random(seed)
            members = _members(3)
            pairs = [(1, 4)]                                    # 4 ушёл из отдела
            for giver in (2, 3):
                receiver = _draw_one(members, pairs, giver, rng)
                self.assertIsNotNone(receiver, seed)
                pairs.append((giver, receiver))
            pairs = [p for p in pairs if p[0] != 1]             # как service.draw при replace
            self.assertIsNotNone(_draw_one(members, pairs, 1, rng), 'тупик replace: seed=%d' % seed)

    def test_redraw_any_order_with_departed_receivers(self):
        for n in range(3, 9):
            for seed in range(200):
                rng = random.Random(seed * 7 + n)
                members = _members(n)
                order = list(members)
                rng.shuffle(order)
                first = order[0]
                pairs = [(first, 999)]                          # подопечный 999 ушёл
                for giver in order[1:] + [first]:
                    if giver == first:
                        pairs = [p for p in pairs if p[0] != first]
                    receiver = _draw_one(members, pairs, giver, rng)
                    self.assertIsNotNone(receiver, 'n=%d seed=%d giver=%d' % (n, seed, giver))
                    pairs.append((giver, receiver))

    def test_alone_draws_nobody(self):
        self.assertIsNone(_draw_one(_members(1), [], 1, random.Random(0)))

    def test_late_joiner_continues_the_chain_while_names_are_left(self):
        for seed in range(300):
            rng = random.Random(seed)
            members = _members(6)
            pairs = self._play(members, [1, 2, 3], rng)
            members[7] = {'id': 7, 'name': 'Новенький', 'key': 'k7', 'joined': True}
            pairs = self._play(members, [4, 7, 5, 6], rng, pairs)
            self.assertIsNotNone(pairs, seed)
            self.assertEqual(sorted(r for _g, r in pairs), sorted(members))

    def test_late_joiner_after_everyone_drew_has_nobody(self):
        rng = random.Random(3)
        members = _members(4)
        pairs = self._play(members, [1, 2, 3, 4], rng)
        self.assertIsNotNone(pairs)
        members[5] = {'id': 5, 'name': 'Поздний', 'key': 'k5', 'joined': True}
        self.assertIsNone(_draw_one(members, pairs, 5, rng))

    def test_room_for_newcomer_while_someone_has_not_drawn(self):
        """Вступление после срока (владелец 07.12.2026): место есть, пока кто-то из
        коллег ещё не тянул, — новичок вытягивает свободное имя, его самого
        вытягивает оставшийся, цепочка замыкается при любом порядке."""
        for seed in range(400):
            rng = random.Random(seed)
            members = _members(6)
            order = list(members)
            rng.shuffle(order)
            pairs = self._play(members, order[:5], rng)        # пятеро вытянули, один ещё нет
            candidates, left, received = service.draw_inputs(members, pairs)
            self.assertTrue(rules.room_for_newcomer(7, user_key='k7', candidates=candidates, givers_left=left,
                                                    received=received), seed)
            members[7] = {'id': 7, 'name': 'Новенький', 'key': 'k7', 'joined': True}
            rest = [order[5], 7]
            rng.shuffle(rest)
            pairs = self._play(members, rest, rng, pairs)
            self.assertIsNotNone(pairs, seed)
            self.assertEqual(sorted(r for _g, r in pairs), sorted(members))

    def test_no_room_for_newcomer_after_everyone_drew(self):
        members = _members(4)
        pairs = self._play(members, [1, 2, 3, 4], random.Random(5))
        candidates, left, received = service.draw_inputs(members, pairs)
        self.assertFalse(rules.room_for_newcomer(5, user_key='k5', candidates=candidates, givers_left=left,
                                                 received=received))
        # До жеребьёвки пар нет — место есть всегда.
        candidates, left, received = service.draw_inputs(members, [])
        self.assertTrue(rules.room_for_newcomer(5, user_key='k5', candidates=candidates, givers_left=left,
                                                received=received))

    def test_no_room_when_only_the_newcomers_second_account_is_left(self):
        """Не тянул только сам новичок второй учёткой — друг друга им не вытянуть."""
        for seed in range(50):
            rng = random.Random(seed)
            members = _members(4)
            pairs = self._play(members, [1, 2, 3], rng)
            candidates, left, received = service.draw_inputs(members, pairs)
            self.assertFalse(rules.room_for_newcomer(5, user_key='k4', candidates=candidates, givers_left=left,
                                                     received=received), seed)
            self.assertTrue(rules.room_for_newcomer(5, user_key='k5', candidates=candidates, givers_left=left,
                                                    received=received), seed)

    def test_departed_giver_frees_the_receiver(self):
        members = _members(4)
        pairs = [(1, 2)]
        del members[1]                      # дарящий уволился
        candidates, left, received = service.draw_inputs(members, pairs)
        self.assertNotIn(2, received)
        self.assertNotIn(1, candidates)

    def test_not_joined_member_is_not_drawn(self):
        members = _members(3)
        members[3]['joined'] = False        # не принял условия до срока — не в игре
        for seed in range(50):
            self.assertEqual(_draw_one(members, [], 1, random.Random(seed)), 2)
        candidates, left, _received = service.draw_inputs(members, [])
        self.assertNotIn(3, candidates)
        self.assertNotIn(3, left)


# ─────────────────────────────────────────────────────────────────────────────
# Сроки и подпись (владелец 02.12.2026)
# ─────────────────────────────────────────────────────────────────────────────

DEADLINE, DRAW_DAY, GIFT_DAY = date(2026, 12, 10), date(2026, 12, 15), date(2026, 12, 25)
TODAY = date(2026, 12, 2)
SCHEDULE = {'wish_deadline': DEADLINE, 'draw_from': DRAW_DAY, 'gift_day': GIFT_DAY}
SIGNATURE = '[[[100,150],[300,160],[500,140]]]'


def _iso(day):
    return day.isoformat()


class ScheduleTests(unittest.TestCase):
    def test_phase_by_days_inclusive(self):
        self.assertEqual(rules.phase_of(None, TODAY), rules.PHASE_UNSCHEDULED)
        self.assertEqual(rules.phase_of(SCHEDULE, TODAY), rules.PHASE_REGISTRATION)
        self.assertEqual(rules.phase_of(SCHEDULE, DEADLINE), rules.PHASE_REGISTRATION)     # срок — включительно
        self.assertEqual(rules.phase_of(SCHEDULE, date(2026, 12, 11)), rules.PHASE_WAITING)
        self.assertEqual(rules.phase_of(SCHEDULE, date(2026, 12, 14)), rules.PHASE_WAITING)
        self.assertEqual(rules.phase_of(SCHEDULE, DRAW_DAY), rules.PHASE_DRAW)
        self.assertEqual(rules.phase_of(SCHEDULE, date(2027, 1, 5)), rules.PHASE_DRAW)   # опоздавший всё равно тянет
        self.assertTrue(rules.can_join(None, TODAY))
        self.assertTrue(rules.can_join(SCHEDULE, DEADLINE))
        self.assertFalse(rules.can_join(SCHEDULE, date(2026, 12, 11)))
        self.assertEqual(rules.season_last_day(2026), date(2027, 1, 31))

    def _check(self, raw, code, **kwargs):
        with self.assertRaises(rules.ScheduleError) as error:
            rules.validate_schedule(raw, today=TODAY, season=SEASON, **kwargs)
        self.assertEqual(error.exception.code, code)
        return error.exception.message

    def test_validate_schedule(self):
        raw = dict({k: _iso(v) for k, v in SCHEDULE.items()}, gift_limit='10 000')
        self.assertEqual(rules.validate_schedule(raw, today=TODAY, season=SEASON),
                         dict(SCHEDULE, gift_limit=10000, draw_time=None, gift_time=None))
        for field in rules.SCHEDULE_FIELDS:
            for bad in (None, '', '10.12.2026', '2026-13-01', 20261210, ['2026-12-10']):
                self._check({**raw, field: bad}, 'SANTA_DATES_REQUIRED')
        self._check(None, 'SANTA_DATES_REQUIRED')
        self._check({**raw, 'draw_from': raw['wish_deadline']}, 'SANTA_DATES_ORDER')    # жеребьёвка — после приёма
        self._check({**raw, 'gift_day': '2026-12-14'}, 'SANTA_DATES_ORDER')
        self.assertIn('31.01.2027', self._check({**raw, 'gift_day': '2027-02-01'}, 'SANTA_DATES_SEASON'))
        self._check({**raw, 'wish_deadline': '2026-12-01'}, 'SANTA_DATES_PAST')
        # День подарков может совпасть с днём жеребьёвки.
        same = {**raw, 'gift_day': raw['draw_from']}
        self.assertEqual(rules.validate_schedule(same, today=TODAY, season=SEASON)['gift_day'], DRAW_DAY)

    def test_unchanged_past_date_is_fine_changed_is_not(self):
        current = {'wish_deadline': date(2026, 11, 30), 'draw_from': date(2026, 12, 1), 'gift_day': GIFT_DAY,
                   'gift_limit': 8000}
        raw = {'wish_deadline': '2026-11-30', 'draw_from': '2026-12-01', 'gift_day': '2026-12-28'}
        days = rules.validate_schedule(raw, today=TODAY, season=SEASON, current=current)
        self.assertEqual(days['gift_day'], date(2026, 12, 28))
        self._check({**raw, 'draw_from': '2026-11-30T00:00'}, 'SANTA_DATES_REQUIRED', current=current)
        self._check({**raw, 'wish_deadline': '2026-11-29'}, 'SANTA_DATES_PAST', current=current)

    def test_locked_after_first_pair(self):
        current = dict(SCHEDULE, gift_limit=10000)
        raw = {k: _iso(v) for k, v in SCHEDULE.items()}
        moved = {**raw, 'draw_from': '2026-12-16'}
        self._check(moved, 'SANTA_DATES_LOCKED', current=current, locked=True)
        self._check({**raw, 'wish_deadline': '2026-12-09'}, 'SANTA_DATES_LOCKED', current=current, locked=True)
        gift = {**raw, 'gift_day': '2026-12-27'}
        self.assertEqual(rules.validate_schedule(gift, today=TODAY, season=SEASON, current=current,
                                                 locked=True)['gift_day'], date(2026, 12, 27))

    def test_gift_limit_required_then_fixed(self):
        """Сумма подарка (владелец 03.12.2026): вписывается вместе со сроками и с первой
        записи не меняется — ни главой, ни супер-админом."""
        raw = {k: _iso(v) for k, v in SCHEDULE.items()}
        self._check(raw, 'SANTA_LIMIT_REQUIRED')
        self._check({**raw, 'gift_limit': ''}, 'SANTA_LIMIT_REQUIRED')
        for bad in ('десять тысяч', '12,5', 12.5, True, [10000], '1e4'):
            self._check({**raw, 'gift_limit': bad}, 'SANTA_LIMIT_INVALID')
        self._check({**raw, 'gift_limit': 99}, 'SANTA_LIMIT_RANGE')
        self._check({**raw, 'gift_limit': 10_000_001}, 'SANTA_LIMIT_RANGE')
        for good, value in (('10 000', 10000), ('10\u00a0000 \u20b8', 10000), (5000, 5000), ('100', 100),
                            ('7000 тг', 7000), (10_000_000, 10_000_000), (15000.0, 15000)):
            self.assertEqual(rules.validate_schedule({**raw, 'gift_limit': good}, today=TODAY, season=SEASON)['gift_limit'],
                             value, good)
        current = dict(SCHEDULE, gift_limit=10000)
        # Закреплена: прислали ту же (в любом виде) или ничего — остаётся; другую — отказ.
        for same in (10000, '10 000', None, ''):
            self.assertEqual(rules.validate_schedule({**raw, 'gift_limit': same}, today=TODAY, season=SEASON,
                                                     current=current)['gift_limit'], 10000)
        self.assertIn('закреплена', self._check({**raw, 'gift_limit': 15000}, 'SANTA_LIMIT_LOCKED', current=current))
        self._check({**raw, 'gift_limit': 'abc'}, 'SANTA_LIMIT_LOCKED', current=current)
        # Сроки, поставленные до появления суммы, при следующем сохранении её требуют.
        self._check(raw, 'SANTA_LIMIT_REQUIRED', current=dict(SCHEDULE, gift_limit=None))
        self.assertEqual(rules.format_money(10000), '10\u00a0000\u00a0\u20b8')
        self.assertEqual(rules.format_money(1_250_000), '1\u00a0250\u00a0000\u00a0\u20b8')


class SignatureTests(unittest.TestCase):
    def test_valid_signature_is_compact_json(self):
        stroke = [[100.4, 150], [200, 160.6], [320, 140]]
        out = rules.validate_signature([stroke, [[400, 100], [480, 120]]])
        self.assertEqual(json.loads(out), [[[100, 150], [200, 161], [320, 140]], [[400, 100], [480, 120]]])
        self.assertNotIn(' ', out)

    def _check(self, value, code):
        with self.assertRaises(rules.AgreementError) as error:
            rules.validate_signature(value)
        self.assertEqual(error.exception.code, code)

    def test_rejects_empty_dots_and_garbage(self):
        for value in (None, [], 'M0 0 L10 10', {'strokes': []}):
            self._check(value, 'SANTA_SIGNATURE_REQUIRED')
        self._check([[[10, 10]]], 'SANTA_SIGNATURE_REQUIRED')                    # точка
        self._check([[[10, 10], [40, 10]]], 'SANTA_SIGNATURE_REQUIRED')          # короче 80
        for bad in ([[]], [[[1, 2, 3]]], [[['1', 2], [100, 2]]], [[[True, 2], [100, 2]]],
                    [[[1001, 2], [100, 2]]], [[[-1, 2], [100, 2]]], [[[1, 301], [100, 2]]],
                    [[[float('nan'), 2], [100, 2]]], [[1, 2]]):
            self._check(bad, 'SANTA_SIGNATURE_INVALID')

    def test_limits(self):
        many = [[[0, 0], [100, 0]] for _ in range(rules.SIGNATURE_MAX_STROKES + 1)]
        self._check(many, 'SANTA_SIGNATURE_TOO_LONG')
        long_stroke = [[[i % 1000, (i // 1000) % 300] for i in range(rules.SIGNATURE_MAX_POINTS + 1)]]
        self._check(long_stroke, 'SANTA_SIGNATURE_TOO_LONG')

    def test_limits_match_frontend_and_ddl(self):
        model = _read(MODEL_JS)
        for name in ('SIGNATURE_WIDTH', 'SIGNATURE_HEIGHT', 'SIGNATURE_MIN_LENGTH', 'SIGNATURE_MAX_STROKES',
                     'SIGNATURE_MAX_POINTS'):
            js = re.search(r'export const %s = (\d+);' % name, model)
            self.assertEqual(int(js.group(1)), getattr(rules, name), name)
        # Самая длинная допустимая подпись влезает в CHECK колонки.
        worst = json.dumps([[[1000, 300]] * rules.SIGNATURE_MAX_POINTS], separators=(',', ':'))
        ddl = '\n'.join(schema._STATEMENTS)
        limit = int(re.search(r'char_length\(signature\) BETWEEN 2 AND (\d+)', ddl).group(1))
        self.assertLess(len(worst), limit)


# ─────────────────────────────────────────────────────────────────────────────
# Права
# ─────────────────────────────────────────────────────────────────────────────

def ctx(user_id=10, role='operator', status='working', department_id=5, enabled=True, headed=(), headed_enabled=()):
    return {
        'user_id': user_id, 'name': 'Сотрудник %d' % user_id, 'role': role, 'status': status,
        'department_id': department_id, 'department_name': 'Отдел %s' % department_id,
        'department_enabled': enabled, 'headed_department_ids': list(headed),
        'headed_enabled_ids': list(headed_enabled),
    }


class AccessTests(unittest.TestCase):
    def test_plays_follows_the_roster(self):
        """Кто в игре отдела, решает SQL — queries.roster_sql: отдел играет
        целиком, СЗоВ — составом (07.12.2026: руководитель, СВ, их операторы и
        стажёры); проверки на настоящем Postgres в tests/test_secret_santa_postgres.py.
        Право играть следует готовому ответу в ctx (отдел игры и «в игре»), роль
        здесь не смотрится."""
        for role in ('operator', 'trainee', 'sv', 'trainer', 'hr_manager', 'accounting_manager', 'admin',
                     'super_admin'):
            self.assertTrue(access.plays(ctx(role=role)), role)
        self.assertTrue(access.plays(ctx(headed=(5,), headed_enabled=(5,))))      # глава тоже играет
        self.assertFalse(access.plays(ctx(role='trainer', enabled=False)))        # вне состава

    def test_not_in_game(self):
        self.assertFalse(access.plays(ctx(enabled=False)))
        self.assertFalse(access.plays(ctx(department_id=None)))
        self.assertFalse(access.plays(ctx(status='fired')))
        self.assertFalse(access.plays(ctx(status='bs')))
        self.assertFalse(access.can_open_section(ctx(enabled=False)))

    def test_only_super_admin_enables_departments(self):
        self.assertTrue(access.can_manage(ctx(role='super_admin', enabled=False)))
        self.assertFalse(access.can_manage(ctx(role='admin', enabled=False)))
        self.assertFalse(access.can_manage(ctx(role='sv')))
        self.assertTrue(access.can_open_section(ctx(role='super_admin', enabled=False, department_id=None)))

    def test_head_schedules_own_department_in_game(self):
        head = ctx(role='sv', headed=(5, 6), headed_enabled=(5,))
        self.assertTrue(access.can_schedule(head, 5))
        self.assertFalse(access.can_schedule(head, 6))                        # отдел не в игре
        self.assertFalse(access.can_schedule(head, 7))
        self.assertFalse(access.can_schedule(ctx(), 5))                       # рядовой
        self.assertTrue(access.can_schedule(ctx(role='super_admin'), 7))
        self.assertFalse(access.can_schedule(ctx(role='super_admin'), None))
        # Глава отдела в игре видит раздел, даже если его собственный отдел не играет.
        outside = ctx(role='sv', department_id=8, enabled=False, headed=(5,), headed_enabled=(5,))
        self.assertTrue(access.can_open_section(outside))
        self.assertFalse(access.plays(outside))

    def test_capabilities(self):
        caps = access.capabilities(ctx(enabled=False))
        self.assertEqual(caps, {'can_open': False, 'plays': False, 'can_manage': False, 'can_settings': False,
                                'scheduled_department_ids': []})
        caps = access.capabilities(ctx(role='super_admin'))
        self.assertEqual((caps['plays'], caps['can_manage'], caps['can_settings']), (True, True, True))
        caps = access.capabilities(ctx(role='sv', headed=(5,), headed_enabled=(5,)))
        self.assertEqual((caps['plays'], caps['can_manage'], caps['can_settings'], caps['scheduled_department_ids']),
                         (True, False, True, [5]))
        self.assertFalse(access.capabilities(ctx())['can_settings'])


# ─────────────────────────────────────────────────────────────────────────────
# Сервис на базе в памяти
# ─────────────────────────────────────────────────────────────────────────────

class FakeStore:
    """Таблицы игры в памяти — тот же контракт, что у queries.*."""

    def __init__(self):
        self.users = {}
        self.pairs = []            # [season, department, giver, receiver]
        self.wishes = {}           # (season, user) -> text
        self.agreements = {}       # (season, user) -> подпись (JSON)
        self.schedules = {}        # (season, department) -> даты и отметка рассылки
        self.departments = {5: {'name': 'Отдел 5', 'active': True, 'head': None, 'code': 'dept5'},
                            6: {'name': 'Отдел 6', 'active': True, 'head': None, 'code': 'dept6'}}
        self.presets = []          # [season, department, giver, receiver, порядок задания]
        self.preset_tick = 0
        self.enabled = set()       # (season, department)
        self.late = {}             # (season, user) -> вступление после срока: отдел и кто открыл
        self.wish_edits = {}       # (season, user) -> кто поменял пожелание (updated_by)
        self.gift_marks = {}       # (season, giver) -> кто отметил «Принёс подарок» (живёт на паре)
        self.excluded = {}         # (season, user) -> убран из игры: отдел и кто убрал (08.12.2026)
        self.log = []              # журнал изменений: строки, как их пишет queries.log_event
        self.locks = []

    def add(self, user_id, department_id=5, status='working', name=None, role='operator', telegram_id=None,
            gender=None):
        self.users[user_id] = {'name': name or 'Сотрудник %d' % user_id, 'status': status,
                               'department_id': department_id, 'role': role, 'telegram_id': telegram_id,
                               'gender': gender}

    def join(self, user_id, wish='Книга', season=SEASON):
        self.wishes[(season, user_id)] = wish
        self.agreements[(season, user_id)] = SIGNATURE

    def schedule(self, department_id=5, season=SEASON, **days):
        row = dict(SCHEDULE)
        row.update(days)
        row['notified'] = None
        self.schedules[(season, department_id)] = row

    def _joined(self, season, user_id):
        return (season, user_id) in self.wishes and (season, user_id) in self.agreements

    def _plays_in(self, season, user_id, department_id=None):
        """Как roster_sql: работает, в отделе (фейк — по карточке) и не убран из игры сезона."""
        user = self.users.get(user_id)
        if not user or not rules.is_playing_status(user['status']) or (season, user_id) in self.excluded:
            return False
        return department_id is None or user['department_id'] == department_id

    def actions(self, action=None):
        """Журнал для проверок: [(действие, кто, с кем, второй человек, подробности)]."""
        return [(row['action'], row['actor_id'], row['user_id'], row['target_id'], row['details'])
                for row in self.log if action is None or row['action'] == action]

    # contract
    def get_schedule(self, cursor, season, department_id):
        row = self.schedules.get((season, department_id))
        if not row:
            return None
        return {'wish_deadline': row['wish_deadline'], 'draw_from': row['draw_from'], 'gift_day': row['gift_day'],
                'set_at': datetime(2026, 12, 1, 9, 0), 'set_by_name': 'Глава', 'gift_limit': row.get('gift_limit'),
                'draw_time': row.get('draw_time'), 'gift_time': row.get('gift_time')}

    def save_schedule(self, cursor, season, department_id, days, actor_id):
        """Как в SQL: записанная сумма не перезаписывается (COALESCE)."""
        old = self.schedules.get((season, department_id))
        notified = (old['notified'] if old and old['draw_from'] == days['draw_from']
                    and old.get('draw_time') == days.get('draw_time') else None)
        limit = old.get('gift_limit') if old and old.get('gift_limit') is not None else days.get('gift_limit')
        self.schedules[(season, department_id)] = dict(days, notified=notified, gift_limit=limit)

    def department_has_pairs(self, cursor, season, department_id):
        return any(s == season and d == department_id for s, d, _g, _r in self.pairs)

    def get_agreement(self, cursor, season, user_id):
        signature = self.agreements.get((season, user_id))
        if not signature:
            return None
        return {'accepted_at': '2026-12-02T10:00:00', 'signature': json.loads(signature), 'department_id': None}

    def insert_agreement(self, cursor, season, user_id, department_id, signature_json):
        if (season, user_id) in self.agreements:
            return False
        self.agreements[(season, user_id)] = signature_json
        return True

    def get_wish(self, cursor, season, user_id):
        text = self.wishes.get((season, user_id))
        return {'text': text, 'created_at': '2026-12-02T10:00:00'} if text else None

    def insert_wish(self, cursor, season, user_id, text):
        if (season, user_id) in self.wishes:
            return False
        self.wishes[(season, user_id)] = text
        return True

    def update_wish(self, cursor, season, user_id, text, actor_id):
        """Как UPDATE в SQL: только существующее пожелание, с тем, кто поменял."""
        if (season, user_id) not in self.wishes:
            return False
        self.wishes[(season, user_id)] = text
        self.wish_edits[(season, user_id)] = actor_id
        return True

    def in_department_roster(self, cursor, season, user_id, department_id):
        return user_id in self.load_members(cursor, season, department_id)

    def own_pair(self, cursor, season, giver_id):
        for s, d, g, r in self.pairs:
            if s == season and g == giver_id:
                return {'department_id': d, 'receiver_id': r, 'drawn_at': '2026-12-15T10:00:00'}
        return None

    def load_receiver(self, cursor, season, receiver_id):
        user = self.users.get(receiver_id)
        if not user:
            return None
        return {'id': receiver_id, 'name': user['name'], 'status': user['status'],
                'department_id': None if (season, receiver_id) in self.excluded else user['department_id'],
                'avatar_bucket': None, 'avatar_blob_path': None,
                'wish': self.wishes.get((season, receiver_id)), 'wish_created_at': None}

    def load_members(self, cursor, season, department_id):
        return {uid: {'id': uid, 'name': u['name'], 'key': rules.person_key(u['name']),
                      'avatar_bucket': None, 'avatar_blob_path': None, 'joined': self._joined(season, uid),
                      'gender': rules.gender_of(u.get('gender'), u['name'])}
                for uid, u in sorted(self.users.items()) if self._plays_in(season, uid, department_id)}

    def load_pairs(self, cursor, season, department_id):
        return [(g, r) for s, d, g, r in self.pairs if s == season and d == department_id]

    def lock_department(self, cursor, department_id):
        self.locks.append(department_id)

    def _drop_marks_of_gone_pairs(self):
        """Отметка «Принёс подарок» — колонка пары: стёрта пара — стёрта и отметка."""
        alive = {(s, g) for s, _d, g, _r in self.pairs}
        self.gift_marks = {key: by for key, by in self.gift_marks.items() if key in alive}

    def delete_pairs_of_givers(self, cursor, season, department_id, giver_ids):
        """Как DELETE … RETURNING: стёртые пары [(дарит, получает)]."""
        ids = set(giver_ids)
        gone = sorted((p[2], p[3]) for p in self.pairs if p[0] == season and p[1] == department_id and p[2] in ids)
        self.pairs = [p for p in self.pairs if not (p[0] == season and p[1] == department_id and p[2] in ids)]
        self._drop_marks_of_gone_pairs()
        return gone

    def delete_foreign_pair(self, cursor, season, giver_id, department_id):
        """Как DELETE … RETURNING: [(прежний отдел, подопечный)]."""
        gone = [(p[1], p[3]) for p in self.pairs if p[0] == season and p[2] == giver_id and p[1] != department_id]
        self.pairs = [p for p in self.pairs if not (p[0] == season and p[2] == giver_id and p[1] != department_id)]
        self._drop_marks_of_gone_pairs()
        return gone

    def mark_gift(self, cursor, season, department_id, giver_id, brought, actor_id):
        """Как UPDATE пары в SQL: только у пары дарящего в этом отделе; повторная
        отметка не меняет того, кто отметил."""
        pair = next((p for p in self.pairs if p[0] == season and p[1] == department_id and p[2] == giver_id), None)
        if pair is None:
            return False
        before = (season, giver_id) in self.gift_marks
        if brought:
            self.gift_marks.setdefault((season, giver_id), actor_id)
        else:
            self.gift_marks.pop((season, giver_id), None)
        return {'gift': self._gift_view(season, giver_id), 'changed': before != brought, 'receiver_id': pair[3]}

    def _gift_view(self, season, giver_id):
        by = self.gift_marks.get((season, giver_id))
        if by is None:
            return None
        return {'at': '2026-12-25T10:00:00', 'by_name': self.users.get(by, {}).get('name', '')}

    def rewrite_pairs(self, cursor, season, department_id, changes):
        """Как DELETE + INSERT в SQL: пары дарящих записаны заново, отметка «Принёс
        подарок» снята; ограничения таблицы — проверкой в insert_pair."""
        marked = {giver: (season, giver) in self.gift_marks for giver in changes}
        self.pairs = [p for p in self.pairs if not (p[0] == season and p[1] == department_id and p[2] in changes)]
        self._drop_marks_of_gone_pairs()
        for giver in sorted(changes):
            self.insert_pair(cursor, season, department_id, giver, changes[giver])
        return marked

    def insert_pair(self, cursor, season, department_id, giver_id, receiver_id):
        assert giver_id != receiver_id
        assert not any(s == season and g == giver_id for s, _d, g, _r in self.pairs), 'PK (season, giver)'
        assert not any(s == season and d == department_id and r == receiver_id for s, d, _g, r in self.pairs), \
            'UNIQUE (season, department, receiver)'
        self.pairs.append([season, department_id, giver_id, receiver_id])
        return '2026-12-15T10:00:00'

    def department_info(self, cursor, department_id):
        dep = self.departments.get(department_id)
        if not dep:
            return None
        return {'id': department_id, 'name': dep['name'], 'active': dep['active'],
                'code': (dep.get('code') or '').strip().lower()}

    def department_enabled(self, cursor, season, department_id):
        return (season, department_id) in self.enabled

    def set_department_enabled(self, cursor, season, department_id, enabled, actor_id):
        """Как INSERT … DO NOTHING / DELETE: 1 — поменялось, 0 — так уже было."""
        before = (season, department_id) in self.enabled
        if enabled:
            self.enabled.add((season, department_id))
        else:
            self.enabled.discard((season, department_id))
        return int(before != bool(enabled))

    def settings_overview(self, cursor, season, only_ids=None):
        rows = []
        for dep_id, dep in sorted(self.departments.items()):
            if not dep['active'] or (only_ids is not None and dep_id not in only_ids):
                continue
            members = self.load_members(None, season, dep_id)
            schedule = self.schedules.get((season, dep_id))
            rows.append({'id': dep_id, 'name': dep['name'], 'head_name': None,
                         'enabled': (season, dep_id) in self.enabled,
                         'people': len(members),
                         'joined': sum(1 for m in members.values() if m['joined']),
                         'drawn': sum(1 for s, d, g, _r in self.pairs if s == season and d == dep_id and g in members),
                         'schedule': (dict({k: schedule[k] for k in rules.SCHEDULE_FIELDS},
                                           gift_limit=schedule.get('gift_limit'), draw_time=schedule.get('draw_time'),
                                           gift_time=schedule.get('gift_time')) if schedule else None)})
        return rows

    def department_people(self, cursor, season, department_id, details=False, no_draw=False):
        """Как _PEOPLE_SQL: работающие сотрудники отдела; пары и пожелания — только с details.
        Игру без жеребьёвки (no_draw) фейк не ведёт — она на настоящем SQL
        (tests/test_secret_santa_postgres.py)."""
        assert not no_draw, 'игру без жеребьёвки фейк не ведёт'
        people = []
        for uid, u in sorted(self.users.items(), key=lambda item: (item[1]['name'], item[0])):
            if not self._plays_in(season, uid, department_id):
                continue
            own = next((r for s, d, g, r in self.pairs if s == season and d == department_id and g == uid), None)
            pair = 'none'
            if own is not None:
                pair = 'active' if self._plays_in(season, own, department_id) else 'gone'
            has_santa = any(
                s == season and d == department_id and r == uid and self._plays_in(season, g, department_id)
                for s, d, g, r in self.pairs)
            person = {'id': uid, 'name': u['name'], 'status': u['status'],
                      'joined': self._joined(season, uid), 'joined_at': None,
                      'pair': pair, 'drawn_at': None, 'has_santa': has_santa}
            if details:
                santa = next((g for s, d, g, r in self.pairs if s == season and d == department_id and r == uid), None)
                person['accepted_at'] = '2026-12-02T10:00:00' if (season, uid) in self.agreements else None
                person['wish'] = self.wishes.get((season, uid))
                person['receiver'] = ({'id': own, 'name': self.users[own]['name'], 'in_game': pair == 'active'}
                                      if own is not None else None)
                person['santa'] = ({'id': santa, 'name': self.users[santa]['name'], 'in_game': has_santa,
                                    'drawn_at': '2026-12-15T10:00:00'} if santa is not None else None)
                editor = self.wish_edits.get((season, uid))
                person['wish_edited'] = ({'by_name': self.users.get(editor, {}).get('name', ''),
                                          'at': '2026-12-07T14:30:00'}
                                         if editor is not None and person['wish'] is not None else None)
                person['gift'] = self._gift_view(season, uid) if own is not None else None
            people.append(person)
        return people

    def member_agreement(self, cursor, season, department_id, user_id):
        user = self.users.get(user_id)
        signature = self.agreements.get((season, user_id))
        if not self._plays_in(season, user_id, department_id) or not signature:
            return None
        return {'name': user['name'], 'accepted_at': '2026-12-02T10:00:00', 'signature': json.loads(signature),
                'wish': self.wishes.get((season, user_id))}

    def load_context(self, cursor, user_id, season):
        user = self.users.get(user_id)
        if not user:
            return None
        dept = user['department_id']
        headed = [d for d, dep in sorted(self.departments.items()) if dep['head'] == user_id and dep['active']]
        # Убранный из игры (08.12.2026) — ни в чьём составе, как в roster_sql.
        in_roster = dept is not None and (season, user_id) not in self.excluded
        return {'user_id': user_id, 'name': user['name'], 'role': user.get('role', 'operator'),
                'status': user['status'], 'department_id': dept,
                'department_name': self.departments.get(dept, {}).get('name'),
                'department_enabled': in_roster and (season, dept) in self.enabled,
                # department_id фейка — уже отдел состава игры (roster_sql в SQL).
                'in_roster': in_roster,
                'headed_department_ids': headed,
                'headed_enabled_ids': [d for d in headed if (season, d) in self.enabled],
                'enabled_department_ids': [d for d, dep in sorted(self.departments.items())
                                           if dep['active'] and (season, d) in self.enabled]}

    def load_presets(self, cursor, season, department_id):
        return [(g, r) for s, d, g, r, _t in sorted(self.presets, key=lambda row: (row[4], row[2]))
                if s == season and d == department_id]

    def save_preset(self, cursor, season, department_id, giver_id, receiver_id, actor_id):
        """Как upsert в SQL: заменённая пара становится самой поздней; ограничения таблицы — проверкой."""
        assert giver_id != receiver_id, 'CHECK not_self'
        rest = [row for row in self.presets if not (row[0] == season and row[1] == department_id and row[2] == giver_id)]
        assert not any(row[0] == season and row[1] == department_id and row[3] == receiver_id for row in rest), \
            'UNIQUE (season, department, receiver)'
        self.preset_tick += 1
        self.presets = rest + [[season, department_id, giver_id, receiver_id, self.preset_tick]]

    def delete_preset(self, cursor, season, department_id, giver_id):
        before = len(self.presets)
        self.presets = [row for row in self.presets
                        if not (row[0] == season and row[1] == department_id and row[2] == giver_id)]
        return before - len(self.presets)

    def user_names(self, cursor, user_ids):
        return {uid: self.users[uid]['name'] for uid in user_ids if uid in self.users}

    def get_late_join(self, cursor, season, user_id):
        row = self.late.get((season, user_id))
        return {'department_id': row['department_id'], 'opened_at': '2026-12-11T10:00:00'} if row else None

    def save_late_join(self, cursor, season, user_id, department_id, actor_id):
        self.late[(season, user_id)] = {'department_id': department_id, 'by': actor_id}

    def delete_late_join(self, cursor, season, user_id):
        return 1 if self.late.pop((season, user_id), None) else 0

    def late_join_ids(self, cursor, season, department_id):
        return {uid for (s, uid), row in self.late.items() if s == season and row['department_id'] == department_id}

    def draw_reminder_state(self, cursor, season, user_id):
        user = self.users.get(user_id)
        if not self._plays_in(season, user_id) or not self._joined(season, user_id):
            return None
        dept = user['department_id']
        row = self.schedules.get((season, dept))
        if (season, dept) not in self.enabled or not row:
            return None
        drawn = any(s == season and g == user_id and d == dept for s, d, g, _r in self.pairs)
        return {'draw_from': row['draw_from'], 'gift_day': row['gift_day'],
                'draw_time': row.get('draw_time'), 'gift_time': row.get('gift_time'),
                'department_name': self.departments[dept]['name'], 'drawn': drawn,
                'gift_limit': row.get('gift_limit')}

    def claim_draw_announcements(self, cursor, season, now):
        """Как SQL: жеребьёвка открылась (день и время настали), сообщения ещё не было."""
        out = []
        for (s, dept), row in sorted(self.schedules.items()):
            if s == season and (s, dept) in self.enabled and rules.draw_open(row, now) and row['notified'] is None:
                row['notified'] = now
                out.append({'department_id': dept, 'department_name': self.departments[dept]['name'],
                            'gift_day': row['gift_day'], 'gift_limit': row.get('gift_limit'),
                            'gift_time': row.get('gift_time')})
        return out

    def draw_announcement_recipients(self, cursor, season, department_ids):
        return [{'user_id': uid, 'department_id': u['department_id'], 'telegram_id': u['telegram_id']}
                for uid, u in sorted(self.users.items())
                if u['department_id'] in department_ids and self._plays_in(season, uid)
                and u['telegram_id'] is not None and self._joined(season, uid)
                and not any(s == season and g == uid for s, _d, g, _r in self.pairs)]

    def exclude_user(self, cursor, season, user_id, department_id, actor_id):
        if (season, user_id) in self.excluded:
            return False
        self.excluded[(season, user_id)] = {'department_id': department_id, 'by': actor_id}
        return True

    def restore_user(self, cursor, season, user_id):
        return self.excluded.pop((season, user_id), None) is not None

    def removed_from_department(self, cursor, season, user_id, department_id):
        user = self.users.get(user_id)
        return ((season, user_id) in self.excluded and bool(user) and rules.is_playing_status(user['status'])
                and user['department_id'] == department_id)

    def removed_people(self, cursor, season, department_id):
        return [{'id': uid, 'name': u['name'], 'status': u['status'],
                 'removed': {'at': '2026-12-08T14:30:00',
                             'by_name': self.users.get(self.excluded[(season, uid)]['by'], {}).get('name', '')}}
                for uid, u in sorted(self.users.items(), key=lambda item: (item[1]['name'], item[0]))
                if self.removed_from_department(None, season, uid, department_id)]

    def log_event(self, cursor, season, department_id, action, *, actor_id=None, user_id=None, target_id=None,
                  details=None):
        # Как в SQL: details — JSON (даты строками), пустые — NULL.
        stored = json.loads(json.dumps(details, default=str)) if details else None
        self.log.append({'id': len(self.log) + 1, 'season': season, 'department_id': department_id,
                         'actor_id': actor_id, 'action': action, 'user_id': user_id, 'target_id': target_id,
                         'details': stored, 'at': '2026-12-08T14:30:%02d' % (len(self.log) % 60),
                         'restored': False})

    def read_log(self, cursor, season, *, department_ids=None, preset_department_ids=(), department_id=None,
                 kind=None, before=None, limit=100):
        rows = []
        for row in reversed(self.log):
            if row['season'] != season:
                continue
            if department_ids is not None and row['department_id'] not in department_ids:
                continue
            if row['action'] in queries.LOG_PRESET_ACTIONS and row['department_id'] not in preset_department_ids:
                continue
            if department_id is not None and row['department_id'] != department_id:
                continue
            player = row['action'] in queries.LOG_PLAYER_ACTIONS
            if (kind == 'players' and not player) or (kind == 'leaders' and player):
                continue
            if before is not None and row['id'] >= before:
                continue
            rows.append(dict(row, details=copy.deepcopy(row['details']) or {}))
        return [{key: row[key] for key in ('id', 'at', 'department_id', 'actor_id', 'action', 'user_id',
                                           'target_id', 'details', 'restored')} for row in rows[:limit]], \
            len(rows) > limit

    def log_overview(self, cursor, season, *, department_ids=None, preset_department_ids=()):
        seen = {row['department_id'] for row in self.log
                if row['season'] == season and (department_ids is None or row['department_id'] in department_ids)}
        return {'departments': [{'id': d, 'name': self.departments[d]['name']} for d in sorted(seen)
                                if d in self.departments],
                'restored_until': None}

    CONTRACT = ('get_schedule', 'save_schedule', 'department_has_pairs', 'get_agreement', 'insert_agreement',
                'get_wish', 'insert_wish', 'own_pair', 'load_receiver', 'load_members', 'load_pairs',
                'lock_department', 'delete_pairs_of_givers', 'delete_foreign_pair', 'insert_pair',
                'department_info', 'department_enabled', 'set_department_enabled', 'settings_overview',
                'department_people', 'member_agreement', 'load_context', 'draw_reminder_state',
                'claim_draw_announcements', 'draw_announcement_recipients',
                'load_presets', 'save_preset', 'delete_preset', 'user_names',
                'get_late_join', 'save_late_join', 'delete_late_join', 'late_join_ids',
                'update_wish', 'in_department_roster', 'mark_gift', 'rewrite_pairs',
                'exclude_user', 'restore_user', 'removed_from_department', 'removed_people',
                'log_event', 'read_log', 'log_overview')

    @contextmanager
    def patched(self):
        with mock.patch.multiple(queries, **{name: getattr(self, name) for name in self.CONTRACT}), \
                mock.patch.object(schema, 'schema_is_ready', lambda cursor: True):
            yield self

    def snapshot(self):
        return copy.deepcopy((self.users, self.pairs, self.wishes, self.agreements, self.schedules, self.enabled,
                              self.presets, self.late, self.wish_edits, self.gift_marks, self.excluded, self.log))

    def restore(self, state):
        (self.users, self.pairs, self.wishes, self.agreements, self.schedules, self.enabled,
         self.presets, self.late, self.wish_edits, self.gift_marks, self.excluded, self.log) = state


class StoreTestCase(unittest.TestCase):
    """Отдел 5 в игре, четверо сотрудников, сроки: письма до 10.12, жеребьёвка с 15.12."""

    def setUp(self):
        self.store = FakeStore()
        for uid in (1, 2, 3, 4):
            self.store.add(uid)
        self.store.enabled.add((SEASON, 5))
        self.store.schedule()
        self.patch = self.store.patched()
        self.patch.__enter__()

    def tearDown(self):
        self.patch.__exit__(None, None, None)

    def me(self, user_id):
        return self.store.load_context(None, user_id, SEASON)

    def screen(self, user_id, today=TODAY):
        return service.screen(None, self.me(user_id), season=SEASON, today=today,
                              now=datetime.combine(today, datetime.min.time()).replace(hour=12))

    def join(self, user_id, wish='Книга', today=TODAY):
        return service.join(None, self.me(user_id), season=SEASON, today=today, wish=wish, signature_json=SIGNATURE)

    def draw(self, user_id, replace=False, seed=0, today=DRAW_DAY):
        return service.draw(None, self.me(user_id), season=SEASON, today=today, replace=replace,
                            rng=random.Random(seed))

    def join_all(self, *uids):
        for uid in uids:
            self.store.join(uid)


class JoinTests(StoreTestCase):
    def test_join_writes_agreement_and_wish_together(self):
        screen = self.screen(1)
        self.assertEqual((screen['phase'], screen['can_join'], screen['joined']), ('registration', True, False))
        self.assertEqual(screen['draw'], {'available': False, 'reason': 'not_joined'})
        self.assertEqual(screen['schedule']['wish_deadline'], '2026-12-10')
        self.assertTrue(screen['server_now'].endswith('+05:00'))
        self.join(1, wish='  Тёплый плед \r\n')
        screen = self.screen(1)
        self.assertTrue(screen['joined'])
        self.assertEqual(screen['wish']['text'], 'Тёплый плед')
        self.assertEqual(screen['agreement']['signature'], json.loads(SIGNATURE))
        self.assertEqual(screen['draw'], {'available': False, 'reason': 'not_yet'})

    def test_wish_validation_happens_before_anything_is_written(self):
        for bad, code in (('   ', 'SANTA_WISH_EMPTY'), ('я' * (rules.WISH_MAX_LENGTH + 1), 'SANTA_WISH_TOO_LONG'),
                          (['x'], 'SANTA_WISH_EMPTY'), (None, 'SANTA_WISH_EMPTY')):
            with self.assertRaises(service.SantaError) as error:
                self.join(1, wish=bad)
            self.assertEqual((error.exception.code, error.exception.status), (code, 400))
        self.assertEqual(self.store.agreements, {})

    def test_wish_is_final(self):
        """«Само пожелание потом не меняется»: повторное вступление не трогает текст."""
        self.join(1, wish='Книга')
        self.join(1, wish='Машина')
        self.assertEqual(self.store.wishes[(SEASON, 1)], 'Книга')
        self.assertEqual(len(self.store.agreements), 1)

    def test_wish_written_before_agreements_needs_only_the_signature(self):
        self.store.wishes[(SEASON, 1)] = 'Старое'
        self.assertFalse(self.screen(1)['joined'])
        self.join(1, wish=None)
        self.assertTrue(self.screen(1)['joined'])
        self.assertEqual(self.store.wishes[(SEASON, 1)], 'Старое')

    def test_registration_closes_after_deadline(self):
        after = date(2026, 12, 11)
        screen = self.screen(1, today=after)
        self.assertEqual((screen['phase'], screen['can_join']), ('waiting', False))
        with self.assertRaises(service.SantaError) as error:
            self.join(1, today=after)
        self.assertEqual(error.exception.code, 'SANTA_REGISTRATION_CLOSED')
        self.assertIn('10.12.2026', error.exception.message)
        self.join(1, today=DEADLINE)                                           # в сам срок — можно
        self.assertTrue(self.screen(1, today=after)['joined'])

    def test_no_dates_yet_letters_still_accepted(self):
        self.store.schedules.clear()
        screen = self.screen(1)
        self.assertEqual((screen['phase'], screen['can_join'], screen['schedule']), ('unscheduled', True, None))
        self.join(1)
        self.assertEqual(self.screen(1)['draw'], {'available': False, 'reason': 'not_yet'})
        with self.assertRaises(service.SantaError) as error:
            self.draw(1)
        self.assertEqual(error.exception.code, 'SANTA_DRAW_NOT_YET')

    def test_not_playing_cannot_join(self):
        self.store.enabled.clear()
        screen = self.screen(1)
        self.assertFalse(screen['capabilities']['plays'])
        self.assertIsNone(screen['wish'])
        self.assertTrue(screen['in_roster'])
        with self.assertRaises(service.SantaError) as error:
            self.join(1)
        self.assertEqual(error.exception.code, 'SANTA_NOT_IN_GAME')
        self.assertEqual(error.exception.message, 'Ваш отдел в этом году не участвует')

    def test_outside_the_roster_is_not_told_his_department_is_out(self):
        """СЗоВ в игре, а человек не в её составе (тренер, админ, оператор без
        СВ): «ваш отдел не участвует» ему не говорят."""
        me = dict(self.me(1), department_enabled=False, in_roster=False)
        screen = service.screen(None, me, season=SEASON, today=TODAY, now=datetime(2026, 12, 2, 12, 0))
        self.assertFalse(screen['capabilities']['plays'] or screen['in_roster'])
        with self.assertRaises(service.SantaError) as error:
            service.join(None, me, season=SEASON, today=TODAY, wish='Книга', signature_json=SIGNATURE)
        self.assertEqual(error.exception.code, 'SANTA_NOT_IN_GAME')
        self.assertEqual(error.exception.message, 'Вы не в составе игры этого года')


class DrawTests(StoreTestCase):
    def test_draw_waits_for_its_day(self):
        self.join_all(1, 2, 3)
        with self.assertRaises(service.SantaError) as error:
            self.draw(1, today=date(2026, 12, 14))
        self.assertEqual(error.exception.code, 'SANTA_DRAW_NOT_YET')
        self.assertIn('15.12.2026', error.exception.message)
        self.assertEqual(self.screen(1, today=date(2026, 12, 14))['draw']['reason'], 'not_yet')
        self.assertEqual(self.screen(1, today=DRAW_DAY)['draw'], {'available': True, 'reason': None})
        self.assertTrue(self.draw(1)['drawn'])

    def test_only_joined_draw_and_are_drawn(self):
        self.join_all(1, 2)
        with self.assertRaises(service.SantaError) as error:
            self.draw(3)
        self.assertEqual(error.exception.code, 'SANTA_NOT_JOINED')
        for seed in range(30):
            self.store.pairs = []
            self.draw(1, seed=seed)
            self.assertEqual(self.store.own_pair(None, SEASON, 1)['receiver_id'], 2)

    def test_draw_gives_colleague_and_shows_wish(self):
        self.join_all(1, 2, 3, 4)
        self.assertTrue(self.draw(1)['drawn'])
        screen = self.screen(1, today=DRAW_DAY)
        self.assertEqual(screen['pair']['state'], 'active')
        receiver = screen['pair']['receiver']
        self.assertIn(receiver['id'], (2, 3, 4))
        self.assertEqual(receiver['wish'], 'Книга')

    def test_screen_carries_no_colleague_names(self):
        """Жеребьёвка — конверты без имён (владелец 24.11.2026): список имён
        отдела в браузер не уходит. После жеребьёвки — только имя подопечного."""
        self.join_all(1, 2, 3, 4)
        names = {uid: self.store.users[uid]['name'] for uid in (2, 3, 4)}
        text = json.dumps(self.screen(1, today=DRAW_DAY), ensure_ascii=False, default=str)
        self.assertNotIn('reel', text)
        for name in names.values():
            self.assertNotIn(name, text)
        self.draw(1)
        screen = self.screen(1, today=DRAW_DAY)
        receiver = screen['pair']['receiver']['id']
        text = json.dumps(screen, ensure_ascii=False, default=str)
        for uid, name in names.items():
            (self.assertIn if uid == receiver else self.assertNotIn)(name, text)

    def test_second_press_does_not_draw_again(self):
        self.join_all(1, 2, 3, 4)
        self.draw(1, seed=1)
        first = self.store.own_pair(None, SEASON, 1)['receiver_id']
        for seed in range(10):
            self.assertFalse(self.draw(1, seed=seed)['drawn'])
        self.assertEqual(self.store.own_pair(None, SEASON, 1)['receiver_id'], first)
        self.assertEqual(len(self.store.pairs), 1)

    def test_draw_locks_the_department(self):
        self.join_all(1, 2)
        self.draw(1)
        self.assertEqual(self.store.locks, [5])

    def test_only_own_department(self):
        self.store.add(9, department_id=6)
        self.store.enabled.add((SEASON, 6))
        self.store.schedule(department_id=6)
        self.join_all(1, 2, 9)
        for seed in range(30):
            self.store.pairs = []
            self.draw(1, seed=seed)
            self.assertNotEqual(self.store.own_pair(None, SEASON, 1)['receiver_id'], 9)

    def test_alone_and_no_one_left(self):
        self.store.add(20, department_id=6)
        self.store.enabled.add((SEASON, 6))
        self.store.schedule(department_id=6)
        self.store.join(20)
        self.assertEqual(self.screen(20, today=DRAW_DAY)['draw'], {'available': False, 'reason': 'alone'})
        with self.assertRaises(service.SantaError) as error:
            self.draw(20)
        self.assertEqual(error.exception.code, 'SANTA_ALONE')

        self.join_all(1, 2, 3, 4)
        for uid in (1, 2, 3, 4):
            self.draw(uid, seed=uid)
        self.store.add(5)
        self.store.join(5)                    # вступил мимо срока (например, на стенде)
        self.assertEqual(self.screen(5, today=DRAW_DAY)['draw'], {'available': False, 'reason': 'no_one_left'})
        with self.assertRaises(service.SantaError) as error:
            self.draw(5)
        self.assertEqual(error.exception.code, 'SANTA_NO_ONE_LEFT')

    def test_departed_receiver_is_gone_until_redrawn(self):
        self.join_all(1, 2, 3, 4)
        self.draw(1, seed=2)
        gone = self.store.own_pair(None, SEASON, 1)['receiver_id']
        self.store.users[gone]['status'] = 'fired'
        screen = self.screen(1, today=DRAW_DAY)
        self.assertEqual(screen['pair']['state'], 'gone')
        self.assertIsNone(screen['pair']['receiver']['wish'])
        self.assertTrue(screen['draw']['available'])
        self.assertFalse(self.draw(1)['drawn'])                        # без replace — не меняем
        self.assertEqual(self.store.own_pair(None, SEASON, 1)['receiver_id'], gone)
        self.assertTrue(self.draw(1, replace=True)['drawn'])
        new = self.store.own_pair(None, SEASON, 1)['receiver_id']
        self.assertNotEqual(new, gone)
        self.assertEqual(self.screen(1, today=DRAW_DAY)['pair']['state'], 'active')

    def test_departed_giver_frees_receiver_for_others(self):
        self.join_all(1, 2, 3, 4)
        self.draw(1, seed=5)
        freed = self.store.own_pair(None, SEASON, 1)['receiver_id']
        self.store.users[1]['status'] = 'fired'
        others = [uid for uid in (2, 3, 4) if uid != freed]
        # Следующая жеребьёвка отдела стирает пару ушедшего — его подопечный свободен.
        self.draw(others[0], seed=7)
        self.assertIsNone(self.store.own_pair(None, SEASON, 1))

    def test_moved_giver_draws_anew_in_new_department(self):
        self.store.add(30, department_id=6)
        self.store.add(31, department_id=6)
        self.store.enabled.add((SEASON, 6))
        self.store.schedule(department_id=6)
        self.join_all(1, 2, 30, 31)
        self.draw(1)
        self.store.users[1]['department_id'] = 6                      # перевели
        self.assertIsNone(self.screen(1, today=DRAW_DAY)['pair'])
        self.assertTrue(self.screen(1, today=DRAW_DAY)['draw']['available'])
        self.draw(1)
        pair = self.store.own_pair(None, SEASON, 1)
        self.assertEqual(pair['department_id'], 6)
        self.assertIn(pair['receiver_id'], (30, 31))
        self.assertEqual(sum(1 for p in self.store.pairs if p[2] == 1), 1)

    def test_whole_department_plays_to_the_end(self):
        for uid in range(5, 12):
            self.store.add(uid)
        members = sorted(u for u, x in self.store.users.items() if x['department_id'] == 5)
        self.join_all(*members)
        for seed in range(40):
            self.store.pairs = []
            order = list(members)
            random.Random(seed).shuffle(order)
            for uid in order:
                self.draw(uid, seed=seed * 100 + uid)
            self.assertEqual(sorted(p[3] for p in self.store.pairs), members)


class SettingsTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.store.add(50, department_id=None, role='super_admin')
        self.store.add(40, role='sv')                                  # глава отдела 5, играет в нём
        self.store.departments[5]['head'] = 40
        self.store.add(41, department_id=6, role='sv')                 # глава отдела 6 (не в игре)
        self.store.departments[6]['head'] = 41

    def settings(self, user_id, today=TODAY):
        return service.settings(None, self.me(user_id), season=SEASON, today=today)

    def set_schedule(self, user_id, department_id=5, today=TODAY, **days):
        raw = dict({k: _iso(v) for k, v in SCHEDULE.items()}, gift_limit=10000)
        raw.update(days)
        return service.set_schedule(None, self.me(user_id), season=SEASON, today=today,
                                    department_id=department_id, raw=raw)

    def test_super_admin_sees_all_head_sees_own(self):
        self.store.join(1)
        data = self.settings(50)
        self.assertTrue(data['can_manage'])
        self.assertEqual([d['id'] for d in data['departments']], [5, 6])
        row = data['departments'][0]
        self.assertEqual((row['enabled'], row['people'], row['joined'], row['drawn']), (True, 5, 1, 0))
        self.assertEqual(row['schedule']['draw_from'], '2026-12-15')
        self.assertEqual(row['phase'], 'registration')
        self.assertEqual(data['season_last_day'], '2027-01-31')
        head = self.settings(40)
        self.assertFalse(head['can_manage'])
        self.assertEqual([d['id'] for d in head['departments']], [5])
        self.assertTrue(head['departments'][0]['can_schedule'])
        self.assertNotIn('receiver', json.dumps(data, default=str))
        # Глава отдела не в игре настроек не получает — отделов у него нет.
        self.assertEqual(self.settings(41)['departments'], [])

    def test_head_sets_dates_for_own_department(self):
        self.store.schedules.clear()
        self.assertEqual(self.screen(40)['schedule_todo'], [{'id': 5, 'name': 'Отдел 5'}])
        self.set_schedule(40)
        self.assertEqual(self.store.schedules[(SEASON, 5)]['draw_from'], DRAW_DAY)
        self.assertEqual(self.store.schedules[(SEASON, 5)]['gift_limit'], 10000)
        self.assertEqual(self.screen(40)['schedule_todo'], [])
        self.assertEqual(self.screen(1)['schedule']['gift_limit'], 10000)          # участник видит сумму
        with self.assertRaises(service.SantaError) as error:
            self.set_schedule(40, department_id=6)
        self.assertEqual((error.exception.code, error.exception.status), ('SANTA_SCHEDULE_FORBIDDEN', 403))
        with self.assertRaises(service.SantaError) as error:
            self.set_schedule(1)
        self.assertEqual(error.exception.status, 403)

    def test_super_admin_sets_any_enabled_department(self):
        with self.assertRaises(service.SantaError) as error:
            self.set_schedule(50, department_id=6)
        self.assertEqual(error.exception.code, 'SANTA_DEPARTMENT_DISABLED')
        self.store.enabled.add((SEASON, 6))
        self.set_schedule(50, department_id=6, gift_day='2026-12-30')
        self.assertEqual(self.store.schedules[(SEASON, 6)]['gift_day'], date(2026, 12, 30))
        with self.assertRaises(service.SantaError) as error:
            self.set_schedule(50, department_id=777)
        self.assertEqual(error.exception.status, 404)

    def test_bad_dates_are_400_and_lock_after_pairs(self):
        with self.assertRaises(service.SantaError) as error:
            self.set_schedule(40, draw_from='2026-12-10')
        self.assertEqual((error.exception.code, error.exception.status), ('SANTA_DATES_ORDER', 400))
        self.join_all(1, 2)
        self.draw(1)
        with self.assertRaises(service.SantaError) as error:
            self.set_schedule(40, today=DRAW_DAY, draw_from='2026-12-16')
        self.assertEqual(error.exception.code, 'SANTA_DATES_LOCKED')
        self.set_schedule(40, today=DRAW_DAY, gift_day='2026-12-27')
        self.assertEqual(self.store.schedules[(SEASON, 5)]['gift_day'], date(2026, 12, 27))

    def test_pairs_before_dates_do_not_lock_them(self):
        """Пары, вытянутые до того, как даты вообще появились (стенд, первые дни
        раздела), не мешают главе поставить сроки."""
        self.store.schedules.clear()
        self.store.pairs = [[SEASON, 5, 1, 2]]
        self.assertFalse(self.settings(40)['departments'][0]['dates_locked'])
        self.set_schedule(40)
        self.assertEqual(self.store.schedules[(SEASON, 5)]['wish_deadline'], DEADLINE)
        # До дня жеребьёвки такие пары сроки не запирают — их можно поправить.
        self.assertFalse(self.settings(40)['departments'][0]['dates_locked'])
        self.set_schedule(40, wish_deadline='2026-12-09')
        # В день жеребьёвки — запирают (уже тянут).
        self.assertTrue(self.settings(40, today=DRAW_DAY)['departments'][0]['dates_locked'])
        with self.assertRaises(service.SantaError) as error:
            self.set_schedule(40, today=DRAW_DAY, wish_deadline='2026-12-09', draw_from='2026-12-16')
        self.assertEqual(error.exception.code, 'SANTA_DATES_LOCKED')

    def test_gift_limit_fixed_after_first_save(self):
        self.store.schedules.clear()
        with self.assertRaises(service.SantaError) as error:
            self.set_schedule(40, gift_limit='')
        self.assertEqual((error.exception.code, error.exception.status), ('SANTA_LIMIT_REQUIRED', 400))
        self.set_schedule(40, gift_limit='7 000')
        self.assertEqual(self.settings(40)['departments'][0]['schedule']['gift_limit'], 7000)
        for who in (40, 50):                                         # ни глава, ни супер-админ
            with self.assertRaises(service.SantaError) as error:
                self.set_schedule(who, gift_limit=9000)
            self.assertEqual((error.exception.code, error.exception.status), ('SANTA_LIMIT_LOCKED', 400))
        self.set_schedule(40, gift_limit=None, gift_day='2026-12-27')  # сроки правятся, сумма та же
        row = self.store.schedules[(SEASON, 5)]
        self.assertEqual((row['gift_day'], row['gift_limit']), (date(2026, 12, 27), 7000))
        # Даже если до записи дойдёт другая сумма, хранилище её не возьмёт (как COALESCE в SQL).
        self.store.save_schedule(None, SEASON, 5, dict(SCHEDULE, gift_limit=1), 40)
        self.assertEqual(self.store.schedules[(SEASON, 5)]['gift_limit'], 7000)

    def test_department_people_for_game_leaders(self):
        """Учёт: у каждого — вступил, вытянул ли, есть ли Санта; ведущим игру группы
        (глава отдела и супер-админ) — ещё пары, пожелания и подписи (03.12.2026)."""
        self.store.add(7, status='annual_leave')
        self.store.add(9, status='fired')
        self.store.join(1, wish='Секретная книга')
        self.store.join(2)
        self.store.join(40)
        self.draw(1, seed=3)
        receiver = self.store.own_pair(None, SEASON, 1)['receiver_id']
        data = service.department_people(None, self.me(40), season=SEASON, department_id=5)
        people = {p['id']: p for p in data['people']}
        self.assertEqual(set(people), {1, 2, 3, 4, 7, 40})             # уволенного нет
        self.assertEqual(people[1]['pair'], 'active')
        self.assertTrue(people[1]['joined'] and people[2]['joined'] and not people[3]['joined'])
        self.assertTrue(people[receiver]['has_santa'])
        self.assertEqual(people[7]['status'], 'annual_leave')
        self.assertEqual(data['counts'], {'people': 6, 'joined': 3, 'drawn': 1, 'with_santa': 1})
        # Глава своей группы видит пары — «админ панель своей группы» (владелец 03.12.2026).
        self.assertTrue(data['details'])
        self.assertEqual({p['id']: p for p in data['people']}[1]['wish'], 'Секретная книга')
        self.assertNotIn('signature', json.dumps(data, ensure_ascii=False))     # подпись — отдельной ручкой
        # Супер-админ — любой отдел.
        full = service.department_people(None, self.me(50), season=SEASON, department_id=5)
        self.assertTrue(full['details'])
        rows = {p['id']: p for p in full['people']}
        self.assertEqual(rows[1]['wish'], 'Секретная книга')
        self.assertEqual(rows[1]['receiver'], {'id': receiver, 'name': self.store.users[receiver]['name'],
                                               'in_game': True})
        self.assertEqual(rows[receiver]['santa']['id'], 1)
        self.assertIsNone(rows[2]['receiver'])
        self.assertIsNone(rows[3]['wish'])
        self.store.users[receiver]['status'] = 'fired'
        again = {p['id']: p for p in service.department_people(None, self.me(50), season=SEASON,
                                                                department_id=5)['people']}
        self.assertEqual(again[1]['pair'], 'gone')
        # Участнику и главе ЧУЖОЙ группы учёт с парами закрыт.
        self.store.enabled.add((SEASON, 6))
        for viewer in (1, 41):
            with self.assertRaises(service.SantaError) as error:
                service.department_people(None, self.me(viewer), season=SEASON, department_id=5)
            self.assertEqual(error.exception.status, 403)
        with self.assertRaises(service.SantaError) as error:
            service.department_people(None, self.me(50), season=SEASON, department_id=777)
        self.assertEqual(error.exception.status, 404)

    def test_member_agreement_for_game_leaders(self):
        self.store.join(1, wish='Плед')
        self.store.schedules[(SEASON, 5)]['gift_limit'] = 10000
        data = service.member_agreement(None, self.me(50), season=SEASON, department_id=5, user_id=1)
        self.assertEqual((data['name'], data['wish']), ('Сотрудник 1', 'Плед'))
        self.assertEqual(data['signature'], json.loads(SIGNATURE))
        self.assertEqual(data['schedule']['gift_limit'], 10000)
        head = service.member_agreement(None, self.me(40), season=SEASON, department_id=5, user_id=1)
        self.assertEqual(head['wish'], 'Плед')                       # глава своей группы — да
        self.store.enabled.add((SEASON, 6))
        for viewer in (41, 1):                                       # глава чужой группы и участник — нет
            with self.assertRaises(service.SantaError) as error:
                service.member_agreement(None, self.me(viewer), season=SEASON, department_id=5, user_id=1)
            self.assertEqual(error.exception.status, 403)
        for user_id, department_id in ((2, 5), (1, 6)):              # не вступал / чужой отдел
            with self.assertRaises(service.SantaError) as error:
                service.member_agreement(None, self.me(50), season=SEASON, department_id=department_id,
                                         user_id=user_id)
            self.assertEqual(error.exception.status, 404)


class BellTests(StoreTestCase):
    def _bell(self, user_id, when):
        from notifications import sources
        with mock.patch.object(sources, '_almaty_now', lambda: when):
            return sources.secret_santa(None, {'user_id': user_id}, 5)

    def test_bell_item_appears_on_draw_day_and_leaves_after_draw(self):
        self.join_all(1, 2)
        self.assertEqual(self._bell(1, datetime(2026, 12, 14, 23, 59)), (0, []))
        count, items = self._bell(1, datetime(2026, 12, 15, 0, 1))
        self.assertEqual(count, 1)
        item = items[0]
        self.assertEqual((item['source'], item['view'], item['tone'], item['target']),
                         ('secret_santa', 'secret_santa', 'default', None))
        self.assertEqual(item['title'], 'Пора выбрать подопечного')
        self.assertIn('25.12.2026', item['body'])
        self.assertNotIn('Сумма', item['body'])                     # суммы нет — строки о ней нет
        self.store.schedules[(SEASON, 5)]['gift_limit'] = 10000
        self.assertIn('Сумма подарка — до 10\u00a0000\u00a0\u20b8.',
                      self._bell(1, datetime(2026, 12, 15, 0, 1))[1][0]['body'])
        self.assertEqual(item['at'], '2026-12-15T12:00:00')
        self.assertEqual(self._bell(3, datetime(2026, 12, 15, 9, 0)), (0, []))      # не вступил
        self.draw(1)
        self.assertEqual(self._bell(1, datetime(2026, 12, 15, 9, 0)), (0, []))

    def test_next_change_part_only_with_installed_schema(self):
        """Будильник колокола — полночь дня жеребьёвки — частью общего запроса;
        без развёрнутой схемы раздела части нет (иначе запрос упал бы весь)."""
        from notifications import sources

        class Cursor:
            def __init__(self):
                self.sql, self.params = [], None

            def execute(self, sql, params=None):
                self.sql.append(sql)
                self.params = params

            def fetchone(self):
                return (None,)

        viewer = {'user_id': 1, 'hidden_sources': ('birthdays',)}
        for installed in (True, False):
            cursor = Cursor()
            with mock.patch.object(schema, '_INSTALLED', installed):
                sources.next_change_at(cursor, viewer)
            sql = ' '.join(cursor.sql)
            self.assertEqual('secret_santa_schedules' in sql, installed)
            if installed:
                self.assertEqual(cursor.params['santa_season'], rules.season_for(sources._almaty_now().date()))
        cursor = Cursor()
        with mock.patch.object(schema, '_INSTALLED', True):
            sources.next_change_at(cursor, {'user_id': 1, 'hidden_sources': ('birthdays', 'secret_santa')})
        self.assertNotIn('secret_santa_schedules', ' '.join(cursor.sql))

    def test_source_is_registered(self):
        from notifications import sources
        self.assertIn('secret_santa', sources.SOURCES)
        self.assertEqual(sources.SOURCE_VIEWS['secret_santa'], ('secret_santa',))
        self.assertIn('secret_santa', sources.OWN_CIRCLE_VIEWS)
        self.assertFalse(sources.mark_seen(None, 1, 'secret_santa'))           # гасит жеребьёвка, не просмотр
        bell = _read(ROOT / 'src' / 'components' / 'notifications' / 'NotificationsBell.jsx')
        self.assertIn("secret_santa: { label: 'Тайный Санта', icon: Gift,", bell)


class AnnounceTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.store.users[1]['telegram_id'] = '1001'
        self.store.users[2]['telegram_id'] = 1002
        self.store.users[3]['telegram_id'] = 'не число'
        self.join_all(1, 2, 3)
        self.sent = []

    def send(self, chat_id, text):
        self.sent.append((chat_id, text))
        return mock.Mock(ok=True)

    def announce(self, when):
        from secret_santa import notify
        return notify.announce_draws(FakeDb(self.store), self.send, now=when)

    def test_one_message_per_joined_person_once(self):
        self.assertEqual(self.announce(datetime(2026, 12, 15, 9, 50)), (0, 0))       # до 10:00 — молчим
        self.assertEqual(self.announce(datetime(2026, 12, 14, 12, 0)), (0, 0))       # ещё не день жеребьёвки
        self.assertEqual(self.announce(datetime(2026, 12, 15, 10, 0)), (1, 2))
        self.assertEqual(sorted(chat for chat, _text in self.sent), [1001, 1002])
        self.assertIn('Тайный Санта', self.sent[0][1])
        self.assertIn('Отдел 5', self.sent[0][1])
        self.assertIn('25.12.2026', self.sent[0][1])
        self.assertNotIn('Сумма', self.sent[0][1])
        self.assertEqual(self.announce(datetime(2026, 12, 15, 10, 10)), (0, 0))      # второй раз — нет

    def test_message_names_gift_limit(self):
        self.store.schedules[(SEASON, 5)]['gift_limit'] = 15000
        self.announce(datetime(2026, 12, 15, 10, 0))
        self.assertIn('Сумма подарка — до 15\u00a0000\u00a0\u20b8.', self.sent[0][1])

    def test_moving_draw_day_announces_again(self):
        self.announce(datetime(2026, 12, 15, 10, 0))
        self.store.save_schedule(None, SEASON, 5, dict(SCHEDULE, draw_from=date(2026, 12, 18)), 40)
        self.assertEqual(self.announce(datetime(2026, 12, 18, 11, 0)), (1, 2))

    def test_failed_send_does_not_stop_others(self):
        def flaky(chat_id, text):
            if chat_id == 1001:
                raise RuntimeError('бот недоступен')
            self.sent.append((chat_id, text))
            return mock.Mock(ok=True)
        from secret_santa import notify
        self.assertEqual(notify.announce_draws(FakeDb(self.store), flaky, now=datetime(2026, 12, 15, 10, 0)), (1, 1))

    def test_html_is_escaped(self):
        from secret_santa import notify
        self.assertIn('«A &lt;b&gt; B»', notify.announcement_text('A <b> B', None))


# ─────────────────────────────────────────────────────────────────────────────
# Вступление после срока (владелец 07.12.2026)
# ─────────────────────────────────────────────────────────────────────────────


# ─────────────────────────────────────────────────────────────────────────────
# Точное время жеребьёвки и подарков (владелец 08.12.2026: «сделай чтобы можно было
# менять время жеребьёвки и время вручения подарков, дату и точное время нужно
# задавать, могут менять суперадмины»)
# ─────────────────────────────────────────────────────────────────────────────

AT_15 = time(15, 0)


class ScheduleTimeRulesTests(unittest.TestCase):
    def timed(self, **extra):
        return dict(SCHEDULE, gift_limit=10000, draw_time=AT_15, gift_time=time(17, 30), **extra)

    def test_phase_and_presets_follow_the_exact_draw_moment(self):
        schedule = self.timed()
        self.assertEqual(rules.phase_of(schedule, datetime(2026, 12, 15, 14, 59)), rules.PHASE_WAITING)
        self.assertEqual(rules.phase_of(schedule, datetime(2026, 12, 15, 15, 0)), rules.PHASE_DRAW)
        self.assertEqual(rules.phase_of(schedule, DRAW_DAY), rules.PHASE_WAITING)          # день — его начало
        self.assertEqual(rules.phase_of(dict(SCHEDULE), DRAW_DAY), rules.PHASE_DRAW)       # без времени — как было
        self.assertEqual(rules.phase_of(schedule, datetime(2026, 12, 10, 23, 0)), rules.PHASE_REGISTRATION)
        self.assertEqual(rules.presets_window(schedule, datetime(2026, 12, 15, 14, 59)), rules.PRESETS_OPEN)
        self.assertEqual(rules.presets_window(schedule, datetime(2026, 12, 15, 15, 0)), rules.PRESETS_DRAW)
        self.assertEqual(rules.gift_start(schedule), datetime(2026, 12, 25, 17, 30))
        self.assertEqual(rules.format_moment(DRAW_DAY, AT_15), '15.12.2026 в 15:00')
        self.assertEqual(rules.format_moment(DRAW_DAY, None), '15.12.2026')

    def validate(self, raw, *, current=None, locked=False, now=datetime(2026, 12, 2, 12, 0), can_time=True):
        payload = dict({k: v.isoformat() for k, v in SCHEDULE.items()}, gift_limit='10 000')
        payload.update(raw)
        return rules.validate_schedule(payload, today=now.date(), season=SEASON, current=current, locked=locked,
                                       now=now, can_time=can_time)

    def refused(self, code, raw, **kwargs):
        with self.assertRaises(rules.ScheduleError) as error:
            self.validate(raw, **kwargs)
        self.assertEqual(error.exception.code, code)

    def test_super_admin_sets_times_others_keep_what_stands(self):
        days = self.validate({'draw_time': '15:00', 'gift_time': '9:05'})
        self.assertEqual((days['draw_time'], days['gift_time']), (AT_15, time(9, 5)))
        self.assertEqual(self.validate({'draw_time': '', 'gift_time': None})['draw_time'], None)
        current = self.timed()
        kept = self.validate({'draw_time': '08:00', 'gift_time': ''}, current=current, can_time=False)
        self.assertEqual((kept['draw_time'], kept['gift_time']), (AT_15, time(17, 30)))     # глава — время не трогает
        self.assertEqual(self.validate({}, current=current)['draw_time'], AT_15)            # не прислано — прежнее

    def test_bad_time_order_past_and_lock(self):
        for bad in ('25:00', '15:7', 'днём', '15:00:00'):
            self.refused('SANTA_TIME_INVALID', {'draw_time': bad})
        same_day = {'gift_day': '2026-12-15', 'draw_time': '15:00', 'gift_time': '14:00'}
        self.refused('SANTA_DATES_ORDER', same_day)                                # подарки раньше жеребьёвки
        self.assertEqual(self.validate(dict(same_day, gift_time='15:00'))['gift_time'], AT_15)
        today = datetime(2026, 12, 15, 12, 0)
        current = dict(SCHEDULE, gift_limit=10000, draw_time=None, gift_time=None)
        self.refused('SANTA_DATES_PAST', {'draw_time': '11:00'}, current=current, now=today)
        self.assertEqual(self.validate({'draw_time': '16:00'}, current=current, now=today)['draw_time'], time(16, 0))
        # Жеребьёвка идёт: её начало не двигается, время подарков — можно.
        self.refused('SANTA_DATES_LOCKED', {'draw_time': '16:00'}, current=current, now=today, locked=True)
        days = self.validate({'gift_time': '18:00'}, current=current, now=today, locked=True)
        self.assertEqual((days['draw_time'], days['gift_time']), (None, time(18, 0)))


class SameDayDrawTests(StoreTestCase):
    """Владелец 08.12.2026: «я не могу поставить срок жеребьёвки 8 декабря 16:30» — письма до
    8 декабря, жеребьёвка в тот же день: письма принимают до её времени, потом сразу тянут."""

    def setUp(self):
        super().setUp()
        self.store.add(40, role='sv')
        self.store.departments[5]['head'] = 40
        self.store.add(50, department_id=None, role='super_admin')
        self.store.schedules[(SEASON, 5)]['gift_limit'] = 10000
        self.join_all(1, 2)

    def save(self, who, now=datetime(2026, 12, 10, 12, 0), **raw):
        body = dict({k: v.isoformat() for k, v in SCHEDULE.items()}, gift_limit=10000)
        body.update(raw)
        return service.set_schedule(None, self.me(who), season=SEASON, today=now.date(), department_id=5, raw=body,
                                    now=now)

    def test_super_admin_sets_draw_on_the_deadline_day_with_time(self):
        with self.assertRaises(service.SantaError) as error:                       # без времени — нельзя
            self.save(50, draw_from='2026-12-10')
        self.assertEqual(error.exception.code, 'SANTA_DATES_ORDER')
        with self.assertRaises(service.SantaError) as error:                       # глава время не ставит
            self.save(40, draw_from='2026-12-10', draw_time='16:30')
        self.assertEqual(error.exception.code, 'SANTA_DATES_ORDER')
        self.save(50, draw_from='2026-12-10', draw_time='16:30')
        row = self.store.schedules[(SEASON, 5)]
        self.assertEqual((row['wish_deadline'], row['draw_from'], row['draw_time']),
                         (DEADLINE, DEADLINE, time(16, 30)))
        schedule = self.store.get_schedule(None, SEASON, 5)
        self.assertEqual(rules.phase_of(schedule, datetime(2026, 12, 10, 16, 29)), rules.PHASE_REGISTRATION)
        self.assertEqual(rules.phase_of(schedule, datetime(2026, 12, 10, 16, 30)), rules.PHASE_DRAW)

    def test_letters_close_at_the_draw_time(self):
        self.save(50, draw_from='2026-12-10', draw_time='16:30')
        before, after = datetime(2026, 12, 10, 16, 29), datetime(2026, 12, 10, 16, 30)
        screen = service.screen(None, self.me(3), season=SEASON, today=DEADLINE, now=before)
        self.assertEqual((screen['phase'], screen['can_join']), ('registration', True))
        service.join(None, self.me(3), season=SEASON, today=DEADLINE, wish='Плед', signature_json=SIGNATURE,
                     now=before)
        screen = service.screen(None, self.me(4), season=SEASON, today=DEADLINE, now=after)
        self.assertEqual((screen['phase'], screen['can_join']), ('draw', False))
        with self.assertRaises(service.SantaError) as error:
            service.join(None, self.me(4), season=SEASON, today=DEADLINE, wish='Плед', signature_json=SIGNATURE,
                         now=after)
        self.assertEqual(error.exception.code, 'SANTA_REGISTRATION_CLOSED')
        self.assertIn('10.12.2026 в 16:30', error.exception.message)
        self.assertEqual(service.draw(None, self.me(1), season=SEASON, today=DEADLINE, rng=random.Random(2),
                                      now=after), {'drawn': True})


class ScheduleTimeServiceTests(StoreTestCase):
    """Отдел 5: глава 40, супер-админ 50; вступили 1, 2, 3. Сроки — письма до 10.12,
    жеребьёвка 15.12, подарки 25.12."""

    def setUp(self):
        super().setUp()
        self.store.add(40, role='sv')
        self.store.departments[5]['head'] = 40
        self.store.add(50, department_id=None, role='super_admin')
        self.store.schedules[(SEASON, 5)]['gift_limit'] = 10000
        self.join_all(1, 2, 3)

    def save(self, who, now=datetime(2026, 12, 2, 12, 0), **times):
        raw = dict({k: v.isoformat() for k, v in SCHEDULE.items()}, gift_limit=10000, **times)
        return service.set_schedule(None, self.me(who), season=SEASON, today=now.date(), department_id=5, raw=raw,
                                    now=now)

    def test_only_super_admin_sets_times_and_everyone_sees_them(self):
        self.save(40, draw_time='15:00', gift_time='17:30')                       # глава — время не берётся
        self.assertEqual(self.store.schedules[(SEASON, 5)]['draw_time'], None)
        self.save(50, draw_time='15:00', gift_time='17:30')
        row = self.store.schedules[(SEASON, 5)]
        self.assertEqual((row['draw_time'], row['gift_time']), (AT_15, time(17, 30)))
        view = self.screen(1)['schedule']
        self.assertEqual((view['draw_time'], view['gift_time']), ('15:00', '17:30'))
        settings = service.settings(None, self.me(40), season=SEASON, today=TODAY, now=datetime(2026, 12, 2, 12, 0))
        self.assertEqual(settings['departments'][0]['schedule']['draw_time'], '15:00')
        self.save(40)                                                             # глава сохраняет даты — время цело
        self.assertEqual(self.store.schedules[(SEASON, 5)]['draw_time'], AT_15)

    def test_draw_opens_at_the_exact_time(self):
        self.save(50, draw_time='15:00')
        before, after = datetime(2026, 12, 15, 14, 59), datetime(2026, 12, 15, 15, 0)
        screen = service.screen(None, self.me(1), season=SEASON, today=DRAW_DAY, now=before)
        self.assertEqual((screen['phase'], screen['draw']['reason']), ('waiting', 'not_yet'))
        with self.assertRaises(service.SantaError) as error:
            service.draw(None, self.me(1), season=SEASON, today=DRAW_DAY, rng=random.Random(1), now=before)
        self.assertEqual(error.exception.code, 'SANTA_DRAW_NOT_YET')
        self.assertIn('15.12.2026 в 15:00', error.exception.message)
        screen = service.screen(None, self.me(1), season=SEASON, today=DRAW_DAY, now=after)
        self.assertEqual((screen['phase'], screen['draw']['available']), ('draw', True))
        self.assertEqual(service.draw(None, self.me(1), season=SEASON, today=DRAW_DAY, rng=random.Random(1),
                                      now=after), {'drawn': True})

    def test_presets_close_at_the_draw_moment(self):
        self.store.departments[5]['code'] = 'szov'
        self.save(50, draw_time='15:00')

        def mode(now):
            return service.department_people(None, self.me(40), season=SEASON, department_id=5, today=now.date(),
                                             now=now)['presets']['mode']

        self.assertEqual(mode(datetime(2026, 12, 15, 14, 59)), rules.PRESETS_OPEN)
        self.assertEqual(mode(datetime(2026, 12, 15, 15, 0)), rules.PRESETS_DRAW)

    def test_bell_and_telegram_wait_for_the_time(self):
        from notifications import sources
        from secret_santa import notify
        self.save(50, draw_time='15:00', gift_time='17:30')

        def bell(when):
            with mock.patch.object(sources, '_almaty_now', lambda: when):
                return sources.secret_santa(None, {'user_id': 1}, 5)

        self.assertEqual(bell(datetime(2026, 12, 15, 14, 59)), (0, []))
        count, items = bell(datetime(2026, 12, 15, 15, 0))
        self.assertEqual(count, 1)
        self.assertIn('25.12.2026 в 17:30', items[0]['body'])
        self.store.users[1]['telegram_id'] = 1001
        sent = []

        def send(chat_id, text):
            sent.append(text)
            return mock.Mock(ok=True)

        db = FakeDb(self.store)
        self.assertEqual(notify.announce_draws(db, send, now=datetime(2026, 12, 15, 14, 50)), (0, 0))
        self.assertEqual(notify.announce_draws(db, send, now=datetime(2026, 12, 15, 15, 0)), (1, 1))
        self.assertIn('День подарков — 25.12.2026 в 17:30.', sent[0])


AFTER_DEADLINE = date(2026, 12, 11)


class LateJoinTests(StoreTestCase):
    """«У девочки не получилось во время присоединиться… сделать так, чтобы она
    смогла сейчас присоединиться, поставить подпись и написать желание; так же
    сделай суперадминам возможность таким сотрудникам открывать доступ»."""

    def setUp(self):
        super().setUp()
        self.store.add(50, department_id=None, role='super_admin')
        self.store.add(40, role='sv')                                  # глава отдела 5, играет в нём
        self.store.departments[5]['head'] = 40

    def open_late(self, user_id, viewer=50, today=AFTER_DEADLINE, opened=True, department_id=5):
        return service.set_late_join(None, self.me(viewer), season=SEASON, today=today, department_id=department_id,
                                     user_id=user_id, opened=opened)

    def refused(self, call, code, status=409):
        with self.assertRaises(service.SantaError) as error:
            call()
        self.assertEqual((error.exception.code, error.exception.status), (code, status))

    def test_opened_after_deadline_joins_and_plays(self):
        self.join_all(1, 2, 3)
        screen = self.screen(4, today=AFTER_DEADLINE)
        self.assertEqual((screen['phase'], screen['can_join'], screen['late_join']), ('waiting', False, None))
        self.refused(lambda: self.join(4, today=AFTER_DEADLINE), 'SANTA_REGISTRATION_CLOSED')
        self.open_late(4)
        screen = self.screen(4, today=AFTER_DEADLINE)
        self.assertEqual((screen['can_join'], screen['late_join'], screen['joined']), (True, 'open', False))
        self.join(4, wish='Плед', today=AFTER_DEADLINE)
        screen = self.screen(4, today=AFTER_DEADLINE)
        self.assertTrue(screen['joined'])
        self.assertEqual((screen['wish']['text'], screen['late_join']), ('Плед', None))
        self.assertEqual(screen['draw'], {'available': False, 'reason': 'not_yet'})
        for uid in (4, 1, 3, 2):
            self.assertEqual(self.draw(uid, seed=uid), {'drawn': True})
        self.assertEqual(sorted(r for *_x, r in self.store.pairs), [1, 2, 3, 4])

    def test_during_draw_takes_a_free_name_and_gets_a_santa(self):
        """Жеребьёвка идёт, двое уже вытянули: опоздавший встаёт в неё — вытягивает
        свободное имя, а его вытягивает тот, кто ещё не тянул, при любом порядке."""
        self.join_all(1, 2, 3)
        start = self.store.snapshot()
        for seed in range(60):
            self.store.restore(copy.deepcopy(start))
            self.store.locks = []
            self.draw(1, seed=seed)
            self.draw(2, seed=seed + 1)
            self.open_late(4, today=DRAW_DAY)
            self.store.locks = []
            self.join(4, today=DRAW_DAY)
            self.assertEqual(self.store.locks, [5])                 # под замком отдела, как жеребьёвка
            self.assertTrue(self.screen(4, today=DRAW_DAY)['draw']['available'])
            for uid in ((4, 3) if seed % 2 else (3, 4)):
                self.assertEqual(self.draw(uid, seed=seed + uid), {'drawn': True}, seed)
            self.assertEqual(sorted(r for *_x, r in self.store.pairs), [1, 2, 3, 4], seed)

    def test_no_place_after_everyone_drew(self):
        self.join_all(1, 2, 3)
        for uid in (1, 2):
            self.draw(uid, seed=uid)
        self.open_late(4, today=DRAW_DAY)                           # пока третий не тянул — место есть
        self.draw(3, seed=3)                                        # …а он вытянул раньше, чем она вступила
        screen = self.screen(4, today=DRAW_DAY)
        self.assertEqual((screen['can_join'], screen['late_join']), (False, 'no_one_left'))
        before = self.store.snapshot()
        self.refused(lambda: self.join(4, today=DRAW_DAY), 'SANTA_LATE_NO_PAIR')
        self.assertEqual((self.store.agreements, self.store.wishes), (before[3], before[2]))
        # Открыть вступление тоже не дадут: вступив, он остался бы без пары.
        self.store.late.clear()
        self.refused(lambda: self.open_late(4, today=DRAW_DAY), 'SANTA_LATE_NO_PAIR')
        self.assertEqual(self.store.late, {})

    def test_only_super_admin_opens_and_only_when_needed(self):
        self.join_all(1, 2)
        for viewer in (40, 1):
            self.refused(lambda: self.open_late(4, viewer=viewer), 'SANTA_LATE_FORBIDDEN', 403)
        self.refused(lambda: self.open_late(4, today=TODAY), 'SANTA_LATE_NOT_NEEDED')        # приём ещё идёт
        self.refused(lambda: self.open_late(1), 'SANTA_LATE_ALREADY_JOINED')
        self.store.add(8, status='fired')
        self.store.add(9, department_id=6)
        for uid in (8, 9, 404):
            self.refused(lambda: self.open_late(uid), 'SANTA_LATE_NOT_MEMBER', 404)
        self.refused(lambda: self.open_late(9, department_id=6), 'SANTA_DEPARTMENT_DISABLED')
        self.assertEqual(self.store.late, {})
        # Открыл — закрыл: до вступления это можно, человек снова видит «приём закрыт».
        self.open_late(4)
        self.assertEqual(self.store.late, {(SEASON, 4): {'department_id': 5, 'by': 50}})
        self.open_late(4, opened=False)
        self.assertEqual(self.store.late, {})
        self.assertFalse(self.screen(4, today=AFTER_DEADLINE)['can_join'])

    def test_opened_in_one_department_does_not_work_in_another(self):
        self.open_late(4)
        self.store.users[4]['department_id'] = 6                     # перевели в отдел 6, он тоже в игре
        self.store.enabled.add((SEASON, 6))
        self.store.schedule(department_id=6)
        screen = self.screen(4, today=AFTER_DEADLINE)
        self.assertEqual((screen['can_join'], screen['late_join']), (False, None))
        self.refused(lambda: self.join(4, today=AFTER_DEADLINE), 'SANTA_REGISTRATION_CLOSED')

    def test_people_view_marks_opened_and_button_only_for_super_admin(self):
        self.join_all(1, 2)

        def people(viewer, today):
            return service.department_people(None, self.me(viewer), season=SEASON, department_id=5, today=today)

        self.assertEqual(people(50, TODAY)['late_join'], {'can_open': False})              # приём ещё идёт
        self.assertEqual(people(50, AFTER_DEADLINE)['late_join'], {'can_open': True})
        self.assertEqual(people(50, DRAW_DAY)['late_join'], {'can_open': True})
        self.open_late(4)
        rows = {p['id']: p for p in people(50, AFTER_DEADLINE)['people']}
        self.assertTrue(rows[4]['late_join'])
        self.assertFalse(rows[3]['late_join'] or rows[1]['late_join'])
        head = people(40, AFTER_DEADLINE)
        self.assertNotIn('late_join', head)                         # глава видит отметку, но не кнопку
        self.assertTrue({p['id']: p for p in head['people']}[4]['late_join'])


# ─────────────────────────────────────────────────────────────────────────────
# Правка пожелания (владелец 07.12.2026)
# ─────────────────────────────────────────────────────────────────────────────

class WishEditAccessTests(unittest.TestCase):
    def test_heads_owner_and_ruslan_where_wishes_are_open_to_them(self):
        """«Я и Руслан» (07.12.2026): 448 — владелец портала, 2 — Руслан, во всех
        отделах; 08.12.2026 «доступы будут у руководителей и у нас с русланом» —
        руководитель любой группы в игре, только в своей."""
        self.assertEqual(access.LEAD_USER_IDS, (448, 2))
        for uid in access.LEAD_USER_IDS:
            self.assertTrue(access.can_edit_wish(ctx(user_id=uid, role='super_admin', department_id=None), 5))
            self.assertTrue(access.can_edit_wish(ctx(user_id=uid, role='super_admin', department_id=None), 6))
            self.assertFalse(access.can_edit_wish(ctx(user_id=uid, role='super_admin'), None))
            # Не супер-админ — правит там, где ему открыт учёт с пожеланиями (свой отдел в игре).
            self.assertFalse(access.can_edit_wish(ctx(user_id=uid, department_id=6), 5))
            self.assertTrue(access.can_edit_wish(ctx(user_id=uid, headed=(5,), headed_enabled=(5,)), 5))
        head = ctx(user_id=40, role='sv', headed=(5,), headed_enabled=(5,))
        self.assertTrue(access.can_edit_wish(head, 5))                                       # своя группа
        self.assertTrue(access.can_edit_wish(dict(head, role='operator'), 5))                # глава по «Отделам»
        self.assertFalse(access.can_edit_wish(head, 6))                                      # чужая — нет
        self.assertFalse(access.can_edit_wish(ctx(user_id=40, role='sv', headed=(5,)), 5))   # отдел не в игре
        self.assertFalse(access.can_edit_wish(ctx(user_id=50, role='super_admin'), 5))       # другой супер-админ
        self.assertFalse(access.can_edit_wish(ctx(), 5))                                     # участник
        self.assertFalse(access.can_edit_wish(None, 5))


class NoDrawAccessTests(unittest.TestCase):
    def test_only_portal_owner_and_ruslan_stop_the_draw(self):
        """Владелец 09.12.2026 (СЗоВ): «сделай так чтобы сейчас у всех сбросились выборы тайной
        санты» — сброс пар и игра без жеребьёвки: владелец портала и Руслан там, где им открыт
        учёт отдела; руководитель группы, другие супер-админы и участники — нет."""
        for uid in access.LEAD_USER_IDS:
            self.assertTrue(access.can_stop_draw(ctx(user_id=uid, role='super_admin', department_id=None), 5))
            self.assertFalse(access.can_stop_draw(ctx(user_id=uid, role='super_admin'), None))
            self.assertFalse(access.can_stop_draw(ctx(user_id=uid, department_id=6), 5))
        self.assertFalse(access.can_stop_draw(ctx(user_id=40, role='sv', headed=(5,), headed_enabled=(5,)), 5))
        self.assertFalse(access.can_stop_draw(ctx(user_id=50, role='super_admin'), 5))
        self.assertFalse(access.can_stop_draw(ctx(), 5))
        self.assertFalse(access.can_stop_draw(None, 5))

    def test_rule_reads_the_schedule_mark(self):
        self.assertTrue(rules.no_draw({'no_draw': True}))
        for schedule in (None, {}, {'no_draw': False}, dict(SCHEDULE)):
            self.assertFalse(rules.no_draw(schedule))

    def test_newcomer_needs_room_only_while_names_are_drawn(self):
        """Место среди пар новичку (вступление после срока, возврат в игру) ищут, только пока
        идёт жеребьёвка; без жеребьёвки (09.12.2026) пар нет — искать нечего."""
        drawing = datetime.combine(SCHEDULE['draw_from'], time(12, 0))
        self.assertTrue(service._pairs_matter(dict(SCHEDULE), drawing))
        self.assertFalse(service._pairs_matter(dict(SCHEDULE, no_draw=True), drawing))
        self.assertFalse(service._pairs_matter(dict(SCHEDULE), datetime.combine(SCHEDULE['wish_deadline'], time(9, 0))))


class WishEditTests(StoreTestCase):
    """«Нужно сделать такую возможность, чтобы я и Руслан могли поменять пожелание
    человека». Отдел 5: участники 1, 3, 4, 5 и глава 40; владелец портала и Руслан
    (LEAD_USER_IDS) — супер-админы вне отделов, 50 — другой супер-админ. С 08.12.2026
    пожелания своей группы правит и её руководитель (сначала только Ару — «открой
    доступ для Ару», затем все руководители)."""

    def setUp(self):
        super().setUp()
        self.owner, self.ruslan = access.LEAD_USER_IDS
        self.store.add(self.owner, department_id=None, role='super_admin', name='Владелец Портала')
        self.store.add(self.ruslan, department_id=None, role='super_admin', name='Второй Разработчик')
        self.store.add(5)
        self.store.add(50, department_id=None, role='super_admin')
        self.store.add(40, role='sv')
        self.store.departments[5]['head'] = 40

    def edit(self, user_id, wish, who=None, department_id=5):
        return service.edit_wish(None, self.me(self.owner if who is None else who), season=SEASON,
                                 department_id=department_id, user_id=user_id, wish=wish)

    def people(self, who):
        return service.department_people(None, self.me(who), season=SEASON, department_id=5, today=DRAW_DAY)

    def refused(self, code, status, *args, **kwargs):
        before = self.store.snapshot()
        with self.assertRaises(service.SantaError) as error:
            self.edit(*args, **kwargs)
        self.assertEqual((error.exception.code, error.exception.status), (code, status))
        self.assertEqual(self.store.snapshot(), before)

    def test_owner_and_ruslan_change_it_and_the_santa_sees_the_new_one(self):
        self.join_all(1, 3, 4)
        for uid in (1, 3, 4):
            self.assertEqual(self.draw(uid, seed=uid), {'drawn': True})
        santa = next(g for _s, _d, g, r in self.store.pairs if r == 3)
        self.assertEqual(self.screen(santa, today=DRAW_DAY)['pair']['receiver']['wish'], 'Книга')
        self.edit(3, '  Тёплый плед \r\n')                        # чистится, как у самого участника
        self.assertEqual(self.store.wishes[(SEASON, 3)], 'Тёплый плед')
        self.assertEqual(self.screen(santa, today=DRAW_DAY)['pair']['receiver']['wish'], 'Тёплый плед')
        mine = self.screen(3, today=DRAW_DAY)
        self.assertEqual((mine['joined'], mine['wish']['text']), (True, 'Тёплый плед'))
        self.edit(3, 'Настольную игру', who=self.ruslan)
        self.assertEqual(self.store.wishes[(SEASON, 3)], 'Настольную игру')
        self.assertEqual(self.store.wish_edits, {(SEASON, 3): self.ruslan})

    def test_others_are_refused(self):
        self.join_all(1, 3)
        for who in (50, 1):                                       # другой супер-админ, участник
            self.refused('SANTA_WISH_EDIT_FORBIDDEN', 403, 3, 'Плед', who=who)

    def test_refusals_write_nothing(self):
        self.join_all(1, 3)
        self.store.add(8, status='fired')
        self.store.add(9, department_id=6)
        self.join_all(8, 9)
        self.refused('SANTA_WISH_NOT_FOUND', 404, 4, 'Плед')     # не вступал: за него не пишем
        for uid in (8, 9, 404):                                   # уволен, из другого отдела, нет учётки
            self.refused('SANTA_WISH_NOT_MEMBER', 404, uid, 'Плед')
        self.refused('SANTA_DEPARTMENT_NOT_FOUND', 404, 3, 'Плед', department_id=777)
        for bad, code in (('   ', 'SANTA_WISH_EMPTY'), ('я' * (rules.WISH_MAX_LENGTH + 1), 'SANTA_WISH_TOO_LONG'),
                          (['Плед'], 'SANTA_WISH_EMPTY'), (None, 'SANTA_WISH_EMPTY')):
            self.refused(code, 400, 3, bad)

    def test_same_text_is_not_an_edit(self):
        self.join_all(3)
        self.edit(3, ' Книга \n')
        self.assertEqual(self.store.wish_edits, {})
        self.assertIsNone({p['id']: p for p in self.people(self.owner)['people']}[3]['wish_edited'])

    def test_people_view_flag_and_edited_mark(self):
        self.join_all(1, 3)
        for who in (self.owner, self.ruslan, 40):
            self.assertIs(self.people(who)['wish_edit'], True)
        self.assertNotIn('wish_edit', self.people(50))
        self.edit(3, 'Плед')
        for who in (self.owner, 50, 40):                         # «изменено» — всем, кто видит пожелания
            rows = {p['id']: p for p in self.people(who)['people']}
            self.assertEqual((rows[3]['wish'], rows[3]['wish_edited']['by_name']), ('Плед', 'Владелец Портала'))
            self.assertIsNone(rows[1]['wish_edited'])

    def test_head_changes_wishes_in_own_group_only(self):
        """08.12.2026 «доступы будут у руководителей»: руководитель правит пожелания в
        учёте своей группы — в любом отделе, не только в СЗоВ; рядовым участником (не
        главой) — нигде, в чужом отделе — нет."""
        self.join_all(3, 4)
        self.edit(3, 'Тёплый плед', who=40)
        self.assertEqual(self.store.wishes[(SEASON, 3)], 'Тёплый плед')
        self.assertEqual(self.store.wish_edits, {(SEASON, 3): 40})
        self.assertEqual(self.store.actions()[-1][:3], ('wish_edit', 40, 3))
        self.store.add(9, department_id=6)
        self.store.add(41, department_id=6, role='sv')
        self.store.departments[6]['head'] = 41
        self.store.enabled.add((SEASON, 6))
        self.join_all(9)
        self.refused('SANTA_WISH_EDIT_FORBIDDEN', 403, 9, 'Плед', who=40, department_id=6)
        self.refused('SANTA_WISH_EDIT_FORBIDDEN', 403, 4, 'Плед', who=41)
        self.refused('SANTA_WISH_EDIT_FORBIDDEN', 403, 4, 'Плед', who=9)      # рядовой участник
        self.edit(9, 'Набор чая', who=41, department_id=6)
        self.assertEqual(self.store.wishes[(SEASON, 9)], 'Набор чая')


# ─────────────────────────────────────────────────────────────────────────────
# Пары, заданные главой СЗоВ (владелец 04.12.2026)
# ─────────────────────────────────────────────────────────────────────────────

def _inputs(members, pairs=()):
    return service.draw_inputs(members, list(pairs))


def _random_presets(members, rng, tries):
    """Пары, как их набирал бы глава: случайные дарящий → подопечный, а
    set_preset пропускает только те, что сразу сработают."""
    presets = []
    candidates, left, received = _inputs(members)
    ids = sorted(members)
    for _ in range(tries):
        giver, receiver = rng.choice(ids), rng.choice(ids)
        if giver in dict(presets) or receiver in dict(presets).values():
            continue
        trial = presets + [(giver, receiver)]
        if rules.effective_presets(trial, candidates=candidates, givers_left=left, received=received).get(giver) \
                == receiver:
            presets = trial
    return presets


class PresetRulesTests(unittest.TestCase):
    def _play(self, members, order, rng, presets, pairs=None):
        pairs = list(pairs or [])
        for giver in order:
            candidates, left, received = _inputs(members, pairs)
            receiver = rules.draw_for(giver, giver_key=members[giver]['key'], candidates=candidates,
                                      givers_left=left, received=received, presets=presets, rng=rng)
            if receiver is None:
                return None
            self.assertNotEqual(receiver, giver)
            self.assertNotEqual(members[receiver]['key'], members[giver]['key'])
            self.assertNotIn(receiver, [r for _g, r in pairs])
            pairs.append((giver, receiver))
        return pairs

    def test_window_after_dates_and_sum_until_draw_day(self):
        """«После установки сроков и сумму, до дня жеребьёвки»."""
        self.assertEqual(rules.presets_window(None, TODAY), rules.PRESETS_NOT_YET)
        self.assertEqual(rules.presets_window(dict(SCHEDULE), TODAY), rules.PRESETS_NOT_YET)    # без суммы
        with_limit = dict(SCHEDULE, gift_limit=10000)
        self.assertEqual(rules.presets_window(with_limit, TODAY), rules.PRESETS_OPEN)
        self.assertEqual(rules.presets_window(with_limit, date(2026, 12, 12)), rules.PRESETS_OPEN)   # приём закрыт
        self.assertEqual(rules.presets_window(with_limit, date(2026, 12, 14)), rules.PRESETS_OPEN)
        # С начала жеребьёвки окно не закрывается (08.12.2026: «даже после жеребьёвки можно
        # было поменять людей»): не вытянувшим задают заранее, вытянувшим меняют.
        self.assertEqual(rules.presets_window(with_limit, DRAW_DAY), rules.PRESETS_DRAW)
        self.assertEqual(rules.presets_window(with_limit, GIFT_DAY), rules.PRESETS_DRAW)

    def test_completion_gap(self):
        from collections import Counter
        self.assertIsNone(rules.completion_gap(Counter(), Counter()))
        self.assertIsNone(rules.completion_gap(Counter(['a', 'b']), Counter(['a', 'b'])))
        self.assertEqual(rules.completion_gap(Counter(['a']), Counter(['a'])), 'a')        # только своё имя
        self.assertEqual(rules.completion_gap(Counter(['a', 'b']), Counter(['c'])), '')     # имён меньше
        self.assertIsNone(rules.completion_gap(Counter(['a', 'a', 'b']), Counter(['a', 'b', 'c'])))
        self.assertEqual(rules.completion_gap(Counter(['a', 'a']), Counter(['a', 'b'])), 'a')  # вторая учётка

    def test_presets_that_leave_room_all_work(self):
        members = _members(4)
        candidates, left, received = _inputs(members)
        fixed = rules.effective_presets([(1, 2), (2, 1)], candidates=candidates, givers_left=left, received=received)
        self.assertEqual(fixed, {1: 2, 2: 1})                       # 3 и 4 дарят друг другу

    def test_dead_end_preset_yields_to_the_earlier_one(self):
        """Вступили трое, заданы 1 → 2 и 2 → 1: третьему осталось бы своё имя."""
        members = _members(3)
        candidates, left, received = _inputs(members)
        self.assertEqual(rules.effective_presets([(1, 2), (2, 1)], candidates=candidates, givers_left=left,
                                                 received=received), {1: 2})
        self.assertEqual(rules.effective_presets([(2, 1), (1, 2)], candidates=candidates, givers_left=left,
                                                 received=received), {2: 1})
        self.assertEqual(rules.preset_gap({1: 2, 2: 1}, candidates=candidates, givers_left=left,
                                          received=received), 'k3')

    def test_impossible_presets_are_ignored(self):
        members = _members(8, dup=[(1, 4)])                        # 4 — вторая учётка 1
        members[5]['joined'] = False
        pairs = [(3, 2)]                                           # 3 уже вытянул 2
        candidates, left, received = _inputs(members, pairs)
        presets = [(1, 1), (1, 4), (1, 5), (3, 1), (9, 1), (1, 2), (2, 3), (6, 3), (7, 8)]
        fixed = rules.effective_presets(presets, candidates=candidates, givers_left=left, received=received)
        # сам себе, вторая учётка, не вступил, уже тянул, нет в отделе, имя уже вытянуто, имя уже задано — мимо
        self.assertEqual(fixed, {2: 3, 7: 8})

    def test_preset_giver_always_gets_the_preset(self):
        members = _members(6)
        for seed in range(200):
            rng = random.Random(seed)
            candidates, left, received = _inputs(members)
            self.assertEqual(rules.draw_for(3, giver_key='k3', candidates=candidates, givers_left=left,
                                            received=received, presets=[(3, 5), (5, 3)], rng=rng), 5)

    def test_random_givers_never_take_names_given_to_others(self):
        members = _members(6)
        for seed in range(300):
            rng = random.Random(seed)
            candidates, left, received = _inputs(members)
            receiver = rules.draw_for(1, giver_key='k1', candidates=candidates, givers_left=left,
                                      received=received, presets=[(3, 5), (5, 3), (6, 2)], rng=rng)
            self.assertIn(receiver, (4, 6))

    def test_chain_closes_with_presets_for_any_arrival_order(self):
        """Тысячи отделов: глава задаёт случайные пары (часть — все), люди
        приходят в случайном порядке — цепочка замыкается, каждая заданная пара
        выпадает, остальные тянут мимо заданных имён."""
        for n in range(2, 11):
            for seed in range(250):
                rng = random.Random(seed * 131 + n)
                members = _members(n, dup=[(1, 2)] if n >= 5 and seed % 3 == 0 else ())
                presets = _random_presets(members, rng, tries=rng.randint(0, 2 * n))
                order = list(members)
                rng.shuffle(order)
                pairs = self._play(members, order, rng, presets)
                self.assertIsNotNone(pairs, 'тупик: n=%d seed=%d presets=%s' % (n, seed, presets))
                self.assertEqual(sorted(r for _g, r in pairs), sorted(members))
                drawn = dict(pairs)
                for giver, receiver in presets:
                    self.assertEqual(drawn[giver], receiver, 'n=%d seed=%d' % (n, seed))

    def test_late_joiner_after_presets_still_closes_the_chain(self):
        """Глава задал 1 ↔ 2, пока вступили двое; потом вступил третий — поздняя
        пара уступает, цепочка замыкается при любом порядке."""
        for seed in range(200):
            rng = random.Random(seed)
            members = _members(3)
            presets = [(1, 2), (2, 1)]
            order = [1, 2, 3]
            rng.shuffle(order)
            pairs = self._play(members, order, rng, presets)
            self.assertIsNotNone(pairs, seed)
            self.assertIn((1, 2), pairs)
            self.assertEqual(sorted(r for _g, r in pairs), [1, 2, 3])

    def test_redraw_after_departed_receiver_with_presets(self):
        """Подопечный ушёл — дарящий тянет другое имя мимо заданных другим."""
        for seed in range(200):
            rng = random.Random(seed)
            members = _members(5)
            presets = [(2, 3), (3, 2)]
            pairs = [(1, 9)]                                       # 9 ушёл
            pairs = self._play(members, [4, 5, 2], rng, presets, pairs)
            self.assertIsNotNone(pairs, seed)
            pairs = [p for p in pairs if p[0] != 1]
            pairs = self._play(members, [3, 1], rng, presets, pairs)
            self.assertIsNotNone(pairs, 'тупик replace: seed=%d' % seed)
            self.assertIn((2, 3), pairs)
            self.assertIn((3, 2), pairs)


class PresetAccessTests(unittest.TestCase):
    """Отделы 5 и 6 в игре (enabled_department_ids). Сначала пары задавал только глава
    СЗоВ (04.12.2026), с 08.12.2026 — руководитель любой группы («все что есть у сзов
    сделать и у других, доступы будут у руководителей и у нас с русланом»)."""

    def _ctx(self, in_game=(5, 6), **kwargs):
        context = ctx(**kwargs)
        context['enabled_department_ids'] = list(in_game)
        return context

    def test_heads_preset_in_their_groups(self):
        head = dict(role='sv', headed=(5, 6), headed_enabled=(5, 6))
        self.assertTrue(access.can_preset(self._ctx(**head), 5))
        self.assertTrue(access.can_preset(self._ctx(**dict(head, role='operator')), 5))  # глава по «Отделам», не по роли
        self.assertTrue(access.can_preset(self._ctx(**head), 6))                      # любой отдел, не только СЗоВ
        self.assertFalse(access.can_preset(self._ctx(**head), None))
        self.assertFalse(access.can_preset(self._ctx(in_game=(6,), **head), 5))       # отдел не в игре
        other = self._ctx(role='sv', headed=(6,), headed_enabled=(6,))
        self.assertTrue(access.can_preset(other, 6))
        self.assertFalse(access.can_preset(other, 5))                                 # чужая группа — нет
        self.assertFalse(access.can_preset(self._ctx(role='super_admin'), 5))         # другой супер-админ — нет
        self.assertFalse(access.can_preset(self._ctx(), 5))                           # участник
        self.assertFalse(access.can_preset(None, 5))

    def test_portal_owner_and_ruslan_in_every_department(self):
        """«Добавь и мне такую возможность» — владельцу портала (448); 08.12.2026 «так же
        Руслану открой… как и у меня» — Руслану (2); с 08.12.2026 — во всех отделах игры."""
        for uid in access.LEAD_USER_IDS:
            self.assertTrue(access.can_preset(self._ctx(user_id=uid, role='super_admin', department_id=None), 5))
            self.assertTrue(access.can_preset(self._ctx(user_id=uid, role='super_admin'), 6))
            self.assertFalse(access.can_preset(self._ctx(in_game=(), user_id=uid, role='super_admin'), 5))
            # Без учёта отдела (не супер-админ и не глава) задавать негде — учёт ему закрыт.
            self.assertFalse(access.can_preset(self._ctx(user_id=uid, role='operator', department_id=6), 5))


class PresetServiceTests(StoreTestCase):
    """Отдел 5 — СЗоВ, его глава 40 играет в нём; глава 41 — отдела 6 (ОП);
    50 — супер-админ. Сроки с суммой у обоих отделов: письма до 10.12, жеребьёвка
    с 15.12. С 08.12.2026 пары задают в любом отделе игры."""

    def setUp(self):
        super().setUp()
        self.store.departments[5]['code'] = 'szov'
        self.store.departments[6]['code'] = 'op'
        self.store.add(40, role='sv')
        self.store.departments[5]['head'] = 40
        self.store.add(41, department_id=6, role='sv')
        self.store.departments[6]['head'] = 41
        self.store.enabled.add((SEASON, 6))
        self.store.add(50, department_id=None, role='super_admin')
        self.store.schedules[(SEASON, 5)]['gift_limit'] = 10000
        self.store.schedule(department_id=6)
        self.store.schedules[(SEASON, 6)]['gift_limit'] = 10000

    def preset(self, giver, receiver, who=40, today=TODAY, department_id=5):
        return service.set_preset(None, self.me(who), season=SEASON, today=today, department_id=department_id,
                                  giver_id=giver, receiver_id=receiver)

    def people(self, who=40, today=TODAY):
        return service.department_people(None, self.me(who), season=SEASON, department_id=5, today=today)

    def refused(self, code, *args, status=409, **kwargs):
        before = self.store.snapshot()
        with self.assertRaises(service.SantaError) as error:
            self.preset(*args, **kwargs)
        self.assertEqual((error.exception.code, error.exception.status), (code, status))
        self.assertEqual(self.store.snapshot(), before)
        return error.exception.message

    def test_rights_heads_in_their_groups_and_portal_owner(self):
        self.join_all(1, 2, 3)
        for who in (50, 41, 1):                                    # супер-админ, глава ОП (чужая группа), участник
            self.refused('SANTA_PRESET_FORBIDDEN', 1, 2, who=who, status=403)
        self.preset(1, 2)
        self.assertEqual(self.store.load_presets(None, SEASON, 5), [(1, 2)])
        # Владелец портала — во всех отделах: видит пару главы и задаёт свою.
        owner = access.LEAD_USER_IDS[0]
        self.store.add(owner, department_id=None, role='super_admin')
        rows = {p['id']: p for p in self.people(who=owner)['people']}
        self.assertEqual(rows[1]['preset']['id'], 2)
        self.preset(2, 3, who=owner)
        self.assertEqual(self.store.load_presets(None, SEASON, 5), [(1, 2), (2, 3)])
        # Другой супер-админ видит учёт с парами, но не заданные пары.
        view = self.people(who=50)
        self.assertNotIn('presets', view)
        self.assertTrue(all('preset' not in p for p in view['people']))

    def test_head_of_another_department_presets_in_his_group(self):
        """08.12.2026: «все что есть у сзов сделать и у других» — глава ОП задаёт пары
        своей группы так же, как глава СЗоВ; в чужой группе — нет."""
        for uid in (7, 8, 9):
            self.store.add(uid, department_id=6)
        self.join_all(7, 8, 9, 1, 2)
        self.preset(7, 8, who=41, department_id=6)
        self.preset(8, 9, who=41, department_id=6)
        self.assertEqual(self.store.load_presets(None, SEASON, 6), [(7, 8), (8, 9)])
        rows = {p['id']: p for p in service.department_people(None, self.me(41), season=SEASON, department_id=6,
                                                               today=TODAY)['people']}
        self.assertEqual((rows[7]['preset']['id'], rows[9]['preset_santa']['id']), (8, 8))
        self.assertEqual(self.store.actions('preset_set')[0][:4], ('preset_set', 41, 7, 8))
        self.refused('SANTA_PRESET_FORBIDDEN', 1, 2, who=41, status=403)          # СЗоВ — чужая группа
        self.refused('SANTA_PRESET_FORBIDDEN', 7, 9, who=40, status=403, department_id=6)
        self.preset(9, 7, who=41, today=DRAW_DAY, department_id=6)          # жеребьёвка идёт: 9 ещё не тянул
        self.assertEqual(self.store.load_presets(None, SEASON, 6), [(7, 8), (8, 9), (9, 7)])

    def test_ruslan_sets_and_changes_presets_like_the_owner(self):
        """08.12.2026: «так же Руслану открой возможность менять и ставить людей именно
        Сант как и у меня». Руслан (2) здесь — супер-админ вне отделов, а не участник."""
        ruslan = access.LEAD_USER_IDS[1]
        self.store.add(ruslan, department_id=None, role='super_admin', name='Второй Разработчик')
        self.join_all(1, 3, 4)
        self.preset(1, 3, who=ruslan)                               # ставит
        self.preset(1, 4, who=ruslan)                               # меняет
        self.assertEqual(self.store.load_presets(None, SEASON, 5), [(1, 4)])
        rows = {p['id']: p for p in self.people(who=ruslan)['people']}
        self.assertEqual(rows[1]['preset']['id'], 4)
        self.assertEqual({p['id']: p for p in self.people()['people']}[1]['preset']['id'], 4)   # видит и глава
        # Другой отдел в игре — тоже (08.12.2026).
        self.store.add(9, department_id=6)
        self.store.add(10, department_id=6)
        self.join_all(9, 10)
        self.preset(9, 10, who=ruslan, department_id=6)
        self.assertEqual(self.store.load_presets(None, SEASON, 6), [(9, 10)])
        self.assertEqual(service.department_people(None, self.me(ruslan), season=SEASON, department_id=6,
                                                   today=TODAY)['presets']['count'], 1)
        # С начала жеребьёвки — только тем, кто ещё не тянул; вытянувшему меняют подопечного.
        self.preset(3, 1, who=ruslan, today=DRAW_DAY)
        self.assertEqual(self.draw(1, seed=1), {'drawn': True})
        self.refused('SANTA_PRESET_DRAWN', 1, 3, who=ruslan, today=DRAW_DAY)

    def test_department_out_of_the_game_has_no_presets(self):
        """Отдел, который в игру не включён, — без пар: ни блока в учёте, ни записи."""
        owner = access.LEAD_USER_IDS[0]
        self.store.add(owner, department_id=None, role='super_admin')
        self.store.enabled.discard((SEASON, 6))
        self.store.add(9, department_id=6)
        self.store.add(10, department_id=6)
        self.join_all(9, 10)
        self.assertNotIn('presets', service.department_people(None, self.me(owner), season=SEASON, department_id=6,
                                                              today=TODAY))
        self.refused('SANTA_PRESET_FORBIDDEN', 9, 10, who=owner, status=403, department_id=6)

    def test_window_after_dates_and_sum_until_draw_day(self):
        self.join_all(1, 2, 3)
        self.store.schedules[(SEASON, 5)]['gift_limit'] = None
        self.assertIn('сроки и сумму', self.refused('SANTA_PRESET_NOT_YET', 1, 2))
        self.store.schedules.clear()
        self.refused('SANTA_PRESET_NOT_YET', 1, 2)
        self.store.schedule()
        self.store.schedules[(SEASON, 5)]['gift_limit'] = 10000
        self.preset(1, 2)                                          # приём писем идёт
        self.preset(2, 3, today=date(2026, 12, 12))                # приём закрыт, жеребьёвки ещё нет
        self.preset(3, 1, today=date(2026, 12, 14))                # накануне жеребьёвки
        # Жеребьёвка идёт (08.12.2026: «даже после жеребьёвки можно было поменять людей»):
        # не вытянувшему пару задают и снимают, вытянувшему — меняют подопечного (change_pair).
        self.preset(3, None, today=DRAW_DAY)
        self.preset(2, None, today=DRAW_DAY)
        self.assertEqual(self.draw(1, seed=1), {'drawn': True})
        self.assertIn('поменяйте ему подопечного', self.refused('SANTA_PRESET_DRAWN', 1, 3, today=GIFT_DAY))

    def test_only_joined_and_not_self_or_second_account(self):
        self.join_all(1, 2)
        self.refused('SANTA_PRESET_NOT_JOINED', 3, 1)              # дарящий не вступил
        self.refused('SANTA_PRESET_NOT_JOINED', 1, 3)              # подопечный не вступил
        self.refused('SANTA_PRESET_NOT_JOINED', 1, 41)             # чужой отдел
        self.refused('SANTA_PRESET_SELF', 1, 1, status=400)
        self.store.add(7, name='Сотрудник 1')                      # вторая учётка того же человека
        self.store.join(7)
        self.refused('SANTA_PRESET_SAME_PERSON', 1, 7, status=400)

    def test_name_is_given_once_and_dead_end_is_explained(self):
        self.join_all(1, 2, 3)
        self.preset(1, 2)
        message = self.refused('SANTA_PRESET_TAKEN', 3, 2)
        self.assertIn('«Сотрудник 1»', message)
        # 2 → 1 при троих: Сотруднику 3 осталось бы только своё имя.
        message = self.refused('SANTA_PRESET_DEAD_END', 2, 1)
        self.assertIn('Сотрудник 3 останется без пары', message)
        self.assertIn('«Случайно»', message)
        self.store.join(4)
        self.preset(2, 1)                                          # с четвёртым — складывается
        self.assertEqual(self.store.load_presets(None, SEASON, 5), [(1, 2), (2, 1)])

    def test_change_and_back_to_random(self):
        self.join_all(1, 2, 3, 4)
        self.preset(1, 2)
        self.preset(3, 4)
        self.preset(1, 3)                                          # поменял — 2 свободен, пара стала поздней
        self.assertEqual(self.store.load_presets(None, SEASON, 5), [(3, 4), (1, 3)])
        self.preset(2, 1)
        self.preset(1, None)                                       # «Случайно»
        self.assertEqual(self.store.load_presets(None, SEASON, 5), [(3, 4), (2, 1)])
        self.preset(4, None)                                       # «Случайно» без пары — ничего
        self.assertEqual(self.store.locks, [5] * 6)                # под замком отдела, как жеребьёвка

    def test_draw_gives_preset_names_and_random_for_the_rest(self):
        members = [1, 2, 3, 4, 40]
        self.join_all(*members)
        self.preset(1, 2)
        self.preset(2, 1)
        self.preset(40, 3)
        for seed in range(60):
            self.store.pairs = []
            order = list(members)
            random.Random(seed).shuffle(order)
            for uid in order:
                self.assertTrue(self.draw(uid, seed=seed * 10 + uid)['drawn'])
            drawn = {g: r for _s, _d, g, r in self.store.pairs}
            self.assertEqual((drawn[1], drawn[2], drawn[40]), (2, 1, 3), seed)
            self.assertEqual(sorted(drawn.values()), sorted(members))
            self.assertEqual({drawn[3], drawn[4]}, {4, 40})        # «пустые поля» — мимо заданных имён

    def test_participant_sees_an_ordinary_draw(self):
        """Для дарящего заданная пара — обычная жеребьёвка: ни в экране до, ни
        в ответе после нет следа, что имя выбрал глава."""
        self.join_all(1, 2, 3, 4)
        self.preset(1, 2)
        before = self.screen(1, today=DRAW_DAY)
        self.assertEqual(before['draw'], {'available': True, 'reason': None})
        self.assertEqual(before, self.screen(3, today=DRAW_DAY) | {'me': before['me'], 'wish': before['wish']})
        self.draw(1)
        self.draw(3, seed=1)
        mine, other = self.screen(1, today=DRAW_DAY), self.screen(3, today=DRAW_DAY)
        self.assertEqual(mine['pair']['receiver']['id'], 2)
        self.assertEqual(set(mine), set(other))
        self.assertEqual(set(mine['pair']), set(other['pair']))
        self.assertEqual(set(mine['pair']['receiver']), set(other['pair']['receiver']))
        for screen in (before, mine):
            self.assertNotIn('preset', json.dumps(screen, ensure_ascii=False, default=str))

    def test_people_view_only_for_szov_head(self):
        self.join_all(1, 2, 3, 40)
        self.preset(1, 2)
        data = self.people()
        self.assertEqual(data['presets'], {'mode': 'open', 'count': 1})
        rows = {p['id']: p for p in data['people']}
        self.assertEqual(rows[1]['preset'], {'id': 2, 'name': 'Сотрудник 2', 'state': 'works', 'note': None})
        self.assertEqual(rows[2]['preset_santa'], {'id': 1, 'name': 'Сотрудник 1'})
        self.assertIsNone(rows[3]['preset'])
        self.assertIsNone(rows[1]['preset_santa'])
        self.assertEqual(self.people(today=DRAW_DAY)['presets']['mode'], 'draw')
        # Супер-админ пары видит, а заданные — нет.
        full = self.people(who=50)
        self.assertTrue(full['details'])
        self.assertNotIn('presets', full)
        self.assertNotIn('preset', json.dumps(full, ensure_ascii=False))

    def test_people_view_explains_what_will_not_happen(self):
        self.join_all(1, 2, 3)
        self.preset(1, 2)
        self.preset(2, 3)
        self.preset(3, 1)                                          # все трое — по кругу
        rows = {p['id']: p for p in self.people()['people']}
        self.assertEqual({uid: rows[uid]['preset']['state'] for uid in (1, 2, 3)},
                         {1: 'works', 2: 'works', 3: 'works'})
        self.store.join(4)                                         # вступил после: ему осталось бы своё имя
        rows = {p['id']: p for p in self.people()['people']}
        self.assertEqual((rows[1]['preset']['state'], rows[2]['preset']['state']), ('works', 'works'))
        self.assertEqual(rows[3]['preset']['state'], 'off')        # уступает поздняя пара
        self.assertIn('Сотрудник 4 останется без пары', rows[3]['preset']['note'])
        self.assertIn('выпадет случайно', rows[3]['preset']['note'])
        self.assertIsNone(rows[1]['preset_santa'])
        self.store.users[2]['status'] = 'fired'                    # подопечный ушёл
        rows = {p['id']: p for p in self.people()['people']}
        self.assertEqual(rows[1]['preset'], {'id': 2, 'name': 'Сотрудник 2', 'state': 'off',
                                             'note': 'Коллега больше не в игре — имя выпадет случайно'})
        self.store.users[2]['status'] = 'working'
        self.draw(1)
        rows = {p['id']: p for p in self.people(today=DRAW_DAY)['people']}
        self.assertEqual(rows[1]['preset']['state'], 'done')
        self.assertEqual(rows[2]['preset_santa'], {'id': 1, 'name': 'Сотрудник 1'})

    def test_availability_skips_names_given_to_others(self):
        self.join_all(1, 2, 3)
        self.preset(1, 2)
        self.assertEqual(self.screen(3, today=DRAW_DAY)['draw'], {'available': True, 'reason': None})
        for seed in range(20):
            self.store.pairs = []
            self.draw(3, seed=seed)
            self.assertEqual(self.store.own_pair(None, SEASON, 3)['receiver_id'], 1)


# ─────────────────────────────────────────────────────────────────────────────
# Поменять подопечного после жеребьёвки (владелец 08.12.2026: «даже после
# жеребьёвки можно было поменять людей»)
# ─────────────────────────────────────────────────────────────────────────────

class PairChangeTests(StoreTestCase):
    """Отдел 5: участники 1–4, руководитель 40; 448 — владелец портала, 50 — другой
    супер-админ, 41 — руководитель отдела 6. Сроки с суммой, жеребьёвка с 15.12."""

    def setUp(self):
        super().setUp()
        self.store.add(40, role='sv', name='Руководитель Группы')
        self.store.departments[5]['head'] = 40
        self.store.add(448, department_id=None, role='super_admin', name='Владелец Портала')
        self.store.add(50, department_id=None, role='super_admin')
        self.store.add(41, department_id=6, role='sv')
        self.store.departments[6]['head'] = 41
        self.store.enabled.add((SEASON, 6))
        self.store.schedules[(SEASON, 5)]['gift_limit'] = 10000
        self.join_all(1, 2, 3, 4)

    def set_pairs(self, *pairs):
        self.store.pairs = [[SEASON, 5, giver, receiver] for giver, receiver in pairs]

    def pairs(self):
        return dict(self.store.load_pairs(None, SEASON, 5))

    def change(self, giver, receiver, who=40, today=DRAW_DAY, department_id=5):
        return service.change_pair(None, self.me(who), season=SEASON, today=today, department_id=department_id,
                                   giver_id=giver, receiver_id=receiver)

    def refused(self, code, *args, status=409, **kwargs):
        before = self.store.snapshot()
        with self.assertRaises(service.SantaError) as error:
            self.change(*args, **kwargs)
        self.assertEqual((error.exception.code, error.exception.status), (code, status))
        self.assertEqual(self.store.snapshot(), before)
        return error.exception.message

    def test_taken_name_swaps_the_two_santas(self):
        """Имя у другого Санты — меняются подопечными: у каждого по-прежнему один
        подопечный, у каждого подопечного — один Санта."""
        self.set_pairs((1, 2), (2, 3), (3, 4), (4, 1))
        self.assertEqual(self.change(1, 4), {1: (2, 4), 3: (4, 2)})
        self.assertEqual(self.pairs(), {1: 4, 2: 3, 3: 2, 4: 1})
        self.assertEqual(sorted(self.pairs().values()), [1, 2, 3, 4])
        self.assertEqual(self.store.actions('pair_change'),
                         [('pair_change', 40, 1, 4, {'before_id': 2, 'swap_id': 3}),
                          ('pair_change', 40, 3, 2, {'before_id': 4, 'swap_id': 1})])
        # Участники видят новых подопечных — каждый своего.
        self.assertEqual(self.screen(1, today=DRAW_DAY)['pair']['receiver']['id'], 4)
        self.assertEqual(self.screen(3, today=DRAW_DAY)['pair']['receiver']['id'], 2)

    def test_free_name_frees_the_old_one(self):
        """Имя ещё не вытянули — дарящий получает его, прежний подопечный снова выпадет."""
        self.set_pairs((1, 2))
        self.assertEqual(self.change(1, 3), {1: (2, 3)})
        self.assertEqual(self.pairs(), {1: 3})
        self.assertEqual(self.store.actions('pair_change'), [('pair_change', 40, 1, 3, {'before_id': 2})])
        for uid, seed in ((2, 1), (3, 2), (4, 3)):                  # жеребьёвка складывается до конца
            self.assertEqual(self.draw(uid, seed=seed), {'drawn': True})
        self.assertEqual(sorted(self.pairs().values()), [1, 2, 3, 4])

    def test_swap_that_makes_someone_his_own_santa_is_refused(self):
        """1 дарит 2, а 2 — 3: 1 → 3 сделало бы 2 Сантой самому себе."""
        self.set_pairs((1, 2), (2, 3), (3, 4), (4, 1))
        self.assertIn('сам(а) себе', self.refused('SANTA_PAIR_SELF_SWAP', 1, 3))
        self.store.add(7, name='Сотрудник 2')                        # вторая учётка того же человека
        self.store.join(7)
        self.set_pairs((1, 2), (7, 3), (3, 4), (4, 7), (2, 1))
        self.refused('SANTA_PAIR_SELF_SWAP', 1, 3)                   # 7 стал бы дарить 2 — себе же

    def test_free_name_that_leaves_someone_without_pair_is_refused(self):
        """1 → 2, 3 → 1, 4 → 3; 2 ещё тянет и может вытянуть только 4. Отдать 1 четвёртого —
        у 2 осталось бы только своё имя."""
        self.set_pairs((1, 2), (3, 1), (4, 3))
        message = self.refused('SANTA_PAIR_DEAD_END', 1, 4)
        self.assertIn('Сотрудник 2 останется без пары', message)

    def test_name_set_in_advance_for_someone_who_has_not_drawn_is_taken(self):
        self.store.save_preset(None, SEASON, 5, 3, 4, 40)
        self.set_pairs((1, 2))
        self.assertIn('Сотрудник 3', self.refused('SANTA_PAIR_TAKEN', 1, 4))

    def test_rights(self):
        self.set_pairs((1, 2), (2, 3), (3, 4), (4, 1))
        for who in (50, 41, 1):                                     # другой супер-админ, чужой руководитель, участник
            self.refused('SANTA_PAIR_FORBIDDEN', 1, 4, who=who, status=403)
        self.change(1, 4, who=448)                                  # владелец портала
        self.assertEqual(self.pairs()[1], 4)

    def test_wrong_requests_change_nothing(self):
        self.set_pairs((1, 2), (2, 1))
        self.refused('SANTA_PAIR_NOT_YET', 1, 3, today=date(2026, 12, 14))   # жеребьёвка ещё не началась
        self.refused('SANTA_PAIR_NOT_DRAWN', 3, 1)                  # 3 ещё не тянул — ему задают заранее
        self.refused('SANTA_PAIR_SELF', 1, 1, status=400)
        self.store.add(8)
        self.refused('SANTA_PAIR_NOT_JOINED', 1, 8)                 # 8 не вступал
        self.refused('SANTA_PAIR_NOT_JOINED', 1, 404)
        self.store.add(9, name='Сотрудник 1')
        self.store.join(9)
        self.refused('SANTA_PAIR_SAME_PERSON', 1, 9, status=400)    # своя вторая учётка
        self.refused('SANTA_PAIR_FORBIDDEN', 1, 3, department_id=777, status=403, who=448)   # отдел не в игре
        before = self.store.snapshot()
        self.assertEqual(self.change(1, 2), {})                     # тот же подопечный — ничего не пишем
        self.assertEqual(self.store.snapshot(), before)

    def test_gift_marks_on_changed_pairs_are_cleared(self):
        self.set_pairs((1, 2), (2, 3), (3, 4), (4, 1))
        service.mark_gift(None, self.me(40), season=SEASON, department_id=5, user_id=1, brought=True)
        service.mark_gift(None, self.me(40), season=SEASON, department_id=5, user_id=2, brought=True)
        self.change(1, 4)
        self.assertEqual(set(self.store.gift_marks), {(SEASON, 2)})  # у 2 пара та же — отметка осталась
        self.assertEqual(self.store.actions('pair_change')[0][4], {'before_id': 2, 'swap_id': 3, 'gift_cleared': True})

    def test_people_view_and_presets_during_the_draw(self):
        """В учёте с начала жеребьёвки — режим draw; ещё не тянувшему пару задают заранее."""
        self.set_pairs((1, 2))
        view = service.department_people(None, self.me(40), season=SEASON, department_id=5, today=DRAW_DAY)
        self.assertEqual(view['presets']['mode'], 'draw')
        service.set_preset(None, self.me(40), season=SEASON, today=DRAW_DAY, department_id=5, giver_id=3,
                           receiver_id=4)
        self.assertEqual(self.draw(3, seed=5), {'drawn': True})
        self.assertEqual(self.pairs()[3], 4)


# ─────────────────────────────────────────────────────────────────────────────
# Ручки
# ─────────────────────────────────────────────────────────────────────────────

class FakeDb:
    """Контракт Database._get_cursor: коммит по выходу, откат по исключению."""

    def __init__(self, store):
        self.store = store
        self.commits = 0
        self.rollbacks = 0

    @contextmanager
    def _get_cursor(self):
        saved = self.store.snapshot()
        try:
            yield object()
        except Exception:
            self.rollbacks += 1
            self.store.restore(saved)
            raise
        self.commits += 1


SIGN_POINTS = [[[100, 150], [300, 160], [500, 140]]]


@unittest.skipIf(Flask is None, 'нет Flask')
class RouteTests(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        for uid in (1, 2, 3):
            self.store.add(uid)
        self.store.add(50, department_id=None, role='super_admin')
        self.store.add(60, department_id=6, role='sv')
        self.store.add(40, role='sv')
        self.store.departments[5]['head'] = 40
        self.store.enabled.add((SEASON, 5))
        self.store.schedule()
        self.viewer = 1
        self.now = datetime(2026, 12, 2, 12, 0)
        self.db = FakeDb(self.store)
        app = Flask(__name__)
        app.register_blueprint(routes.build_secret_santa_blueprint(
            db=self.db,
            require_api_key=lambda f: f,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (self.viewer, None, None),
            clock=lambda: self.now,
            rng_factory=lambda: random.Random(4),
        ))
        self.client = app.test_client()
        self.patches = [self.store.patched()]
        for p in self.patches:
            p.__enter__()

    def tearDown(self):
        for p in reversed(self.patches):
            p.__exit__(None, None, None)

    def test_preflight(self):
        self.assertEqual(self.client.open('/api/secret_santa/join', method='OPTIONS').status_code, 204)

    def test_closed_for_department_not_in_game(self):
        self.viewer = 60
        response = self.client.get('/api/secret_santa')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()['code'], 'SANTA_SECTION_CLOSED')

    def test_schema_not_ready(self):
        with mock.patch.object(schema, 'schema_is_ready', lambda cursor: False):
            response = self.client.get('/api/secret_santa')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 'SANTA_SCHEMA_NOT_READY')

    def test_full_flow(self):
        screen = self.client.get('/api/secret_santa').get_json()
        self.assertEqual((screen['season'], screen['new_year'], screen['phase']), (SEASON, 2027, 'registration'))
        self.assertEqual(screen['today'], '2026-12-02')

        no_sign = self.client.post('/api/secret_santa/join', json={'wish': 'Книга'})
        self.assertEqual((no_sign.status_code, no_sign.get_json()['code']), (400, 'SANTA_SIGNATURE_REQUIRED'))
        empty = self.client.post('/api/secret_santa/join', json={'wish': '  ', 'signature': SIGN_POINTS})
        self.assertEqual((empty.status_code, empty.get_json()['code']), (400, 'SANTA_WISH_EMPTY'))
        self.assertEqual(self.store.agreements, {})                     # ничего не записано

        joined = self.client.post('/api/secret_santa/join',
                                  json={'wish': ' Тёплый плед \r\n', 'signature': SIGN_POINTS}).get_json()
        self.assertTrue(joined['joined'])
        self.assertEqual(joined['wish']['text'], 'Тёплый плед')
        # Правки пожелания нет вовсе.
        self.assertIn(self.client.put('/api/secret_santa/wish', json={'wish': 'Другое'}).status_code, (404, 405))

        early = self.client.post('/api/secret_santa/draw', json={})
        self.assertEqual((early.status_code, early.get_json()['code']), (409, 'SANTA_DRAW_NOT_YET'))

        self.store.join(2)
        self.now = datetime(2026, 12, 15, 9, 0)
        drawn = self.client.post('/api/secret_santa/draw', json={}).get_json()
        self.assertTrue(drawn['drawn_now'])
        self.assertEqual(drawn['pair']['state'], 'active')
        self.assertEqual(drawn['pair']['receiver']['id'], 2)
        again = self.client.post('/api/secret_santa/draw', json={}).get_json()
        self.assertFalse(again['drawn_now'])

    def test_join_after_deadline_is_refused(self):
        self.now = datetime(2026, 12, 11, 9, 0)
        response = self.client.post('/api/secret_santa/join', json={'wish': 'Книга', 'signature': SIGN_POINTS})
        self.assertEqual((response.status_code, response.get_json()['code']), (409, 'SANTA_REGISTRATION_CLOSED'))
        self.assertEqual(self.store.wishes, {})

    def test_error_rolls_back_cleanup(self):
        """«Никого не осталось» откатывает и уборку пар ушедших — в базе ничего не меняется."""
        self.store.join(1)
        self.store.join(2)
        self.store.join(3)
        self.now = datetime(2026, 12, 15, 9, 0)
        # 2 и 3 дарят друг другу, уволенный 99 тянул 1. Тянет 1: пару 99 уборка
        # снимает, но свободен только сам 1 — вытянуть некого, и уборка
        # откатывается вместе со всем.
        self.store.pairs = [[SEASON, 5, 2, 3], [SEASON, 5, 3, 2], [SEASON, 5, 99, 1]]
        self.store.add(99, department_id=5, status='fired')
        before = copy.deepcopy(self.store.pairs)
        response = self.client.post('/api/secret_santa/draw', json={})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 'SANTA_NO_ONE_LEFT')
        self.assertEqual(self.store.pairs, before)
        self.assertGreaterEqual(self.db.rollbacks, 1)

    def test_settings_rights(self):
        response = self.client.get('/api/secret_santa/settings')
        self.assertEqual((response.status_code, response.get_json()['code']), (403, 'SANTA_SETTINGS_FORBIDDEN'))
        # Глава: свой отдел, сроки — да, тумблер — нет.
        self.viewer = 40
        data = self.client.get('/api/secret_santa/settings').get_json()
        self.assertEqual([d['id'] for d in data['departments']], [5])
        toggle = self.client.put('/api/secret_santa/settings/departments/5', json={'enabled': False})
        self.assertEqual((toggle.status_code, toggle.get_json()['code']), (403, 'SANTA_MANAGE_FORBIDDEN'))
        no_limit = self.client.put('/api/secret_santa/settings/departments/5/schedule',
                                   json={'wish_deadline': '2026-12-12', 'draw_from': '2026-12-20', 'gift_day': '2026-12-28'})
        self.assertEqual((no_limit.status_code, no_limit.get_json()['code']), (400, 'SANTA_LIMIT_REQUIRED'))
        saved = self.client.put('/api/secret_santa/settings/departments/5/schedule',
                                json={'wish_deadline': '2026-12-12', 'draw_from': '2026-12-20', 'gift_day': '2026-12-28',
                                      'gift_limit': '10 000'})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.get_json()['departments'][0]['schedule']['draw_from'], '2026-12-20')
        self.assertEqual(saved.get_json()['departments'][0]['schedule']['gift_limit'], 10000)
        locked = self.client.put('/api/secret_santa/settings/departments/5/schedule',
                                 json={'wish_deadline': '2026-12-12', 'draw_from': '2026-12-20', 'gift_day': '2026-12-28',
                                       'gift_limit': 20000})
        self.assertEqual((locked.status_code, locked.get_json()['code']), (400, 'SANTA_LIMIT_LOCKED'))
        bad = self.client.put('/api/secret_santa/settings/departments/5/schedule', json={'wish_deadline': '2026-12-12'})
        self.assertEqual((bad.status_code, bad.get_json()['code']), (400, 'SANTA_DATES_REQUIRED'))
        people = self.client.get('/api/secret_santa/settings/departments/5/people').get_json()
        self.assertEqual(sorted(p['id'] for p in people['people']), [1, 2, 3, 40])
        self.assertTrue(people['details'])                                         # глава своей группы
        agreement = self.client.get('/api/secret_santa/settings/departments/5/people/1/agreement')
        self.assertEqual((agreement.status_code, agreement.get_json()['code']), (404, 'SANTA_AGREEMENT_NOT_FOUND'))
        self.viewer = 60                                                           # глава отдела не в игре
        foreign = self.client.get('/api/secret_santa/settings/departments/5/people/1/agreement')
        self.assertEqual(foreign.status_code, 403)
        self.viewer = 40
        # Супер-админ: все отделы и тумблер.
        self.viewer = 50
        data = self.client.get('/api/secret_santa/settings').get_json()
        self.assertEqual({d['id'] for d in data['departments']}, {5, 6})
        bad = self.client.put('/api/secret_santa/settings/departments/6', json={'enabled': 'yes'})
        self.assertEqual(bad.status_code, 400)
        missing = self.client.put('/api/secret_santa/settings/departments/777', json={'enabled': True})
        self.assertEqual(missing.status_code, 404)
        on = self.client.put('/api/secret_santa/settings/departments/6', json={'enabled': True}).get_json()
        self.assertTrue(next(d for d in on['departments'] if d['id'] == 6)['enabled'])
        self.assertEqual(self.client.get('/api/secret_santa/settings/departments/777/people').status_code, 404)
        self.assertTrue(self.client.get('/api/secret_santa/settings/departments/5/people').get_json()['details'])
        self.store.join(1)
        signed = self.client.get('/api/secret_santa/settings/departments/5/people/1/agreement')
        self.assertEqual(signed.status_code, 200)
        self.assertIn('signature', signed.get_json())
        self.assertEqual(self.client.get('/api/secret_santa/settings/departments/5/people/2/agreement').status_code, 404)

    def test_super_admin_sets_draw_and_gift_time(self):
        body = {'wish_deadline': '2026-12-12', 'draw_from': '2026-12-20', 'gift_day': '2026-12-28',
                'gift_limit': 10000, 'draw_time': '15:00', 'gift_time': '17:30'}
        self.viewer = 40                                                           # глава — время не берётся
        data = self.client.put('/api/secret_santa/settings/departments/5/schedule', json=body).get_json()
        self.assertEqual(data['departments'][0]['schedule']['draw_time'], None)
        self.viewer = 50
        saved = self.client.put('/api/secret_santa/settings/departments/5/schedule', json=body)
        self.assertEqual(saved.status_code, 200)
        schedule = next(d for d in saved.get_json()['departments'] if d['id'] == 5)['schedule']
        self.assertEqual((schedule['draw_time'], schedule['gift_time']), ('15:00', '17:30'))
        bad = self.client.put('/api/secret_santa/settings/departments/5/schedule', json=dict(body, draw_time='31:00'))
        self.assertEqual((bad.status_code, bad.get_json()['code']), (400, 'SANTA_TIME_INVALID'))
        # Жеребьёвка — с 15:00: в 14:59 тянуть нельзя, в 15:00 — можно.
        self.store.join(1)
        self.store.join(2)
        self.viewer = 1
        self.now = datetime(2026, 12, 20, 14, 59)
        early = self.client.post('/api/secret_santa/draw', json={})
        self.assertEqual((early.status_code, early.get_json()['code']), (409, 'SANTA_DRAW_NOT_YET'))
        self.now = datetime(2026, 12, 20, 15, 0)
        self.assertTrue(self.client.post('/api/secret_santa/draw', json={}).get_json()['drawn_now'])

    def test_manager_without_department_sees_section_but_does_not_play(self):
        self.viewer = 50
        screen = self.client.get('/api/secret_santa').get_json()
        caps = screen['capabilities']
        self.assertEqual((caps['can_open'], caps['plays'], caps['can_manage'], caps['can_settings']),
                         (True, False, True, True))
        response = self.client.post('/api/secret_santa/join', json={'wish': 'Книга', 'signature': SIGN_POINTS})
        self.assertEqual(response.get_json()['code'], 'SANTA_NOT_IN_GAME')

    def test_unexpected_error_is_500_with_section_name(self):
        with mock.patch.object(service, 'screen', side_effect=RuntimeError('boom')):
            response = self.client.get('/api/secret_santa')
        self.assertEqual(response.status_code, 500)
        self.assertIn('Тайный Санта', response.get_json()['error'])


@unittest.skipIf(Flask is None, 'нет Flask')
class PresetRouteTests(unittest.TestCase):
    """Стенд RouteTests (его setUp), отдел 5 — СЗоВ, смотрит его глава 40."""

    def setUp(self):
        RouteTests.setUp(self)
        self.addCleanup(RouteTests.tearDown, self)
        self.store.departments[5]['code'] = 'szov'
        self.store.schedules[(SEASON, 5)]['gift_limit'] = 10000
        for uid in (1, 2, 3):
            self.store.join(uid)
        self.viewer = 40

    def put(self, giver, body):
        return self.client.put('/api/secret_santa/settings/departments/5/presets/%d' % giver, json=body)

    def test_head_sets_and_clears(self):
        data = self.put(1, {'receiver_id': 2}).get_json()
        self.assertEqual(data['presets'], {'mode': 'open', 'count': 1})
        self.assertEqual({p['id']: p for p in data['people']}[1]['preset']['id'], 2)
        cleared = self.put(1, {'receiver_id': None})
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.get_json()['presets']['count'], 0)
        people = self.client.get('/api/secret_santa/settings/departments/5/people').get_json()
        self.assertEqual(people['presets']['mode'], 'open')

    def test_bad_body_and_rights(self):
        for body in ({}, {'receiver_id': '2'}, {'receiver_id': True}, {'receiver_id': 2.5}):
            response = self.put(1, body)
            self.assertEqual((response.status_code, response.get_json()['code']), (400, 'SANTA_PRESET_INVALID'))
        for viewer, code in ((50, 'SANTA_PRESET_FORBIDDEN'), (1, 'SANTA_SETTINGS_FORBIDDEN')):
            self.viewer = viewer
            response = self.put(1, {'receiver_id': 2})
            self.assertEqual((response.status_code, response.get_json()['code']), (403, code))
        self.assertEqual(self.store.presets, [])

    def test_refusal_writes_nothing(self):
        self.assertEqual(self.put(1, {'receiver_id': 2}).status_code, 200)
        before = copy.deepcopy(self.store.presets)
        response = self.put(2, {'receiver_id': 1})                 # третьему осталось бы своё имя
        self.assertEqual((response.status_code, response.get_json()['code']), (409, 'SANTA_PRESET_DEAD_END'))
        self.assertEqual(self.store.presets, before)
        self.now = datetime(2026, 12, 15, 9, 0)                    # жеребьёвка идёт: 3 ещё не тянул
        self.assertEqual(self.put(3, {'receiver_id': None}).status_code, 200)


class PairChangeRouteTests(unittest.TestCase):
    """Стенд RouteTests (его setUp): 1–3 вступили и вытянули имена 15.12; меняет
    руководитель отдела 40."""

    def setUp(self):
        RouteTests.setUp(self)
        self.addCleanup(RouteTests.tearDown, self)
        self.store.schedules[(SEASON, 5)]['gift_limit'] = 10000
        for uid in (1, 2, 3, 40):
            self.store.join(uid)
        self.now = datetime(2026, 12, 15, 12, 0)
        self.store.pairs = [[SEASON, 5, 1, 2], [SEASON, 5, 2, 3], [SEASON, 5, 3, 40], [SEASON, 5, 40, 1]]
        self.viewer = 40

    def put(self, giver, body):
        return self.client.put('/api/secret_santa/settings/departments/5/pairs/%d' % giver, json=body)

    def test_swap_returns_the_people_and_who_changed(self):
        response = self.put(1, {'receiver_id': 40})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data['changed'], [{'giver_id': 1, 'before_id': 2, 'after_id': 40},
                                           {'giver_id': 3, 'before_id': 40, 'after_id': 2}])
        rows = {p['id']: p for p in data['people']}
        self.assertEqual((rows[1]['receiver']['id'], rows[3]['receiver']['id']), (40, 2))
        self.assertEqual(data['presets']['mode'], 'draw')

    def test_three_in_a_circle_cannot_swap(self):
        """Круг 1 → 2 → 3 → 1 обменом двух Сант не переставить: один стал бы Сантой сам себе."""
        self.store.pairs = [[SEASON, 5, 1, 2], [SEASON, 5, 2, 3], [SEASON, 5, 3, 1]]
        response = self.put(1, {'receiver_id': 3})
        self.assertEqual((response.status_code, response.get_json()['code']), (409, 'SANTA_PAIR_SELF_SWAP'))

    def test_bad_body_and_rights(self):
        for body in ({}, {'receiver_id': '3'}, {'receiver_id': True}, {'receiver_id': None}, {'receiver_id': 2.5}):
            response = self.put(1, body)
            self.assertEqual((response.status_code, response.get_json()['code']), (400, 'SANTA_PAIR_INVALID'))
        for viewer, code in ((50, 'SANTA_PAIR_FORBIDDEN'), (1, 'SANTA_SETTINGS_FORBIDDEN')):
            self.viewer = viewer
            response = self.put(1, {'receiver_id': 3})
            self.assertEqual((response.status_code, response.get_json()['code']), (403, code))
        self.assertEqual(self.store.pairs, [[SEASON, 5, 1, 2], [SEASON, 5, 2, 3], [SEASON, 5, 3, 40], [SEASON, 5, 40, 1]])


class LateJoinRouteTests(unittest.TestCase):
    """Стенд RouteTests (его setUp): приём писем закрыт 10.12, сегодня 11.12; первый и
    второй вступили, третий не успел — супер-админ 50 открывает ему вступление."""

    def setUp(self):
        RouteTests.setUp(self)
        self.addCleanup(RouteTests.tearDown, self)
        for uid in (1, 2):
            self.store.join(uid)
        self.now = datetime(2026, 12, 11, 12, 0)
        self.viewer = 50

    def put(self, user_id, body):
        return self.client.put('/api/secret_santa/settings/departments/5/people/%d/late_join' % user_id, json=body)

    def test_super_admin_opens_and_person_joins(self):
        response = self.put(3, {'open': True})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data['late_join'], {'can_open': True})
        self.assertTrue({p['id']: p for p in data['people']}[3]['late_join'])
        self.viewer = 3
        screen = self.client.get('/api/secret_santa').get_json()
        self.assertEqual((screen['can_join'], screen['late_join']), (True, 'open'))
        joined = self.client.post('/api/secret_santa/join', json={'wish': 'Плед', 'signature': SIGN_POINTS})
        self.assertEqual(joined.status_code, 200)
        self.assertTrue(joined.get_json()['joined'])

    def test_bad_body_and_rights(self):
        for body in ({}, {'open': 'yes'}, {'open': 1}, {'open': None}):
            response = self.put(3, body)
            self.assertEqual((response.status_code, response.get_json()['code']), (400, 'SANTA_LATE_INVALID'))
        for viewer in (40, 1):                                      # глава отдела и участник
            self.viewer = viewer
            response = self.put(3, {'open': True})
            self.assertEqual((response.status_code, response.get_json()['code']), (403, 'SANTA_MANAGE_FORBIDDEN'))
        self.assertEqual(self.store.late, {})

    def test_refusal_writes_nothing(self):
        self.now = datetime(2026, 12, 2, 12, 0)                     # приём ещё идёт — вступит сам
        response = self.put(3, {'open': True})
        self.assertEqual((response.status_code, response.get_json()['code']), (409, 'SANTA_LATE_NOT_NEEDED'))
        self.assertEqual(self.store.late, {})


@unittest.skipIf(Flask is None, 'нет Flask')
class WishEditRouteTests(unittest.TestCase):
    """Стенд RouteTests (его setUp): 1 и 3 вступили, пожелание меняет владелец портала
    или глава отдела 40. Учётка 2 здесь — рядовой участник: номер Руслана без учёта
    отдела правки не даёт."""

    def setUp(self):
        RouteTests.setUp(self)
        self.addCleanup(RouteTests.tearDown, self)
        self.owner = access.LEAD_USER_IDS[0]
        self.store.add(self.owner, department_id=None, role='super_admin', name='Владелец Портала')
        for uid in (1, 3):
            self.store.join(uid)
        self.viewer = self.owner

    def put(self, user_id, body):
        return self.client.put('/api/secret_santa/settings/departments/5/people/%d/wish' % user_id, json=body)

    def test_owner_changes_and_gets_the_people_back(self):
        response = self.put(3, {'wish': ' Плед '})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIs(data['wish_edit'], True)
        row = {p['id']: p for p in data['people']}[3]
        self.assertEqual((row['wish'], row['wish_edited']['by_name']), ('Плед', 'Владелец Портала'))
        self.viewer = 3
        self.assertEqual(self.client.get('/api/secret_santa').get_json()['wish']['text'], 'Плед')

    def test_bad_body_and_rights(self):
        for body in ({}, {'wish': '  '}, {'wish': 5}, {'wish': ['Плед']}):
            response = self.put(3, body)
            self.assertEqual((response.status_code, response.get_json()['code']), (400, 'SANTA_WISH_EMPTY'))
        for viewer, code in ((50, 'SANTA_WISH_EDIT_FORBIDDEN'), (60, 'SANTA_SECTION_CLOSED'),
                             (1, 'SANTA_SETTINGS_FORBIDDEN'), (2, 'SANTA_SETTINGS_FORBIDDEN')):
            self.viewer = viewer
            response = self.put(3, {'wish': 'Плед'})
            self.assertEqual((response.status_code, response.get_json()['code']), (403, code))
        self.assertEqual((self.store.wishes[(SEASON, 3)], self.store.wish_edits), ('Книга', {}))

    def test_head_changes_wishes_of_his_group(self):
        self.viewer = 40
        response = self.put(3, {'wish': 'Плед'})
        self.assertEqual(response.status_code, 200)
        self.assertIs(response.get_json()['wish_edit'], True)
        self.assertEqual((self.store.wishes[(SEASON, 3)], self.store.wish_edits), ('Плед', {(SEASON, 3): 40}))

    def test_refusal_writes_nothing(self):
        response = self.put(2, {'wish': 'Плед'})                    # 2 не вступал — пожелания нет
        self.assertEqual((response.status_code, response.get_json()['code']), (404, 'SANTA_WISH_NOT_FOUND'))
        self.assertNotIn((SEASON, 2), self.store.wishes)

# ─────────────────────────────────────────────────────────────────────────────
# «Принёс подарок» и выгрузка в Excel (владелец 07.12.2026 — СЗоВ, с 08.12.2026 —
# все отделы игры: «все что есть у сзов сделать и у других»)
# ─────────────────────────────────────────────────────────────────────────────

SZOV = {'id': 5, 'name': 'СЗоВ', 'active': True, 'code': 'szov'}
OP = {'id': 6, 'name': 'ОП', 'active': True, 'code': 'op'}


class GiftAccessTests(unittest.TestCase):
    """«Рукводитель сзов могла отмечать в доп колонке галочкой…», затем «галочку могут
    ставить, аур, я и руслан»; 08.12.2026 — в каждом отделе: руководитель своей группы,
    владелец портала и Руслан. Отметки видят и учёт выгружают все, кому он открыт
    целиком (руководитель и супер-админы)."""

    def test_heads_mark_in_their_groups(self):
        head = ctx(role='sv', headed=(5,), headed_enabled=(5,))
        self.assertTrue(access.can_mark_gift(head, SZOV))
        self.assertTrue(access.can_mark_gift(dict(head, role='operator'), SZOV))   # глава по «Отделам», не по роли
        self.assertTrue(access.can_mark_gift(head, dict(SZOV, code='op')))        # код отдела больше не важен
        self.assertFalse(access.can_mark_gift(ctx(role='sv', headed=(5,)), SZOV))   # отдел не в игре
        op_head = ctx(role='sv', headed=(6,), headed_enabled=(6,))
        self.assertTrue(access.can_mark_gift(op_head, OP))                         # глава ОП — в своей группе
        self.assertFalse(access.can_mark_gift(op_head, SZOV))                      # в чужой — нет
        self.assertFalse(access.can_mark_gift(ctx(role='super_admin'), SZOV))     # другой супер-админ
        self.assertFalse(access.can_mark_gift(ctx(), SZOV))                         # участник
        self.assertFalse(access.can_mark_gift(None, SZOV))
        self.assertFalse(access.can_mark_gift(head, None))

    def test_owner_and_ruslan_mark_in_every_department(self):
        """«Аур, я и руслан»: 448 — владелец портала, 2 — Руслан; с 08.12.2026 — везде."""
        for uid in access.LEAD_USER_IDS:
            for department in (SZOV, OP):
                self.assertTrue(access.can_mark_gift(ctx(user_id=uid, role='super_admin', department_id=None),
                                                     department))
            # Не супер-админ и не руководитель — учёт ему не открыт, отмечать негде.
            self.assertFalse(access.can_mark_gift(ctx(user_id=uid, department_id=6), SZOV))
        for uid in (50, 22, 10):                                                     # другие супер-админы
            self.assertFalse(access.can_mark_gift(ctx(user_id=uid, role='super_admin'), SZOV))
            self.assertFalse(access.can_mark_gift(ctx(user_id=uid, role='super_admin'), OP))

    def test_head_and_super_admins_see_marks_and_export(self):
        self.assertTrue(access.can_see_gifts(ctx(role='sv', headed=(5,), headed_enabled=(5,)), SZOV))
        for department in (SZOV, OP):
            self.assertTrue(access.can_see_gifts(ctx(role='super_admin', department_id=None), department))
        op_head = ctx(role='sv', headed=(6,), headed_enabled=(6,))
        self.assertTrue(access.can_see_gifts(op_head, OP))
        self.assertFalse(access.can_see_gifts(op_head, SZOV))
        self.assertFalse(access.can_see_gifts(ctx(), SZOV))
        self.assertFalse(access.can_see_gifts(None, SZOV))
        self.assertFalse(access.can_see_gifts(ctx(role='super_admin'), None))


class GiftServiceTests(StoreTestCase):
    """Отдел 5 — СЗоВ с руководителем 40; 1–4 вступили и вытянули имена, 5 не
    вступал. 50 — супер-админ, 448 — владелец портала; отдел 6 в игре — другой
    (ОП), его глава 60, сотрудник 61 не вступал."""

    def setUp(self):
        super().setUp()
        self.store.departments[5].update(code='szov', head=40)
        self.store.add(40, role='sv', name='Руководитель СЗоВ')
        self.store.add(5)
        self.store.add(50, department_id=None, role='super_admin')
        self.owner = access.LEAD_USER_IDS[0]
        self.store.add(self.owner, department_id=None, role='super_admin', name='Владелец Портала')
        self.store.add(60, department_id=6, role='sv')
        self.store.add(61, department_id=6)
        self.store.departments[6]['head'] = 60
        self.store.enabled.add((SEASON, 6))
        self.join_all(1, 2, 3, 4)
        for uid in (1, 2, 3, 4):
            self.assertEqual(self.draw(uid, seed=uid), {'drawn': True})

    def mark(self, user_id, brought=True, who=40, department_id=5):
        return service.mark_gift(None, self.me(who), season=SEASON, department_id=department_id,
                                 user_id=user_id, brought=brought)

    def people(self, who, department_id=5):
        return service.department_people(None, self.me(who), season=SEASON, department_id=department_id,
                                         today=GIFT_DAY)

    def refused(self, code, status, *args, **kwargs):
        before = self.store.snapshot()
        with self.assertRaises(service.SantaError) as error:
            self.mark(*args, **kwargs)
        self.assertEqual((error.exception.code, error.exception.status), (code, status))
        self.assertEqual(self.store.snapshot(), before)

    def test_head_marks_and_unmarks(self):
        marked = {'id': 2, 'gift': {'at': '2026-12-25T10:00:00', 'by_name': 'Руководитель СЗоВ'}}
        self.assertEqual(self.mark(2), marked)
        self.assertEqual(self.mark(2), marked)                       # повторно — то же, без второй отметки
        for who in (40, 50, self.owner):                            # видят руководитель и супер-админы
            rows = {p['id']: p for p in self.people(who)['people']}
            self.assertEqual(rows[2]['gift'], marked['gift'])
            self.assertEqual([rows[uid]['gift'] for uid in (1, 3, 4, 5, 40)], [None] * 5)
        self.assertEqual(self.mark(2, brought=False), {'id': 2, 'gift': None})
        self.assertEqual(self.store.gift_marks, {})
        self.assertEqual(self.mark(3, brought=False), {'id': 3, 'gift': None})   # снять пустое — не ошибка

    def test_refusals_write_nothing(self):
        self.refused('SANTA_GIFT_NO_PAIR', 409, 5)                  # не вступал — подопечного нет
        self.store.add(8, status='fired')
        for uid in (8, 61, 404):                                    # уволен, из другого отдела, нет учётки
            self.refused('SANTA_GIFT_NOT_MEMBER', 404, uid)
        self.refused('SANTA_DEPARTMENT_NOT_FOUND', 404, 2, department_id=777)
        for who in (50, 1, 60):                     # другой супер-админ, участник, глава другого отдела
            self.refused('SANTA_GIFT_FORBIDDEN', 403, 2, who=who)
        self.refused('SANTA_GIFT_FORBIDDEN', 403, 61, who=40, department_id=6)   # глава СЗоВ — в чужом отделе
        self.refused('SANTA_GIFT_NO_PAIR', 409, 61, who=60, department_id=6)     # свой отдел: 61 не тянул

    def test_owner_marks_too_and_head_can_unmark(self):
        """«Галочку могут ставить, аур, я и руслан»: владелец портала отмечает, руководитель
        видит, кто отметил, и может снять."""
        self.assertEqual(self.mark(3, who=self.owner)['gift']['by_name'], 'Владелец Портала')
        self.assertEqual({p['id']: p for p in self.people(40)['people']}[3]['gift']['by_name'], 'Владелец Портала')
        self.assertEqual(self.mark(3, brought=False), {'id': 3, 'gift': None})
        self.assertEqual(self.store.gift_marks, {})

    def test_head_of_another_department_marks_his_group(self):
        """08.12.2026 «все что есть у сзов сделать и у других»: глава ОП отмечает
        подарки своей группы — как руководитель СЗоВ."""
        self.store.add(62, department_id=6)
        self.store.schedule(department_id=6)
        self.join_all(61, 62)
        for uid in (61, 62):
            self.assertEqual(self.draw(uid, seed=uid), {'drawn': True})
        self.assertEqual(self.mark(61, who=60, department_id=6)['gift']['by_name'], 'Сотрудник 60')
        rows = {p['id']: p for p in self.people(60, department_id=6)['people']}
        self.assertTrue(rows[61]['gift'] and not rows[62]['gift'])
        self.assertEqual(self.store.actions('gift_mark'), [('gift_mark', 60, 61, 62, None)])
        self.assertEqual(self.mark(61, who=self.owner, department_id=6, brought=False), {'id': 61, 'gift': None})

    def test_mark_lives_on_the_pair(self):
        """Подопечный ушёл, человек вытянул другое имя — на новой паре отметки нет."""
        self.mark(1)
        self.store.add(7)
        self.store.join(7)                                           # свободное имя для нового конверта
        receiver = next(r for _s, _d, g, r in self.store.pairs if g == 1)
        self.store.users[receiver]['status'] = 'fired'
        self.assertEqual(self.draw(1, replace=True, seed=3), {'drawn': True})
        self.assertNotIn((SEASON, 1), self.store.gift_marks)
        self.assertIsNone({p['id']: p for p in self.people(40)['people']}[1]['gift'])

    def test_people_block_and_export_flag(self):
        for who in (40, self.owner):                                # руководитель и владелец портала
            view = self.people(who)
            self.assertEqual((view['gifts'], view['export']), ({'can_mark': True}, True))
        view = self.people(50)                                      # другой супер-админ — без правки
        self.assertEqual((view['gifts'], view['export']), ({'can_mark': False}, True))
        # Другой отдел (08.12.2026) — так же: глава своей группы и владелец портала отмечают,
        # другой супер-админ только видит; выгрузка — у всех троих.
        for who, can_mark in ((60, True), (self.owner, True), (50, False)):
            view = self.people(who, department_id=6)
            self.assertEqual((view['gifts'], view['export']), ({'can_mark': can_mark}, True), who)

    def test_export_has_everyone_joined_or_not(self):
        """«Чтобы в выгрузке были все вне зависимости участвует он или нет»: весь учёт
        отдела — и вступившие, и нет; кому открыто вступление после срока — помечено."""
        self.mark(2)
        self.store.save_late_join(None, SEASON, 5, 5, 50)
        for who in (40, 50):
            data = service.export_people(None, self.me(who), season=SEASON, department_id=5)
            self.assertEqual(data['department'], {'id': 5, 'name': 'Отдел 5'})
            people = data['people']
            self.assertEqual([p['id'] for p in people], [40, 1, 2, 3, 4, 5])       # порядок учёта, по имени
            self.assertEqual([p['joined'] for p in people], [False, True, True, True, True, False])
            self.assertEqual([p['late_join'] for p in people], [False, False, False, False, False, True])
            self.assertEqual([bool(p['gift']) for p in people], [False, False, True, False, False, False])
            self.assertEqual([report.row_values(p)[1] for p in (people[0], people[5])], ['—', 'Открыто после срока'])
            self.assertTrue(all('preset' not in p for p in people))                # заданных пар в файле нет
        for who, department_id in ((60, 5), (40, 6), (1, 5)):
            with self.assertRaises(service.SantaError) as error:
                service.export_people(None, self.me(who), season=SEASON, department_id=department_id)
            self.assertEqual((error.exception.code, error.exception.status), ('SANTA_EXPORT_FORBIDDEN', 403))
        # Другой отдел (08.12.2026): выгружают его глава и супер-админы.
        for who in (60, 50):
            data = service.export_people(None, self.me(who), season=SEASON, department_id=6)
            self.assertEqual([p['id'] for p in data['people']], [60, 61])


class GiftReportTests(unittest.TestCase):
    """Книга выгрузки: колонки учёта, «Вступил» — датой, пометки ушедших как на экране."""

    PERSON = {
        'id': 1, 'name': 'Иванова Айгерим', 'joined': True,
        'accepted_at': '2026-12-02T10:15:00', 'joined_at': '2026-12-02T10:16:00',
        'wish': 'Тёплый плед и настольную игру',
        'receiver': {'id': 2, 'name': 'Петров Пётр', 'in_game': True},
        'santa': {'id': 3, 'name': 'Сидорова Анна', 'in_game': True, 'drawn_at': '2026-12-11T09:00:00'},
        'gift': {'at': '2026-12-26T10:00:00', 'by_name': 'Руководитель'},
    }

    def test_row_values_follow_the_screen(self):
        self.assertEqual(report.row_values(self.PERSON),
                         ['Иванова Айгерим', date(2026, 12, 2), 'Тёплый плед и настольную игру',
                          'Петров Пётр', 'Сидорова Анна', 'Да'])
        waiting = dict(self.PERSON, receiver=None, santa=None, gift=None, accepted_at=None)
        self.assertEqual(report.row_values(waiting)[1:],
                         [date(2026, 12, 2), 'Тёплый плед и настольную игру', '—', '—', '—'])
        outsider = dict(self.PERSON, joined=False, accepted_at=None, joined_at=None, wish=None, receiver=None,
                        santa=None, gift=None)
        self.assertEqual(report.row_values(outsider), ['Иванова Айгерим', '—', '—', '—', '—', '—'])
        self.assertEqual(report.row_values(dict(outsider, late_join=True))[1], 'Открыто после срока')
        # Подпись без пожелания (не вступил) — не дата вступления.
        self.assertEqual(report.row_values(dict(outsider, accepted_at='2026-12-02T10:15:00'))[1], '—')
        gone = dict(self.PERSON, gift=None, receiver=dict(self.PERSON['receiver'], in_game=False),
                    santa=dict(self.PERSON['santa'], in_game=False))
        self.assertEqual(report.row_values(gone)[3:],
                         ['Петров Пётр — ушёл(ла) из игры, тянет заново', 'Сидорова Анна — ушёл(ла) из игры', 'Нет'])
        self.assertEqual(report.row_values(dict(self.PERSON, wish='\x07 Плед\x00 '))[2], 'Плед')

    def test_no_draw_rows_have_four_columns(self):
        """Игра без жеребьёвки (09.12.2026): «сотрудник, вступление, пожелание и отметка, что
        человек принёс подарок» — без пар; отметка — у вступившего."""
        person = dict(self.PERSON, receiver=None, santa=None)
        self.assertEqual(report.row_values(person, no_draw=True),
                         ['Иванова Айгерим', date(2026, 12, 2), 'Тёплый плед и настольную игру', 'Да'])
        self.assertEqual(report.row_values(dict(person, gift=None), no_draw=True)[3], 'Нет')
        outsider = dict(person, joined=False, accepted_at=None, joined_at=None, wish=None, gift=None)
        self.assertEqual(report.row_values(outsider, no_draw=True), ['Иванова Айгерим', '—', '—', '—'])
        removed = {'id': 9, 'name': 'Убранная Сотрудница', 'removed': {'at': '2026-12-08T10:00:00', 'by_name': 'X'}}
        self.assertEqual(report.row_values(removed, no_draw=True), ['Убранная Сотрудница', 'Убран(а) из игры', '—', '—'])

    def test_no_draw_workbook_layout(self):
        from openpyxl import load_workbook
        person = dict(self.PERSON, receiver=None, santa=None)
        sheet = load_workbook(report.build_workbook([person, dict(person, id=4, gift=None)], no_draw=True)).active
        self.assertEqual([c.value for c in sheet[1]], [title for title, _width in report.NO_DRAW_COLUMNS])
        self.assertEqual(sheet.max_column, 4)
        self.assertEqual([c.value for c in sheet[3]][3], 'Нет')
        self.assertEqual(sheet.auto_filter.ref, 'A1:D3')
        self.assertEqual(sheet['D2'].alignment.horizontal, 'center')

    def test_workbook_layout(self):
        from openpyxl import load_workbook
        other = dict(self.PERSON, id=4, name='Ахметов Бауыржан', gift=None)
        sheet = load_workbook(report.build_workbook([self.PERSON, other])).active
        self.assertEqual(sheet.title, 'Сотрудники')
        rows = list(sheet.iter_rows(values_only=True))
        self.assertEqual(rows[0], ('Сотрудник', 'Вступил', 'Пожелание', 'Дарит подарок', 'Его Санта',
                                   'Принёс подарок'))
        self.assertEqual([row[0] for row in rows[1:]], ['Иванова Айгерим', 'Ахметов Бауыржан'])   # порядок учёта
        self.assertEqual(rows[1][1], datetime(2026, 12, 2))
        self.assertEqual((rows[1][5], rows[2][5]), ('Да', 'Нет'))
        self.assertEqual(sheet['B2'].number_format, 'dd.mm.yyyy')                # «DD» на Mac — день года
        self.assertTrue(sheet['C2'].alignment.wrap_text)
        self.assertEqual(sheet['B2'].alignment.horizontal, 'center')             # дата и «—» — в одну линию
        self.assertEqual((sheet.freeze_panes, sheet.auto_filter.ref), ('A2', 'A1:F3'))
        empty = load_workbook(report.build_workbook([])).active
        self.assertEqual((empty.max_row, empty.auto_filter.ref), (1, 'A1:F1'))

    def test_file_name(self):
        day = date(2026, 12, 7)
        self.assertEqual(report.report_filename(2026, 'СЗоВ', day), 'Тайный Санта 2026 — СЗоВ — 07.12.2026.xlsx')
        self.assertEqual(report.report_filename(2026, ' А/Б: "В" ', day), 'Тайный Санта 2026 — А Б В — 07.12.2026.xlsx')
        self.assertEqual(report.report_filename(2026, '', day), 'Тайный Санта 2026 — отдел — 07.12.2026.xlsx')

    def test_columns_are_the_screen_columns(self):
        """Подписи колонок файла — дословно как в шапке учёта."""
        settings = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SantaSettings.jsx')
        head = settings[settings.index('<div className="santa-people-head" aria-hidden={presets'):]
        head = head[:head.index('</div>')]
        labels = [re.sub(r'\s+', ' ', text).strip() for text in re.findall(r'<span>\s*([^<{]+?)\s*(?:<|\{)', head)]
        self.assertEqual(labels, [title for title, _width in report.COLUMNS])

    def test_no_draw_columns_are_the_screen_columns(self):
        """Игра без жеребьёвки (09.12.2026): подписи файла — как в шапке учёта без пар."""
        settings = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SantaSettings.jsx')
        head = settings[settings.index(') : details && noDraw ? ('):]
        head = head[head.index('<div className="santa-people-head"'):]
        head = head[:head.index('</div>')]
        labels = [re.sub(r'\s+', ' ', text).strip() for text in re.findall(r'<span>\s*([^<{]+?)\s*(?:<|\{)', head)]
        self.assertEqual(labels, [title for title, _width in report.NO_DRAW_COLUMNS])


@unittest.skipIf(Flask is None, 'нет Flask')
class GiftRouteTests(unittest.TestCase):
    """Стенд RouteTests (его setUp): отдел 5 — СЗоВ, руководитель 40; 1–3 вступили и
    вытянули имена в день жеребьёвки, 50 — супер-админ. С 08.12.2026 то же — в любом
    отделе игры."""

    def setUp(self):
        RouteTests.setUp(self)
        self.addCleanup(RouteTests.tearDown, self)
        self.store.departments[5]['code'] = 'szov'
        for uid in (1, 2, 3):
            self.store.join(uid)
        self.now = datetime(2026, 12, 15, 12, 0)
        for uid in (1, 2, 3):
            self.viewer = uid
            self.assertTrue(self.client.post('/api/secret_santa/draw', json={}).get_json()['drawn_now'])
        self.viewer = 40

    def put(self, user_id, body):
        return self.client.put('/api/secret_santa/settings/departments/5/people/%d/gift' % user_id, json=body)

    def test_head_marks_and_gets_only_the_row_back(self):
        response = self.put(2, {'brought': True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(),
                         {'id': 2, 'gift': {'at': '2026-12-25T10:00:00', 'by_name': 'Сотрудник 40'}})
        self.assertEqual(self.put(2, {'brought': False}).get_json(), {'id': 2, 'gift': None})
        self.assertEqual(self.store.gift_marks, {})

    def test_bad_body_and_rights(self):
        for body in ({}, {'brought': 'да'}, {'brought': 1}, {'brought': None}):
            response = self.put(2, body)
            self.assertEqual((response.status_code, response.get_json()['code']), (400, 'SANTA_GIFT_INVALID'))
        # 2 здесь — рядовой участник: номер Руслана без учёта отдела права не даёт.
        for viewer, code in ((50, 'SANTA_GIFT_FORBIDDEN'), (1, 'SANTA_SETTINGS_FORBIDDEN'),
                             (2, 'SANTA_SETTINGS_FORBIDDEN')):
            self.viewer = viewer
            response = self.put(2, {'brought': True})
            self.assertEqual((response.status_code, response.get_json()['code']), (403, code))
        self.assertEqual(self.store.gift_marks, {})

    def test_portal_owner_marks(self):
        owner = access.LEAD_USER_IDS[0]
        self.store.add(owner, department_id=None, role='super_admin', name='Владелец Портала')
        self.viewer = owner
        response = self.put(3, {'brought': True})
        self.assertEqual((response.status_code, response.get_json()['gift']['by_name']), (200, 'Владелец Портала'))
        people = self.client.get('/api/secret_santa/settings/departments/5/people').get_json()
        self.assertEqual(people['gifts'], {'can_mark': True})

    def test_export_is_a_workbook_of_everyone(self):
        from openpyxl import load_workbook
        from urllib.parse import unquote
        self.put(2, {'brought': True})
        for viewer in (40, 50):
            self.viewer = viewer
            response = self.client.get('/api/secret_santa/settings/departments/5/export')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, report.XLSX_MIME)
            disposition = response.headers['Content-Disposition']
            self.assertEqual(unquote(disposition.split("filename*=UTF-8''")[1]),
                             'Тайный Санта 2026 — Отдел 5 — 15.12.2026.xlsx')
            rows = list(load_workbook(io.BytesIO(response.data)).active.iter_rows(values_only=True))
            self.assertEqual(rows[0], tuple(title for title, _width in report.COLUMNS))
            # Все из учёта: руководитель 40 не вступал — он в файле с «—».
            self.assertEqual({row[0]: (row[1], row[5]) for row in rows[1:]},
                             {'Сотрудник 1': (datetime(2026, 12, 2), 'Нет'), 'Сотрудник 2': (datetime(2026, 12, 2), 'Да'),
                              'Сотрудник 3': (datetime(2026, 12, 2), 'Нет'), 'Сотрудник 40': ('—', '—')})

    def test_export_refused_to_participants_and_open_in_any_department(self):
        self.viewer = 1
        response = self.client.get('/api/secret_santa/settings/departments/5/export')
        self.assertEqual((response.status_code, response.get_json()['code']), (403, 'SANTA_SETTINGS_FORBIDDEN'))
        # Не СЗоВ (08.12.2026: «все что есть у сзов сделать и у других») — колонка и выгрузка те же.
        self.store.departments[5]['code'] = 'op'
        for viewer, can_mark in ((40, True), (50, False)):
            self.viewer = viewer
            response = self.client.get('/api/secret_santa/settings/departments/5/export')
            self.assertEqual((response.status_code, response.mimetype), (200, report.XLSX_MIME))
            people = self.client.get('/api/secret_santa/settings/departments/5/people').get_json()
            self.assertEqual((people['gifts'], people['export']), ({'can_mark': can_mark}, True))
        self.viewer = 40
        self.assertEqual(self.put(2, {'brought': True}).status_code, 200)



class ProfileFlagTests(unittest.TestCase):
    def test_flag_follows_access_rule(self):
        store = FakeStore()
        store.add(1)
        store.add(40, department_id=6, role='sv')
        store.departments[5]['head'] = 40
        store.enabled.add((SEASON, 5))
        db = FakeDb(store)
        with store.patched():
            self.assertTrue(routes.section_open_for(db, 1, today=date(2026, 11, 24)))
            self.assertTrue(routes.section_open_for(db, 40, today=date(2026, 11, 24)))   # глава отдела в игре
            self.assertFalse(routes.section_open_for(db, 1, today=date(2027, 2, 2)))     # новый сезон пуст
            self.assertFalse(routes.section_open_for(db, None))
            self.assertFalse(routes.section_open_for(db, 404, today=date(2026, 11, 24)))
        with mock.patch.object(schema, 'schema_is_ready', side_effect=RuntimeError('db down')):
            self.assertFalse(routes.section_open_for(db, 1, today=date(2026, 11, 24)))


# ─────────────────────────────────────────────────────────────────────────────
# Проводка
# ─────────────────────────────────────────────────────────────────────────────

class WiringTests(unittest.TestCase):
    def test_blueprint_and_profile_flag_in_monolith(self):
        bot = _read(BOT_PY)
        self.assertIn('from secret_santa.routes import build_secret_santa_blueprint', bot)
        self.assertIn('avatar_url_for=_build_avatar_signed_url', bot)
        self.assertIn('"secret_santa_access": secret_santa_access,', bot)
        self.assertIn('secret_santa_access = _secret_santa_section_open_for(user_id)', bot)

    def test_schema_runs_at_startup(self):
        database = _read(DATABASE_PY)
        self.assertIn('self._init_secret_santa_schema_tx(cursor)', database)
        self.assertIn('from secret_santa.schema import init_secret_santa_schema', database)

    def test_schema_tables_before_indexes(self):
        executed = []

        class Cursor:
            def execute(self, sql, params=None):
                executed.append(sql)

        schema.init_secret_santa_schema(Cursor())
        tables = [i for i, sql in enumerate(executed) if 'CREATE TABLE' in sql]
        indexes = [i for i, sql in enumerate(executed) if 'CREATE INDEX' in sql]
        self.assertEqual(len(tables), 9)                # + убранные из игры и журнал (08.12.2026)
        self.assertLess(max(tables), min(indexes))
        # Каждый старт повторяет DDL — всё идемпотентно.
        self.assertTrue(all('IF NOT EXISTS' in sql or 'CREATE OR REPLACE' in sql for sql in executed))
        # Колокол будят свои триггеры раздела (пара — дарящего, сроки — отдел, убрали или вернули — его самого).
        ddl = '\n'.join(executed)
        for trigger in ('trg_secret_santa_bell_pairs', 'trg_secret_santa_bell_schedules',
                        'trg_secret_santa_bell_exclusions'):
            self.assertIn(trigger, ddl)
        self.assertIn("pg_notify('bell_events'", ddl)
        # Журнал: пустой при старте — заполняется по данным игры, и это — после таблиц и колонок,
        # которые добавляют миграции (отметки подарка, кто поменял пожелание).
        backfill = next(i for i, sql in enumerate(executed) if 'INSERT INTO secret_santa_log' in sql)
        self.assertIn('IF NOT EXISTS (SELECT 1 FROM secret_santa_log)', executed[backfill])
        migrations = [i for i, sql in enumerate(executed) if 'ADD COLUMN IF NOT EXISTS' in sql]
        self.assertGreater(backfill, max(tables + migrations))
        # Готовность схемы смотрит последнюю таблицу.
        self.assertEqual([t for t in re.findall(r'CREATE TABLE IF NOT EXISTS (\w+)', ddl)][-1], 'secret_santa_log')

        class ReadyCursor:
            def execute(self, sql, params=None):
                executed.append(sql)

            def fetchone(self):
                return (True,)

        self.assertTrue(schema.schema_is_ready(ReadyCursor()))
        self.assertIn("to_regclass('secret_santa_log')", executed[-1])

    def test_draw_announcement_job_is_scheduled(self):
        bot = _read(BOT_PY)
        self.assertIn('def secret_santa_draw_announce_job():', bot)
        self.assertIn('announce_draws(db, _send_telegram_text_message)', bot)
        job = bot[bot.index('        secret_santa_draw_announce_job,'):]
        self.assertIn("id='secret_santa_draw_announce'", job[:400])
        self.assertIn('max_instances=1', job[:400])

    def test_agreement_screen_follows_the_owner_text(self):
        """02.12.2026: оленёнок с письмом; правило 1 крупно; 5 секунд; подпись
        пёрышком; Ctrl+Z; пожелание после отправки не меняется."""
        agree = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SantaAgreement.jsx')
        for text in ('Вы принимаете условие о том, что будете участвовать и при участии соблюдёте правила:',
                     'Не обижайте подопечного и принесите подарок вовремя',
                     'Проведите Новый год от души',
                     'Принять условия',
                     'изменить его потом нельзя'):
            self.assertIn(text, agree)
        self.assertIn('const READ_SECONDS = 5;', agree)
        self.assertIn("event.code === 'KeyZ'", agree)                  # и в русской раскладке
        self.assertIn('santa-agree-rule-main', agree)
        self.assertIn("import fawnImage from './assets/fawn.webp';", agree)
        assets = ROOT / 'src' / 'components' / 'secret_santa' / 'assets'
        for name in ('fawn.webp', 'fawn-blink.webp'):
            self.assertTrue((assets / name).exists(), name)
        self.assertRegex(_read(BLENDER_PY), r"mesh_object\('FawnHead'")
        game = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SantaGame.jsx')
        self.assertIn("api.post('/join', { wish: pendingWishRef.current, signature })", game)
        self.assertNotIn("api.put('/wish'", game)
        self.assertIn('изменить его потом будет нельзя', game)
        self.assertIn('<SantaCountdown day={drawFrom}', game)
        self.assertIn('<SantaCountdown day={giftDay}', game)
        countdown = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SantaCountdown.jsx')
        self.assertIn('clockOffset(serverNow)', countdown)               # по часам сервера
        settings = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SantaSettings.jsx')
        self.assertIn("import IosDatePicker from '../ui/DatePicker';", settings)
        self.assertNotIn('type="date"', settings)

    def test_wish_edit_lives_in_the_department_people_by_server_flag(self):
        """07.12.2026: пожелание меняют владелец портала и Руслан — в учёте отдела; кнопку
        рисует флаг wish_edit, его шлёт только сервер, который правку умеет (фронт
        выкладывается раньше бэкенда). У участника правки по-прежнему нет."""
        settings = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SantaSettings.jsx')
        self.assertIn("api.put(`/settings/departments/${departmentId}/people/${person.id}/wish`", settings)
        self.assertIn('const wishEdit = details && data.wish_edit === true;', settings)
        self.assertIn('{wishEdit && wishEditing === person.id && person.wish && (', settings)
        game = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SantaGame.jsx')
        self.assertNotIn('/wish`', game)

    def test_gift_marks_and_export_follow_server_flags(self):
        """07.12.2026: «Принёс подарок» и «Выгрузить в Excel» — в учёте СЗоВ; рисуют их
        блок gifts и флаг export — их шлёт только сервер, который это умеет (фронт
        выкладывается раньше бэкенда). Файл — запросом с заголовком, не ссылкой."""
        settings = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SantaSettings.jsx')
        self.assertIn('const gifts = details && data.gifts ? data.gifts : null;', settings)
        self.assertIn('const exportable = details && data.export === true;', settings)
        self.assertIn("api.put(`/settings/departments/${departmentId}/people/${person.id}/gift`", settings)
        self.assertIn('api.download(`/settings/departments/${departmentId}/export`)', settings)
        self.assertIn('{gifts && <GiftCell person={person} canMark={canMarkGift} onToggle={toggleGift} noDraw={noDraw} />}',
                      settings)
        view = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SecretSantaView.jsx')
        self.assertIn("download: (path) => axios.get(url(path), { ...config(), responseType: 'blob' }),", view)

    def test_no_draw_follows_server_flags_and_has_no_button(self):
        """Игра без жеребьёвки (09.12.2026): учёт без пар рисует флаг no_draw, экран участника —
        mode 'list' и список participants; их шлёт только сервер, который так умеет (фронт
        выкладывается раньше бэкенда). Сброс — «один раз сейчас»: кнопки на экране нет."""
        settings = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SantaSettings.jsx')
        self.assertIn('const noDraw = data.no_draw === true;', settings)
        self.assertIn('const presets = details && data.presets && !noDraw ? data.presets : null;', settings)
        model = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'santaModel.js')
        self.assertIn("if (screen.mode === 'list') {", model)
        game = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SantaGame.jsx')
        self.assertIn("<ParticipantsCard people={screen.participants || []}", game)
        self.assertIn("const myWishCard = screen.joined && screen.wish && phase !== 'list' && (", game)
        for name in ('SantaSettings.jsx', 'SantaGame.jsx', 'SecretSantaView.jsx', 'SantaLog.jsx', 'santaModel.js'):
            self.assertNotIn('/no_draw', _read(ROOT / 'src' / 'components' / 'secret_santa' / name), name)
        # Владелец 09.12.2026: «слишком длинный… разложить по экрану, сделать столбцами и строками» —
        # на широком экране колонка игры шириной с настройки, участники — колонками; телефон — списком.
        self.assertIn("phase === 'list' ? 'santa-list-wrap' : 'max-w-[600px]'", game)
        css = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'santa.css')
        wide = css[css.index('.santa-list-wrap { max-width: 1080px; }'):]
        wide = wide[wide.index('@container santa (min-width: 700px) {'):]
        self.assertIn('.santa-wl { display: block; column-width: 290px; column-gap: 14px; }', wide[:wide.index('\n}\n')])
        route = _read(ROOT / 'secret_santa' / 'routes.py')
        self.assertIn("@santa_route('/settings/departments/<int:department_id>/no_draw', methods=('POST',), need='settings')",
                      route)

    def test_menu_item_once_for_all_roles_and_guards(self):
        app = _read(APP_JSX)
        self.assertEqual(app.count("handleSidebarViewNavigation(e, 'secret_santa')"), 1)
        self.assertEqual(app.count('<span className="sidebar-text">Тайный Санта</span>'), 1)
        self.assertIn("const canAccessSecretSantaForUser = (userLike) => userLike?.secret_santa_access === true;", app)
        self.assertIn("(requestedViewFromUrl !== 'secret_santa' || canAccessSecretSantaSection) &&", app)
        self.assertIn("if (view === 'secret_santa' && !canAccessSecretSantaSection) {", app)
        self.assertIn("if (view === 'secret_santa' && canAccessSecretSantaSection) return;", app)
        self.assertIn("{view === 'secret_santa' && canAccessSecretSantaSection && (", app)
        self.assertIn('|| canAccessSecretSantaSection\n', app)
        # Пункт меню не в ролевой ветке: гейт — только флаг раздела.
        gate = app.index("handleSidebarViewNavigation(e, 'secret_santa')")
        self.assertIn('{canAccessSecretSantaSection && (', app[gate - 600:gate])
        # Тренер отдела в игре тоже играет.
        trainer_views = app[app.index('TRAINER_ALLOWED_VIEWS'):]
        trainer_views = trainer_views[:trainer_views.index(']);')]
        self.assertIn("'secret_santa'", trainer_views)

    def test_section_is_edge_to_edge(self):
        """Раздел — от края до края (владелец 24.11: «окно в самом разделе… анимации
        урезаны»): у области раздела нет полей p-8, а 3D-холст лежит в корне раздела."""
        app = _read(APP_JSX)
        start = app.index('className={`main-content w-full ${')
        branch = app[app.index(": view === 'secret_santa'", start):]
        classes = re.search(r"\?\s*'([^']*)'", branch).group(1).split()
        self.assertIn('p-0', classes)
        self.assertNotIn('p-8', classes)
        game = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SantaGame.jsx')
        self.assertIn('createPortal(', game)
        self.assertIn('stageEl,\n    ) : null;', game)

    def test_scene_and_blender_agree_on_node_names(self):
        blender = _read(BLENDER_PY)
        scene = _read(SCENE_JS)
        for name in ('FlapPivot', 'Letter'):
            self.assertIn("getObjectByName('%s')" % name, scene)
        for name in ('Envelope', 'EnvelopeBack', 'EnvelopePocket', 'Letter', 'FlapPivot', 'EnvelopeFlap',
                     'Seal', 'Holly', 'Stamp'):
            self.assertRegex(blender, r"(empty|mesh_object)\('%s'" % name)
        # Цвет и тон корпуса конверта сцена подбирает по имени материала.
        self.assertIn("material?.name !== 'EnvelopeRed'", scene)
        self.assertIn("material('EnvelopeRed'", blender)

    def test_letter_colors_agree_between_site_and_blender(self):
        """Конверты хоровода: цвета сайта (santaModel.js LETTER_COLORS) и картинок
        без WebGL (santa_models.py → build_assets.py) — одни и те же, у каждого
        цвета есть картинка, и запасной хоровод берёт картинки всех цветов."""
        model = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'santaModel.js')
        site = re.findall(r"\{ key: '(\w+)', hex: '(#[0-9a-f]{6})'", model)
        blender = re.findall(r"\('(\w+)', '(#[0-9a-f]{6})'\)", _read(BLENDER_PY))
        self.assertEqual(len(site), 6)
        self.assertEqual(site, blender)
        assets = ROOT / 'src' / 'components' / 'secret_santa' / 'assets'
        build = _read(ROOT / 'scripts' / 'secret_santa' / 'build_assets.py')
        wheel = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'RingFallback.jsx')
        for key, _hex in site:
            self.assertTrue((assets / ('envelope-%s.webp' % key)).exists(), key)
            self.assertIn("'%s'" % key, build)
            self.assertIn("./assets/envelope-%s.webp" % key, wheel)

    def test_ring_draw_opens_the_chosen_envelope_without_names(self):
        """Владелец 24.11.2026: «более удобный и красивый рандомайзер… и после
        выбора чтобы данный конверт открывался». Хоровод тормозит, конверт
        напротив выходит вперёд и открывается, карточка растёт из его письма;
        имён в хоровод не попадает вовсе."""
        game = _read(ROOT / 'src' / 'components' / 'secret_santa' / 'SantaGame.jsx')
        order = [game.index(call) for call in ('scene?.spinRing()', "api.post('/draw'", 'await stop();\n        setPhase(\'opening\')',
                                                'await scene.pickFront()', 'await scene.openPicked()',
                                                'scene.pickedLetterRect()', "setPhase('result')")]
        self.assertEqual(order, sorted(order))
        self.assertNotIn('screen.reel', game)
        self.assertNotIn('receiver.name', game.split('drawOnce')[1].split('const draw = ')[0])
        scene = _read(SCENE_JS)
        for api in ('showRing', 'spinRing', 'stopRing', 'pickFront', 'openPicked', 'handOffPicked'):
            self.assertIn('        %s,\n' % api, scene)

    def test_glb_files_carry_the_nodes(self):
        def node_names(path):
            data = path.read_bytes()
            magic, _version, length = struct.unpack_from('<4sII', data, 0)
            self.assertEqual(magic, b'glTF')
            self.assertEqual(length, len(data))
            chunk_length, chunk_type = struct.unpack_from('<I4s', data, 12)
            self.assertEqual(chunk_type, b'JSON')
            gltf = json.loads(data[20:20 + chunk_length])
            return {node.get('name') for node in gltf.get('nodes', [])}

        envelope = node_names(MODELS_DIR / 'santa-envelope.glb')
        self.assertTrue({'Envelope', 'FlapPivot', 'Letter', 'Seal'} <= envelope, envelope)
        self.assertEqual([path.name for path in MODELS_DIR.glob('*.glb')], ['santa-envelope.glb'])
        for path in MODELS_DIR.glob('*.glb'):
            self.assertLess(path.stat().st_size, 200_000, path.name)


if __name__ == '__main__':
    unittest.main()
