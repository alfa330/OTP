# -*- coding: utf-8 -*-
"""«Тайный Санта»: как распределяются пары (владелец 08.12.2026).

«Установленные сотрудники админами заранее остаются так же, а остальным уже
рандомно будут падать участники, но по типу парень девушка… а если уже пар прям
не остаётся — нужно просто как обычно рандомом; так же нельзя делать замкнутый
круг, то есть участник 1 дарит участнику 2 и наоборот».

Жеребьёвка идёт по одному — кто когда пришёл; симуляции ниже тянут в случайном
порядке тысячи раз и проверяют: цепочка всегда замыкается (никто без подопечного и
без Санты), взаимных пар нет, когда без них можно, «парень — девушка» — пока
складывается, заданные пары — как заданы. Люди выдуманы.
"""
import random
import unittest
from datetime import date, datetime

from secret_santa import rules, service
from tests import test_secret_santa as base


def _members(boys=0, girls=0, unknown=0):
    """Вступившие: сначала парни, потом девушки, потом без пола; ключи ФИО разные."""
    members, uid = {}, 0
    for gender, count in ((rules.MALE, boys), (rules.FEMALE, girls), (None, unknown)):
        for _ in range(count):
            uid += 1
            members[uid] = {'id': uid, 'name': 'Участник %d' % uid, 'key': 'k%d' % uid, 'joined': True,
                            'gender': gender}
    return members


def _draw(members, pairs, giver, rng, presets=()):
    """Как service.draw: тянет giver; pairs — уже вытянутые [(дарит, получает)]."""
    candidates, left, received = service.draw_inputs(members, pairs)
    return rules.draw_for(giver, giver_key=members[giver]['key'], candidates=candidates, givers_left=left,
                          received=received, presets=list(presets), rng=rng,
                          settled=service.settled_pairs(members, pairs),
                          genders={uid: m.get('gender') for uid, m in members.items()})


def _play(members, rng, presets=()):
    order = list(members)
    rng.shuffle(order)
    pairs = []
    for giver in order:
        receiver = _draw(members, pairs, giver, rng, presets)
        if receiver is None:
            return None
        pairs.append((giver, receiver))
    return pairs


def _mutual(pairs):
    given = dict(pairs)
    return [(g, r) for g, r in pairs if given.get(r) == g]


class GenderTests(unittest.TestCase):
    def test_card_first_then_patronymic_surname_and_name(self):
        cases = {
            'Иванов Иван Иванович': rules.MALE,
            'Сагинтаева Дана Ерлановна': rules.FEMALE,
            'Серік Айгерім Нұрланқызы': rules.FEMALE,
            'Асқар Ерлан Серікұлы': rules.MALE,
            'Ахмет Нурлан Серик улы': rules.MALE,
            'Абдрахманова Айгерим': rules.FEMALE,
            'Есенов Арман': rules.MALE,
            'Мусина Аружан': rules.FEMALE,
            'Демченко Ольга': rules.FEMALE,          # «-енко» не говорит — говорит имя
            'Петрович Анна': rules.FEMALE,           # фамилия на «-вич» — не отчество
            'Ким Виктор': None,                       # не понять — без предпочтения
            'Ли Илья': None,                          # Илья — мужское имя на «-я»
            'Шевченко Нуржан': None,
            '': None,
            None: None,
        }
        for name, expected in cases.items():
            self.assertEqual(rules.gender_from_name(name), expected, name)
        self.assertEqual(rules.gender_of('female', 'Есенов Арман'), rules.FEMALE)       # карточка — главнее
        self.assertEqual(rules.gender_of(' Male ', 'Абдрахманова Айгерим'), rules.MALE)
        self.assertEqual(rules.gender_of(None, 'Абдрахманова Айгерим'), rules.FEMALE)
        self.assertEqual(rules.gender_of('other', 'Есенов Арман'), rules.MALE)

    def test_other_gender_first_and_everyone_when_there_is_none(self):
        genders = {1: rules.MALE, 2: rules.FEMALE, 3: rules.MALE, 4: None}
        self.assertEqual(rules.prefer_other_gender(1, [2, 3, 4], genders), [2])
        self.assertEqual(rules.prefer_other_gender(1, [3, 4], genders), [3, 4])          # девушек не осталось
        self.assertEqual(rules.prefer_other_gender(4, [1, 2], genders), [1, 2])          # пол тянущего не знаем
        self.assertEqual(rules.prefer_other_gender(1, [2], None), [2])


