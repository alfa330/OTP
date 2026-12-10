# -*- coding: utf-8 -*-
"""«Отчёты → Источники» (просьба HR 10.12.2026): чистые правила отчёта — без базы.

Главное свойство: каждый этап — часть своей базы процента, при любом сочетании фактов карточки; иначе процент
«от предыдущего» выходит за 100 и сравнение источников теряет смысл. Расчёт на настоящем Postgres —
tests/test_hiring_source_report_postgres.py.
"""

import itertools
import unittest

from hiring import rules, source_report as sr


def stages(**card):
    return sr.card_stages(card)


class CardStagesTests(unittest.TestCase):
    def test_every_stage_is_part_of_its_base_for_any_card(self):
        """Перебор: этапы истории, виды собеседований, связь, аттестация, нынешний этап и уволенная учётка."""
        history = (rules.INVITED_OFFICE, rules.ONLINE_INTERVIEW, rules.INVITED_TRAINING, rules.ON_TRAINING, rules.ON_LINE,
                   rules.HIRED)
        nows = (rules.IN_WORK, rules.INVITED_OFFICE, rules.ONLINE_INTERVIEW, rules.INVITED_TRAINING, rules.ON_TRAINING,
                rules.ON_LINE, rules.HIRED, rules.REFUSED, rules.DROPPED, rules.NO_RESPONSE)
        checked = 0
        for mask in range(1 << len(history)):
            reached = [stage for bit, stage in enumerate(history) if mask >> bit & 1]
            for kinds, contacted, attestation, now, closed in itertools.product(
                    ((), ('online',), ('office',), ('online', 'office')), (False, True), (None, 'passed', 'failed'),
                    nows, (False, True)):
                got = sr.card_stages({'reached': reached + [rules.IN_WORK], 'interviews': kinds, 'contacted': contacted,
                                      'attestation': attestation, 'stage': now, 'employee_closed': closed})
                for code, base in sr.ROW_BASES.items():
                    if base and code in got:
                        self.assertIn(base, got, (code, base, reached, kinds, contacted, attestation, now, closed))
                self.assertIn('taken', got)
                checked += 1
        self.assertGreater(checked, 10000)

    def test_contact_from_calls_marks_answers_and_later_stages(self):
        self.assertEqual(stages(stage='in_work', reached=['in_work']), {'taken'})
        self.assertIn('contact', stages(stage='in_work', reached=['in_work'], contacted=True))
        # Пригласили в офис или на собеседование онлайн — связь была, даже без отметки.
        for reached in (['in_work', 'invited_office'], ['in_work', 'online_interview']):
            got = stages(stage='refused', reached=reached)
            self.assertEqual(got, {'taken', 'contact', 'refused'})
        # Отказ без связи (не выходит на связь) — контакта нет.
        self.assertEqual(stages(stage='refused', reached=['in_work']), {'taken', 'refused'})

    def test_interviews_split_online_and_office(self):
        got = stages(stage='invited_office', reached=['in_work', 'invited_office'], interviews=['office'])
        self.assertEqual(got, {'taken', 'contact', 'interview', 'interview_office'})
        got = stages(stage='online_interview', reached=['in_work', 'online_interview'], interviews=['online', 'office'])
        self.assertEqual(got & {'interview', 'interview_online', 'interview_office'}, {'interview', 'interview_online', 'interview_office'})

    def test_training_attestation_line_and_working(self):
        base = ['in_work', 'online_interview', 'invited_training']
        self.assertEqual(stages(stage='invited_training', reached=base, interviews=['online']) - {'interview', 'interview_online'},
                         {'taken', 'contact', 'invited'})
        learning = base + ['on_training']
        self.assertNotIn('completed', stages(stage='on_training', reached=learning))
        # Аттестация «Не сдал» — обучение завершено, аттестация не пройдена.
        failed = stages(stage='on_training', reached=learning, attestation='failed')
        self.assertIn('completed', failed)
        self.assertNotIn('attested', failed)
        passed = stages(stage='on_training', reached=learning, attestation='passed')
        self.assertTrue({'completed', 'attested'} <= passed)
        self.assertNotIn('line', passed)
        # Вышел на линию до отметок — обучение и аттестация пройдены; работает, пока не в отсеве и учётка не уволена.
        line = stages(stage='hired', reached=learning + ['on_line', 'hired'])
        self.assertTrue({'training', 'completed', 'attested', 'line', 'working'} <= line)
        self.assertNotIn('working', stages(stage='hired', reached=learning + ['on_line', 'hired'], employee_closed=True))
        dropped = stages(stage='dropped', reached=learning + ['on_line', 'dropped'])
        self.assertTrue({'line', 'dropped'} <= dropped)
        self.assertNotIn('working', dropped)
        # Отсев с обучения: обучение начиналось, завершённым не считается.
        self.assertEqual(stages(stage='dropped', reached=learning + ['dropped']) & {'training', 'completed', 'dropped'},
                         {'training', 'dropped'})

    def test_reason_groups_follow_stage_and_initiator(self):
        self.assertEqual(sr.reason_group({'stage': 'refused', 'close_initiator': 'ours'}), rules.REASON_REFUSAL_OURS)
        self.assertEqual(sr.reason_group({'stage': 'refused', 'close_initiator': 'candidate'}), rules.REASON_REFUSAL_CANDIDATE)
        self.assertEqual(sr.reason_group({'stage': 'dropped', 'close_initiator': 'self'}), rules.REASON_DROP_SELF)
        self.assertEqual(sr.reason_group({'stage': 'dropped', 'close_initiator': 'we'}), rules.REASON_DROP_WE)
        self.assertIsNone(sr.reason_group({'stage': 'in_work', 'close_initiator': None}))
        # Отказ, записанный до справочника инициаторов (подстатус «Дозвон»), — без группы, но в строке «Отказы» он есть.
        self.assertIsNone(sr.reason_group({'stage': 'refused', 'close_initiator': 'dial'}))

    def test_rows_and_keys(self):
        # Пункты просьбы по порядку; «Провели собеседование» — строка над онлайн и офисом.
        self.assertEqual(sr.ROW_CODES, ('taken', 'contact', 'interview', 'interview_online', 'interview_office', 'invited',
                                        'training', 'completed', 'attested', 'line', 'working', 'refused', 'dropped'))
        self.assertEqual([sr.ROW_LABELS[code] for code in ('taken', 'contact', 'interview_online', 'interview_office', 'invited',
                                                           'training', 'completed', 'refused', 'attested', 'line', 'working')],
                         ['Взяты в работу', 'Установлен контакт', 'онлайн', 'в офисе', 'Приглашены на обучение',
                          'Приступили к обучению', 'Завершили обучение', 'Отказы', 'Прошли обучение и аттестацию',
                          'Вышли на линию', 'Работают сейчас'])
        # База каждой строки — строка выше по цепочке или сама цепочка; у потерь — взятые и приступившие к обучению.
        self.assertEqual(sr.ROW_BASES['invited'], 'contact')
        self.assertEqual(sr.ROW_BASES['refused'], 'taken')
        self.assertEqual(sr.ROW_BASES['dropped'], 'training')
        for code, base in sr.ROW_BASES.items():
            if base:
                self.assertIn(base, sr.BASE_WORDS, code)
                self.assertLess(sr.ROW_CODES.index(base), sr.ROW_CODES.index(code))
        self.assertEqual(sr.parse_sources('596, 1,x,,1'), [1, 596])
        self.assertEqual(sr.parse_sources(None), [])
        self.assertEqual(sr.parse_sources([4, '0']), [0, 4])
        self.assertEqual(sr.column_key(None), '0')
        self.assertEqual(sr.column_key(12), '12')
        self.assertEqual(sr.column_key(sr.ALL), 'all')
        self.assertEqual(sr.cell_key('12', 'line'), '12:line')
        self.assertEqual(sr.reason_key('all', 'refusal_ours', 'Языковой барьер'), 'all:reason:refusal_ours:Языковой барьер')


if __name__ == '__main__':
    unittest.main()