class ChainTests(unittest.TestCase):
    def test_chains_and_when_they_close(self):
        candidates = {i: 'k%d' % i for i in range(1, 6)}
        self.assertEqual(rules.open_chains(candidates, {1: 2, 2: 3}), [(1, 3, 3), (4, 4, 1), (5, 5, 1)])
        self.assertEqual(rules.open_chains(candidates, {1: 2, 2: 1}), [(3, 3, 1), (4, 4, 1), (5, 5, 1)])
        self.assertTrue(rules.chains_close([]))
        self.assertTrue(rules.chains_close([(1, 1, 1), (2, 2, 1), (3, 3, 1)]))
        self.assertFalse(rules.chains_close([(1, 1, 1), (2, 2, 1)]))      # двое остались бы дарить друг другу
        self.assertTrue(rules.chains_close([(1, 2, 2), (3, 3, 1)]))
        self.assertFalse(rules.chains_close([(1, 2, 2)]))
        self.assertTrue(rules.chains_close([(1, 3, 3)]))

    def test_no_one_gives_back_to_their_own_santa(self):
        candidates = {i: 'k%d' % i for i in range(1, 6)}
        self.assertFalse(rules.keeps_circles_long(2, 1, candidates, {1: 2}))   # 1 → 2, и 2 → 1 — нельзя
        self.assertTrue(rules.keeps_circles_long(2, 3, candidates, {1: 2}))
        three = {1: 'k1', 2: 'k2', 3: 'k3'}
        self.assertTrue(rules.keeps_circles_long(3, 1, three, {1: 2, 2: 3}))       # круг из трёх — можно
        # Из пяти: замкнуть 1 → 2 → 3 → 1 — и 4 с 5 остались бы дарить друг другу.
        self.assertFalse(rules.keeps_circles_long(3, 1, candidates, {1: 2, 2: 3}))
        self.assertTrue(rules.keeps_circles_long(3, 4, candidates, {1: 2, 2: 3}))


class DrawSimulationTests(unittest.TestCase):
    def test_no_mutual_pairs_and_the_chain_always_closes(self):
        for n in range(3, 13):
            for seed in range(300):
                rng = random.Random(seed * 101 + n)
                members = _members(unknown=n)
                pairs = _play(members, rng)
                self.assertIsNotNone(pairs, 'тупик: n=%d seed=%d' % (n, seed))
                self.assertEqual(sorted(r for _g, r in pairs), sorted(members))
                self.assertEqual(_mutual(pairs), [], 'взаимная пара: n=%d seed=%d %s' % (n, seed, pairs))

    def test_two_people_still_give_to_each_other(self):
        """Вдвоём иначе нельзя — лучше взаимная пара, чем человек без подопечного."""
        pairs = _play(_members(unknown=2), random.Random(1))
        self.assertEqual(sorted(pairs), [(1, 2), (2, 1)])

    def test_boy_girl_while_it_fits(self):
        """Поровну парней и девушек — все пары «парень → девушка» и «девушка → парень»."""
        for k in range(2, 8):
            for seed in range(200):
                rng = random.Random(seed * 13 + k)
                members = _members(boys=k, girls=k)
                pairs = _play(members, rng)
                self.assertIsNotNone(pairs)
                same = [(g, r) for g, r in pairs if members[g]['gender'] == members[r]['gender']]
                self.assertEqual(same, [], 'k=%d seed=%d %s' % (k, seed, pairs))
                self.assertEqual(_mutual(pairs), [])

    def test_when_boys_run_out_it_is_random_again(self):
        """Двое парней и шесть девушек: парни дарят девушкам, двоим девушкам выпадают
        парни, остальные — как обычно, без взаимных пар; цепочка замыкается."""
        for seed in range(400):
            rng = random.Random(seed)
            members = _members(boys=2, girls=6)
            pairs = _play(members, rng)
            self.assertIsNotNone(pairs, seed)
            given = dict(pairs)
            self.assertTrue(all(members[given[b]]['gender'] == rules.FEMALE for b in (1, 2)), (seed, pairs))
            santas_of_boys = [g for g, r in pairs if r in (1, 2)]
            self.assertTrue(all(members[g]['gender'] == rules.FEMALE for g in santas_of_boys), (seed, pairs))
            self.assertEqual(_mutual(pairs), [], seed)

    def test_presets_stay_and_the_rest_never_give_back(self):
        """Заданное заранее — как задано; остальные не дарят «в ответ» ни заданным, ни
        вытянутым парам."""
        for n in range(4, 11):
            for seed in range(200):
                rng = random.Random(seed * 17 + n)
                members = _members(boys=n // 2, girls=n - n // 2)
                ids = list(members)
                rng.shuffle(ids)
                presets = [(ids[0], ids[1]), (ids[2], ids[3])]          # не взаимные
                pairs = _play(members, rng, presets)
                self.assertIsNotNone(pairs, 'n=%d seed=%d' % (n, seed))
                given = dict(pairs)
                self.assertEqual((given[ids[0]], given[ids[2]]), (ids[1], ids[3]), (n, seed))
                self.assertEqual(_mutual(pairs), [], 'n=%d seed=%d %s' % (n, seed, pairs))

    def test_mutual_preset_set_by_the_leader_stays(self):
        """Ведущий сам задал «1 дарит 2, а 2 — 1» — так и остаётся."""
        for seed in range(100):
            rng = random.Random(seed)
            members = _members(unknown=6)
            pairs = _play(members, rng, presets=[(1, 2), (2, 1)])
            self.assertIsNotNone(pairs, seed)
            self.assertEqual((dict(pairs)[1], dict(pairs)[2]), (2, 1))
            self.assertEqual(sorted(_mutual(pairs)), [(1, 2), (2, 1)], seed)      # только заданная

    def test_second_accounts_and_late_redraw_still_close(self):
        """Вторая учётка того же человека и «подопечный ушёл — тяну другое имя»:
        цепочка замыкается, как и раньше."""
        for seed in range(300):
            rng = random.Random(seed)
            members = _members(boys=3, girls=4)
            members[2]['key'] = members[1]['key']                     # 1 и 2 — один человек
            pairs = _play(members, rng)
            self.assertIsNotNone(pairs, seed)
            self.assertTrue(all(members[g]['key'] != members[r]['key'] for g, r in pairs))
        for seed in range(300):
            rng = random.Random(seed)
            members = _members(boys=3, girls=3)
            order = list(members)
            rng.shuffle(order)
            pairs = [(order[0], 99)]                                    # подопечный 99 ушёл
            for giver in order[1:]:
                pairs.append((giver, _draw(members, pairs, giver, rng)))
            pairs = [p for p in pairs if p[0] != order[0]]
            receiver = _draw(members, pairs, order[0], rng)
            self.assertIsNotNone(receiver, seed)
            pairs.append((order[0], receiver))
            self.assertEqual(sorted(r for _g, r in pairs), sorted(members))


class ServiceDrawTests(base.StoreTestCase):
    """Через service.draw — с полом из карточки и по ФИО."""

    def setUp(self):
        super().setUp()
        self.store.users.clear()
        people = {1: ('Есенов Арман', None), 2: ('Абдрахманова Айгерим', None), 3: ('Сериков Данияр', None),
                  4: ('Мусина Аружан', None), 5: ('Ким Виктор', 'male'), 6: ('Ким Ирина', None)}
        for uid, (name, gender) in people.items():
            self.store.add(uid, name=name, gender=gender)
            self.store.join(uid)

    def test_draws_mix_boys_and_girls_without_mutual_pairs(self):
        for seed in range(60):
            self.store.pairs = []
            rng = random.Random(seed)
            order = list(range(1, 7))
            rng.shuffle(order)
            for uid in order:
                self.assertEqual(self.draw(uid, seed=rng.randrange(10 ** 6)), {'drawn': True})
            pairs = [(g, r) for _s, _d, g, r in self.store.pairs]
            self.assertEqual(_mutual(pairs), [], (seed, pairs))
            members = self.store.load_members(None, base.SEASON, 5)
            same = [(g, r) for g, r in pairs if members[g]['gender'] == members[r]['gender']]
            self.assertEqual(same, [], (seed, pairs))


if __name__ == '__main__':
    unittest.main()
