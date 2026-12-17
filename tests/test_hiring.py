# -*- coding: utf-8 -*-
"""Раздел «Воронка найма» (#404): правила, права, разбор файла, HeadHunter, отчёты, проводка.

Без базы: процесс на схеме раздела проверяет tests/test_hiring_postgres.py.
"""

import io
import re
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from openpyxl import Workbook

from hiring import access, hh, reports, rules, upload
from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]
BOT_PY = source_cache.monolith_flat_path()
DATABASE_PY = source_cache.database_flat_path()
APP_JSX = ROOT / 'src' / 'App.jsx'
SOURCES_PY = ROOT / 'notifications' / 'sources.py'
BELL_JSX = ROOT / 'src' / 'components' / 'notifications' / 'NotificationsBell.jsx'
SCOPES_PY = ROOT / 'partner_keys' / 'scopes.py'


def ctx(**overrides):
    base = {'user_id': 7, 'name': 'Рекрутер', 'role': 'operator', 'status': 'working', 'department_id': 1,
            'department_code': 'op', 'headed_ids': [], 'headed_codes': [], 'grant': None, 'trainer_group_ids': [],
            'vacancy_department_ids': []}
    base.update(overrides)
    return base


class PhoneTests(unittest.TestCase):
    def test_normalizes_to_plus7(self):
        for raw in ('8 705 123 45 67', '+7 (705) 123-45-67', '77051234567', '7051234567', '  8-705-1234567 '):
            self.assertEqual(rules.normalize_phone(raw), '+77051234567', raw)

    def test_rejects_garbage(self):
        for raw in ('', None, '123', '+1 650 555 1234', '705123456', 'abc'):
            self.assertIsNone(rules.normalize_phone(raw), raw)

    def test_pretty_and_whatsapp(self):
        self.assertEqual(rules.pretty_phone('+77051234567'), '+7 705 123 45 67')
        self.assertEqual(rules.whatsapp_link('87051234567'), 'https://web.whatsapp.com/send?phone=77051234567')
        self.assertEqual(rules.phone_key('8 705 123 45 67'), '7051234567')


class StageTests(unittest.TestCase):
    def test_ten_columns_in_tz_order(self):
        # Десять колонок ТЗ 4.1, «Собеседование онлайн» рядом с офисом (схема владельца 04.12.2026) и последняя — архив
        # «Не отвечает звонок/чат» (владелец 20.11.2026).
        self.assertEqual(rules.STAGE_CODES, ('contacts', 'responses', 'in_work', 'invited_office', 'online_interview',
                                             'invited_training', 'refused', 'on_training', 'on_line', 'dropped', 'hired',
                                             'no_response'))
        self.assertEqual(rules.STAGE_LABELS['no_response'], 'Не отвечает звонок/чат')
        self.assertEqual(rules.STAGE_LABELS['online_interview'], 'Собеседование онлайн')
        self.assertEqual(rules.TARGETS_FROM['no_response'], ['in_work', 'refused'])
        self.assertNotIn('no_response', rules.ASSIGNED_STAGES)          # без задач и без возврата в пул через месяц
        self.assertIn('no_response', rules.RELEASABLE_STAGES)
        self.assertIn('online_interview', rules.ASSIGNED_STAGES)        # закреплена, с задачами и возвратом в пул
        # Туда — сторож молчащих и «Не пришел» из «Приглашен в офис»; из «В работе» руками туда не уводят.
        self.assertEqual([src for (src, dst) in rules.TRANSITIONS if dst == 'no_response'], ['invited_office'])

    def test_no_response_after_48_hours(self):
        # Схема владельца 04.12.2026: «После 48 часов переходит на не ответивших» (до этого 72).
        self.assertEqual(rules.NO_RESPONSE_HOURS, 48)
        self.assertEqual([rules.hours_text(n) for n in (1, 2, 5, 11, 21, 22, 48, 72, 112)],
                         ['1 час', '2 часа', '5 часов', '11 часов', '21 час', '22 часа', '48 часов', '72 часа', '112 часов'])

    def test_interview_moment_is_the_planned_time_once_it_has_come(self):
        # «Пришел» часто отмечают позже визита: собеседование засчитывается в назначенное время; раньше него — сейчас.
        from datetime import datetime as dt
        now = dt(2026, 12, 4, 15, 0)
        self.assertEqual(rules.interview_moment(dt(2026, 12, 3, 11, 0), now), dt(2026, 12, 3, 11, 0))
        self.assertEqual(rules.interview_moment(dt(2026, 12, 4, 15, 0), now), now)
        self.assertEqual(rules.interview_moment(dt(2026, 12, 5, 10, 0), now), now)
        self.assertEqual(rules.interview_moment(None, now), now)
        self.assertEqual(rules.CONTACT_SUBSTAGES, ('dial', 'whatsapp', 'thinking'))
        self.assertEqual(rules.TOUCH_MARKS, {'dial': 'mark_dial', 'whatsapp': 'mark_whatsapp', 'no_answer': 'mark_no_answer',
                                             'thinking': 'mark_thinking'})
        self.assertEqual(rules.ANSWER_MARKS, ('mark_dial', 'mark_whatsapp', 'mark_thinking'))
        self.assertEqual(rules.INTERVIEW_LABELS, {'office': 'Собеседование в офисе', 'online': 'Собеседование онлайн'})

    def test_ten_days_is_a_category_next_to_seven(self):
        # «Отработал 10 дней» (SZOV-10) — категория тренера, а не этап: колонка доски и строка воронки сразу за
        # «Отработал 7 дней», карточка же остаётся в «7 днях» — поэтому в этапах и переходах её нет.
        self.assertNotIn('hired_10', rules.STAGE_CODES)
        self.assertEqual([code for code, _ in rules.BOARD_COLUMNS],
                         ['contacts', 'responses', 'in_work', 'invited_office', 'online_interview', 'invited_training',
                          'refused', 'on_training', 'on_line', 'dropped', 'hired', 'hired_10', 'no_response'])
        self.assertEqual(dict(rules.BOARD_COLUMNS)['hired_10'], 'Отработал 10 дней')
        self.assertEqual(rules.FUNNEL_STAGES[-2:], ('hired', 'hired_10'))
        self.assertEqual(rules.FUNNEL_LABELS['hired_10'], 'Отработал 10 дней')
        self.assertNotIn('hired_10', [dst for (_src, dst) in rules.TRANSITIONS])
        # «Отработал 7 дней» руками тоже не ставится — только система по сменам.
        self.assertNotIn('hired', [dst for (_src, dst) in rules.TRANSITIONS])

    def test_whatsapp_repeat_only_after_72_hours(self):
        # Владелец 23.11.2026: новая карточка «повторно» по сообщению WhatsApp — только через 72 часа после закрытия.
        from datetime import datetime as dt, timedelta as td
        closed = dt(2026, 11, 20, 12, 35)
        self.assertEqual(rules.WA_REPEAT_AFTER_HOURS, 72)
        self.assertFalse(rules.wa_repeat_allowed(closed, closed + td(hours=2)))
        self.assertFalse(rules.wa_repeat_allowed(closed, closed + td(hours=72) - td(seconds=1)))
        self.assertTrue(rules.wa_repeat_allowed(closed, closed + td(hours=72)))
        self.assertTrue(rules.wa_repeat_allowed(None, closed))           # закрытия не было — как раньше

    def test_shift_credits_one_decision_for_seven_and_ten(self):
        """Логика SZOV-10 буквально: 7 смен — «7 дней»; 10 — обе; 8 — рекрутеру 7, тренеру ничего; недобор до 10 не
        отклоняет «7 дней»; раз засчитанное не повторяется."""
        credits = rules.shift_credits
        self.assertEqual(credits('on_line', None, 6), [])
        self.assertEqual(credits('on_line', None, 7), ['hired'])
        self.assertEqual(credits('on_line', None, 8), ['hired'])
        self.assertEqual(credits('on_line', None, 9), ['hired'])
        self.assertEqual(credits('on_line', None, 10), ['hired', 'hired_10'])     # обе за один пересчёт
        self.assertEqual(credits('on_line', None, 12), ['hired', 'hired_10'])
        self.assertEqual(credits('hired', None, 8), [])                          # 7 уже засчитано, до 10 не дошёл
        self.assertEqual(credits('hired', None, 10), ['hired_10'])
        self.assertEqual(credits('hired', '2026-11-23 12:12', 11), [])           # 10 уже засчитано
        for stage in ('on_training', 'dropped', 'refused', 'in_work', None):
            self.assertEqual(credits(stage, None, 15), [], stage)                # только линия и «7 дней»
        self.assertEqual((rules.SHIFTS_TO_HIRE, rules.SHIFTS_FOR_TRAINER), (7, 10))

    def test_thinking_comes_after_the_interview(self):
        # Владелец 07.12.2026: «Кнопку думает нужно поставить после собеседования, потому что оператор обдумывает решение
        # после собеса». «Думает» — подстатус «Приглашен в офис» и «Собеседование онлайн», не статус связи «В работе».
        self.assertNotIn('thinking', rules.SUBSTAGE_LABELS['in_work'])
        self.assertEqual(rules.SUBSTAGE_LABELS['invited_office']['thinking'], 'Думает')
        self.assertEqual(rules.SUBSTAGE_LABELS['online_interview']['thinking'], 'Думает')
        self.assertEqual(rules.THINKING_STAGES, ('invited_office', 'online_interview'))
        self.assertEqual(rules.HELD_SUBSTAGE, {'invited_office': 'came', 'online_interview': 'done'})
        self.assertFalse(rules.substage_allowed('in_work', 'thinking'))
        # Ставят только после собеседования и записанного итога.
        office = {'stage': 'invited_office', 'substage': 'came', 'interview_result': 'Подходит'}
        online = {'stage': 'online_interview', 'substage': 'done', 'interview_result': 'Берём'}
        self.assertIsNone(rules.thinking_problem(office))
        self.assertIsNone(rules.thinking_problem(online))
        self.assertIsNone(rules.thinking_problem(dict(office, substage='thinking')))
        self.assertEqual(rules.thinking_problem(dict(office, substage='expected')), 'Сначала отметьте «Пришел»')
        self.assertEqual(rules.thinking_problem(dict(office, substage='no_show')), 'Сначала отметьте «Пришел»')
        self.assertEqual(rules.thinking_problem(dict(office, interview_result='  ')), 'Сначала запишите итог собеседования')
        self.assertEqual(rules.thinking_problem(dict(online, substage='expected', interview_result=None)),
                         'Сначала запишите итог собеседования онлайн')
        for stage in ('in_work', 'invited_training', 'responses'):
            self.assertIn('после собеседования', rules.thinking_problem({'stage': stage, 'interview_result': 'x'}), stage)
        # Решил — на обучение прямо из «Думает»; в «Не отвечает звонок/чат» думающего не отправить.
        trainee = {'full_name': 'Ахметова Асель', 'birth_date': '2001-03-12', 'group_id': 1}
        rules.check_transition(dict(office, substage='thinking', recruiter_id=7), 'invited_training', {'owner'}, payload=trainee)
        rules.check_transition(dict(online, substage='thinking', recruiter_id=7), 'invited_training', {'owner'}, payload=trainee)
        with self.assertRaises(rules.TransitionError) as caught:
            rules.check_transition(dict(office, substage='thinking'), 'no_response', {'owner'}, payload={})
        self.assertEqual(caught.exception.code, 'HIRING_ALREADY_CAME')
        rules.check_transition(dict(office, substage='thinking'), 'refused', {'owner'},
                               payload={'initiator': 'candidate', 'reason_id': 3})
        # Выгрузка подписывает «Думает» и у карточек «В работе», отмеченных 05–07.12.2026.
        self.assertEqual(rules.substage_label('in_work', 'thinking'), 'Думает')
        self.assertEqual(rules.substage_label('invited_office', 'thinking'), 'Думает')
        self.assertEqual(rules.substage_label('in_work', 'dial'), 'Дозвон')
        self.assertIsNone(rules.substage_label('in_work', None))

    def test_thinking_marked_in_work_before_the_move_stays_until_the_candidate_decides(self):
        # «Думает» «В работе» (05–07.12.2026) у уже отмеченных карточек: кандидат на связи, но не решил. Наше сообщение и
        # звонок, где он ответил, отметку не снимают; недозвон — снимает: дальше, как у всех, срок молчания.
        self.assertEqual(rules.call_substage('thinking', True), 'thinking')
        self.assertEqual(rules.call_substage('thinking', False), 'no_answer')
        for current in (None, 'dial', 'whatsapp', 'no_answer'):
            self.assertEqual(rules.call_substage(current, True), 'dial', current)
            self.assertEqual(rules.call_substage(current, False), 'no_answer', current)
        self.assertEqual([rules.our_message_substage(s) for s in (None, 'dial', 'whatsapp', 'no_answer', 'thinking')],
                         ['whatsapp', 'whatsapp', 'whatsapp', 'no_answer', 'thinking'])
        # Решил — приглашают прямо из «Думает», как после дозвона.
        card = {'stage': 'in_work', 'substage': 'thinking', 'recruiter_id': 7}
        rules.check_transition(card, 'invited_office', {'owner'}, payload={'office_visit_at': '2026-12-07T10:00'})
        rules.check_transition(card, 'online_interview', {'owner'}, payload={})

    def test_substages_of_tz_4_1(self):
        self.assertEqual([c for c, _ in rules.SUBSTAGES['in_work']], ['dial', 'no_answer', 'whatsapp'])
        self.assertEqual([c for c, _ in rules.SUBSTAGES['invited_office']], ['expected', 'came', 'no_show', 'thinking'])
        self.assertEqual(rules.SUBSTAGES['online_interview'],
                         (('expected', 'Ожидается'), ('done', 'Проведено'), ('thinking', 'Думает')))
        self.assertEqual([c for c, _ in rules.SUBSTAGES['refused']], ['ours', 'candidate'])
        self.assertEqual([c for c, _ in rules.SUBSTAGES['dropped']], ['self', 'we'])
        self.assertTrue(rules.substage_allowed('in_work', None))
        self.assertFalse(rules.substage_allowed('refused', None))
        self.assertFalse(rules.substage_allowed('in_work', 'came'))

    def test_targets_follow_tz_4_2(self):
        # Схема владельца 04.12.2026: после дозвона — офис или собеседование онлайн; в группу — только после них.
        self.assertEqual(rules.TARGETS_FROM['in_work'], ['invited_office', 'online_interview', 'refused'])
        self.assertEqual(rules.TARGETS_FROM['invited_office'], ['invited_training', 'refused', 'no_response'])
        self.assertEqual(rules.TARGETS_FROM['online_interview'], ['invited_training', 'refused'])
        self.assertEqual(rules.FUNNEL_STAGES, ('in_work', 'dialed', 'invited_office', 'online_interview', 'invited_training',
                                               'on_training', 'on_line', 'hired', 'hired_10'))
        # Офис и онлайн — два пути из одной точки: оба считаются от дозвона, обучение — от прошедших любой из них.
        counts = {'dialed': 10, 'invited_office': 4, 'online_interview': 5, 'invited_any': 8, 'invited_training': 6}
        self.assertEqual(rules.funnel_previous_count('invited_office', 10, counts), 10)
        self.assertEqual(rules.funnel_previous_count('online_interview', 4, counts), 10)
        self.assertEqual(rules.funnel_previous_count('invited_training', 5, counts), 8)
        self.assertEqual(rules.funnel_previous_count('on_training', 6, counts), 6)
        # «Отказ» — с каждого этапа до обучения, на обучении и на линии — «Отсев» (владелец 04.12.2026: «Отказ должен
        # быть доступной кнопкой на каждом этапе воронки»).
        for stage in ('in_work', 'invited_office', 'online_interview', 'invited_training', 'no_response'):
            self.assertIn('refused', rules.TARGETS_FROM[stage], stage)
        for stage in ('on_training', 'on_line'):
            self.assertIn('dropped', rules.TARGETS_FROM[stage], stage)
        self.assertEqual(rules.TARGETS_FROM['on_line'], ['dropped'])   # «Отработал 7 дней» — сам, по сменам
        self.assertEqual(rules.TARGETS_FROM['refused'], ['in_work'])
        self.assertNotIn('hired', rules.TARGETS_FROM)

    def test_reasons_seed_is_the_tz_lists(self):
        self.assertEqual(len(rules.SEED_REASONS['refusal_ours']), 10)
        self.assertEqual(len(rules.SEED_REASONS['refusal_candidate']), 9)
        self.assertEqual(len(rules.SEED_REASONS['drop_self']), 6)
        self.assertEqual(len(rules.SEED_REASONS['drop_we']), 5)
        self.assertIn(rules.REASON_NO_SHOW_OFFICE, rules.SEED_REASONS['refusal_candidate'])
        self.assertIn(rules.REASON_NO_CONTACT, rules.SEED_REASONS['refusal_candidate'])
        for names in rules.SEED_REASONS.values():
            self.assertEqual(names[-1], 'Другое')

    def test_sources_seed(self):
        codes = [code for code, *_ in rules.SEED_SOURCES]
        self.assertEqual(codes[:6], ['hh', 'kaspi', 'olx', 'target', 'manual', 'referral'])
        self.assertEqual({kind for _c, _n, kind, _p in rules.SEED_SOURCES}, {'responses', 'contacts'})

    def test_source_colors_match_the_interface(self):
        # Владелец 20.11.2026: каналы слиты с источниками, цвет — у источника; стартовые цвета — его слова о каналах
        # 09.11.2026: Таргет — синий, hh — красный, Каспи — розовый.
        self.assertEqual(rules.SEED_SOURCE_COLORS, {'target': 'blue', 'hh': 'red', 'kaspi': 'pink'})
        self.assertTrue(set(rules.SEED_SOURCE_COLORS.values()) <= set(rules.SOURCE_COLORS))
        self.assertTrue(set(rules.SEED_SOURCE_COLORS) <= {code for code, *_ in rules.SEED_SOURCES})
        # «Таргет» ставится сам по коду источника (владелец 09.11.2026).
        self.assertEqual(rules.SOURCE_TARGET, 'target')
        # Цвет проверяет сервер, рисует интерфейс — коды палитры одни и те же и в том же порядке.
        meta = (ROOT / 'src' / 'components' / 'hiring' / 'hiringMeta.js').read_text(encoding='utf-8')
        block = re.search(r'export const SOURCE_COLORS = \{(.*?)\n\};', meta, re.S).group(1)
        self.assertEqual(tuple(re.findall(r'^\s+(\w+): \{ label:', block, re.M)), rules.SOURCE_COLORS)

    def test_response_group_total_is_the_count_not_the_portion(self):
        """Число у группы «Откликов» — сколько всего (с отборами и периодом), а не сколько карточек пришло порцией; карточки
        группы — номерами, без копий; порядок — справочника, «Без источника» — последней, выключенный источник — с именем."""
        from hiring import routes
        cards = [{'id': 1, 'source_id': 4}, {'id': 2, 'source_id': 4}, {'id': 3, 'source_id': None}, {'id': 5, 'source_id': 7}]
        sources = [{'id': 1, 'name': 'HeadHunter', 'color': 'red', 'is_active': True},
                   {'id': 7, 'name': 'Старый', 'color': 'teal', 'is_active': False},
                   {'id': 4, 'name': 'Таргет', 'color': 'blue', 'is_active': True}]
        groups = routes.response_groups(cards, {None: 1, 4: 198, 7: 1}, sources)
        self.assertEqual([(g['name'], g['color'], g['total'], g['card_ids']) for g in groups],
                         [('Старый', 'teal', 1, [5]), ('Таргет', 'blue', 198, [1, 2]), ('Без источника', None, 1, [3])])
        self.assertEqual(routes._source_ids_arg('4, 10,abc,none,99999999999,-1'), ([4, 10], True))
        self.assertEqual(routes._source_ids_arg('-'), ([], False))

    def test_invited_columns_by_day(self):
        """Владелец 24.11.2026: «Приглашен в офис» и «Приглашен на обучение» — по дням «начиная от сегодня», «прошлые дни
        должны уходить вниз». День — дата визита и старт группы; сегодня и дальше по порядку, ниже прошедшие от вчерашнего,
        без даты — последней; число у дня — сколько всего, а не порция; карточки — номерами."""
        from datetime import date
        from hiring import routes
        today = date(2026, 11, 24)
        self.assertEqual(rules.DATED_STAGES, ('invited_office', 'online_interview', 'invited_training'))
        # «Собеседование онлайн» — по дням своего времени; время ещё не назначили — без даты.
        self.assertEqual(rules.board_day({'stage': 'online_interview', 'online_at': datetime(2026, 11, 26, 15, 0),
                                          'office_visit_at': datetime(2026, 11, 20, 10, 0)}), date(2026, 11, 26))
        self.assertIsNone(rules.board_day({'stage': 'online_interview', 'online_at': None}))
        self.assertEqual(rules.board_day({'stage': 'invited_office', 'office_visit_at': datetime(2026, 11, 25, 14, 0)}),
                         date(2026, 11, 25))
        self.assertEqual(rules.board_day({'stage': 'invited_training', 'group_start_date': date(2026, 11, 30),
                                          'office_visit_at': datetime(2026, 11, 20, 10, 0)}), date(2026, 11, 30))
        self.assertIsNone(rules.board_day({'stage': 'invited_office', 'office_visit_at': None}))
        self.assertIsNone(rules.board_day({'stage': 'invited_training', 'group_start_date': None}))
        self.assertIsNone(rules.board_day({'stage': 'in_work', 'office_visit_at': datetime(2026, 11, 25, 14, 0)}))
        days = [date(2026, 11, 20), None, date(2026, 11, 26), today, date(2026, 11, 23), date(2026, 11, 25)]
        self.assertEqual(rules.day_order(days, today), [today, date(2026, 11, 25), date(2026, 11, 26), date(2026, 11, 23),
                                                        date(2026, 11, 20), None])
        self.assertEqual(rules.day_order([], today), [])
        cards = [{'id': 1, 'stage': 'invited_office', 'office_visit_at': datetime(2026, 11, 24, 9, 30)},
                 {'id': 2, 'stage': 'invited_office', 'office_visit_at': datetime(2026, 11, 23, 16, 0)},
                 {'id': 3, 'stage': 'invited_office', 'office_visit_at': datetime(2026, 11, 24, 15, 0)}]
        groups = routes.day_groups(cards, {date(2026, 11, 23): 1, today: 2, date(2026, 11, 27): 4, None: 1}, today)
        self.assertEqual([(g['day'], g['total'], g['card_ids']) for g in groups],
                         [('2026-11-24', 2, [1, 3]), ('2026-11-27', 4, []), ('2026-11-23', 1, [2]), (None, 1, [])])
        self.assertEqual(routes._days_arg('2026-11-24, 2026-02-30,abc,none,2026-11-25'),
                         ([date(2026, 11, 24), date(2026, 11, 25)], True))
        self.assertEqual(routes._days_arg('-'), ([], False))
        self.assertEqual(routes._days_arg(None), ([], False))
        # Перенесённое обучение (24.11.2026) — в колонке по своей дате кандидата, а не по старту группы.
        self.assertEqual(rules.board_day({'stage': 'invited_training', 'group_start_date': date(2026, 11, 25),
                                          'training_date': date(2026, 11, 27)}), date(2026, 11, 27))

    def test_period_basis_switch(self):
        """Владелец 07.12.2026: «Переключатель у дат» — колонки после «Откликов» по дню взятия (как с 26.11.2026) или по дню
        отклика. Незнакомое и пустое — по дню взятия: старая страница параметра не шлёт, и доска не меняется."""
        self.assertEqual(rules.PERIOD_BASES, ('taken', 'received'))
        self.assertEqual(rules.period_basis('received'), rules.PERIOD_BY_RECEIVED)
        self.assertEqual(rules.period_basis(' Received '), rules.PERIOD_BY_RECEIVED)
        for junk in (None, '', 'taken', 'мусор', 1, 'received_at'):
            self.assertEqual(rules.period_basis(junk), rules.PERIOD_BY_TAKEN, junk)

    def test_reschedule_reasons_and_feed_line(self):
        """Владелец 24.11.2026: причины переноса — «форс-мажор, поменялись планы, учёба, другое с комментом»; строка ленты
        говорит, с какой даты на какую и почему."""
        from datetime import date
        self.assertEqual(rules.RESCHEDULE_REASONS, (('force_majeure', 'Форс-мажор'), ('plans', 'Поменялись планы'),
                                                    ('study', 'Учёба'), ('other', 'Другое')))
        self.assertEqual(rules.RESCHEDULE_NEEDS_COMMENT, ('other',))
        self.assertEqual(rules.reschedule_text('invited_office', datetime(2026, 11, 25, 10, 0), datetime(2026, 11, 27, 14, 30), 'plans'),
                         'Визит перенесён: 25.11 10:00 → 27.11 14:30 · Поменялись планы')
        self.assertEqual(rules.reschedule_text('invited_training', date(2026, 11, 23), date(2026, 11, 25), 'other', 'Сессия'),
                         'Обучение перенесено: 23.11 → 25.11 · Другое\nСессия')
        # В другую группу (владелец 05.12.2026) — и в тот же день: видно, из какой группы в какую.
        self.assertEqual(rules.reschedule_text('invited_training', date(2026, 12, 7), date(2026, 12, 7), 'plans',
                                               groups=('ОАК 11:00', 'ОАК 15:00')),
                         'Обучение перенесено: 07.12, «ОАК 11:00» → 07.12, «ОАК 15:00» · Поменялись планы')
        self.assertEqual(rules.reschedule_text('invited_office', None, datetime(2026, 11, 27, 9, 0), 'study'),
                         'Визит перенесён: — → 27.11 09:00 · Учёба')
        # Собеседованию онлайн время назначают и позже приглашения — это не перенос, причины нет.
        self.assertEqual(rules.reschedule_text('online_interview', None, datetime(2026, 12, 5, 15, 0), None),
                         'Собеседование онлайн назначено: 05.12 15:00')
        self.assertEqual(rules.reschedule_text('online_interview', datetime(2026, 12, 5, 15, 0), datetime(2026, 12, 6, 11, 30), 'plans'),
                         'Собеседование онлайн перенесено: 05.12 15:00 → 06.12 11:30 · Поменялись планы')
        # Подписи ленты на экране — те же коды причин, что у сервера (экран берёт их из меты раздела).
        meta = (ROOT / 'src' / 'components' / 'hiring' / 'hiringMeta.js').read_text(encoding='utf-8')
        block = re.search(r'export const SYSTEM_TOUCH_LABELS = \{(.*?)\n\};', meta, re.S).group(1)
        self.assertIn("%s: 'Перенос даты'," % rules.TOUCH_RESCHEDULED, block)
        # Цепочка кнопок (схема владельца 04.12.2026): у отметок статуса связи, «Пришел», «Не пришел», итога и «Думает»
        # после собеседования (07.12.2026) в ленте — свои подписи; коды — те же, что пишет сервер.
        labelled = set(re.findall(r'(\w+): \'', block))
        self.assertEqual(labelled, {rules.TOUCH_RESCHEDULED, rules.TOUCH_VACANCY, *rules.TOUCH_MARKS.values(), rules.TOUCH_CAME,
                                    rules.TOUCH_CAME_UNDONE, rules.TOUCH_NO_SHOW, rules.TOUCH_RESULT, rules.TOUCH_ACCOUNT,
                                    rules.TOUCH_THINKING, rules.TOUCH_THINKING_UNDONE, rules.TOUCH_GROUP_MOVED,
                                    rules.TOUCH_RENAMED, rules.TOUCH_ATTESTATION})

    def test_channels_are_gone_from_code(self):
        """Понятия «Канал» больше нет (владелец 20.11.2026): ни ручек, ни меток в карточке, ни раздела настроек."""
        ui = ROOT / 'src' / 'components' / 'hiring'
        for path in [*ui.glob('*.jsx'), *ui.glob('*.js'), *(ROOT / 'hiring').glob('*.py')]:
            text = path.read_text(encoding='utf-8')
            if path.name == 'schema.py':      # таблица и колонка остаются следом слияния — только там
                continue
            self.assertNotRegex(text, r'channel_id|channel_name|channel_color|ChannelPill|/channels|list_channels', path.name)


class ChatsWindowInterfaceTests(unittest.TestCase):
    """23.11.2026: в «Чатах» — отбор кандидатов по статусам, и окно на весь экран без внешнего контейнера со своей
    прокруткой страницы. Поведение отбора проверяет tests/test_hiring_postgres.py (wa_chats с stages)."""

    @classmethod
    def setUpClass(cls):
        ui = ROOT / 'src' / 'components' / 'hiring'
        cls.view = (ui / 'HiringView.jsx').read_text(encoding='utf-8')
        cls.chats = (ui / 'ChatsTab.jsx').read_text(encoding='utf-8')
        cls.css = (ui / 'hiringChats.css').read_text(encoding='utf-8')

    def test_status_filter_goes_to_the_list_request(self):
        self.assertIn("stages: stages.length ? stages.join(',') : undefined", self.chats)
        self.assertIn('options={stageOptions}', self.chats)
        self.assertIn('placeholder="Все статусы"', self.chats)
        # Счётчик «Ждут ответа» на вкладке раздела — по всем чатам: отбор по статусам его не трогает.
        self.assertIn("if (params.mode === 'all' && !params.q && !params.stages) onWaiting?.(", self.chats)
        self.assertIn("{active === 'chats' && <ChatsTab {...shared}", self.view)   # boot — в shared

    def test_full_screen_only_for_chats_and_only_on_computer(self):
        self.assertIn("boot && current === 'chats' ? ' hiring-screen-chats' : ''", self.view)
        self.assertIn('body:not(.mobile-shell) .main-content:has(> .hiring-screen-chats) {', self.css)
        rules_text = self.css[self.css.index('body:not(.mobile-shell) .main-content'):]
        for prop in ('padding: 0;', 'overflow: hidden;', 'height: 100vh;'):
            self.assertIn(prop, rules_text[:rules_text.index('}')])
        # Телефон — как было: своя высота окна под оболочкой.
        self.assertIn('body.mobile-shell .hiring-chats {', self.css)
        self.assertNotIn('body.mobile-shell .main-content', self.css)


class GroupsAndBoardInterfaceTests(unittest.TestCase):
    """Владелец 18.11.2026: тренер ведёт группы с вместимостью, рекрутер при приглашении видит свободные места;
    полоса прокрутки под доской тонкая до наведения, «Взять в работу» — маленькая кнопка в углу карточки."""

    @classmethod
    def setUpClass(cls):
        ui = ROOT / 'src' / 'components' / 'hiring'
        cls.view = (ui / 'HiringView.jsx').read_text(encoding='utf-8')
        cls.board = (ui / 'BoardTab.jsx').read_text(encoding='utf-8')
        cls.sheet = (ui / 'CardSheet.jsx').read_text(encoding='utf-8')
        cls.settings = (ui / 'SettingsTab.jsx').read_text(encoding='utf-8')
        cls.groups = (ui / 'GroupsTab.jsx').read_text(encoding='utf-8')
        cls.meta = (ui / 'hiringMeta.js').read_text(encoding='utf-8')
        cls.hh_integration = (ui / 'HhIntegration.jsx').read_text(encoding='utf-8')
        cls.styles = (ROOT / 'src' / 'styles.css').read_text(encoding='utf-8')

    def test_hh_auto_response_wiring(self):
        """Владелец 07.12.2026: «интеграция передавала признак Автоотклик» — плашка на карточке доски и в шапке карточки
        (код с сервера — hh_auto_response; подписи одни с сервером); «выключить получение авто откликов в настройках
        вакансии» — выбор у отслеживаемой вакансии hh, только у сервера, который его знает."""
        self.assertIn("export const HH_AUTO_RESPONSE_LABELS = { AUTO_RESPONSE: '%s', AUTO_RESPONSE_HH_PRO: '%s' };"
                      % (hh.AUTO_RESPONSES['AUTO_RESPONSE'], hh.AUTO_RESPONSES['AUTO_RESPONSE_HH_PRO']), self.meta)
        tile = ('{hhAutoResponseLabel(card.hh_auto_response) && (', '<Pill tone="amber" title={HH_AUTO_RESPONSE_HINTS[card.hh_auto_response]}>'
                '{hhAutoResponseLabel(card.hh_auto_response)}</Pill>')
        for source in (self.board, self.sheet):
            for piece in tile:
                self.assertIn(piece, source)
        self.assertIn("{state === 'on' && typeof v.auto_responses === 'boolean' && (", self.hh_integration)
        self.assertIn('<IosSegmented size="xs" value={v.auto_responses ? \'on\' : \'off\'} options={HH_AUTO_RESPONSE_OPTIONS}',
                      self.hh_integration)
        self.assertIn("save(v, { on: true, vacancy_id: v.vacancy_id || null, auto_responses: value === 'on' });", self.hh_integration)
        self.assertIn('<IosHint text={HH_AUTO_RESPONSES_HINT} label="Что такое автоотклик" />', self.hh_integration)

    def test_trainee_vacancy_wiring(self):
        """Владелец 17.12.2026: тренер меняет вакансию стажёра — в журнале группы и в карточке, одной ручкой; этапы и код
        строки ленты — одни с сервером."""
        ui = ROOT / 'src' / 'components' / 'hiring'
        journal = (ui / 'GroupJournal.jsx').read_text(encoding='utf-8')
        routes = (ROOT / 'hiring' / 'routes.py').read_text(encoding='utf-8')
        self.assertIn("export const VACANCY_STAGES = [%s];" % ', '.join("'%s'" % stage for stage in rules.VACANCY_STAGES), self.meta)
        self.assertIn("%s: 'Вакансия'," % rules.TOUCH_VACANCY, self.meta)
        self.assertIn("canChangeVacancyRow(row, journal) && { key: 'vacancy', label: 'Сменить вакансию', onSelect: () => setRehiring(row) },", journal)
        self.assertIn('await api.put(`/cards/${row.card_id}/vacancy`, { vacancy_id: vacancyId });', journal)
        self.assertIn('await api.put(`/cards/${card.id}/vacancy`, { vacancy_id: vacancyId });', self.sheet)
        self.assertIn("(isOwnerOrLead || actor.includes('trainer'));", self.sheet)
        self.assertIn("@hiring_route('/cards/<int:card_id>/vacancy', methods=('PUT',))", routes)
        self.assertIn("'trainee_vacancy': True,", routes)

    def test_vacancy_changed_text(self):
        self.assertEqual(rules.vacancy_changed_text('Тех. поддержка', 'Продажи', 'Отдел продаж'),
                         'Вакансия: «Тех. поддержка» → «Продажи», отдел — «Отдел продаж»')
        self.assertEqual(rules.vacancy_changed_text(None, 'Продажи'), 'Вакансия: не указана → «Продажи»')

    def test_hh_vacancy_waits_for_choice_and_pool_is_cleared_with_confirmation(self):
        """Владелец 17.12.2026: новая вакансия hh — «только после включения и выбора вакансии»: у включённой без вакансии
        iCORE строка говорит, что отклики не идут. «Убрать» и «Перенести прежние» — через подтверждение, «Убрать» — с
        ожиданием; обе ручки те, что есть на сервере."""
        source = self.hh_integration
        self.assertIn("{state === 'wait' && (", source)
        self.assertIn("{state === 'off' && v.pool > 0 && !pending[v.id] && (", source)
        self.assertIn("await api.post(`/integrations/hh/vacancies/${vacancy.id}/${kind}`);", source)
        self.assertIn("onClick={() => setAsking({ kind: 'clear', vacancy: v })}", source)
        self.assertIn("onClick={() => setAsking({ kind: 'previous', vacancy: v })}", source)
        self.assertIn('danger busy={busy} holdSeconds={CLEAR_HOLD}', source)
        routes = (ROOT / 'hiring' / 'routes.py').read_text(encoding='utf-8')
        for kind in ('clear', 'previous'):
            self.assertIn("@hiring_route('/integrations/hh/vacancies/<vacancy_key>/%s', methods=('POST',))" % kind, routes)

    def test_capacity_limit_is_one_for_server_and_interface(self):
        self.assertIn('export const GROUP_CAPACITY_MAX = %d;' % rules.GROUP_CAPACITY_MAX, self.meta)

    def test_groups_tab_for_trainer_and_lead(self):
        self.assertIn("import GroupsTab from './GroupsTab';", self.view)
        self.assertIn("{active === 'groups' && <GroupsTab {...shared} />}", self.view)
        # Набор и порядок вкладок — hiringTabs (поведение проверяет tests/hiring_meta.test.mjs).
        self.assertIn('const tabs = useMemo(() => hiringTabs(caps), [caps]);', self.view)
        # Группы — одним местом: из «Настроек» они ушли во вкладку.
        self.assertNotIn("value: 'groups'", self.settings)
        self.assertNotIn('GroupsSection', self.settings)
        # Тренера и отдел группе назначает руководитель — поля только у него (сервер проверяет то же); тело запроса —
        # groupRequestBody, шаг степпера — stepCapacity (оба проверены node-тестами).
        self.assertIn('{lead && (', self.groups)
        self.assertIn("api.get('/people/search')", self.groups)
        self.assertIn('if (!lead) return undefined;', self.groups)
        self.assertIn('const body = groupRequestBody(form, { lead });', self.groups)
        self.assertEqual(self.groups.count('onChange(stepCapacity(value, '), 2)
        self.assertIn('onClick={() => onOpen(group)}', self.groups)
        # «Новая группа» — только тем, кто вправе заводить группы; места перечитываются при изменении карточек.
        self.assertIn('{caps.create_groups && (', self.groups)
        self.assertIn('useEffect(() => { load(); }, [load, version]);', self.groups)
        self.assertIn("if (codeOf(error) === 'HIRING_CAPACITY_BELOW_TAKEN') onStale(group?.id);", self.groups)

    def test_card_is_read_only_for_reader(self):
        # Тренер в чужой карточке только читает: поля комментария нет (сервер его и не примет). «Обновить из статусов»
        # нет ни у кого: смены и обе категории система считает сама (SZOV-10).
        self.assertIn('const readOnly = Boolean(data?.read_only);', self.sheet)
        self.assertEqual(self.sheet.count('{!readOnly && ('), 1)
        self.assertNotIn('shifts/sync', self.sheet)
        self.assertNotIn('Обновить из статусов', self.sheet)
        self.assertNotIn("setMove('hired')", self.sheet)
        self.assertIn('placeholder="Комментарий в ленту"', self.sheet[self.sheet.index('{!readOnly && ('):])
        # Рекрутер в отборе доски — и тренеру: он читает всю воронку.
        self.assertIn('{(caps.lead || caps.read_all) && (', self.board)

    def test_recruiter_sees_free_seats_when_inviting(self):
        self.assertIn("api.get('/groups', { pick: 1 })", self.sheet)
        self.assertIn("const picker = usePickGroups(api, boot, open && target === 'invited_training');", self.sheet)
        self.assertIn("<GroupChoice picker={picker} value={form.group_id} onChange={set('group_id')} locked={Boolean(traineeIssue)} card={card} />",
                      self.sheet)
        # Полная группа погашена; своя группа при переносе («сейчас здесь») выбирается всегда.
        self.assertIn('return { group, seats, here, disabled: !here && seats.full, started: section.started };', self.sheet)
        self.assertIn('disabled={disabled || locked}', self.sheet)
        self.assertIn("if (codeOf(error) === 'HIRING_GROUP_FULL') {", self.sheet)
        self.assertIn('picker.markFull(payload.group_id);', self.sheet)
        self.assertIn("setForm((f) => ({ ...f, group_id: '' }));", self.sheet)
        # Места не загрузились — честная пометка и «Повторить». Окно с группами шире обычного, своей прокрутки у списка нет
        # (владелец 05.12.2026: «окно выбора группы надо сделать по больше»).
        self.assertIn('{picker.stale && (', self.sheet)
        self.assertIn("const GROUP_MODAL_WIDTH = 'max-w-2xl';", self.sheet)
        self.assertIn('maxWidth={wide ? GROUP_MODAL_WIDTH : undefined}', self.sheet)
        self.assertNotIn('sm:max-h-[272px]', self.sheet)
        self.assertNotIn("boot.dictionaries?.groups || []).filter((g) => g.status === 'active');\n    const kind", self.sheet)

    def test_reschedule_training_into_another_group_wiring(self):
        """Владелец 05.12.2026: «при переносе кандидата хотелось бы иметь возможность открыть доступные группы и
        самостоятельно выбрать нужную дату, время и направление, в которое мы его перезаписываем». Окно переноса обучения —
        тот же список групп (своя — «сейчас здесь»), дата — старт выбранной группы; сервер без переноса в группу — окно
        прежнее."""
        from hiring import routes
        self.assertIn("'reschedule_group': True,", (ROOT / 'hiring' / 'routes.py').read_text(encoding='utf-8'))
        self.assertTrue(hasattr(routes, 'build_hiring_blueprint'))
        self.assertIn('export const rescheduleGroupReady = (boot) => Boolean(boot?.meta?.reschedule_group);', self.meta)
        self.assertIn("const withGroups = kind.stage === 'invited_training' && rescheduleGroupReady(boot);", self.sheet)
        self.assertIn('const picker = usePickGroups(api, boot, open && withGroups);', self.sheet)
        self.assertIn('<GroupChoice picker={picker} value={form.group_id} onChange={pickGroup} currentId={kind.group} card={card} />',
                      self.sheet)
        self.assertIn('maxWidth={withGroups ? GROUP_MODAL_WIDTH : undefined}', self.sheet)
        self.assertIn("if (what.stage === 'invited_training' && form.group_id) body.group_id = Number(form.group_id);", self.meta)
        # Группа «не того» направления подписана в списке.
        self.assertIn('другое направление', self.sheet)

    def test_trainee_name_and_birth_date_before_the_group_wiring(self):
        """Владелец 04.12.2026: «в момент перевода карточки сразу указать ФИО стажера и дату рождения только после чего
        выбирается группа». Окно перевода: поля стажёра, группа заперта до них; сервер без шага — окно прежнее."""
        self.assertIn('export const traineeStepReady = (boot) => Number(boot?.meta?.flow) >= FLOW_TRAINEE;', self.meta)
        self.assertIn("const traineeStep = target === 'invited_training' && traineeStepReady(boot);", self.sheet)
        self.assertIn("const traineeIssue = traineeStep ? traineeProblem(form, todayIso(), { birthOptional }) : '';", self.sheet)
        self.assertIn("if (traineeIssue) { toast(traineeIssue, 'error'); return; }", self.sheet)
        self.assertIn('if (traineeStep) { payload.full_name = traineeName(form.full_name); payload.birth_date = birthDateIso(form.birth) || null; }',
                      self.sheet)
        self.assertIn("full_name: card?.full_name || '', birth: card?.birth_date ? fullDate(card.birth_date) : '' };", self.sheet)
        self.assertIn('<BirthDateField id="hiring-trainee-birth" value={form.birth}', self.sheet)
        self.assertIn('Группа выбирается после ФИО и даты рождения', self.sheet)
        # Поля стажёра стоят в окне раньше группы.
        self.assertLess(self.sheet.index('{traineeStep && ('), self.sheet.index("{target === 'invited_training' && ("))
        # Границы возраста и подписи — одни у сервера и окна.
        self.assertIn('export const TRAINEE_AGE_MIN = %d;' % rules.TRAINEE_AGE_MIN, self.meta)
        self.assertIn('export const TRAINEE_AGE_MAX = %d;' % rules.TRAINEE_AGE_MAX, self.meta)
        self.assertIn("return 'Укажите ФИО стажёра: фамилию и имя';", self.meta)
        self.assertIn("'Укажите дату рождения стажёра';", self.meta)
        # Дата рождения необязательна, когда так говорит сервер (meta.birth_date_optional), — окно узнаёт его отметкой.
        self.assertIn('const birthOptional = traineeStep && birthDateOptional(boot);', self.sheet)
        self.assertIn("traineeProblem(form, todayIso(), { birthOptional })", self.sheet)
        self.assertIn('<Label required={!birthOptional} htmlFor="hiring-trainee-birth"', self.sheet)
        self.assertIn('payload.birth_date = birthDateIso(form.birth) || null;', self.sheet)
        # Дата рождения видна в карточке и правится в «Изменить карточку»; без телефона её не отдают.
        self.assertIn('{card.birth_date && <InfoRow label="Дата рождения">{fullDate(card.birth_date)} · {ageText(card.birth_date)}</InfoRow>}',
                      self.sheet)
        self.assertIn('if (withBirth) payload.birth_date = birthDateIso(form.birth) || null;', self.sheet)
        self.assertIn("data['birth_date'] = None", (ROOT / 'hiring' / 'routes.py').read_text(encoding='utf-8'))

    def test_transfer_between_groups_rules_and_wiring(self):
        """Владелец 07.12.2026: «удобно переводить стажеров между группами… со всеми отметками». Переводят приглашённых и
        учащихся; строка ленты называет обе группы и сколько отметок переехало; день до старта группы открыт только тем, у
        кого в нём уже стоит отметка (перевезённые). Экран зовёт ту же ручку, что объявляет сервер."""
        from datetime import date
        self.assertEqual(rules.TRANSFER_STAGES, ('invited_training', 'on_training'))
        self.assertEqual(rules.group_moved_text('ОАК 11:00', 'ОАК 15:00', 2),
                         'Переведён в группу «ОАК 15:00» из «ОАК 11:00» — с отметками журнала: 2')
        self.assertEqual(rules.group_moved_text('ОАК 11:00', 'ОАК 15:00', 0), 'Переведён в группу «ОАК 15:00» из «ОАК 11:00»')
        self.assertEqual(rules.group_moved_text(None, 'ОАК 15:00'), 'Переведён в группу «ОАК 15:00»')
        start = date(2026, 10, 22)
        self.assertTrue(rules.day_open_for(date(2026, 10, 22), start, False))
        self.assertTrue(rules.day_open_for(date(2026, 10, 23), start, False))
        self.assertFalse(rules.day_open_for(date(2026, 10, 21), start, False))
        self.assertTrue(rules.day_open_for(date(2026, 10, 21), start, True))
        self.assertTrue(rules.day_open_for(date(2026, 10, 21), None, False))
        journal = (ROOT / 'src' / 'components' / 'hiring' / 'GroupJournal.jsx').read_text(encoding='utf-8')
        routes_text = (ROOT / 'hiring' / 'routes.py').read_text(encoding='utf-8')
        self.assertIn("api.post(`/groups/${groupId}/transfer`, { card_id: row.card_id, to_group_id: Number(targetId) })", journal)
        self.assertIn("@hiring_route('/groups/<int:group_id>/transfer', methods=('POST',))", routes_text)
        self.assertIn("export { GROUP_MODAL_WIDTH, GroupChoice, usePickGroups };", self.sheet)
        self.assertIn("import { GROUP_MODAL_WIDTH, GroupChoice, usePickGroups } from './CardSheet';", journal)
        # Дни до старта, счётчик и «Все были» знают старт группы.
        for line in ('const counts = journalDayCounts(rows, current, start);', ') : cellMarkable(row, current, today, start) ? (',
                     "journalDayLine(rows, current, today, start) || 'Отметок пока нет'"):
            self.assertIn(line, journal)
        # После перевода места в карточках групп перечитываются.
        self.assertIn('boot={boot} onChanged={load}', self.groups)

    def test_journal_search_rule_is_the_same_on_server_and_screen(self):
        """Поиск по другим группам (владелец 07.12.2026: «если стажера поиск нашел в другой группе то будет кнопка
        перевести его в эту») ищет на сервере тем же правилом, что поиск по своей группе на экране (journalRowMatches): те же
        случаи, что в node-тесте, и те же пороги."""
        rows = [
            {'card_id': 1, 'candidate_no': 101, 'full_name': 'Ахметова Асель Сериковна', 'phone': '+77051234567', 'whatsapp': None},
            {'card_id': 2, 'candidate_no': 102, 'full_name': 'Сейтов Ерлан', 'phone': '+77779876543', 'whatsapp': '+77010001122'},
            {'card_id': 3, 'candidate_no': 12, 'full_name': 'Пётр Ёлкин', 'phone': None, 'whatsapp': None},
        ]
        ids = lambda query: [row['card_id'] for row in rows if rules.trainee_matches(row, query)]   # noqa: E731
        for query, want in (('', [1, 2, 3]), ('   ', [1, 2, 3]), ('асель', [1]), ('Асель Ахметова', [1]),
                            ('елкин петр', [3]), ('ахметова ерлан', []), ('8 705 123 45 67', [1]),
                            ('+7 (705) 123-45-67', [1]), ('705123', [1]), ('8705', [1]), ('987 65', [2]),
                            ('8 701 000', [2]), ('70', []), ('102', [2]), ('№ 12', [3]), ('12', [3]), ('Асель 705', [])):
            with self.subTest(query=query):
                self.assertEqual(ids(query), want)
        consts = dict(re.findall(r'export const (JOURNAL_\w+) = (\d+);', self.meta))
        self.assertEqual(int(consts['JOURNAL_PHONE_MIN_DIGITS']), rules.JOURNAL_PHONE_MIN_DIGITS)
        self.assertEqual(int(consts['JOURNAL_SEARCH_MIN_CHARS']), rules.JOURNAL_SEARCH_MIN_CHARS)
        self.assertEqual(rules.JOURNAL_SEARCH_LIMIT, 20)
        self.assertEqual([rules.journal_search_ready(q) for q in ('а', ' а ', 'ас', '7', '12', '')], [False, False, True, True, True, False])
        journal = (ROOT / 'src' / 'components' / 'hiring' / 'GroupJournal.jsx').read_text(encoding='utf-8')
        routes_text = (ROOT / 'hiring' / 'routes.py').read_text(encoding='utf-8')
        self.assertIn("api.get(`/groups/${groupId}/journal/search`, { q: asked })", journal)
        self.assertIn("@hiring_route('/groups/<int:group_id>/journal/search')", routes_text)
        # «Перевести сюда» — та же ручка перевода, без to_group_id: в эту группу.
        self.assertIn("api.post(`/groups/${groupId}/transfer`, { card_id: item.card_id })", journal)
        self.assertIn('Показаны первые 20 — уточните запрос', journal)

    def test_attestation_and_account_delete_wiring(self):
        """Владелец 10.12.2026: «Надо добавить возможность отметить сдал не сдал (с возможностью в дальнейшем поменять), так же
        у тренера должна быть возможность в любой момент удалить аккаунт стажера деактивировав его (обязательно с подтверждением с
        ожиданием 5 сек)». Правило строки ленты, проводка страницы к ручкам и отметки сервера, без которых страница нового не
        рисует."""
        self.assertEqual(rules.ATTESTATION_STAGES, ('on_training', 'on_line', 'hired', 'dropped'))
        self.assertEqual(rules.attestation_text(None, 'passed'), 'Аттестация: сдал')
        self.assertEqual(rules.attestation_text('passed', 'failed'), 'Аттестация: не сдал (было: сдал)')
        self.assertEqual(rules.attestation_text('failed', None), 'Отметка аттестации снята (было: не сдал)')
        self.assertEqual(rules.attestation_text(None, None), 'Отметка аттестации снята')
        journal = (ROOT / 'src' / 'components' / 'hiring' / 'GroupJournal.jsx').read_text(encoding='utf-8')
        ui = (ROOT / 'src' / 'components' / 'hiring' / 'hiringUi.jsx').read_text(encoding='utf-8')
        routes_text = (ROOT / 'hiring' / 'routes.py').read_text(encoding='utf-8')
        service = (ROOT / 'hiring' / 'service.py').read_text(encoding='utf-8')
        self.assertIn("@hiring_route('/groups/<int:group_id>/attestation', methods=('PUT',))", routes_text)
        self.assertIn("api.put(`/groups/${groupId}/attestation`, { card_id: row.card_id, result: value })", journal)
        self.assertIn("@hiring_route('/cards/<int:card_id>/account/delete', methods=('POST',))", routes_text)
        self.assertIn("await api.post(`/cards/${row.card_id}/account/delete`);", journal)
        self.assertIn("await api.post(`/cards/${card.id}/account/delete`);", self.sheet)
        # Страница рисует новое только по отметкам сервера.
        self.assertIn("'attestation': True,", service)
        self.assertIn("'account_delete': True,", service)
        self.assertIn("'can_delete': state == 'trainee' and self._deletes_account(ctx, card)}", service)
        self.assertIn('export const journalAttestationReady = (journal) => Boolean(journal?.attestation);', self.meta)
        self.assertIn("export const canDeleteAccountRow = (row, journal) => Boolean(journal?.account_delete) && row?.account === 'trainee' && !row?.moved_to;",
                      self.meta)
        self.assertIn("data.account.can_delete && { key: 'delete', label: 'Удалить учётку', danger: true, onSelect: () => setDeletingAccount(true) },",
                      self.sheet)
        self.assertIn("canDeleteAccountRow(row, journal) && { key: 'account', label: 'Удалить учётку', danger: true, onSelect: () => setDeleting(row) },",
                      journal)
        # Пять секунд ожидания — и в журнале, и в карточке; кнопка недоступна, пока идёт отсчёт.
        self.assertIn('export const ACCOUNT_DELETE_HOLD = 5;', self.meta)
        self.assertIn('holdSeconds={ACCOUNT_DELETE_HOLD} title="Удалить учётку стажёра?"', journal)
        self.assertIn('holdSeconds={ACCOUNT_DELETE_HOLD}' + chr(10), self.sheet)
        self.assertIn('onClick={onConfirm} disabled={busy || left > 0}', ui)
        # Аттестация — у тех, кому её ставит сервер; день снова выбирают — снова «Был / Не был».
        self.assertIn('row.attestable ? (', journal)
        self.assertIn('const pickDay = (value) => { setAttesting(false); setDay(value); };', journal)

    def test_trainer_rename_wiring(self):
        """Владелец 07.12.2026: «у Тренера должна быть возможность поменять фио стажера». В журнале — «Изменить ФИО» в меню
        строки, в карточке у тренера — кнопка «Изменить ФИО»; обе зовут PUT /cards/<id>/name, когда сервер это умеет."""
        journal = (ROOT / 'src' / 'components' / 'hiring' / 'GroupJournal.jsx').read_text(encoding='utf-8')
        ui = (ROOT / 'src' / 'components' / 'hiring' / 'hiringUi.jsx').read_text(encoding='utf-8')
        routes_text = (ROOT / 'hiring' / 'routes.py').read_text(encoding='utf-8')
        self.assertIn("@hiring_route('/cards/<int:card_id>/name', methods=('PUT',))", routes_text)
        self.assertIn("await api.put(`/cards/${row.card_id}/name`, { full_name: name });", journal)
        self.assertIn("await api.put(`/cards/${card.id}/name`, { full_name: name });", self.sheet)
        self.assertIn("canRenameRow(row, journal) && { key: 'rename', label: 'Изменить ФИО', onSelect: () => setRenaming(row) },", journal)
        self.assertIn("const trainerRenames = Boolean(card) && !isOwnerOrLead && actor.includes('trainer') && TRAINEE_STAGES.includes(card.stage)",
                      self.sheet)
        self.assertIn("'trainee_rename': True,", routes_text)
        self.assertIn('export const TraineeNameDialog = ', ui)
        self.assertEqual(re.findall(r"'(\w+)'", self.meta[self.meta.index('export const TRAINEE_STAGES = ['):][:120])[:4],
                         list(rules.TRAINEE_STAGES))

    def test_group_journal_search_wiring(self):
        """Владелец 07.12.2026: «у тренера когда он отмечает своих стажеров кто пришел и не пришел на обучение, надо
        добавить возможность Поиска в плашке отметок по номеру телефона, по фио и т.д». Поле над списком ищет по ФИО,
        телефону, WhatsApp и номеру кандидата (правило — journalRowMatches, его проверяет node-тест); пока ищут, «Все
        были» скрыта — она отмечает всю группу; при поиске по цифрам в строке виден номер. Телефоны в строках журнала
        отдаёт сервер — тем, кому они видны в карточке."""
        journal = (ROOT / 'src' / 'components' / 'hiring' / 'GroupJournal.jsx').read_text(encoding='utf-8')
        service = (ROOT / 'hiring' / 'service.py').read_text(encoding='utf-8')
        queries_text = (ROOT / 'hiring' / 'queries.py').read_text(encoding='utf-8')
        self.assertIn('const shownRows = useMemo(() => journalSearch(rows, query), [rows, query]);', journal)
        self.assertIn('{shownRows.map((row) => {', journal)
        self.assertNotIn('{rows.map((row) => {', journal)
        self.assertIn('{dayOpen && counts.unmarked > 0 && !searching && (', journal)
        self.assertIn('<input type="search" value={query} onChange={(event) => setQuery(event.target.value)}', journal)
        self.assertIn("placeholder={journalPhonesReady(rows) ? 'ФИО, телефон или № кандидата' : 'ФИО или № кандидата'}", journal)
        self.assertIn('Никого не нашли по «{query.trim()}»', journal)
        self.assertIn("const phone = byDigits ? row.phone_pretty || row.phone || '' : '';", journal)
        # Другая группа — поиск с чистого листа.
        reset = journal[journal.index("setRemoving(null);" + chr(10) + "        setQuery('');"):]
        self.assertTrue(reset.startswith("setRemoving(null);"))
        # Сервер: телефоны строк журнала — по правилу видимости телефона карточки.
        self.assertIn("if not access.sees_phone(ctx, card):" + chr(10) + "            return {'phone': None, 'whatsapp': None, 'phone_pretty': None}",
                      service)
        self.assertEqual(service.count('self._journal(cursor, group, now.date(), ctx)'), 7)
        self.assertNotIn('self._journal(cursor, group, now.date())', service)
        self.assertIn("g.name AS group_name, c.phone, c.whatsapp", queries_text)

    def test_group_journal_wiring(self):
        """Владелец 04.12.2026: «тренер своей группе отмечает дни обучения (каждой группе) и когда эти стажеры приходят
        он должен у себя отмечать присутсвие». Нажатие на группу открывает журнал (сервер без журнала — настройки, как
        раньше); отметка — «Был / Не был», повторное нажатие снимает; «Все были»; рекрутеру — группа рабочего стола."""
        journal = (ROOT / 'src' / 'components' / 'hiring' / 'GroupJournal.jsx').read_text(encoding='utf-8')
        desk = (ROOT / 'src' / 'components' / 'hiring' / 'DeskTab.jsx').read_text(encoding='utf-8')
        routes_text = (ROOT / 'hiring' / 'routes.py').read_text(encoding='utf-8')
        service = (ROOT / 'hiring' / 'service.py').read_text(encoding='utf-8')
        self.assertIn('export const journalReady = (boot) => Boolean(boot?.meta?.journal);', self.meta)
        self.assertIn("'journal': True,", routes_text)
        self.assertIn('const openGroup = (group) => (journalReady(boot) ? setJournalId(group.id) : setEditing(group));', self.groups)
        self.assertIn('<GroupCard key={group.id} group={group} showTrainer={lead} onOpen={openGroup} />', self.groups)
        self.assertIn('onSettings={() => setEditing(journalGroup)} version={version + saves} />', self.groups)
        # Ручки журнала — те же, что зовёт экран.
        for call, route in (("api.get(`/groups/${groupId}/journal`)", "@hiring_route('/groups/<int:group_id>/journal')"),
                            ("api.put(`/groups/${groupId}/attendance`, { card_id: row.card_id, day: current, present: value })",
                             "@hiring_route('/groups/<int:group_id>/attendance', methods=('PUT',))"),
                            ("api.put(`/groups/${groupId}/attendance`, { day: current, all: true })",
                             "@hiring_route('/groups/<int:group_id>/attendance', methods=('PUT',))"),
                            ("api.post(`/groups/${groupId}/days`, { day: value })",
                             "@hiring_route('/groups/<int:group_id>/days', methods=('POST',))"),
                            ("api.delete(`/groups/${groupId}/days/${value}${force ? '?force=1' : ''}`)",
                             "@hiring_route('/groups/<int:group_id>/days/<day>', methods=('DELETE',))")):
            self.assertIn(call, journal)
            self.assertIn(route, routes_text)
        # Отметка словами, нажатие на выбранную её снимает; завтрашний день и выбывшего не отмечают.
        self.assertIn('onClick={() => onChange(active ? null : option.mark)}', journal)
        self.assertIn("{ mark: true, label: 'Был', icon: Check,", journal)
        self.assertIn("{ mark: false, label: 'Не был', icon: X,", journal)
        self.assertIn(') : cellMarkable(row, current, today, start) ? (', journal)
        # «Все были» — пока день открыт и в нём есть пустые отметки; во время поиска её нет (07.12.2026).
        self.assertIn('{dayOpen && counts.unmarked > 0 && !searching && (', journal)
        # День с отметками убирают только после подтверждения.
        self.assertIn("if (codeOf(requestError) === 'HIRING_DAY_HAS_MARKS' && !force) setRemoving({ day: value, text: errorOf(requestError, '') });",
                      journal)
        self.assertIn('confirmLabel="Убрать" onConfirm={() => removeDay(removing.day, true)} />', journal)
        # Сколько дней от старта можно добавить — одно число у сервера и календаря.
        self.assertIn('const DAYS_SPAN = %d;' % rules.GROUP_DAYS_SPAN, journal)
        # Отметка ничего не рассылает и не пишет в ленту: в сервисе журнала нет ни касаний, ни уведомлений.
        body = service[service.index('    def _mark(self, cursor, ctx, group, card, day, present, now):'):service.index('    def move(self, ctx, card_id, target, payload):')]
        self.assertNotIn('add_touch', body)
        self.assertNotIn('notices.', body)
        self.assertIn("elif card.get('training_by_journal'):", body)
        # Рекрутер: «Не пришли на обучение» на рабочем столе и посещаемость в карточке.
        self.assertIn("{ key: 'absent', label: 'Не пришли на обучение', icon: UserX },", desk)
        self.assertIn("grouped = {'today': [], 'overdue': [], 'office': [], 'online': [], 'retry': [], 'absent': absent}", routes_text)
        self.assertIn('{attendanceSummary(data.attendance) && <InfoRow label="Был на обучении">{attendanceSummary(data.attendance)}</InfoRow>}',
                      self.sheet)

    def test_trainee_account_wiring(self):
        """Владелец 04.12.2026: при переводе на обучение «стажеру должен создаться стажерский аккаунт согласно задаче
        IC-355 и прикрепиться». Учётки заводит hiring/accounts.py через Database монолита; экран показывает логин и пароль
        один раз. Операторской стажёрскую делает СВ в «Учёте сотрудников» (17.12.2026, tests/test_trainee_settlement.py)."""
        monolith = (ROOT / 'bot_schedule2.py').read_text(encoding='utf-8')
        routes_text = (ROOT / 'hiring' / 'routes.py').read_text(encoding='utf-8')
        service = (ROOT / 'hiring' / 'service.py').read_text(encoding='utf-8')
        module = (ROOT / 'hiring' / 'accounts.py').read_text(encoding='utf-8')
        # Приложение отдаёт сервису воронки настоящие учётки портала.
        self.assertIn('from hiring.accounts import TraineeAccounts as _HiringTraineeAccounts  # noqa: E402', monolith)
        self.assertIn('trainee_accounts=_HiringTraineeAccounts(db),', monolith)
        # Учётка создаётся последним шагом перевода на обучение; её срок ведёт сам переход карточки.
        self.assertIn("issued = self._attach_account(cursor, ctx, card, fields, now) if target == rules.INVITED_TRAINING else None", service)
        self.assertIn('self._account_after(ctx, moved, target, now)', service)
        self.assertIn("if target in (rules.REFUSED, rules.DROPPED) or target in rules.POOL_STAGES:", service)
        # Операторскую учётку воронка не делает (владелец 17.12.2026): её оформляет СВ, а на линию без неё не выходят.
        self.assertNotIn('to_operator(', service + module + routes_text)
        self.assertIn("checked = dict(checked, has_operator=self.has_operator(card))", service)
        # Пароль уходит только в ответ на перевод и на «Новый пароль» — в карточку и в ленту он не попадает.
        self.assertIn("issued = card.pop('account_issued', None)", routes_text)
        self.assertIn("'account': issued})", routes_text)
        self.assertNotIn("issued['password']) %", service)
        self.assertIn("return {'login': account['login'], 'state': state, 'can_password': trainee,", service)
        # Телефона у стажёрской учётки нет — он появляется вместе с ролью оператора.
        create = module[module.index('    def _create(self'):module.index('    def sync(self')]
        self.assertNotIn('phone', create)
        self.assertIn("telegram_id=None, name=full_name, role=ROLE_TRAINEE, rate=1.0, hire_date=_iso(hire_date), login=login,", create)
        # create_user при занятой паре «ФИО + роль» отдаёт чужую учётку — своя только с нашим логином.
        self.assertIn("if not created or created['login'] != login:", create)
        # Экран: окно с логином и паролем после перевода и после «Нового пароля»; строка «Учётка» с действиями.
        self.assertIn("if (reply?.account?.password) setIssued(reply.account);", self.sheet)
        self.assertIn('target={move} boot={boot} caps={caps} api={api} toast={toast} onDone={moved} />}', self.sheet)
        self.assertIn("const { data: reply } = await api.post(`/cards/${card.id}/account/password`);", self.sheet)
        self.assertIn("data.account.can_password && { key: 'password', label: 'Новый пароль', onSelect: () => setResetting(true) },", self.sheet)
        self.assertIn('<CredentialsDialog issued={issued} onClose={() => setIssued(null)} toast={toast} />', self.sheet)
        self.assertIn("@hiring_route('/cards/<int:card_id>/account/password', methods=('POST',))", routes_text)
        for gone in ('account/operator', 'can_operator', 'Перевести в операторы'):
            self.assertNotIn(gone, self.sheet + self.meta + routes_text + service)
        self.assertIn("account: 'Учётка',", self.meta)

    def test_card_attestation_wiring(self):
        """«Вышел на линию нужно поменять на сдал аттестацию» (владелец 17.12.2026): кнопка карточки ставит ту же отметку, что
        журнал группы; сдавший виден на доске плашкой; бросок карточки на «Вышел на линию» объясняет, почему рано."""
        routes_text = (ROOT / 'hiring' / 'routes.py').read_text(encoding='utf-8')
        board = (ROOT / 'src' / 'components' / 'hiring' / 'BoardTab.jsx').read_text(encoding='utf-8')
        self.assertIn("await api.put(`/cards/${card.id}/attestation`, { result });", self.sheet)
        self.assertIn("@hiring_route('/cards/<int:card_id>/attestation', methods=('PUT',))", routes_text)
        self.assertIn("if (act === 'attested') return setAttestation('passed');", self.sheet)
        self.assertIn("if (act === 'undo_attested') return setAttestation(null);", self.sheet)
        self.assertIn("card['has_operator'] = service.has_operator(card)", routes_text)
        self.assertIn("{card.stage === 'on_training' && attestationOf(card) === 'passed' && <Pill tone=\"green\">Сдал аттестацию</Pill>}", board)
        drop = board[board.index("if (!(card.targets || []).includes(stage)) {"):board.index("onOpenCard(id, { move: stage });")]
        self.assertIn("if (stage === 'on_line' && card.stage === 'on_training') {", drop)
        self.assertIn('когда супервайзер оформит операторский аккаунт', drop)

    def test_board_and_card_wiring_for_sources(self):
        """Связки интерфейса правки 20.11.2026 (каналы → источники, «Отклики» группами); период — общий (24.11.2026)."""
        # Доска перезагружается по периоду, раскрытым группам и «Показать ещё»; на доске — ответ на последний запрос.
        self.assertIn("mine: scope === 'mine', query: debounced, filters, period, periodBy, expanded, open: openGroups, openDays, "
                      "expandedDays,", self.board)
        self.assertIn('}, [api, scope, debounced, filters, period, periodBy, expanded, openGroups, openDays, expandedDays, toast]);',
                      self.board)
        # Переключатель у дат (владелец 07.12.2026): виден только с выбранным периодом и у сервера, который назвал основу
        # (фронт выкладывается раньше бэкенда); выбор помнит браузер; дата на карточке — по основе, что применил сервер.
        self.assertIn('setServedBy(data.period_by || null);', self.board)
        self.assertIn('const showPeriodBy = Boolean(servedBy) && Boolean(period.from || period.to);', self.board)
        self.assertIn('<IosSegmented value={periodBy} onChange={choosePeriodBy} options={PERIOD_BASE_OPTIONS}', self.board)
        self.assertIn('<IosHint text={PERIOD_BY_HINT} label="Что это" />', self.board)
        self.assertIn('saveStored(PERIOD_BY_KEY, next);', self.board)
        self.assertIn('periodBy={servedBy || PERIOD_BY_TAKEN}', self.board)
        self.assertIn('boardCardDay(card, periodBy)', self.board)
        self.assertIn('onDragEnd={onDragEnd} periodBy={periodBy} {...extra} />', self.board)
        self.assertIn('if (seq !== requestSeq.current) return;\n                setColumns(data.columns);', self.board)
        # Группы свёрнуты по умолчанию: раскрытые — список в браузере, карточки группы — по номерам из колонки.
        self.assertIn("const [openGroups, setOpenGroups] = useState(() => readList(OPEN_GROUPS_KEY).map(String));", self.board)
        self.assertIn('open={openGroups.includes(groupKey(group))} cards={cards}', self.board)
        self.assertIn('const cards = groupCards(group, cardsById);', self.board)
        self.assertIn('onExpand={() => onExpandGroup(group)}', self.board)
        self.assertIn('const expandGroup = (group) => setExpanded((prev) => withExpanded(prev, group));', self.board)
        # Внутри групп плашки источника нет — он в шапке группы.
        self.assertIn('{cards.map((card) => tile(card, { showSource: false, inGroup: true }))}', self.board)
        self.assertIn("{...(column.stage === 'responses' ? {", self.board)
        # Период — один на все колонки, в панели рядом с «Фильтрами» (владелец 24.11.2026), а не в шапке «Откликов».
        toolbar = self.board[self.board.index('<FiltersToggle open={filtersOpen}'):self.board.index('<FiltersRow open={filtersOpen}')]
        self.assertIn('<IosDateRangePicker portal from={period.from} to={period.to}', toolbar)
        self.assertNotIn('ResponsesPeriod', self.board)
        self.assertNotIn('onPeriod', self.board)
        # Карточка меняет источник полем source_id, у завершённой — только руководитель; окно источника — sourceRequestBody.
        self.assertIn('await api.patch(`/cards/${card.id}`, { source_id: sourceId });', self.sheet)
        self.assertIn('canEdit={isOwnerOrLead && (!card.is_closed || Boolean(caps.lead))}', self.sheet)
        self.assertIn('const body = sourceRequestBody(form, editing);', self.settings)
        self.assertNotIn("value: 'channels'", self.settings)

    def test_board_invited_days_wiring(self):
        """Владелец 24.11.2026: «Приглашен в офис / на обучение» по дням — раскрытые дни помнит браузер, они уходят с
        запросом доски; подписи — по дню сервера; перед прошедшими — «Прошедшие дни»; в дне визита — время визита."""
        self.assertIn("const OPEN_DAYS_KEY = 'hiring.board.openDays';", self.board)
        self.assertIn('const [openDays, setOpenDays] = useState(readOpenDays);', self.board)
        self.assertIn('if (data.today) setToday(data.today);', self.board)
        self.assertIn('} : DATED_STAGES.includes(column.stage) ? {', self.board)
        self.assertIn(': dated ? column.days.map(dayGroup) :', self.board)
        self.assertIn('{past && !isPastDay(column.days[index - 1]?.day, today) && (', self.board)
        self.assertIn('Прошедшие дни', self.board)
        # В дне на карточке — встреча: «визит 10:00» в офисе, «онлайн 15:00» у собеседования онлайн (meetingLine).
        self.assertIn('{cards.map((card) => tile(card, { inGroup: true, visit: meetingLine(card) }))}', self.board)
        self.assertIn("const DAY_ARG = { invited_office: 'office', online_interview: 'online', invited_training: 'training' };",
                      self.meta)
        # «Показаны N из M» — только у колонок без групп: у дней свёрнутые группы — не «недогрузка».
        self.assertIn('{!grouped && !dated && column.total > column.cards.length && (', self.board)

    def test_reschedule_wiring(self):
        """Владелец 24.11.2026: дату визита и обучения переносят с причиной — кнопкой в карточке и значком на карточке доски
        (она открывается сразу с окном переноса); правка карточки дату визита больше не меняет."""
        self.assertIn("await api.post(`/cards/${card.id}/reschedule`, body);", self.sheet)
        self.assertIn('const kind = rescheduleKind(card);', self.sheet)
        self.assertIn('const problem = rescheduleProblem(form, kind, reasons);', self.sheet)
        self.assertIn('const body = rescheduleBody(form, kind);', self.sheet)
        # Назначить время собеседованию онлайн — ещё не перенос: причины в окне нет.
        self.assertIn('{!kind.first && (', self.sheet)
        self.assertIn('{reschedulable && (\n                                            <button type="button" onClick={() => setRescheduling(true)}',
                      self.sheet)
        self.assertIn('<RescheduleDialog open={rescheduling}', self.sheet)
        self.assertIn("if (target === 'on_training') initial.date = trainingDay(card) || todayIso();", self.sheet)
        edit = self.sheet[self.sheet.index('const EditDialog = '):self.sheet.index('const ReasonChoice = ')]
        self.assertNotIn('office_visit_at', edit)
        self.assertIn('const reschedule = (card) => onOpenCard(card.id, { reschedule: true });', self.board)
        self.assertIn('reschedulable={canMoveDate(card)}', self.board)
        self.assertIn('setOpenReschedule(Boolean(options?.reschedule));', self.view)
        self.assertIn('initialReschedule={openReschedule}', self.view)
        # Разбор 24.11.2026: опоздавший ответ по прежней карточке отбрасывается, а перенос и звонок с доски ждут данных именно
        # открытой карточки — иначе они ушли бы в чужую.
        self.assertIn('if (shownCardId.current !== cardId) return;', self.sheet)
        self.assertIn('const loadedHere = Boolean(data?.card) && Number(data.card.id) === Number(cardId);', self.sheet)
        self.assertIn('if (!initialReschedule || !loadedHere) return;', self.sheet)
        self.assertIn('if (initialCall && loadedHere) { onCallConsumed?.(); startCall(); }', self.sheet)

    def test_card_flow_wiring(self):
        """Схема владельца 04.12.2026 («в карточках построить правильную последовательность нажиманий кнопок»): шаг карточки
        — по cardFlow (кнопки и их порядок проверяет tests/hiring_meta.test.mjs), только у сервера с цепочкой (meta.flow);
        у прежнего сервера — прежние кнопки. Статус связи и «Пришел» — PUT /substage, итог — POST /interview, «Не пришел» —
        с подтверждением."""
        from hiring import routes
        self.assertIn('export const FLOW_VERSION = %d;' % routes.FLOW_VERSION, self.meta)
        self.assertIn('const flow = card && flowReady(boot)\n        ? cardFlow(card, { ownerOrLead: isOwnerOrLead, can: canMoveTo, '
                      'statuses: contactStatuses(boot.meta),\n                           thinking: thinkingAfterInterview(boot.meta),\n'
                      "                           attest: attestationStepReady(boot) ? isOwnerOrLead || actor.includes('trainer') : null })"
                      ' : null;', self.sheet)
        self.assertIn('{flow && (\n                                    <FlowSteps card={card} flow={flow} meta={boot.meta} onStatus={setSubstage} onMove={setMove}',
                      self.sheet)
        self.assertIn('{!flow && (targets.length > 0 || reschedulable) && (', self.sheet)
        self.assertIn('{!flow && substages.length > 0 && isOwnerOrLead && !card.is_closed && (', self.sheet)
        self.assertIn("if (act === 'came') return setSubstage('came');", self.sheet)
        self.assertIn("if (act === 'undo_came') return setSubstage('expected');", self.sheet)
        self.assertIn("if (act === 'no_show') return setMove('no_response');", self.sheet)
        self.assertIn("await api.post(`/cards/${card.id}/interview`, { result: text });", self.sheet)
        self.assertIn("<ConfirmDialog open={move === 'no_response'}", self.sheet)
        self.assertIn("<MoveDialog open={Boolean(move) && move !== 'no_response'}", self.sheet)
        self.assertIn("await api.post(`/cards/${card.id}/move`, { target: 'no_response', flow: FLOW_VERSION });", self.sheet)
        # Переходы шлют отметку flow: страницу, открытую до выкладки цепочки, сервер просит обновить.
        self.assertIn('const payload = { target, flow: FLOW_VERSION };', self.sheet)
        routes = (ROOT / 'hiring' / 'routes.py').read_text(encoding='utf-8')
        self.assertIn("since, appears = STALE_PAGE_HINTS.get(exc.code, (0, ''))", routes)
        self.assertIn("if (_int(body.get('flow')) or 0) < since:", routes)
        # «Отказ» («Отсев») — справа на каждом шаге; время собеседования онлайн в окне перехода — необязательное.
        self.assertIn('<button type="button" className={`${FLOW_CLOSE_BTN} ml-auto`} onClick={() => onMove(flow.closing)}>', self.sheet)
        self.assertIn("if (target === 'online_interview') payload.online_at = form.online_date ? joinDateTime(form.online_date, form.online_time) : null;",
                      self.sheet)
        # Коды те же, что у сервера: этапы, статусы связи, срок молчания — из меты.
        self.assertIn("export const CONTACT_SUBSTAGES = ['dial', 'whatsapp', 'thinking'];", self.meta)
        # «Думает» среди кнопок статуса связи — только пока его так называет прежний сервер (мета in_work).
        self.assertEqual(tuple(re.findall(r"\{ value: '(\w+)', label:", self.meta[self.meta.index('export const CONTACT_STATUSES'):][:400])),
                         ('dial', 'whatsapp', 'thinking', 'no_answer'))
        self.assertEqual(set(rules.CONTACT_SUBSTAGES), {'dial', 'whatsapp', 'thinking'})
        # Кнопки статуса связи сверяются с метой раздела; «Думает» после собеседования — когда сервер его знает.
        self.assertIn('statuses: contactStatuses(boot.meta)', self.sheet)
        self.assertIn('thinking: thinkingAfterInterview(boot.meta)', self.sheet)
        self.assertIn("if (act === 'undo_thinking') return setSubstage(HELD_SUBSTAGES[card.stage]);", self.sheet)
        self.assertIn("export const HELD_SUBSTAGES = { invited_office: 'came', online_interview: 'done' };", self.meta)
        self.assertEqual(rules.HELD_SUBSTAGE, {'invited_office': 'came', 'online_interview': 'done'})
        self.assertIn("flowHeadline(card, flow, { noResponseHours: meta?.no_response_hours })", self.sheet)
        # Рабочий стол: собеседования онлайн сегодняшнего дня — своей группой задач.
        desk = (ROOT / 'src' / 'components' / 'hiring' / 'DeskTab.jsx').read_text(encoding='utf-8')
        self.assertIn("{ key: 'online', label: 'Собеседования онлайн сегодня', icon: Video },", desk)

    def test_chat_handled_button_under_last_candidate_message(self):
        """Владелец 20.11.2026: «Ответ не нужен» — снизу под последним сообщением кандидата, как в «Чатах ОП», а не в
        шапке чата."""
        chats = (ROOT / 'src' / 'components' / 'hiring' / 'ChatsTab.jsx').read_text(encoding='utf-8')
        self.assertEqual(chats.count('Ответ не нужен\n'), 1)
        self.assertIn('{data.can_handle && row.id === lastIncoming && (', chats)
        self.assertIn('const lastIncoming = useMemo(() => lastIncomingId(rows), [rows]);', chats)
        header = chats[chats.index('<div className="flex flex-wrap items-center gap-2">'):chats.index('<div className="relative min-h-0 flex-1">')]
        self.assertNotIn('handled', header)

    def test_no_response_archive_column_and_back_to_work(self):
        """Владелец 20.11.2026: «Не отвечает звонок/чат» — последняя колонка, «по умолчанию завёрнутый и серый»; из карточки —
        снова в работу закреплённым рекрутером, без повторной активации."""
        self.assertIn("const ARCHIVE_OPEN_KEY = 'hiring.board.openArchive';", self.board)
        self.assertIn('collapsed={columnCollapsed(column.stage, collapsed, openedArchive)}', self.board)
        self.assertIn("archive ? 'bg-slate-100/50' : 'bg-slate-100/80'", self.board)
        self.assertIn("archive ? 'opacity-75 transition-opacity hover:opacity-100' : ''", self.board)
        self.assertIn("const backToWork = target === 'in_work' && card?.stage === ARCHIVE_STAGE;", self.sheet)
        self.assertIn("if (target === 'in_work' && !backToWork) { payload.reactivate = true;", self.sheet)
        self.assertIn("{target === 'in_work' && !backToWork && (", self.sheet)
        self.assertIn("return card.stage === ARCHIVE_STAGE ? isOwnerOrLead : actor.includes('lead');", self.sheet)

    def test_card_whatsapp_opens_portal_chat(self):
        """Владелец 20.11.2026: «при нажатии на ватсап … полноценный чат, мб просто переход на чаты» — кнопка карточки и
        значок рабочего стола открывают окно «Чаты» с чатом карточки, а не WhatsApp Web; касание пишет отправка."""
        ui = ROOT / 'src' / 'components' / 'hiring'
        desk = (ui / 'DeskTab.jsx').read_text(encoding='utf-8')
        chats = (ui / 'ChatsTab.jsx').read_text(encoding='utf-8')
        for text in (self.sheet, desk):
            self.assertNotIn('window.open(card.whatsapp_link', text)
            self.assertNotIn("{ kind: 'whatsapp' }", text)
        self.assertIn("const whatsapp = () => { if (card?.id) onOpenChat?.(card.id); };", self.sheet)
        self.assertIn("...(whatsappCount && !onOpenChat ? [{ value: 'whatsapp'", self.sheet)
        self.assertIn('const whatsapp = onOpenChat ? (card) => onOpenChat(card.id) : null;', desk)
        self.assertIn("const onOpenChat = tabs.includes('chats') ? openChat : undefined;", self.view)
        self.assertIn('focus={chatFocus} onFocusConsumed={focusConsumed}', self.view)
        self.assertIn('onOpenChat={onOpenChat}', self.view)
        self.assertIn('api.post(`/cards/${focus.cardId}/chat`)', chats)
        self.assertIn('.then(({ data }) => { if (data?.key) setSelectedKey(data.key); })', chats)

    def test_chats_live_channel_wiring(self):
        """Владелец 20.11.2026: «чаты работают не так быстро и не в реальном времени» — окно держит живой канал
        (/api/hiring/wa/stream), по тычку перечитывает список и открытый чат; опрос — страховка, реже при живом канале."""
        chats = (ROOT / 'src' / 'components' / 'hiring' / 'ChatsTab.jsx').read_text(encoding='utf-8')
        self.assertIn("import { runSseStream } from '../common/sseClient';", chats)
        self.assertIn("url: api.streamUrl('/wa/stream'),", chats)
        self.assertIn("onEvent: (event, payload) => { if (event === 'chats') bump(payload); },", chats)
        self.assertIn('if (now && !wasLive) bump({ all: 1 });', chats)
        self.assertIn("const onVisibility = () => (visible() ? open() : close());", chats)
        self.assertEqual(chats.count('liveRef.current ? LIVE_POLL_MS :'), 2)
        self.assertIn('if (!pulseTouches(pulse, cardId) || pulseTimer.current) return;', chats)
        self.assertIn('live={live} pulse={pulse}', chats)
        self.assertIn('streamUrl: url,', self.view)
        self.assertIn("headers: () => (headersRef.current ? headersRef.current() : {}),", self.view)

    def test_board_scrollbar_and_take_button(self):
        self.assertIn('className="board-scroll -mx-3 overflow-x-auto', self.board)
        block = self.styles[self.styles.index('.board-scroll::-webkit-scrollbar {'):]
        block = block[:block.index('@supports not selector(::-webkit-scrollbar)')]
        self.assertNotIn('scrollbar-width', block)      # иначе Chrome рисует штатную полосу ~11 px
        self.assertIn('height: 13px;', block)
        self.assertIn('border: 5px solid transparent;', block)   # 13 − 2×5 = 3 px до наведения
        self.assertIn('.board-scroll::-webkit-scrollbar-thumb:hover', block)
        self.assertIn('border-width: 2px;', block)               # 13 − 2×2 = 9 px под курсором
        # «Темнее над доской» Chromium не перерисовывает и залипает — правила нет ни в одной теме.
        theme = (ROOT / 'src' / 'theme-dark.css').read_text(encoding='utf-8')
        self.assertNotIn('.board-scroll:hover::-webkit-scrollbar-thumb {', self.styles + theme)
        # Кнопка пула — маленькая, в нижней строке, только у карточек пула и только тому, кто берёт в работу; щелчок по
        # ней карточку не открывает, Enter на ней — тоже.
        self.assertIn("const TAKE_BTN = 'hiring-take-btn';", self.board)
        self.assertIn('{canTake && inPool ? (', self.board)
        self.assertIn('<button type="button" onClick={(event) => { event.stopPropagation(); onTake(card); }}\n'
                      '                            className={TAKE_BTN}>', self.board)
        self.assertIn("if (event.key === 'Enter' && event.target === event.currentTarget) onOpen(card.id);", self.board)
        self.assertNotIn('absolute inset-x-3 bottom-3', self.board)
        self.assertNotIn('h-8 w-full items-center justify-center rounded-xl bg-blue-600', self.board)
        # С мышью кнопка проявляется с задержкой и до этого невидима и щелчков не берёт (visibility), на сенсорном видна всегда.
        take = self.styles[self.styles.index('.hiring-take-btn {'):]
        take = take[:take.index('\n}\n', take.index('.group:focus-within .hiring-take-btn')) + 3]
        self.assertIn('@media (hover: hover) {\n    .hiring-take-btn {\n        visibility: hidden;\n        opacity: 0;', take)
        self.assertIn('.group:hover .hiring-take-btn,\n    .group:focus-within .hiring-take-btn {\n        visibility: visible;', take)
        self.assertIn('opacity 0.12s ease 0.15s, visibility 0s linear 0.15s;', take)
        self.assertIn('height: 24px;', take)
        self.assertIn('html[data-otp-theme="dark"] .hiring-take-btn:hover {', theme)


class TransitionTests(unittest.TestCase):
    def check(self, card, target, kinds, payload=None):
        return rules.check_transition(card, target, set(kinds), payload=payload or {})

    def test_take_requires_free_card(self):
        rule = self.check({'stage': 'contacts', 'recruiter_id': None}, 'in_work', ['recruiter'])
        self.assertTrue(rule.get('take'))
        with self.assertRaises(rules.TransitionError) as caught:
            self.check({'stage': 'contacts', 'recruiter_id': 5}, 'in_work', ['recruiter'])
        self.assertEqual(caught.exception.code, 'HIRING_ALREADY_TAKEN')

    def test_in_work_needs_contact_and_fields(self):
        """Схема владельца 04.12.2026: дальше «В работе» — после «Дозвона» или «Переписки в WhatsApp»; путей два — офис
        и собеседование онлайн; время онлайн-собеседования необязательно; прямо в группу из «В работе» не приглашают."""
        office = {'office_visit_at': '2026-11-01T10:00'}
        for substage in (None, 'no_answer'):
            for target, payload in (('invited_office', office), ('online_interview', {})):
                with self.assertRaises(rules.TransitionError) as caught:
                    self.check({'stage': 'in_work', 'recruiter_id': 7, 'substage': substage}, target, ['owner'], payload=payload)
                self.assertEqual(caught.exception.code, 'HIRING_NO_CONTACT', (substage, target))
        for substage in ('dial', 'whatsapp'):
            card = {'stage': 'in_work', 'recruiter_id': 7, 'substage': substage}
            with self.assertRaises(rules.TransitionError) as caught:
                self.check(card, 'invited_office', ['owner'])
            self.assertEqual(caught.exception.code, 'HIRING_NEED_OFFICE_DATE')
            self.check(card, 'invited_office', ['owner'], payload=office)
            self.check(card, 'online_interview', ['owner'])                       # время — сразу или позже
            self.check(card, 'online_interview', ['lead'], payload={'online_at': '2026-11-02T15:00'})
            with self.assertRaises(rules.TransitionError) as caught:
                self.check(card, 'invited_training', ['owner'], payload={'group_id': 1})
            self.assertEqual(caught.exception.code, 'HIRING_BAD_TRANSITION')
            with self.assertRaises(rules.TransitionError) as caught:
                self.check(card, 'refused', ['owner'], payload={'initiator': 'ours'})
            self.assertEqual(caught.exception.code, 'HIRING_NEED_REASON')
        with self.assertRaises(rules.TransitionError) as caught:                 # тренер и чужой рекрутер не приглашают
            self.check({'stage': 'in_work', 'substage': 'dial'}, 'online_interview', ['trainer', 'recruiter'])
        self.assertEqual(caught.exception.code, 'HIRING_FORBIDDEN')

    def test_refusal_needs_no_contact_but_still_a_reason(self):
        """Владелец 24.11.2026: отказ — без обязательного звонка или WhatsApp перед ним, причины обязательны; 04.12.2026:
        «Отказ должен быть доступной кнопкой на каждом этапе воронки»."""
        for card in ({'stage': 'in_work', 'recruiter_id': 7}, {'stage': 'in_work', 'substage': 'no_answer'},
                     {'stage': 'invited_office', 'substage': 'expected'}, {'stage': 'invited_office', 'substage': 'came'},
                     {'stage': 'online_interview', 'substage': 'expected'},
                     {'stage': 'online_interview', 'substage': 'done', 'interview_result': 'не подошёл'},
                     {'stage': 'invited_training'}, {'stage': 'no_response'}):
            self.check(card, 'refused', ['owner'], payload={'initiator': 'candidate', 'reason_id': 3})
            with self.assertRaises(rules.TransitionError) as caught:
                self.check(card, 'refused', ['owner'], payload={'reason_id': 3})
            self.assertEqual(caught.exception.code, 'HIRING_NEED_INITIATOR', card)
            with self.assertRaises(rules.TransitionError) as caught:
                self.check(card, 'refused', ['owner'], payload={'initiator': 'ours'})
            self.assertEqual(caught.exception.code, 'HIRING_NEED_REASON', card)
        self.assertEqual([pair for pair, rule in rules.TRANSITIONS.items() if pair[1] == 'refused' and rule.get('contact')], [])

    def test_training_asks_trainee_name_and_birth_date_before_the_group(self):
        """Владелец 04.12.2026: «в момент перевода карточки сразу указать ФИО стажера и дату рождения только после чего
        выбирается группа» — без ФИО перевод отказывает раньше, чем спросит группу. Дата рождения с 07.12.2026
        необязательна («нужно убрать или сделать не обязательной»), но вписанная проверяется."""
        for card in ({'stage': 'invited_office', 'substage': 'came', 'interview_result': 'Подходит'},
                     {'stage': 'online_interview', 'substage': 'done', 'interview_result': 'Подходит'}):
            self.assertEqual(rules.TRANSITIONS[(card['stage'], 'invited_training')]['needs'], ('trainee', 'group'))
            for payload, code in (({'group_id': 1}, 'HIRING_NEED_TRAINEE_NAME'),
                                  ({'group_id': 1, 'full_name': 'Асель', 'birth_date': '2001-03-12'}, 'HIRING_NEED_TRAINEE_NAME'),
                                  ({'full_name': 'Ахметова Асель'}, 'HIRING_NEED_GROUP'),
                                  ({'group_id': 1, 'full_name': 'Ахметова Асель', 'birth_date': '12.03.2001'}, 'HIRING_BAD_BIRTH_DATE'),
                                  ({'group_id': 1, 'full_name': 'Ахметова Асель', 'birth_date': 'вчера'}, 'HIRING_BAD_BIRTH_DATE'),
                                  ({'group_id': 1, 'full_name': 'Ахметова Асель', 'birth_date': '2099-01-01'}, 'HIRING_BAD_BIRTH_DATE'),
                                  ({'group_id': 1, 'full_name': 'Ахметова Асель', 'birth_date': '1901-01-01'}, 'HIRING_BAD_BIRTH_DATE')):
                with self.assertRaises(rules.TransitionError) as caught:
                    self.check(card, 'invited_training', ['owner'], payload=payload)
                self.assertEqual(caught.exception.code, code, payload)
            self.check(card, 'invited_training', ['owner'],
                       payload={'group_id': 1, 'full_name': '  Ахметова   Асель Сериковна ', 'birth_date': '2001-03-12'})
            # Без даты рождения — можно: пустое поле, пробелы и null — «не указана».
            for birth in (None, '', '   '):
                self.check(card, 'invited_training', ['owner'], payload={'group_id': 1, 'full_name': 'Ахметова Асель', 'birth_date': birth})
            self.check(card, 'invited_training', ['owner'], payload={'group_id': 1, 'full_name': 'Ахметова Асель'})

    def test_trainee_name_and_birth_date_rules(self):
        from datetime import date
        self.assertEqual(rules.trainee_name('  Ахметова   Асель  '), 'Ахметова Асель')
        self.assertEqual(rules.trainee_name('Асель'), '')
        self.assertEqual(rules.trainee_name('Асель 87011234567'), '')          # номер — не фамилия
        self.assertEqual(rules.trainee_name('Ким Ю'), 'Ким Ю')
        self.assertEqual(rules.trainee_name(None), '')
        self.assertEqual(rules.parse_birth_date('2001-03-12'), date(2001, 3, 12))
        self.assertIsNone(rules.parse_birth_date('2001-02-30'))
        self.assertIsNone(rules.parse_birth_date(''))
        today = date(2026, 12, 4)
        self.assertEqual(rules.age_on(date(2001, 12, 4), today), 25)
        self.assertEqual(rules.age_on(date(2001, 12, 5), today), 24)
        self.assertIsNone(rules.birth_date_problem(date(2012, 12, 4), today))   # ровно 14
        self.assertIn('от 14 до 80', rules.birth_date_problem(date(2012, 12, 5), today))
        self.assertIn('от 14 до 80', rules.birth_date_problem(date(1945, 1, 1), today))
        self.assertEqual(rules.birth_date_problem(None, today), 'Укажите дату рождения стажёра')
        self.assertEqual(rules.trainee_fields({'full_name': 'Ахметова Асель'}, today), ('Ахметова Асель', None))
        self.assertEqual(rules.trainee_fields({'full_name': 'Ахметова Асель', 'birth_date': ' '}, today), ('Ахметова Асель', None))
        with self.assertRaises(rules.TransitionError) as caught:
            rules.trainee_fields({'full_name': 'Ахметова Асель', 'birth_date': '2001-02-30'}, today)
        self.assertEqual((caught.exception.code, caught.exception.message), ('HIRING_BAD_BIRTH_DATE', 'Не разобрать дату рождения'))
        self.assertEqual(rules.trainee_fields({'full_name': 'Ахметова Асель', 'birth_date': '2001-03-12'}, today),
                         ('Ахметова Асель', date(2001, 3, 12)))

    def test_training_only_after_interview_with_a_result(self):
        """«Пришел» → «Написать итог» → «Приглашен на обучение»; собеседование онлайн — итог → обучение."""
        card = {'stage': 'invited_office', 'recruiter_id': 7, 'substage': 'no_show'}
        with self.assertRaises(rules.TransitionError) as caught:
            self.check(card, 'invited_training', ['owner'], payload={'group_id': 1})
        self.assertEqual(caught.exception.code, 'HIRING_NOT_CAME')
        with self.assertRaises(rules.TransitionError) as caught:
            self.check(dict(card, substage='came'), 'invited_training', ['owner'], payload={'group_id': 1})
        self.assertEqual(caught.exception.code, 'HIRING_NEED_RESULT')
        with self.assertRaises(rules.TransitionError) as caught:
            self.check(dict(card, substage='came', interview_result='   '), 'invited_training', ['owner'], payload={'group_id': 1})
        self.assertEqual(caught.exception.code, 'HIRING_NEED_RESULT')
        came = dict(card, substage='came', interview_result='Подходит')
        trainee = {'full_name': 'Ахметова Асель', 'birth_date': '2001-03-12'}
        with self.assertRaises(rules.TransitionError) as caught:
            self.check(came, 'invited_training', ['owner'], payload=trainee)
        self.assertEqual(caught.exception.code, 'HIRING_NEED_GROUP')
        self.check(came, 'invited_training', ['owner'], payload=dict(trainee, group_id=1))
        online = {'stage': 'online_interview', 'substage': 'expected'}
        with self.assertRaises(rules.TransitionError) as caught:
            self.check(online, 'invited_training', ['owner'], payload={'group_id': 1})
        self.assertEqual(caught.exception.code, 'HIRING_NEED_RESULT')
        self.assertIn('онлайн', caught.exception.message)
        self.check(dict(online, substage='done', interview_result='Берём'), 'invited_training', ['lead'],
                   payload=dict(trainee, group_id=1))
        # Не пришёл — отказ с причиной можно оформить из любого подстатуса.
        self.check(card, 'refused', ['owner'], payload={'initiator': 'candidate', 'reason_id': 3})

    def test_no_show_goes_to_no_response(self):
        """«Не пришел» — в «Не отвечает звонок/чат» (схема владельца 04.12.2026); пришедшего туда не отправить."""
        for substage in ('expected', 'no_show', None):
            self.check({'stage': 'invited_office', 'substage': substage}, 'no_response', ['owner'])
        with self.assertRaises(rules.TransitionError) as caught:
            self.check({'stage': 'invited_office', 'substage': 'came'}, 'no_response', ['owner'])
        self.assertEqual(caught.exception.code, 'HIRING_ALREADY_CAME')
        with self.assertRaises(rules.TransitionError) as caught:
            self.check({'stage': 'invited_office', 'substage': 'expected'}, 'no_response', ['trainer', 'dept_head'])
        self.assertEqual(caught.exception.code, 'HIRING_FORBIDDEN')
        for stage in ('in_work', 'online_interview', 'invited_training'):
            with self.assertRaises(rules.TransitionError) as caught:
                self.check({'stage': stage, 'substage': 'dial'}, 'no_response', ['owner', 'lead'])
            self.assertEqual(caught.exception.code, 'HIRING_BAD_TRANSITION', stage)

    def test_who_may_do_what(self):
        # «Отработал 7 дней» не переход ни для кого — ни для руководителя отдела с семью сменами (SZOV-10).
        for kinds in (['dept_head'], ['owner', 'lead'], ['dept_head', 'owner', 'lead', 'trainer']):
            with self.assertRaises(rules.TransitionError) as caught:
                self.check({'stage': 'on_line'}, 'hired', kinds, payload={'shifts_done': 12})
            self.assertEqual(caught.exception.code, 'HIRING_BAD_TRANSITION')
        with self.assertRaises(rules.TransitionError) as caught:
            self.check({'stage': 'on_line'}, 'dropped', ['trainer'], payload={'initiator': 'self', 'reason_id': 1, 'day': 2})
        self.assertEqual(caught.exception.code, 'HIRING_FORBIDDEN')
        self.assertIn('руководитель отдела', caught.exception.message)
        self.check({'stage': 'on_line'}, 'dropped', ['dept_head'], payload={'initiator': 'self', 'reason_id': 1, 'day': 2})
        self.check({'stage': 'invited_training'}, 'on_training', ['trainer'])
        with self.assertRaises(rules.TransitionError):
            self.check({'stage': 'refused'}, 'in_work', ['owner'])
        self.check({'stage': 'dropped'}, 'in_work', ['lead'])

    def test_line_needs_the_operator_account(self):
        """Владелец 17.12.2026: «Как они могут выйти на линию если операторского аккаунта ещё нет». Отказ говорит, кто его
        оформит и что отметить сейчас, — раньше просьбы о дате; с аккаунтом переход прежний."""
        card = {'stage': 'on_training', 'attestation': 'passed'}
        for kinds in (['trainer'], ['owner'], ['lead'], ['trainer', 'owner', 'lead', 'dept_head']):
            for payload in ({}, {'line_started_at': '2026-12-18'}):
                with self.assertRaises(rules.TransitionError) as caught:
                    self.check(card, 'on_line', kinds, payload=payload)
                self.assertEqual(caught.exception.code, 'HIRING_NO_OPERATOR')
        self.assertIn('оформит супервайзер', caught.exception.message)
        self.assertIn('«Сдал аттестацию»', caught.exception.message)
        ready = dict(card, has_operator=True)
        with self.assertRaises(rules.TransitionError) as caught:
            self.check(ready, 'on_line', ['trainer'])
        self.assertEqual(caught.exception.code, 'HIRING_NEED_LINE_DATE')
        for kinds in (['trainer'], ['owner'], ['lead']):
            self.check(ready, 'on_line', kinds, payload={'line_started_at': '2026-12-18'})
        with self.assertRaises(rules.TransitionError) as caught:                    # чужому — «кто вправе», а не про аккаунт
            self.check(card, 'on_line', ['dept_head'])
        self.assertEqual(caught.exception.code, 'HIRING_FORBIDDEN')
        self.assertEqual([pair for pair, rule in rules.TRANSITIONS.items() if rule.get('operator')], [('on_training', 'on_line')])

    def test_the_line_is_a_target_only_with_the_account(self):
        """Цели карточки: «Вышел на линию» есть, только когда аккаунт есть; в списках о нём не знают — и цели нет."""
        from hiring import routes
        ctx = {'user_id': 1, 'role': 'super_admin', 'name': 'Админ'}
        for has_operator, targets in ((None, ['dropped']), (False, ['dropped']), (True, ['on_line', 'dropped'])):
            card = {'id': 5, 'stage': 'on_training', 'phone': None}
            if has_operator is not None:
                card['has_operator'] = has_operator
            self.assertEqual(routes.public_card(card, ctx)['targets'], targets)
        self.assertEqual(routes.public_card({'id': 5, 'stage': 'on_line', 'phone': None}, ctx)['targets'], ['dropped'])
        self.assertEqual(routes.public_card({'id': 5, 'stage': 'responses', 'phone': None}, ctx)['targets'], [])

    def test_drop_needs_initiator_reason_day(self):
        card = {'stage': 'on_training'}
        with self.assertRaises(rules.TransitionError) as caught:
            self.check(card, 'dropped', ['trainer'], payload={'initiator': 'self', 'reason_id': 1})
        self.assertEqual(caught.exception.code, 'HIRING_NEED_DAY')
        self.check(card, 'dropped', ['trainer'], payload={'initiator': 'we', 'reason_id': 1, 'day': 3})
        self.assertEqual(rules.drop_stage_for('on_line'), 'line')
        self.assertEqual(rules.drop_stage_for('on_training'), 'training')

    def test_group_seats(self):
        # Место занимает приглашённый и не отпавший: отказ до обучения и отсев место освобождают.
        self.assertEqual(rules.SEAT_STAGES, ('invited_training', 'on_training', 'on_line', 'hired'))
        self.assertEqual(rules.seats_free(12, 8), 4)
        self.assertEqual(rules.seats_free(3, 3), 0)
        self.assertEqual(rules.seats_free(3, 5), 0)
        self.assertEqual(rules.seats_free(10, None), 10)
        self.assertIsNone(rules.seats_free(None, 4))    # группа до 18.11.2026: вместимость не задана
        # До приглашения на обучение карточка — работа рекрутера: тренер её не видит, даже если она помнит группу.
        self.assertEqual(rules.TRAINER_HIDDEN_STAGES, ('contacts', 'responses', 'in_work', 'invited_office', 'online_interview',
                                                       'no_response'))
        self.assertFalse(set(rules.TRAINER_HIDDEN_STAGES) & set(rules.SEAT_STAGES))

    def test_parse_capacity(self):
        for raw, expected in ((12, 12), ('12', 12), (' 7 ', 7), (12.0, 12), (1, 1), (500, 500)):
            self.assertEqual(rules.parse_capacity(raw), expected, raw)
        for raw in (None, '', 0, -3, 501, '1e3', 'abc', 2.5, True, False, [], {}):
            self.assertIsNone(rules.parse_capacity(raw), raw)

    def test_actor_kinds(self):
        caps = {'lead': False, 'recruiter': True, 'headed_ids': [5], 'super_admin': False}
        card = {'recruiter_id': 7, 'group_id': 3, 'department_id': 5}
        self.assertEqual(rules.actor_kinds(caps, card, 7, trainer_group_ids=[3]), {'recruiter', 'owner', 'trainer', 'dept_head'})
        self.assertEqual(rules.actor_kinds(caps, card, 8, trainer_group_ids=[]), {'recruiter', 'dept_head'})
        # Выдачу сняли — «владельцем» своей старой карточки человек больше не считается.
        self.assertEqual(rules.actor_kinds({'lead': False, 'recruiter': False, 'headed_ids': []}, card, 7, trainer_group_ids=[3]), {'trainer'})
        self.assertIn('lead', rules.actor_kinds({'lead': True, 'headed_ids': []}, card, 8))
        self.assertIn('dept_head', rules.actor_kinds({'super_admin': True, 'headed_ids': []}, card, 8))


class AccessTests(unittest.TestCase):
    def test_lead_circle(self):
        self.assertTrue(access.is_lead(ctx(role='super_admin')))
        self.assertTrue(access.is_lead(ctx(headed_codes=['hr'])))
        self.assertTrue(access.is_lead(ctx(department_code='hr', role='hr_manager')))
        self.assertTrue(access.is_lead(ctx(grant='lead')))
        self.assertFalse(access.is_lead(ctx(grant='staff')))

    def test_recruiters_and_remote_phones(self):
        remote = ctx(grant='remote')
        self.assertTrue(access.can_open_section(remote))
        self.assertTrue(access.is_remote(remote))
        self.assertFalse(access.sees_phone(remote, {'recruiter_id': None}))
        self.assertFalse(access.sees_phone(remote, {'recruiter_id': 8}))
        self.assertTrue(access.sees_phone(remote, {'recruiter_id': 7}))
        self.assertTrue(access.sees_phone(ctx(grant='staff'), {'recruiter_id': None}))
        self.assertFalse(access.can_upload(remote))
        self.assertFalse(access.can_manage(ctx(grant='staff')))

    def test_trainer_and_dept_head(self):
        # Тренеру раздел открыт ролью, и без группы (владелец 18.11.2026): группы он заводит сам.
        self.assertTrue(access.can_open_section(ctx(role='trainer')))
        self.assertTrue(access.can_open_section(ctx(role=' Trainer ')))
        self.assertTrue(access.can_open_section(ctx(role='trainer', trainer_group_ids=[4])))
        self.assertFalse(access.can_open_section(ctx(role='trainer', status='fired')))
        # Тренер группы без роли «тренер» — тоже тренер, пока группа действует.
        self.assertTrue(access.is_trainer(ctx(role='operator', trainer_group_ids=[4])))
        self.assertFalse(access.is_trainer(ctx(role='trainee')))
        # Глава отдела без вакансии в воронке: в пилоте заявок раздел закрыт, после пилота (10.12.2026) открыт ради
        # вкладки «Заявки» — заявку на рост заводит глава любого отдела.
        from unittest import mock
        from hr_process import access as hr_access
        with mock.patch.object(hr_access, 'PILOT', True):
            self.assertFalse(access.can_open_section(ctx(role='admin', headed_ids=[9], vacancy_department_ids=[3])))
        with mock.patch.object(hr_access, 'PILOT', False):
            self.assertTrue(access.can_open_section(ctx(role='admin', headed_ids=[9], vacancy_department_ids=[3])))
        self.assertTrue(access.can_open_section(ctx(role='admin', headed_ids=[9], vacancy_department_ids=[9, 3])))
        self.assertFalse(access.can_see_pool(ctx(role='trainer', trainer_group_ids=[4])))
        trainer = access.capabilities(ctx(role='trainer'))
        self.assertTrue(trainer['trainer'] and trainer['groups'])
        self.assertFalse(trainer['lead'] or trainer['manage'] or trainer['recruiter'] or trainer['pool'] or trainer['take'])
        self.assertEqual(trainer['trainer_group_ids'], [])
        self.assertEqual(access.scope_label(ctx(role='trainer')), 'Тренер')

    def test_who_edits_groups(self):
        trainer = ctx(role='trainer')
        self.assertTrue(access.can_edit_group(trainer, {'trainer_id': 7}))
        self.assertFalse(access.can_edit_group(trainer, {'trainer_id': 8}))
        self.assertFalse(access.can_edit_group(trainer, {'trainer_id': None}))
        self.assertTrue(access.can_edit_group(ctx(grant='lead'), {'trainer_id': 8}))
        self.assertTrue(access.can_edit_group(ctx(role='super_admin'), {'trainer_id': None}))
        # Рекрутер и руководитель отдела групп не ведут; свою группу правит её тренер, кем бы он ни был по роли.
        self.assertFalse(access.can_manage_groups(ctx(grant='staff')))
        self.assertFalse(access.can_edit_group(ctx(grant='staff'), {'trainer_id': 8}))
        self.assertTrue(access.can_edit_group(ctx(grant='staff'), {'trainer_id': 7}))
        self.assertFalse(access.can_manage_groups(ctx(role='admin', headed_ids=[9], vacancy_department_ids=[9])))
        self.assertTrue(access.capabilities(ctx(grant='lead'))['groups'])

    def test_trainer_reads_the_whole_funnel(self):
        # Владелец 19.11.2026: тренеру — все кандидаты для чтения. Только роли «тренер»: назначенный тренер группы
        # без роли, рекрутер и глава отдела читают, как раньше, свой круг.
        self.assertTrue(access.can_read_all(ctx(role='trainer')))
        self.assertTrue(access.capabilities(ctx(role=' Trainer '))['read_all'])
        for other in (ctx(role='operator', trainer_group_ids=[4]), ctx(grant='staff'), ctx(grant='lead'),
                      ctx(role='admin', headed_ids=[9], vacancy_department_ids=[9])):
            self.assertFalse(access.capabilities(other)['read_all'], other)
        # Читать — не действовать: брать в работу, добавлять отклики и вести справочники тренер не может.
        caps = access.capabilities(ctx(role='trainer'))
        self.assertFalse(caps['take'] or caps['pool'] or caps['add_response'] or caps['manage'] or caps['recruiter'])

    def test_who_creates_groups(self):
        # Новые группы — руководитель и роль «тренер». Тренер группы без роли (его назначил руководитель) свою
        # группу ведёт, но новыми группами продлевать себе раздел не может (разбор 18.11.2026).
        self.assertTrue(access.can_create_groups(ctx(role='trainer')))
        self.assertTrue(access.can_create_groups(ctx(grant='lead')))
        self.assertTrue(access.can_create_groups(ctx(role='super_admin')))
        appointed = ctx(role='operator', trainer_group_ids=[4])
        self.assertTrue(access.can_manage_groups(appointed) and not access.can_create_groups(appointed))
        self.assertFalse(access.can_create_groups(ctx(grant='staff')))
        caps = access.capabilities(appointed)
        self.assertTrue(caps['groups'] and not caps['create_groups'])
        self.assertTrue(access.capabilities(ctx(role='trainer'))['create_groups'])

    def test_fired_sees_nothing(self):
        self.assertFalse(access.can_open_section(ctx(role='super_admin', status='fired')))
        self.assertFalse(access.can_open_section(ctx(grant='staff', status='dismissal')))

    def test_stranger(self):
        self.assertFalse(access.can_open_section(ctx()))
        caps = access.capabilities(ctx(grant='staff'))
        self.assertTrue(caps['recruiter'] and caps['take'] and caps['add_response'])
        self.assertFalse(caps['lead'] or caps['manage'] or caps['reports'])
        self.assertEqual(access.scope_label(ctx(grant='remote')), 'Удалённый рекрутер')


class UploadTests(unittest.TestCase):
    def test_csv_with_headers_and_duplicates(self):
        raw = 'ФИО;Телефон;Город;Комментарий\nИванов Иван;8 705 123 45 67;Алматы;ок\nПетров;+7 701 000 00 00;;\nСидоров;77051234567;Астана;повтор\nБез номера;;;\n'.encode('cp1251')
        contacts, errors, total = upload.parse(raw, 'база.csv')
        self.assertEqual(total, 4)
        self.assertEqual([c['phone'] for c in contacts], ['+77051234567', '+77010000000'])
        self.assertEqual(contacts[0]['full_name'], 'Иванов Иван')
        self.assertEqual(contacts[0]['city'], 'Алматы')
        self.assertEqual([e['error'] for e in errors], ['Повтор номера в файле', 'Пустой или неразборный номер'])
        self.assertEqual([e['row'] for e in errors], [4, 5])

    def test_xlsx_without_headers_uses_tz_order(self):
        book = Workbook()
        sheet = book.active
        sheet.append(['Асель', 7051112233, 'Шымкент', None])
        sheet.append([None, None, None, None])
        sheet.append(['Данияр', '8 (777) 555 66 77', '', 'вечером'])
        stream = io.BytesIO()
        book.save(stream)
        contacts, errors, total = upload.parse(stream.getvalue(), 'контакты.xlsx')
        self.assertEqual(total, 2)
        self.assertEqual(errors, [])
        self.assertEqual(contacts[0], {'row': 1, 'full_name': 'Асель', 'phone': '+77051112233', 'city': 'Шымкент', 'comment': None})
        self.assertEqual(contacts[1]['phone'], '+77775556677')
        self.assertEqual(contacts[1]['comment'], 'вечером')

    def test_wrong_format(self):
        with self.assertRaises(upload.UploadError):
            upload.parse(b'x', 'файл.pdf')


class HHTests(unittest.TestCase):
    """Отклики hh.kz от моста на шлюзе (hiring/hh.py): разбор темы, настройки руководителя, вид для «Настроек»."""

    RAW = {'topic_id': '5735665687', 'vacancy_id': '139445254', 'vacancy_name': '  Супервайзер   контакт-центра ',
           'responded_at': '2026-11-23T12:30:00.370925+03:00', 'last_name': 'Иванов', 'first_name': 'Иван',
           'middle_name': '', 'phone': '+7 (701) 234-56-78', 'city': 'Алматы',
           'resume_hash': '9F2c4a1b0d3e5f6a7b8c9d0e1f2a3b4c5d6e7f'}

    def test_clean_item(self):
        item = hh.clean_item(self.RAW)
        self.assertEqual(item['topic_id'], 5735665687)
        self.assertEqual(item['vacancy_id'], '139445254')
        self.assertEqual(item['vacancy_name'], 'Супервайзер контакт-центра')
        # Время hh — московское с поясом; у портала — наивное время Алматы (+2 часа).
        self.assertEqual(item['responded_at'], datetime(2026, 11, 23, 14, 30, 0, 370925))
        self.assertEqual(item['full_name'], 'Иванов Иван')
        self.assertEqual(rules.normalize_phone(item['phone']), '+77012345678')
        self.assertEqual(item['resume_url'], 'https://hh.kz/resume/9f2c4a1b0d3e5f6a7b8c9d0e1f2a3b4c5d6e7f'
                                             '?vacancyId=139445254&t=5735665687')

    def test_clean_resume(self):
        """Резюме от моста (владелец 23.11.2026: «все резюме и письмо человека который обратился отобразились сразу в
        карточке»): подписи вместо кодов hh, длины в потолках, лишних ключей (контактов) нет."""
        raw = {'title': ' Оператор  call-центра ', 'salary': {'amount': 250000, 'currency': 'KZT'}, 'age': 27,
               'gender': 'female', 'area': 'Алматы', 'metro': 'Алатау', 'citizenship': ['Казахстан'],
               'relocation': 'no_relocation', 'business_trips': 'never', 'travel_time': 'any',
               'employment': ['full', 'part'], 'schedule': ['shift', 'новый_код'], 'formats': ['ON_SITE'],
               'experience_total': {'years': 0, 'months': 70},
               'experience': [{'company': 'ТОО Ромашка', 'area': 'Алматы', 'position': 'Оператор', 'start': '2020-01-01',
                               'end': None, 'years': 5, 'months': 10, 'description': 'Звонки\r\n\r\n\r\nЧаты'},
                              {'company': None, 'position': None}],
               'education_level': 'higher', 'education': [{'name': 'КазНУ', 'year': 2019}], 'courses': [{'name': ''}],
               'languages': [{'title': 'Русский', 'degree': 'l1'}, {'title': 'Английский', 'degree': 'b1'}],
               'key_skills': ['Продажи', 'CRM'], 'about': 'я' * 7000, 'driver_license': ['B'], 'medical_book': True,
               'email': 'candidate@example.com', 'phone': '+7 701 000 00 00'}
        resume = hh.clean_resume(raw)
        self.assertEqual(resume['title'], 'Оператор call-центра')
        self.assertEqual(resume['salary'], {'amount': 250000, 'currency': 'KZT', 'sign': '₸'})
        self.assertEqual((resume['age'], resume['gender'], resume['area'], resume['metro'], resume['citizenship']),
                         (27, 'женщина', 'Алматы', 'Алатау', ['Казахстан']))
        self.assertEqual((resume['relocation'], resume['business_trips'], resume['travel_time']),
                         ('не готов к переезду', 'не готов к командировкам', 'не имеет значения'))
        self.assertEqual(resume['employment'], ['полная занятость', 'частичная занятость'])
        self.assertEqual(resume['schedule'], ['сменный график', 'новый_код'])         # незнакомый код hh — как есть
        self.assertEqual(resume['formats'], ['на месте работодателя'])
        self.assertEqual(resume['experience_total'], {'years': 5, 'months': 10})        # 70 месяцев — 5 лет 10 мес.
        self.assertEqual(resume['experience'], [{'company': 'ТОО Ромашка', 'area': 'Алматы', 'position': 'Оператор',
                                                 'start': '2020-01-01', 'end': None, 'span': {'years': 5, 'months': 10},
                                                 'description': 'Звонки\n\nЧаты'}])
        self.assertEqual((resume['education_level'], resume['education'], resume['courses']),
                         ('высшее', [{'name': 'КазНУ', 'organization': None, 'result': None, 'year': 2019}], []))
        self.assertEqual(resume['languages'], [{'title': 'Русский', 'level': 'родной'},
                                               {'title': 'Английский', 'level': 'B1 — средний'}])
        self.assertEqual((resume['key_skills'], len(resume['about']), resume['driver_license'], resume['medical_book']),
                         (['Продажи', 'CRM'], 6000, ['B'], True))
        self.assertFalse({'email', 'phone'} & set(resume))                               # контактов в резюме нет
        self.assertIsNone(hh.clean_resume(None))
        self.assertIsNone(hh.clean_resume({'email': 'x@example.com'}))                   # одни контакты — резюме нет
        item = hh.clean_item(dict(self.RAW, resume=raw, letter='  Здравствуйте!\r\n\r\n\r\nХочу к вам.  '))
        self.assertEqual((item['letter'], item['resume']['title']), ('Здравствуйте!\n\nХочу к вам.', 'Оператор call-центра'))
        self.assertEqual((hh.clean_item(self.RAW)['resume'], hh.clean_item(self.RAW)['letter']), (None, None))

    def test_clean_item_auto_response(self):
        """Владелец 07.12.2026: «интеграция передавала признак Автоотклик». Мост hh/1.9.0 приносит тег автоотклика hh;
        портал берёт только знакомые коды, мусор — «не автоотклик», а не отказ всей темы; у прежнего моста поля нет."""
        self.assertEqual(hh.AUTO_RESPONSES, {'AUTO_RESPONSE': 'Автоотклик', 'AUTO_RESPONSE_HH_PRO': 'Автоотклик hh PRO'})
        self.assertIsNone(hh.clean_item(self.RAW)['auto_response'])
        for code in hh.AUTO_RESPONSES:
            self.assertEqual(hh.clean_item(dict(self.RAW, auto_response=code))['auto_response'], code)
        for junk in ('auto_response', 'AWAITING_REPLY', '', ['AUTO_RESPONSE'], {'type': 'AUTO_RESPONSE'}, True, 1):
            item = hh.clean_item(dict(self.RAW, auto_response=junk))
            self.assertIsNotNone(item, junk)
            self.assertIsNone(item['auto_response'], junk)

    def test_clean_item_refuses_what_it_cannot_place(self):
        for broken in ({}, {'topic_id': 'x1', 'vacancy_id': '1', 'responded_at': '2026-11-23T10:00:00+03:00'},
                       dict(self.RAW, vacancy_id=None), dict(self.RAW, responded_at='вчера'), 'тема'):
            self.assertIsNone(hh.clean_item(broken))
        # Хеш резюме — только шестнадцатеричный: иначе ссылки нет, отклик всё равно принимается.
        self.assertIsNone(hh.clean_item(dict(self.RAW, resume_hash='../../evil'))['resume_url'])
        self.assertIsNone(hh.resume_url('', '1', '2'))

    def test_parse_moment(self):
        self.assertEqual(hh.parse_moment('2026-11-23T09:28:27+0300'), datetime(2026, 11, 23, 11, 28, 27))
        self.assertEqual(hh.parse_moment('2026-11-23T09:28:27Z'), datetime(2026, 11, 23, 14, 28, 27))
        self.assertEqual(hh.parse_moment('2026-11-23T12:08:00'), datetime(2026, 11, 23, 12, 8))
        self.assertIsNone(hh.parse_moment(None))
        self.assertIsNone(hh.parse_moment('завтра'))

    def test_session_and_vacancies(self):
        self.assertEqual(hh.clean_session({'session': 'ok'}), ('ok', None))
        self.assertEqual(hh.clean_session({'session': 'login_required', 'detail': ' редирект  на вход '}),
                         ('login_required', 'редирект на вход'))
        self.assertEqual(hh.clean_session({'session': 'что-то'})[0], 'error')
        # Мост hh/1.8.0: вход жив, а вакансий компании учётке не видно — своя беда, не «ошибка hh».
        self.assertEqual(hh.clean_session({'session': 'no_access', 'detail': 'учётке не видно ни одной из 8'}),
                         ('no_access', 'учётке не видно ни одной из 8'))
        self.assertIn('не видно вакансий компании', hh.SESSION_TEXTS['no_access'])
        # Сколько вакансий у компании открыто — число или None (прежний мост не сообщает).
        self.assertEqual(hh.clean_account({'manager': ' Руслан  Тестов ', 'employer_id': 10106941, 'open_vacancies': 8}),
                         {'manager': 'Руслан Тестов', 'employer': None, 'employer_id': '10106941', 'open_vacancies': 8})
        for odd in (None, '8', True, -1, 10 ** 9, 8.5):
            self.assertIsNone(hh.clean_account({'open_vacancies': odd})['open_vacancies'], odd)
        self.assertIsNone(hh.clean_vacancies(None))
        self.assertEqual(hh.clean_vacancies([{'id': '1', 'name': 'A', 'area': 'Алматы', 'area_id': 160, 'responses': 5},
                                             {'id': '1', 'name': 'дубль'}, {'id': 'x', 'name': 'B'},
                                             {'id': '2', 'name': ''},
                                             {'id': '3', 'name': 'C', 'area_id': '1' * 12, 'responses': -1}]),
                         [{'id': '1', 'name': 'A', 'area': 'Алматы', 'area_id': 160, 'responses': 5},
                          {'id': '3', 'name': 'C', 'area': None, 'area_id': None, 'responses': None}])

    def test_settings_rules(self):
        settings = {'since': '2026-11-23T12:08:00',
                    'vacancies': {'139508734': {'on': False}, '139079696': {'on': True, 'vacancy_id': 2}}}
        self.assertEqual(hh.since(settings), datetime(2026, 11, 23, 12, 8))
        self.assertEqual(hh.since({}), rules.HH_SINCE_DEFAULT)
        off = {'on': False, 'vacancy_id': None, 'active': False, 'since': None, 'auto_responses': False}
        self.assertEqual(hh.vacancy_rule(settings, '139508734'), off)
        self.assertEqual(hh.vacancy_rule(settings, 139079696),
                         {'on': True, 'vacancy_id': 2, 'active': True, 'since': None, 'auto_responses': False})
        # Новая вакансия hh — выключена (владелец 17.12.2026: «новые вакансии не попадали в воронку автоматически а только
        # после включения и выбора вакансии»); мусор и «on» не true — тоже.
        for key, rules_by_id in (('1', {}), ('1', {'1': 'мусор'}), ('1', {'1': {'vacancy_id': 2}}), ('1', {'1': {'on': 'true', 'vacancy_id': 2}}),
                                 ('1', {'1': {'on': 1, 'vacancy_id': 2}})):
            rule = hh.vacancy_rule({'vacancies': rules_by_id}, key)
            self.assertEqual((rule['on'], rule['active']), (False, False), rules_by_id)
        self.assertEqual(hh.vacancy_rule(settings, '1'), off)
        # Включили, но вакансию iCORE не выбрали (или она — мусор): ждёт выбора, отклики не идут.
        for icore in (None, 0, True, '2', -1):
            rule = hh.vacancy_rule({'vacancies': {'1': {'on': True, 'vacancy_id': icore}}}, '1')
            self.assertEqual((rule['on'], rule['vacancy_id'], rule['active']), (True, None, False), icore)
        # Мосту — нужные вакансии (hh/1.12.0) и, для прежнего моста, все остальные: настройки и кабинет. Закреплённая за
        # «Нелинейной вакансией» нужна и без вакансии iCORE — если включена.
        self.assertEqual((hh.tracked_ids(settings), hh.off_ids(settings)), (['139079696'], ['139508734']))
        self.assertEqual(hh.off_ids(settings, ['1', 139079696, 'мусор', None, '139508734']), ['1', '139508734'])
        waiting = {'vacancies': {'5': {'on': True}, '6': {'on': True, 'vacancy_id': 2}, '7': {'on': False, 'vacancy_id': 2},
                                 '8': {'on': False}, 'x': {'on': True, 'vacancy_id': 2}}}
        self.assertEqual((hh.tracked_ids(waiting), hh.off_ids(waiting)), (['6'], ['5', '7', '8']))
        self.assertEqual((hh.tracked_ids(waiting, {'5': {}, '8': {}, '9': {}}), hh.off_ids(waiting, ['9'], {'5': {}, '8': {}, '9': {}})),
                         (['5', '6'], ['7', '8', '9']))
        self.assertEqual((hh.tracked_ids(None), hh.off_ids(None, ['3'])), ([], ['3']))
        # Автоотклики переносятся только по явному «Переносить» (true): «не переносить», пусто, мусор — нет.
        auto = {'vacancies': {'1': {'on': True, 'auto_responses': False}, '2': {'on': True, 'auto_responses': None},
                              '3': {'on': False, 'auto_responses': False}, '4': 'мусор', '5': {'on': True, 'auto_responses': True},
                              '6': {'on': True, 'auto_responses': 'true'}, 'x': {'auto_responses': True}}}
        self.assertEqual([hh.vacancy_rule(auto, key)['auto_responses'] for key in ('1', '2', '3', '4', '5', '6', '9')],
                         [False, False, False, False, True, False, False])
        self.assertEqual(hh.vacancy_rule(auto, '4'), off)
        # Мосту — где не переносятся: вакансии настроек и те, что он видит в кабинете, кроме выбранных «Переносить».
        self.assertEqual(hh.auto_off_ids(auto), ['1', '2', '3', '4', '6'])
        self.assertEqual(hh.auto_off_ids(auto, ['9', 77, '5', 'мусор', None, '1']), ['1', '2', '3', '4', '6', '77', '9'])
        self.assertEqual(hh.auto_on_ids(auto), ['5'])
        self.assertEqual(hh.auto_off_ids(settings), ['139079696', '139508734'])
        self.assertEqual(hh.auto_on_ids(settings), [])
        self.assertEqual((hh.auto_off_ids(None), hh.auto_off_ids(None, ['3'])), ([], ['3']))
        self.assertEqual((hh.auto_on_ids(None), hh.auto_on_ids({'vacancies': ['мусор']}), hh.off_ids({'vacancies': 'мусор'})),
                         ([], [], []))
        self.assertEqual(hh.vacancy_rule({'vacancies': ['мусор']}, '1')['auto_responses'], False)
        # Решения владельца 23.11.2026: только новые с этой минуты, все вакансии, кроме «Младший маркетолог».
        self.assertEqual(rules.HH_SINCE_DEFAULT, datetime(2026, 11, 23, 12, 8))
        self.assertEqual(rules.HH_OFF_DEFAULT, ('139508734',))
        # «Добавь в настройки возможность выбрать какие вакансии отслеживать»: вакансию включили позже — её отклики с
        # минуты включения (то же «только новые с этой минуты», что у всего моста).
        later = {'since': '2026-11-23T12:08:00', 'vacancies': {'1': {'on': True, 'since': '2026-11-24T10:15:00'},
                                                               '2': {'on': True, 'since': '2026-11-01T00:00:00'},
                                                               '3': {'on': False, 'since': '2026-11-24T10:15:00'}}}
        self.assertEqual(hh.vacancy_rule(later, '1')['since'], datetime(2026, 11, 24, 10, 15))
        self.assertIsNone(hh.vacancy_rule(later, '2')['since'])              # раньше общей отсечки — действует общая
        self.assertIsNone(hh.vacancy_rule(later, '3')['since'])              # выключена — не в счёт
        self.assertEqual(hh.vacancy_since(later, '1'), datetime(2026, 11, 24, 10, 15))
        self.assertEqual(hh.vacancy_since(later, '2'), datetime(2026, 11, 23, 12, 8))
        self.assertEqual(hh.vacancy_since(later, '9'), datetime(2026, 11, 23, 12, 8))   # новая вакансия — общая
        self.assertEqual(hh.since_by_vacancy(later), {'1': datetime(2026, 11, 24, 10, 15)})
        merged = hh.merge_vacancy_settings(
            {'1': {'on': False}, '2': {'on': True, 'vacancy_id': 5, 'since': '2026-11-24T10:15:00'}, '3': {'on': True, 'since': '2026-11-24T10:15:00'},
             '5': {'on': True, 'since': '2026-11-24T10:15:00'}, '6': {'on': True, 'vacancy_id': 5, 'since': '2026-11-24T10:15:00'},
             '7': {'on': True, 'vacancy_id': 5}, '8': {'on': True, 'since': '2026-11-24T10:15:00'}},
            {'1': {'on': True}, '2': {'on': True, 'vacancy_id': 7}, '3': {'on': False}, '4': {'on': True, 'vacancy_id': 7},
             '5': {'on': True, 'vacancy_id': 7}, '6': {'on': True}, '7': {'on': True, 'vacancy_id': 5}, '8': {'on': True}},
            datetime(2026, 11, 25, 9, 30))
        self.assertEqual(merged, {
            '1': {'on': True, 'since': '2026-11-25T09:30:00'},                                  # включили — с этой минуты
            '2': {'on': True, 'vacancy_id': 7, 'since': '2026-11-24T10:15:00'},                 # другая вакансия iCORE — момент цел
            '3': {'on': False},                                                                # выключили — момента нет
            '4': {'on': True, 'vacancy_id': 7, 'since': '2026-11-25T09:30:00'},                 # новая — тоже с этой минуты
            '5': {'on': True, 'vacancy_id': 7, 'since': '2026-11-25T09:30:00'},                 # ждала выбора — пошла сейчас
            '6': {'on': True, 'since': '2026-11-24T10:15:00'},                                  # связь сняли — снова ждёт
            '7': {'on': True, 'vacancy_id': 5},                                                # шла с общей отсечки — так и идёт
            '8': {'on': True, 'since': '2026-11-24T10:15:00'}})                                 # закреплена за нелинейной
        self.assertEqual(hh.merge_vacancy_settings(None, {'1': {'on': True}}, datetime(2026, 11, 25)),
                         {'1': {'on': True, 'since': '2026-11-25T00:00:00'}})
        # «Перенести прежние» держится, пока вакансия идёт; выключили — пропало вместе с моментом.
        asked = {'on': True, 'vacancy_id': 5, 'since': '2026-11-20T10:00:00', 'previous_from': '2026-11-20T10:00:00', 'previous_done': True}
        self.assertEqual(hh.merge_vacancy_settings({'1': asked, '2': asked}, {'1': {'on': True, 'vacancy_id': 5}, '2': {'on': False, 'vacancy_id': 5}},
                                                   datetime(2026, 11, 25)), {'1': asked, '2': {'on': False, 'vacancy_id': 5}})
        # Выбор по автооткликам — из правки как есть: выключение и включение вакансии его не трогают.
        self.assertEqual(hh.merge_vacancy_settings({'1': {'on': False, 'auto_responses': False}},
                                                   {'1': {'on': True, 'auto_responses': False}}, datetime(2026, 11, 25, 9, 30)),
                         {'1': {'on': True, 'auto_responses': False, 'since': '2026-11-25T09:30:00'}})
        # Правка молчит об автооткликах (страница, открытая до выкладки 11.12.2026, «Переносить» полем не слала) —
        # прежний выбор остаётся; правка с выбором — его меняет; выбора не было — его и нет (не переносятся).
        moment = datetime(2026, 12, 11, 15, 0)
        self.assertEqual(hh.merge_vacancy_settings({'1': {'on': True, 'auto_responses': True}, '2': {'on': True, 'auto_responses': False},
                                                    '3': {'on': True, 'auto_responses': 'да'}, '4': {'on': True}},
                                                   {'1': {'on': True}, '2': {'on': False}, '3': {'on': True}, '4': {'on': True},
                                                    '5': {'on': False}}, moment),
                         {'1': {'on': True, 'auto_responses': True}, '2': {'on': False, 'auto_responses': False},
                          '3': {'on': True}, '4': {'on': True}, '5': {'on': False}})
        self.assertEqual(hh.merge_vacancy_settings({'1': {'on': True, 'auto_responses': True}},
                                                   {'1': {'on': True, 'auto_responses': False}}, moment),
                         {'1': {'on': True, 'auto_responses': False}})

    def test_previous_responses_only_by_button(self):
        """Отклики, пришедшие до включения вакансии: сами не идут, по кнопке — не старше 14 дней и не раньше общей отсечки;
        мост сообщил, что дочитал именно этот момент, — «перенесены». У каждой просьбы момент свой: выключили, включили и
        попросили снова — мост дочитывает заново, а не считает прежнюю просьбу исполненной."""
        now = datetime(2026, 12, 17, 15, 0)
        rule = {'on': True, 'vacancy_id': 2, 'since': '2026-12-17T14:00:00', 'auto_responses': False}
        settings = {'since': '2026-11-23T12:08:00', 'vacancies': {'1': rule, '2': {'on': True, 'vacancy_id': 2}, '3': {'on': False, 'vacancy_id': 2},
                                                                  '4': {'on': True, 'since': '2026-12-17T14:00:00'}}}
        self.assertEqual([hh.previous_state(settings, key) for key in ('1', '2', '3', '4', '9')], ['offer', None, None, None, None])
        self.assertEqual(hh.backfill(settings), {})
        for key in ('2', '3', '4', '9'):                   # с общей отсечки, выключена, ждёт вакансии, незнакомая — нечего
            self.assertIsNone(hh.ask_previous(settings, key, now), key)
        asked = dict(settings, vacancies=hh.ask_previous(settings, '1', now))
        self.assertEqual(asked['vacancies']['1'], dict(rule, since='2026-12-03T15:00:00', previous_from='2026-12-03T15:00:00'))
        self.assertEqual({key: asked['vacancies'][key] for key in ('2', '3', '4')}, {key: settings['vacancies'][key] for key in ('2', '3', '4')})
        self.assertEqual(hh.previous_state(asked, '1'), 'asked')
        self.assertIsNone(hh.ask_previous(asked, '1', now))                                  # второй раз — нечего
        self.assertEqual(hh.backfill(asked), {'1': datetime(2026, 12, 3, 15, 0)})
        self.assertEqual(hh.since_by_vacancy(asked)['1'], datetime(2026, 12, 3, 15, 0))      # и обычный опрос — с него же
        # Выключили или отвязали, пока мост не дочитал, — просить его больше не о чем.
        for stopped in ({'on': False}, {'vacancy_id': None}):
            self.assertEqual(hh.backfill(dict(asked, vacancies={'1': dict(asked['vacancies']['1'], **stopped)})), {}, stopped)
        # Мост: чужой момент, мусор и чужая вакансия — не «перенесены»; свой (с поясом) — да, один раз.
        for reported in (None, [], {}, {'1': '2026-12-01T00:00:00+05:00'}, {'1': 'мусор'}, {'2': '2026-12-03T15:00:00+05:00'}):
            self.assertIsNone(hh.previous_done(asked, reported), reported)
        done = dict(asked, vacancies=hh.previous_done(asked, {'1': '2026-12-03T10:00:00+00:00', '7': 'x'}))
        self.assertEqual((hh.previous_state(done, '1'), hh.previous_done(done, {'1': '2026-12-03T10:00:00+00:00'})), ('done', None))
        self.assertEqual(hh.backfill(done), hh.backfill(asked))                              # мосту — тот же момент: повторно не листает
        # Выключили и включили позже — снова «с этой минуты», и просьба уже с другим моментом.
        again = datetime(2026, 12, 18, 9, 30)
        off = hh.merge_vacancy_settings(done['vacancies'], {'1': {'on': False, 'vacancy_id': 2}}, again)
        on = dict(settings, vacancies=hh.merge_vacancy_settings(off, {'1': {'on': True, 'vacancy_id': 2}}, again))
        self.assertEqual(hh.previous_state(on, '1'), 'offer')
        self.assertEqual(hh.backfill(dict(on, vacancies=hh.ask_previous(on, '1', again))), {'1': datetime(2026, 12, 4, 9, 30)})
        # Раньше общей отсечки моста прежних не бывает.
        early = {'since': '2026-11-23T12:08:00', 'vacancies': {'1': dict(rule, since='2026-11-25T10:00:00')}}
        self.assertEqual(hh.ask_previous(early, '1', datetime(2026, 11, 25, 11, 0))['1']['previous_from'], '2026-11-23T12:08:00')

    def test_bridge_pace(self):
        """Владелец 23.11.2026: «максимально безопасно… чтобы не получить банов», затем «добавь случайный тайминг в
        опросе лидов а ночью от 45 мин до 2 часов» — пауза случайная: днём 2–5 минут, ночью 45 минут – 2 часа, но не
        дальше начала дня; «не на связи» — не раньше полутора пауз с пятью минутами запаса (и не раньше 20 минут)."""
        low, high = SimpleNamespace(randint=lambda a, _b: a), SimpleNamespace(randint=lambda _a, b: b)
        self.assertEqual([rules.hh_poll_seconds(datetime(2026, 11, 23, 8, 0), low),
                          rules.hh_poll_seconds(datetime(2026, 11, 23, 20, 59), high)], [120, 300])
        self.assertEqual([rules.hh_poll_seconds(datetime(2026, 11, 23, 21, 0), r) for r in (low, high)], [2700, 7200])
        self.assertEqual(rules.hh_poll_seconds(datetime(2026, 11, 24, 5, 0), low), 2700)
        # Под утро ночная пауза не перескакивает начало дня: первый опрос — в 8:02–8:05, а не к девяти-десяти.
        self.assertEqual(rules.hh_poll_seconds(datetime(2026, 11, 24, 7, 0), high), 3600 + 300)
        self.assertEqual(rules.hh_poll_seconds(datetime(2026, 11, 24, 7, 30), low), 1800 + 120)
        for _ in range(300):
            self.assertTrue(120 <= rules.hh_poll_seconds(datetime(2026, 11, 23, 13, 0)) <= 300)
            self.assertTrue(2700 <= rules.hh_poll_seconds(datetime(2026, 11, 24, 0, 30)) <= 7200)
        self.assertGreater(len({rules.hh_poll_seconds(datetime(2026, 11, 23, 13, 0)) for _ in range(50)}), 1)
        self.assertEqual(rules.hh_silent_after(300).total_seconds(), 1200)
        self.assertEqual(rules.hh_silent_after(7200).total_seconds(), 11100)
        self.assertEqual(rules.hh_silent_after(None).total_seconds(), 1200)
        self.assertEqual(rules.hh_silent_after('мусор').total_seconds(), 1200)
        # Свой отступ моста при беде с hh (сторож ждёт не раньше него): секунды, мусор — ноль.
        self.assertEqual(hh.clean_pause({'pause_sec': 1800.0}), 1800)
        self.assertEqual(hh.clean_pause({'pause_sec': 10 ** 9}), hh.PAUSE_MAX_SECONDS)
        for broken in (None, {}, {'pause_sec': None}, {'pause_sec': True}, {'pause_sec': 'полчаса'},
                       {'pause_sec': -5}, {'pause_sec': float('nan')}, {'pause_sec': float('inf')}):
            self.assertEqual(hh.clean_pause(broken), 0)

    def test_clean_vacancy_settings(self):
        # Включена — только явное true (владелец 17.12.2026: новые — «только после включения»).
        self.assertEqual(hh.clean_vacancy_settings({'1': {'on': False}, '2': {'on': True, 'vacancy_id': '7'},
                                                    '3': {'vacancy_id': None}, '4': {'on': 'true', 'vacancy_id': 7}, '5': {'on': True}}, {7}),
                         {'1': {'on': False}, '2': {'on': True, 'vacancy_id': 7}, '3': {'on': False},
                          '4': {'on': False, 'vacancy_id': 7}, '5': {'on': True}})
        # Автоотклики (владелец 07.12.2026): выбор хранится как есть — «Переносить» (true) и «Не переносить» (false); не
        # выбор (строка, число, пусто) — поля нет, и автоотклики не переносятся (владелец 11.12.2026).
        self.assertEqual(hh.clean_vacancy_settings({'1': {'on': True, 'auto_responses': False}, '2': {'on': True, 'auto_responses': True},
                                                    '3': {'on': True, 'auto_responses': 'false'}, '4': {'on': False, 'auto_responses': False},
                                                    '5': {'on': True, 'auto_responses': 1}, '6': {'on': True, 'auto_responses': None}}, {7}),
                         {'1': {'on': True, 'auto_responses': False}, '2': {'on': True, 'auto_responses': True}, '3': {'on': True},
                          '4': {'on': False, 'auto_responses': False}, '5': {'on': True}, '6': {'on': True}})
        for broken in (None, [], {'x': {'on': True}}, {'1': 'on'}, {'1': {'vacancy_id': 'abc'}}, {'1': {'vacancy_id': 8}}):
            with self.assertRaises(ValueError):
                hh.clean_vacancy_settings(broken, {7})

    def test_view(self):
        now = datetime(2026, 11, 23, 13, 0)
        row = {'settings': {'vacancies': {'2': {'on': False}, '3': {'on': True, 'auto_responses': False},
                                          '4': {'on': True, 'auto_responses': True}}},
               'cursor': {'bridge': {'seen_at': '2026-11-23T12:59:00', 'session': 'ok', 'version': 'hh/1.0.0'},
                          'account': {'manager': 'Руслан', 'employer': 'Ресурс Плюс KZ'},
                          'vacancies': [{'id': '1', 'name': 'Оператор'}, {'id': '2', 'name': 'Маркетолог'},
                                        {'id': '3', 'name': 'Супервайзер'}, {'id': '4', 'name': 'Юрист'}]}}
        view = hh.view(row, now, pool={'2': 638, 9: 1})
        self.assertEqual(view['since'], '2026-11-23T12:08')
        self.assertFalse(view['silent'])
        # Автоотклики (07.12.2026) — у каждой вакансии: по нему страница узнаёт, что сервер умеет этот выбор. Новая
        # вакансия и вакансия без выбора — «Не переносить» (владелец 11.12.2026), «Переносить» — только выбранная.
        self.assertEqual([(v['id'], v['on'], v['auto_responses']) for v in view['vacancies']],
                         [('1', False, False), ('2', False, False), ('3', True, False), ('4', True, True)])
        # Новая вакансия выключена, и руководитель её ещё не трогал (configured); включённая без вакансии iCORE ждёт выбора
        # — отклики не идут (active). pool — сколько карточек можно убрать из «Откликов».
        self.assertEqual([(v['active'], v['configured'], v['pool'], v['previous']) for v in view['vacancies']],
                         [(False, False, 0, None), (False, True, 638, None), (False, True, 0, None), (False, True, 0, None)])
        linked = {'settings': {'vacancies': {'3': {'on': True, 'vacancy_id': 7, 'since': '2026-11-23T12:30:00'},
                                             '4': {'on': True, 'vacancy_id': 7, 'since': '2026-11-23T12:30:00'}, '2': {'on': False},
                                             '1': {'on': True, 'since': '2026-11-23T12:30:00'}}},
                  'cursor': row['cursor']}
        shown = {v['id']: v for v in hh.view(linked, now, nl_links={'1': {'id': 4, 'title': 'Оператор'}, '4': {'id': 5, 'title': 'Юрист'},
                                                                    '2': {'id': 6, 'title': 'Маркетолог'}})['vacancies']}
        # Закреплённая за нелинейной идёт и без вакансии iCORE, а о прежних откликах там свой вопрос.
        self.assertEqual({key: (v['active'], v['previous']) for key, v in shown.items()},
                         {'1': (True, None), '2': (False, None), '3': (True, 'offer'), '4': (True, None)})
        self.assertTrue(hh.view(row, datetime(2026, 11, 23, 13, 30))['silent'])
        self.assertEqual(hh.view(None, now)['vacancies'], [])


class CallsTests(unittest.TestCase):
    """Звонки из телефонии Binotel (hiring/calls.py): разбор вебхука и истории, исход, запись."""

    WEBHOOK = {
        'callDetails[generalCallID]': '4411', 'callDetails[callType]': '1', 'callDetails[internalNumber]': '8501',
        'callDetails[externalNumber]': '77051234567', 'callDetails[disposition]': 'ANSWER', 'callDetails[billsec]': '187',
        'callDetails[waitsec]': '12', 'callDetails[startTime]': '1793350000', 'callDetails[recordingStatus]': '1',
        'callDetails[companyID]': '77', 'requestType': 'apiCallCompleted',
    }

    def test_result_mapping_matches_remote_call_center(self):
        from hiring import calls
        self.assertEqual(calls.map_result('ANSWER'), 'answered')
        self.assertEqual(calls.map_result('vm-success'), 'answered')
        self.assertEqual(calls.map_result('BUSY'), 'busy')
        self.assertEqual(calls.map_result('NOANSWER'), 'no_answer')
        self.assertEqual(calls.map_result('CANCEL'), 'no_answer')
        self.assertEqual(calls.map_result('CONGESTION'), 'other')
        for pending in ('', 'ONLINE', 'CALLING', 'RINGING'):
            self.assertEqual(calls.map_result(pending), '')

    def test_webhook_fields_become_a_call(self):
        from hiring import calls
        call = calls.from_webhook(self.WEBHOOK)
        self.assertEqual(call['general_call_id'], '4411')
        self.assertEqual(call['internal_number'], '8501')
        self.assertEqual(call['external_phone'], '+77051234567')
        self.assertEqual(call['direction'], 'out')
        self.assertEqual((call['billsec'], call['waitsec']), (187, 12))
        self.assertEqual(call['started_at'], datetime(2026, 10, 30, 13, 46, 40))   # unix UTC → Алматы (+5)
        self.assertTrue(calls.talked(call))
        self.assertEqual(calls.touch_result(call), 'dial')
        self.assertEqual(calls.touch_body(call), 'Исходящий звонок · Дозвонились · 3:07')
        self.assertEqual(calls.recording_state(call), 'available')
        incoming = calls.from_webhook(dict(self.WEBHOOK, **{'callDetails[callType]': '0', 'callDetails[disposition]': 'NOANSWER',
                                                              'callDetails[billsec]': '0'}))
        self.assertEqual(incoming['direction'], 'in')
        self.assertEqual(calls.touch_result(incoming), 'no_answer')
        self.assertEqual(calls.touch_body(incoming), 'Входящий звонок · Не поднял трубку')
        self.assertEqual(calls.recording_state(incoming), 'none')
        self.assertIsNone(calls.from_webhook({'callDetails[generalCallID]': '1'}))          # без линии
        self.assertIsNone(calls.from_webhook({'generalCallID': '', 'internalNumber': '8501'}))

    def test_history_row_becomes_the_same_call(self):
        from hiring import calls
        call = calls.from_history({'general_call_id': '4411', 'call_type': 1, 'internal_number': '8501',
                                   'external_number': '87051234567', 'disposition': 'ANSWER', 'billsec': 61, 'waitsec': 4,
                                   'start_time': 1793350000, 'recording_status': ''})
        self.assertEqual(call['external_phone'], '+77051234567')
        self.assertEqual(call['started_at'], datetime(2026, 10, 30, 13, 46, 40))
        self.assertEqual(calls.format_duration(61), '1:01')
        self.assertIsNone(calls.from_history({'general_call_id': '', 'internal_number': '8501'}))


class ReportFilterTests(unittest.TestCase):
    def test_month_and_cohort_bounds(self):
        filters = reports.parse_filters({'month': '2026-10', 'recruiters': '3,5,x', 'sources': '2'})
        self.assertEqual(filters['cohort_from'], datetime(2026, 10, 1))
        self.assertEqual(filters['cohort_to'], datetime(2026, 11, 1))
        self.assertEqual(filters['recruiters'], [3, 5])
        self.assertEqual(filters['sources'], [2])
        self.assertIsNone(filters['stage'])

    def test_period_overrides_month_and_stage_filter(self):
        filters = reports.parse_filters({'from': '2026-09-15', 'to': '2026-09-20', 'stage': 'on_line', 'stage_from': '2026-09-01'})
        self.assertIsNone(filters['month'])
        self.assertEqual(filters['cohort_to'], datetime(2026, 9, 21))
        self.assertEqual(filters['stage'], 'on_line')
        self.assertEqual(filters['stage_from'], datetime(2026, 9, 1))
        self.assertIsNone(filters['stage_to'])

    def test_recruiter_is_forced_for_non_lead(self):
        filters = reports.parse_filters({'recruiters': '1,2'}, forced_recruiter_id=9)
        self.assertEqual(filters['recruiters'], [9])

    def test_bad_month_falls_back_to_current(self):
        filters = reports.parse_filters({'month': 'oops'})
        self.assertEqual(filters['month'], rules.month_of(rules.now_almaty()))

    def test_rates(self):
        self.assertEqual(rules.through_rate(1, 3), 33.3)
        self.assertIsNone(rules.through_rate(1, 0))
        self.assertEqual(rules.month_bounds('2026-12'), (datetime(2026, 12, 1), datetime(2027, 1, 1)))


class WiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bot = BOT_PY.read_text(encoding='utf-8')
        cls.app = APP_JSX.read_text(encoding='utf-8')
        cls.database = DATABASE_PY.read_text(encoding='utf-8')
        cls.sources = SOURCES_PY.read_text(encoding='utf-8')
        cls.bell = BELL_JSX.read_text(encoding='utf-8')
        cls.scopes = SCOPES_PY.read_text(encoding='utf-8')

    def test_schema_blueprint_flag_and_scheduler(self):
        self.assertIn('self._init_hiring_schema_tx(cursor)', self.database)
        self.assertIn("TG_TABLE_NAME = 'hiring_notifications'", self.database)
        self.assertIn("('trg_bell_hiring_notifications_insert', 'hiring_notifications', 'AFTER INSERT', ''),", self.database)
        self.assertIn('build_hiring_blueprint(', self.bot)
        self.assertIn('build_hiring_external_blueprint(', self.bot)
        self.assertIn('"hiring_access": hiring_access,', self.bot)
        # Линии Binotel «Удаленного КЦ» рекрутерам — сервис раздела по требованию (появляется ниже по файлу).
        self.assertEqual(self.bot.count('dial_list=lambda: _dial_list_service,'), 2)   # Blueprint и сервис
        # Звонки из телефонии: наблюдатель вебхука Binotel и добор истории линий рекрутеров.
        self.assertIn("_dial_list_service.call_observers.append(_HIRING['service'].on_binotel_call)", self.bot)
        self.assertIn("('calls_sync', CronTrigger(", self.bot)
        self.assertIn("if name == 'calls_sync':", self.bot)
        self.assertIn("('shifts_sync', CronTrigger(", self.bot)
        self.assertIn("if name == 'shifts_sync':", self.bot)
        # «Не отвечает звонок/чат» (владелец 20.11.2026): сторож раз в 10 минут.
        self.assertIn("('no_response', CronTrigger(minute='3,13,23,33,43,53'", self.bot)
        self.assertIn("if name == 'no_response':\n            return service.archive_silent()", self.bot)
        # Отклики hh.kz приносит мост на шлюзе по подписи моста; задача hh — его сторож (владелец 23.11.2026) и балл ИИ
        # резюме из базы hh, которым его ещё не поставили (владелец 25.11.2026).
        self.assertIn('app.register_blueprint(build_hiring_hh_agent_blueprint(', self.bot)
        self.assertIn("if name == 'hh':\n", self.bot)
        hh_job = self.bot.split("if name == 'hh':\n", 1)[1].split('        if name ==', 1)[0]
        self.assertIn('alert = service.hh_watchdog()', hh_job)
        self.assertIn('service.hh_base_sweep()', hh_job)
        self.assertIn('return alert', hh_job)
        self.assertNotIn('pull_hh', self.bot)
        for name in ('olx', 'hh', 'next_contacts', 'auto_return', 'overdue'):
            self.assertIn("('%s', CronTrigger(" % name, self.bot)
        self.assertIn("id='hiring_%s' % _hiring_name", self.bot)

    def test_bell_source(self):
        self.assertIn("'hiring': ('hiring',),", self.sources)
        self.assertIn("'hiring': hiring,", self.sources)
        self.assertIn("'hiring'})", self.sources)
        self.assertIn("hiring: { label: 'Воронка найма'", self.bell)

    def test_partner_scope(self):
        self.assertIn("HIRING_LEADS = 'hiring_leads'", self.scopes)
        self.assertIn("'POST /api/hiring/external/responses'", self.scopes)

    def test_menu_guards_and_view(self):
        self.assertIn("const HiringView = lazyWithRetry(() => import('./components/hiring/HiringView'));", self.app)
        self.assertIn("userLike?.hiring_access === true", self.app)
        self.assertIn("(requestedViewFromUrl !== 'hiring' || canAccessHiringSection) &&", self.app)
        self.assertIn("if (view === 'hiring' && !canAccessHiringSection) {", self.app)
        self.assertIn("if (view === 'hiring' && canAccessHiringSection) return;", self.app)
        self.assertEqual(self.app.count("handleSidebarViewNavigation(e, 'hiring')"), 1)
        self.assertEqual(self.app.count('<span className="sidebar-text">Воронка найма</span>'), 1)
        self.assertIn("{view === 'hiring' && canAccessHiringSection && (", self.app)
        self.assertIn('|| canAccessHiringSection\n', self.app)
        # Уход из раздела снимает его метки: карточку (card=…), резюме «Базы hh» (hh_resume=…, владелец 26.11.2026),
        # заявку на найм вкладки «Заявки» (hr_request=… — не request: эту метку снимает «Оплата счетов») и вакансию и
        # резюме «Нелинейных вакансий» (nl_vacancy=…, nl_resume=…, владелец 07.12.2026).
        self.assertEqual(self.app.count(
            "if (nextView !== 'hiring') ['card', 'hh_resume', 'hr_request', 'nl_vacancy', 'nl_resume']"
            ".forEach((name) => url.searchParams.delete(name));"), 2)
        self.assertIn("if (nextView === 'hiring' && Number(target)) {", self.app)
        # Колокол заявки на найм ведёт на неё: target «request:<id>» (notifications/sources.py: hiring).
        self.assertIn("/^request:(\\d+)$/.exec(String(target || ''))", self.app)
        self.assertIn("requestId: Number(hiringRequestTarget[1]),", self.app)
        self.assertIn("if (view !== 'hiring') setHiringFocusRequest(null);", self.app)
        trainer_block = self.app[self.app.index('const TRAINER_ALLOWED_VIEWS'):self.app.index(']);', self.app.index('const TRAINER_ALLOWED_VIEWS'))]
        self.assertIn("'hiring',", trainer_block)


class HhBaseTests(unittest.TestCase):
    """Поиск по базе резюме hh.kz (владелец 25.11.2026): настройка поиска вакансии, запрос к hh, расписание, разбор
    найденного, контакты, текст резюме для ИИ и ответ ИИ."""

    def test_profile_and_keywords(self):
        from hiring import hh_base
        self.assertEqual(hh_base.clean_keywords('оператор call-центра\n"оператор колл-центра", (менеджер)!; Оператор CALL-центра'),
                         ['оператор call-центра', 'оператор колл-центра', 'менеджер'])
        self.assertEqual(len(hh_base.clean_keywords(['слово %d' % n for n in range(30)])), hh_base.KEYWORDS_MAX)
        self.assertEqual(hh_base.clean_profile({'enabled': False}), {'enabled': False, 'portrait': None, 'keywords': []})
        with self.assertRaises(hh_base.ProfileError):
            hh_base.clean_profile({'enabled': True, 'portrait': 'Портрет', 'keywords': []})
        with self.assertRaises(hh_base.ProfileError):
            hh_base.clean_profile({'enabled': True, 'portrait': '  ', 'keywords': ['оператор']})
        profile = hh_base.clean_profile({'enabled': True, 'portrait': ' Портрет\r\n\r\n\r\nсотрудника ', 'keywords': ['оператор']})
        self.assertEqual(profile['portrait'], 'Портрет\n\nсотрудника')
        self.assertIs(hh_base.clean_profile({'enabled': 'true', 'keywords': []})['enabled'], False)   # только true
        self.assertEqual(hh_base.search_text(['оператор call-центра', 'оператор', 'специалист контакт-центра']),
                         '"оператор call-центра" OR оператор OR "специалист контакт-центра"')

    def test_search_task_and_schedule(self):
        from hiring import hh_base
        noon = datetime(2026, 11, 25, 12, 0)
        profile = {'enabled': True, 'keywords': ['оператор'], 'last_run_at': None, 'area_id': 188}
        first = hh_base.search_task(profile, noon)
        self.assertEqual((first['params']['area'], first['params']['search_period'], first['params']['order_by'],
                          first['pages'], first['stop_before'], first['reason']), ('188', '30', 'relevance', 5, None, 'auto'))
        self.assertEqual(hh_base.search_task(dict(profile, area_id=None), noon)['params']['area'], '160')
        later = hh_base.search_task(dict(profile, last_run_at=datetime(2026, 11, 25, 9, 0)), noon, manual=True)
        self.assertEqual((later['params']['search_period'], later['params']['order_by'], later['pages'], later['stop_before'],
                          later['reason']), ('3', 'publication_time', 3, '2026-11-24T09:00:00+05:00', 'manual'))
        self.assertTrue(hh_base.search_due(profile, datetime(2026, 11, 25, 23, 0)))           # первый — в любое время
        ran = dict(profile, last_run_at=datetime(2026, 11, 25, 9, 0))
        self.assertFalse(hh_base.search_due(ran, datetime(2026, 11, 25, 11, 59)))
        self.assertTrue(hh_base.search_due(ran, datetime(2026, 11, 25, 12, 0)))
        self.assertFalse(hh_base.search_due(ran, datetime(2026, 11, 25, 19, 0)))              # вечером — нет
        self.assertFalse(hh_base.search_due(ran, datetime(2026, 11, 26, 8, 59)))
        self.assertTrue(hh_base.search_due(ran, datetime(2026, 11, 26, 9, 0)))
        self.assertFalse(hh_base.search_due(dict(profile, enabled=False), noon))
        self.assertFalse(hh_base.search_due(dict(profile, keywords=[]), noon))
        self.assertTrue(hh_base.run_now_allowed({}, noon))
        self.assertFalse(hh_base.run_now_allowed({'requested_at': datetime(2026, 11, 25, 11, 55)}, noon))
        self.assertTrue(hh_base.run_now_allowed({'last_run_at': datetime(2026, 11, 25, 11, 50)}, noon))
        self.assertEqual(hh_base.contacts_next_check(noon, noon), datetime(2026, 11, 25, 12, 1))
        self.assertEqual(hh_base.contacts_next_check(noon, datetime(2026, 11, 25, 12, 2)), datetime(2026, 11, 25, 12, 3))
        self.assertEqual(hh_base.contacts_next_check(noon, datetime(2026, 11, 25, 12, 9, 59)), datetime(2026, 11, 25, 12, 10))
        self.assertIsNone(hh_base.contacts_next_check(noon, datetime(2026, 11, 25, 12, 10)))

    def test_found_and_contacts(self):
        from hiring import hh_base
        self.assertIsNone(hh_base.clean_found({'hash': 'не хеш'}))
        found = hh_base.clean_found({
            'hash': 'AB12CD3400112233445566778899AABBCCDDEE', 'resume_id': '900000001', 'title': '  Оператор   call-центра ',
            'age': 26, 'gender': 'female', 'area': 'Алматы', 'salary': {'amount': 200000, 'currency': 'KZT'},
            'experience_months': 38, 'experience': [{'company': 'ТОО Ромашка', 'position': 'Продавец', 'start': '2023-09-01'}, 'мусор'],
            'skills': ['Продажи', '', 5], 'job_status': 'active_search', 'online': 1, 'access': 'openned',
            'last_activity_at': '2026-11-25T09:30:00.500+03:00', 'updated_at': '2026-11-24T20:00:00+00:00',
            'topic': {'vacancy_id': 138923446, 'topic_id': 5000000777, 'type': 'INVITATION_BY_EMPLOYER',
                      'at': '2026-11-25T09:40:00.100+03:00'},
            'phone': '+77070000000', 'first_name': 'Нельзя'})
        self.assertEqual(found['hash'], 'ab12cd3400112233445566778899aabbccddee')
        self.assertEqual(found['resume_id'], 900000001)
        self.assertEqual(found['snippet'], {
            'title': 'Оператор call-центра', 'age': 26, 'gender': 'женщина', 'area': 'Алматы',
            'salary': {'amount': 200000, 'currency': 'KZT', 'sign': '₸'}, 'experience_months': 38,
            'experience': [{'company': 'ТОО Ромашка', 'position': 'Продавец', 'start': '2023-09-01', 'end': None}],
            'skills': ['Продажи', '5'], 'job_status': 'active_search', 'online': False})
        self.assertIsNone(found['access'])                       # неизвестное состояние контактов — не выдумываем
        self.assertEqual(found['hh_updated_at'], datetime(2026, 11, 25, 1, 0))
        self.assertEqual(found['last_activity_at'], datetime(2026, 11, 25, 11, 30, 0, 500000))
        self.assertEqual(found['topic'], {'vacancy_id': '138923446', 'topic_id': '5000000777',
                                          'type': 'INVITATION_BY_EMPLOYER', 'at': '2026-11-25T11:40'})
        self.assertNotIn('phone', str(found))
        self.assertIsNone(hh_base.clean_contacts({}))
        self.assertEqual(hh_base.clean_contacts({'last_name': 'Иванова', 'first_name': 'Анна', 'phones': ['+998 90 1', '8 (707) 123-45-67'],
                                                 'email': 'anna@example.kz'}),
                         {'full_name': 'Иванова Анна', 'phone': '+77071234567', 'email': 'anna@example.kz',
                          'phone_raw': '+998 90 1'})
        self.assertIsNone(hh_base.clean_contacts({'first_name': 'Анна', 'phones': ['+998 90 123 45 67']})['phone'])

    def test_phone_glued_from_masked_hh_is_recognised(self):
        """Номер, собранный мостом hh/1.4.1–1.5.0 из урезанного показа «+7 776 622-» («+7 776 7776622»): после кода
        оператора — «7» и тот же код. Настоящие номера — нет."""
        from hiring import hh_base
        for glued in ('+77767776622', '+7 701 770-11-23', '87077707123'):
            self.assertTrue(hh_base.phone_suspect(glued), glued)
        for real in ('+77011234567', '+77767766622', '+77077012345', None, '', '+7701'):
            self.assertFalse(hh_base.phone_suspect(real), real)

    def test_photo_is_checked_by_its_bytes(self):
        """Фото от моста — base64; тип — по самим байтам (JPEG, PNG, WebP), слово моста не в счёт; больше 200 КБ, пусто,
        не base64 или не картинка — None."""
        import base64
        from hiring import hh_base

        def raw(data, kind='image/jpeg'):
            return {'type': kind, 'data': base64.b64encode(data).decode('ascii')}

        jpeg, png = b'\xff\xd8\xff\xe0' + b'1' * 30, b'\x89PNG\r\n\x1a\n' + b'2' * 30
        webp = b'RIFF' + b'\x10\x00\x00\x00' + b'WEBP' + b'3' * 20
        self.assertEqual(hh_base.clean_photo(raw(jpeg)), ('image/jpeg', jpeg))
        self.assertEqual(hh_base.clean_photo(raw(png, 'image/jpeg')), ('image/png', png))
        self.assertEqual(hh_base.clean_photo(raw(webp)), ('image/webp', webp))
        for bad in (raw(b'<html>hello</html>', 'image/jpeg'), raw(b''), raw(jpeg + b'0' * (200 * 1024)),
                    {'type': 'image/jpeg', 'data': 'не base64!'}, {'data': 5}, None, 'строка'):
            self.assertIsNone(hh_base.clean_photo(bad), str(bad)[:40])

    def test_candidate_text_score_and_card_entries(self):
        from hiring import hh, hh_base
        snippet = hh_base.clean_found({'hash': 'b' * 38, 'title': 'Оператор', 'age': 21, 'gender': 'male',
                                       'salary': {'amount': 250000, 'currency': 'KZT'}, 'experience_months': 0,
                                       'skills': ['Excel'], 'job_status': 'looking_for_offers'})['snippet']
        text = hh_base.candidate_text(snippet)
        self.assertIn('Желаемая должность: Оператор', text)
        self.assertIn('О кандидате: 21 лет, мужчина, ожидает 250 000 ₸', text)
        self.assertIn('Общий стаж: нет', text)
        self.assertIn('Статус на hh: Рассматривает предложения', text)
        self.assertIn('краткая карточка', text)
        full = hh.clean_resume({'title': 'Оператор КЦ', 'languages': [{'title': 'Казахский', 'degree': 'l1'}],
                                'experience_total': {'years': 1, 'months': 2}, 'about': 'Люблю людей',
                                'experience': [{'company': 'ТОО', 'position': 'Оператор', 'start': '2024-01-01',
                                                'description': 'Звонки\n\nЧаты'}]})
        text = hh_base.candidate_text(snippet, full)
        self.assertIn('Языки: Казахский (родной)', text)
        self.assertIn('Общий стаж: 1 год 2 мес.', text)
        self.assertIn('- Оператор, ТОО (2024-01-01 — сейчас): Звонки Чаты', text)
        self.assertNotIn('краткая карточка', text)
        self.assertEqual(hh_base.clean_score({'score': '87.6', 'verdict': ' Хороший ', 'pros': ['a', '', 'b', 'c', 'd'],
                                              'cons': None}),
                         {'score': 88, 'verdict': 'Хороший', 'pros': ['a', 'b', 'c'], 'cons': []})
        for bad in ({'score': 101}, {'score': -1}, {'score': 'x'}, None):
            self.assertIsNone(hh_base.clean_score(bad))
        self.assertEqual([hh_base.experience_text(m) for m in (1, 12, 26, 61, 0)],
                         ['1 мес.', '1 год', '2 года 2 мес.', '5 лет 1 мес.', None])
        entries = hh_base.card_entries([{'resume_hash': 'c' * 38, 'hh_vacancy_id': 1, 'vacancy_name': 'Оператор',
                                         'status_at': datetime(2026, 11, 25, 12, 0), 'snippet': snippet, 'resume': None,
                                         'score': 80, 'score_data': {'verdict': 'Ок'}}])
        self.assertEqual((entries[0]['resume']['title'], entries[0]['resume']['key_skills'], entries[0]['resume_url'],
                          entries[0]['verdict']), ('Оператор', ['Excel'], 'https://hh.kz/resume/' + 'c' * 38, 'Ок'))
        self.assertTrue(hh_base.bridge_ready('hh/1.4.0/3.12.3'))
        self.assertTrue(hh_base.bridge_ready('hh/2.0.1'))
        self.assertFalse(hh_base.bridge_ready('hh/1.3.0/3.12.3'))
        self.assertFalse(hh_base.bridge_ready(None))

    def test_ai_keywords_and_scores(self):
        import importlib
        import sys
        import types
        from unittest import mock
        from hiring import hh_ai
        # ai_feedback.service тянет database (time.tzset — только Linux, плюс пул к базе): заглушка, как в test_dress_code_ai.
        if 'ai_feedback.service' not in sys.modules:
            stub = types.ModuleType('database')
            stub.db = mock.MagicMock()
            stub.IT_TICKET_CATALOG = {}
            with mock.patch.dict(sys.modules, {'database': stub}):
                module = importlib.import_module('ai_feedback.service')
            sys.modules['ai_feedback.service'] = module
            import ai_feedback
            ai_feedback.service = module
        ai = sys.modules['ai_feedback.service']
        endpoint = mock.patch.object(ai, 'gemini_endpoint', return_value=('https://vertex.test/model', {}))
        endpoint.start()
        self.addCleanup(endpoint.stop)

        def post_with(answer):
            calls = []

            def post(url, headers, payload):
                calls.append(payload)
                return 200, {'candidates': [{'content': {'parts': [{'text': answer}]}}],
                             'usageMetadata': {'promptTokenCount': 120, 'candidatesTokenCount': 30}}
            return post, calls

        post, calls = post_with('{"keywords": ["оператор call-центра", "OR", "\\"оператор колл-центра\\"", "оператор call-центра"]}')
        self.assertEqual(hh_ai.suggest_keywords('Оператор', 'Грамотная речь, опыт с клиентами', post=post),
                         ['оператор call-центра', 'оператор колл-центра'])   # «OR» — не фраза
        self.assertIn('Грамотная речь', calls[0]['contents'][0]['parts'][0]['text'])
        with self.assertRaises(hh_ai.HhAiError):
            hh_ai.suggest_keywords('Оператор', 'кратко', post=post)
        post, calls = post_with('{"results": [{"id": "1", "score": 91, "verdict": "Подходит"},'
                                ' {"id": "2", "score": 300, "verdict": "мусор"}, {"id": "чужой", "score": 50, "verdict": "x"}]}')
        results, meta = hh_ai.score_candidates('Оператор', 'Портрет', [('1', 'резюме 1'), ('2', 'резюме 2')], post=post)
        self.assertEqual(list(results), ['1'])
        self.assertEqual(results['1']['score'], 91)
        self.assertEqual((meta['tokens_in'], meta['tokens_out']), (120, 30))
        self.assertIn('Кандидат id=2', calls[0]['contents'][0]['parts'][0]['text'])
        self.assertNotIn('Уточнения рекрутеров', calls[0]['contents'][0]['parts'][0]['text'])
        # Уточнения рекрутеров (IC-5) — в запросе балла следом за портретом, признаки «не подходит» и «подходит» отдельно.
        lessons = [{'kind': 'unfit', 'text': 'Только продажи на рынке — не подходит', 'support': 4},
                   {'kind': 'fit', 'text': 'Опыт продаж по телефону — подходит', 'support': 3}]
        post, calls = post_with('{"results": [{"id": "1", "score": 55, "verdict": "Рынок"}]}')
        hh_ai.score_candidates('Оператор', 'Портрет', [('1', 'резюме 1')], post=post, lessons=lessons)
        prompt = calls[0]['contents'][0]['parts'][0]['text']
        self.assertLess(prompt.index('Портрет'), prompt.index('Уточнения рекрутеров'))
        self.assertLess(prompt.index('Уточнения рекрутеров'), prompt.index('Кандидат id=1'))
        self.assertIn('Не подходят:\n- Только продажи на рынке — не подходит\nПодходят:\n- Опыт продаж по телефону', prompt)
        # Дообучение: в запросе — отметки без возраста и пола, уточнения сейчас и убранные руководителем; ответ ИИ
        # чистится — правило о личном и убранное не проходят.
        answer = ('{"lessons": [{"kind": "unfit", "text": "Нет опыта работы с клиентами — не подходит", "support": 5},'
                  ' {"kind": "unfit", "text": "Кандидаты старше 45 лет не подходят", "support": 9},'
                  ' {"kind": "fit", "text": "Опыт продаж по телефону — подходит", "support": 2},'
                  ' {"kind": "maybe", "text": "Непонятный вид правила", "support": 1}], "note": "Добавлено правило про клиентов"}')
        post, calls = post_with(answer)
        example = {'rating': 'unfit', 'rating_reasons': ['other_field'], 'rating_comment': 'работал только на складе',
                   'rating_score': 88, 'rating_basis': 'snippet',
                   'snippet': {'title': 'Кладовщик', 'age': 47, 'gender': 'мужчина', 'area': 'Алматы',
                               'experience_months': 30, 'experience': [{'company': 'ТОО Склад', 'position': 'Кладовщик'}]}}
        learned, note, meta = hh_ai.learn_lessons('Оператор', 'Портрет', [example], current=lessons[:1],
                                                  blocked=[{'kind': 'fit', 'text': 'Опыт продаж по телефону — подходит'}],
                                                  post=post)
        self.assertEqual(learned, [{'kind': 'unfit', 'text': 'Нет опыта работы с клиентами — не подходит', 'support': 5}])
        self.assertEqual((note, meta['tokens_in']), ('Добавлено правило про клиентов', 120))
        prompt = calls[0]['contents'][0]['parts'][0]['text']
        self.assertIn('Отметка 1 · балл ИИ 88 (по краткой карточке) → не подходит: Опыт не по профилю; рекрутер: '
                      '«работал только на складе»', prompt)
        self.assertIn('- [не подходит] Только продажи на рынке — не подходит', prompt)
        self.assertIn('- Опыт продаж по телефону — подходит', prompt)
        self.assertNotIn('47', prompt)
        self.assertNotIn('мужчина', prompt)
        with self.assertRaises(hh_ai.HhAiError):
            hh_ai.learn_lessons('Оператор', 'Портрет', [], post=post)

    def test_feedback_reasons_lessons_and_learning_pace(self):
        """Оценка рекрутера (задача IC-5): «Не подходит» — только с причиной, «Другое» — своими словами; уточнения бота —
        без правил о личном, повторов и убранного руководителем; учится по ошибкам бота в первую очередь и не чаще
        LEARN_GAP."""
        from datetime import timedelta
        from hiring import hh_base
        self.assertEqual(hh_base.clean_feedback({}), {'rating': None, 'reasons': [], 'comment': None})
        self.assertEqual(hh_base.clean_feedback({'rating': 'fit', 'reasons': ['salary'], 'comment': ' Хороший опыт '}),
                         {'rating': 'fit', 'reasons': [], 'comment': 'Хороший опыт'})
        for bad in ({'rating': 'unfit'}, {'rating': 'unfit', 'comment': 'нет'}, {'rating': 'unfit', 'reasons': ['bogus']},
                    {'rating': 'unfit', 'reasons': ['other']}, {'rating': 'unfit', 'reasons': ['other'], 'comment': 'ну'},
                    {'rating': 'maybe'}):
            with self.assertRaises(hh_base.FeedbackError, msg=str(bad)):
                hh_base.clean_feedback(bad)
        self.assertEqual(hh_base.clean_feedback({'rating': 'unfit', 'reasons': ['location', 'salary', 'salary', 'bogus', {}]}),
                         {'rating': 'unfit', 'reasons': ['salary', 'location'], 'comment': None})   # порядок справочника
        self.assertEqual(hh_base.clean_feedback({'rating': 'unfit', 'comment': 'Только ночные смены'})['reasons'], [])
        self.assertEqual(hh_base.clean_feedback({'rating': 'unfit', 'reasons': ['other'], 'comment': 'Нет ноутбука'}),
                         {'rating': 'unfit', 'reasons': ['other'], 'comment': 'Нет ноутбука'})
        # Причины — только профессиональные: в справочнике нет ни возраста, ни пола.
        labels = ' '.join(label for _code, label in hh_base.FEEDBACK_REASONS).lower()
        self.assertNotRegex(labels, 'возраст|пол\\b|женщ|мужч')
        # Справочник руководителя (02.12.2026): порядок и «только своими словами» — его, не кода; выключенная причина у
        # оценки принимается (стояла в окне), неизвестная — выпадает.
        catalog = [{'code': 'r40', 'label': 'Нет продаж по телефону', 'requires_comment': True, 'active': True},
                   {'code': 'salary', 'label': 'Хочет больше 300 000 ₸', 'requires_comment': False, 'active': False}]
        with self.assertRaises(hh_base.FeedbackError) as caught:
            hh_base.clean_feedback({'rating': 'unfit', 'reasons': ['r40']}, catalog)
        self.assertIn('«Нет продаж по телефону»', str(caught.exception))
        self.assertEqual(hh_base.clean_feedback({'rating': 'unfit', 'reasons': ['salary', 'r40', 'other'],
                                                 'comment': 'Только склад'}, catalog)['reasons'], ['r40', 'salary'])
        self.assertEqual(hh_base.clean_feedback({'rating': 'unfit', 'reasons': ['other'], 'comment': 'Нет ноутбука'},
                                                catalog)['reasons'], [])
        self.assertEqual(hh_base.catalog_labels(catalog), {'r40': 'Нет продаж по телефону', 'salary': 'Хочет больше 300 000 ₸'})
        self.assertEqual(hh_base.rating_words({'rating': 'unfit', 'rating_reasons': ['salary', 'gone']},
                                              hh_base.catalog_labels(catalog)), 'не подходит: Хочет больше 300 000 ₸')
        self.assertEqual(len(hh_base.default_catalog()), len(hh_base.FEEDBACK_REASONS))
        # О личном (владелец 03.12.2026: «нельзя задать свои про возраст но это важная часть») — можно, но помечается:
        # бот на такой причине не учится.
        for personal in ('Возраст старше 40', 'Старше 26 лет', 'Слишком молодой', 'Не тот пол', 'Внешний вид',
                         'Семейное положение'):
            self.assertTrue(hh_base.reason_personal(personal), personal)
        for work in ('Нет продаж по телефону', 'Старший оператор не нужен', 'Опыт меньше года', 'Не говорит по-казахски'):
            self.assertFalse(hh_base.reason_personal(work), work)

    def test_vacancy_reasons_own_common_hidden_and_personal(self):
        """Причины «Не подходит» у каждой вакансии свои (владелец 03.12.2026): свои — первыми, общие — за ними, «Другое» —
        последним; скрытые у вакансии общие и убранные свои остаются в списке (ими подписаны старые оценки), но с
        пометкой; о личном — personal."""
        from hiring import hh_base
        common = [{'code': 'salary', 'label': 'Ожидания по зарплате выше', 'requires_comment': False, 'active': True},
                  {'code': 'other', 'label': 'Другое', 'requires_comment': True, 'active': True},
                  {'code': 'r7', 'label': 'Не тот пол', 'requires_comment': False, 'active': False}]
        own = [{'code': 'v2', 'label': 'Не говорит по-казахски', 'active': True},
               {'code': 'v1', 'label': ' Старше 26 лет ', 'active': False},
               {'code': 'x9', 'label': 'чужой код'}, {'code': 'v3', 'label': ''}, 'мусор',
               {'code': 'v2', 'label': 'повтор кода'}]
        catalog = hh_base.vacancy_catalog(common, own, ['salary'])
        self.assertEqual([(item['code'], item['own'], item['active'], item['hidden'], item['personal']) for item in catalog], [
            ('v2', True, True, False, False), ('v1', True, False, False, True), ('salary', False, True, True, False),
            ('r7', False, False, False, True), ('other', False, True, False, False)])
        self.assertEqual(catalog[1]['label'], 'Старше 26 лет')
        self.assertEqual(hh_base.vacancy_catalog(common)[-1]['code'], 'other')
        # Оценка — в порядке списка вакансии; своя причина чужой вакансии здесь неизвестна и выпадает.
        self.assertEqual(hh_base.clean_feedback({'rating': 'unfit', 'reasons': ['salary', 'v2', 'v9']}, catalog)['reasons'],
                         ['v2', 'salary'])
        self.assertEqual(hh_base.next_own_code(hh_base.own_reasons(own)), 'v3')
        self.assertEqual(hh_base.next_own_code([]), 'v1')
        self.assertEqual(hh_base.clean_reason_label('  Старше   26 лет '), 'Старше 26 лет')
        for bad in ('', ' x ', None, 5, 'а' * 81):
            with self.assertRaises(hh_base.ReasonError):
                hh_base.clean_reason_label(bad)

    def test_learning_skips_personal_only_refusals(self):
        """Бот учится только профессиональному (задача IC-5): отказ только по причине о личном (и своими словами о
        личном) в примеры не идёт; у смешанного личная причина снимается, профессиональная остаётся."""
        from hiring import hh_base
        personal = {'v1', 'r7'}
        rows = [{'id': 1, 'rating': 'unfit', 'rating_reasons': ['v1']},
                {'id': 2, 'rating': 'unfit', 'rating_reasons': ['v1'], 'rating_comment': 'Старше 30'},
                {'id': 3, 'rating': 'unfit', 'rating_reasons': ['v1'], 'rating_comment': 'И нет опыта звонков'},
                {'id': 4, 'rating': 'unfit', 'rating_reasons': ['v1', 'no_experience']},
                {'id': 5, 'rating': 'unfit', 'rating_reasons': [], 'rating_comment': 'Возраст не подходит'},
                {'id': 6, 'rating': 'unfit', 'rating_reasons': [], 'rating_comment': None},
                {'id': 7, 'rating': 'fit', 'rating_reasons': []}]
        kept = hh_base.learning_rows(rows, personal)
        self.assertEqual([(row['id'], row['rating_reasons']) for row in kept],
                         [(3, []), (4, ['no_experience']), (6, []), (7, [])])
        self.assertEqual(rows[3]['rating_reasons'], ['v1', 'no_experience'])        # исходная строка не тронута
        self.assertEqual(hh_base.rating_words(kept[1], {'no_experience': 'Нет нужного опыта', 'v1': 'Старше 26 лет'}),
                         'не подходит: Нет нужного опыта')

    def test_lessons_examples_and_learning_pace(self):
        """Уточнения бота — без правил о личном, повторов и убранного руководителем; учится по ошибкам бота в первую
        очередь и не чаще LEARN_GAP."""
        from datetime import timedelta
        from hiring import hh_base
        raw = [{'kind': 'unfit', 'text': 'Нет опыта работы с клиентами — не подходит', 'support': 4},
               {'kind': 'unfit', 'text': 'нет опыта работы с клиентами, не подходит!', 'support': 1},     # повтор
               {'kind': 'unfit', 'text': 'Женщины после декрета не подходят', 'support': 3},
               {'kind': 'unfit', 'text': 'Возраст старше 40 — не подходит', 'support': 3},
               {'kind': 'unfit', 'text': 'Без фото в резюме не брать', 'support': 2},
               {'kind': 'fit', 'text': 'Старший оператор колл-центра — подходит', 'support': 2},           # «старший» — должность
               {'kind': 'fit', 'text': 'Опыт продаж по телефону — подходит', 'support': True},
               {'kind': 'fit', 'text': 'коротко'},
               {'kind': 'other', 'text': 'Вид правила неизвестен'},
               {'kind': 'unfit', 'text': 'Ожидания по зарплате выше 400 000 ₸ — не подходит'}]
        cleaned = hh_base.clean_lessons(raw, blocked=[{'text': 'Ожидания по зарплате выше 400 000 ₸ — не подходит'}])
        self.assertEqual(cleaned, [
            {'kind': 'unfit', 'text': 'Нет опыта работы с клиентами — не подходит', 'support': 4},
            {'kind': 'fit', 'text': 'Старший оператор колл-центра — подходит', 'support': 2},
            {'kind': 'fit', 'text': 'Опыт продаж по телефону — подходит', 'support': 0}])
        # Верхний предел стажа у «не подходит» — скрытый возраст; нижний предел и «подходит» с годами — о деле.
        capped = hh_base.clean_lessons([
            {'kind': 'unfit', 'text': 'Общий стаж работы более 4 лет — не подходит', 'support': 7},
            {'kind': 'unfit', 'text': 'Опыт работы 5 лет и больше в продажах — не подходит', 'support': 3},
            {'kind': 'unfit', 'text': 'Нет опыта работы с клиентами от 1 года — не подходит', 'support': 3},
            {'kind': 'fit', 'text': 'Опыт продаж по телефону более 2 лет — подходит', 'support': 3}])
        self.assertEqual([item['text'] for item in capped], ['Нет опыта работы с клиентами от 1 года — не подходит',
                                                            'Опыт продаж по телефону более 2 лет — подходит'])
        many = [{'kind': 'unfit', 'text': 'Правило номер %d про опыт' % n, 'support': 2} for n in range(15)]
        self.assertEqual(len(hh_base.clean_lessons(many)), hh_base.LESSONS_MAX)
        kept, removed = hh_base.without_lesson(cleaned, ' нет опыта работы с клиентами — не подходит ')
        self.assertEqual((len(kept), removed['support']), (2, 4))
        self.assertEqual(hh_base.without_lesson(cleaned, 'такого нет'), (cleaned, None))
        self.assertEqual(hh_base.lessons_block([]), '')

        # Примеры: сначала ошибки бота (высокий балл — «не подходит», с причиной первыми; низкий — «подходит»), потом
        # верные отборы и отказы с причиной; доля каждой группы, недобор — остатком.
        def rated(n, rating, score, **extra):
            return dict({'id': n, 'rating': rating, 'rating_score': score, 'rating_reasons': [], 'rating_comment': None},
                        **extra)
        rows = ([rated(n, 'unfit', 90) for n in range(1, 21)] + [rated(21, 'unfit', 75, rating_reasons=['salary'])]
                + [rated(n, 'fit', 30 + n) for n in range(30, 33)] + [rated(n, 'fit', 85) for n in range(40, 60)]
                + [rated(n, 'unfit', 20, rating_comment='склад') for n in range(60, 75)] + [rated(80, 'unfit', 20)])
        picked = hh_base.pick_examples(rows)
        ids = [row['id'] for row in picked]
        self.assertEqual(len(picked), hh_base.LEARN_EXAMPLES)
        self.assertEqual(ids[0], 21)                                    # ошибка бота с причиной — первой
        # Недобор недооценённых (их 3 из 6) — по кругу: ошибкам, верным отборам и отказам с причиной по одной.
        self.assertEqual(ids[15:18], [30, 31, 32])                      # недооценённые — по возрастанию балла
        self.assertEqual(ids[18:29], list(range(40, 51)))               # верные отборы — свежие
        self.assertEqual(len(ids[29:]), 11)                             # отказы с причиной ниже порога
        self.assertNotIn(80, ids)                                       # отказ ниже порога без причины — не пример
        self.assertEqual(len(set(ids)), len(ids))
        # До IC-5 причин нет: ошибок много — верных отборов почти столько же (доли 14 и 10, добор по одной), а не 10.
        legacy = [rated(n, 'unfit', 90) for n in range(100, 160)] + [rated(n, 'fit', 85) for n in range(200, 260)]
        groups = [row['rating'] for row in hh_base.pick_examples(legacy)]
        self.assertEqual((groups.count('unfit'), groups.count('fit')), (22, 18))
        small = hh_base.pick_examples([rated(1, 'fit', 85), rated(2, 'unfit', 90), rated(3, 'maybe', 50)])
        self.assertEqual([row['id'] for row in small], [2, 1])

        now = datetime(2026, 12, 1, 12, 0)
        self.assertFalse(hh_base.learn_due(hh_base.LEARN_MIN - 1, 99, None, None, now))
        self.assertTrue(hh_base.learn_due(hh_base.LEARN_MIN, 0, None, None, now))                       # первый раз
        self.assertFalse(hh_base.learn_due(500, 100, now - timedelta(minutes=30), None, now))           # недавно учился
        self.assertFalse(hh_base.learn_due(500, hh_base.LEARN_EVERY - 1, now - timedelta(hours=5), None, now))
        self.assertTrue(hh_base.learn_due(500, hh_base.LEARN_EVERY, now - hh_base.LEARN_GAP, None, now))
        self.assertFalse(hh_base.learn_due(500, 100, None, now - timedelta(minutes=10), now))           # ИИ не ответил
        self.assertTrue(hh_base.learn_due(500, 100, None, now - hh_base.LEARN_GAP, now))
        self.assertEqual((hh_base.relevance(171, 348), hh_base.relevance(0, 0), hh_base.relevance(19, 20)),
                         (49.1, None, 95.0))

    def test_learning_text_and_stats_series(self):
        """Резюме для дообучения — только профессиональное (без возраста, пола, «о себе»); ряд статистики — без пропусков
        по дням, а за длинный период — по неделям с понедельника."""
        from datetime import date
        from hiring import hh, hh_base
        snippet = {'title': 'Оператор', 'age': 33, 'gender': 'женщина', 'area': 'Алматы', 'experience_months': 26,
                   'salary': {'amount': 300000, 'sign': '₸'}, 'skills': ['Excel'] * 3,
                   'experience': [{'company': 'ТОО %d' % n, 'position': 'Оператор'} for n in range(6)]}
        full = hh.clean_resume({'title': 'Оператор КЦ', 'about': 'Мама двоих детей, 33 года', 'age': 33,
                                'experience': [{'company': 'ТОО', 'position': 'Оператор', 'description': 'Звонки ' * 80}]})
        text = hh_base.candidate_text(snippet, full, personal=False, jobs_max=4, description_max=160)
        self.assertNotIn('33', text)
        self.assertNotIn('женщина', text)
        self.assertNotIn('Мама', text)
        self.assertIn('О кандидате: Алматы, ожидает 300 000 ₸', text)
        job = next(line for line in text.split('\n') if line.startswith('- Оператор, ТОО ('))
        self.assertEqual(len(job.split('): ', 1)[1]), 160)          # описание — до 160 знаков
        self.assertIn('33 лет', hh_base.candidate_text(snippet))                          # балл — как раньше
        brief = hh_base.candidate_text(snippet, None, personal=False, jobs_max=4)
        self.assertEqual(brief.count('- Оператор, ТОО'), 4)
        self.assertIn('Отметка 3 · балл ИИ не ставился → подходит (взят в работу)',
                      hh_base.example_text(3, {'rating': 'fit', 'rating_source': 'take', 'snippet': snippet}))
        self.assertIn('→ не подходит (причина не указана)',
                      hh_base.example_text(1, {'rating': 'unfit', 'rating_score': 80, 'rating_reasons': [], 'snippet': snippet}))

        day = lambda d, **counts: dict({'day': d, 'found': 0, 'selected': 0, 'rated': 0, 'fit': 0, 'low_rated': 0,
                                        'low_fit': 0}, **counts)
        series, step = hh_base.stats_series([day(date(2026, 11, 26), found=40, selected=10, rated=8, fit=6),
                                             day(date(2026, 11, 28), found=5, rated=2, fit=2, low_rated=3, low_fit=1)],
                                            date(2026, 11, 25), date(2026, 11, 28))
        self.assertEqual(step, 'day')
        # С первого дня, когда что-то нашлось (25.11 пуст — не показывается), пропуски внутри — нулями.
        self.assertEqual([(b['day'], b['rated'], b['fit'], b['relevance']) for b in series], [
            (date(2026, 11, 26), 8, 6, 75.0), (date(2026, 11, 27), 0, 0, None), (date(2026, 11, 28), 2, 2, 100.0)])
        # Всё время — с первого дня данных; больше 45 дней — неделями с понедельника.
        series, step = hh_base.stats_series([day(date(2026, 10, 1), rated=4, fit=1), day(date(2026, 10, 3), rated=4, fit=3),
                                             day(date(2026, 11, 30), rated=1, fit=1)], None, date(2026, 12, 1))
        self.assertEqual(step, 'week')
        self.assertEqual((series[0]['day'], series[0]['days'], series[0]['rated'], series[0]['relevance']),
                         (date(2026, 9, 28), 7, 8, 50.0))
        self.assertEqual((series[-1]['day'], series[-1]['rated']), (date(2026, 11, 30), 1))
        self.assertEqual(hh_base.stats_series([], None, date(2026, 12, 1))[0][0]['day'], date(2026, 12, 1))


# Фильтры владельца со снимка его поиска на hh 02.12.2026: «Алматы · Активно ищет работу · Тип занятости 2 · На месте
# работодателя · Общий опыт 3 · До 500 000 ₸ · От 16 до 26 лет · Указан пол».
OWNER_FILTERS = {
    'job_search_status': ['active_search'], 'employment_form': ['PART_TIME', 'FULL', 'НЕ_КОД'], 'work_format': ['ON_SITE'],
    'experience': ['between3And6', 'noExperience', 'between1And3'], 'salary': {'to': '500 000'},
    'age': {'from': 16, 'to': 26, 'only_with': True}, 'gender': {'value': None, 'only_with': True}, 'label': 'чужое',
}


class HhBaseFilterTests(unittest.TestCase):
    """Фильтры поиска как на hh и отсев «Новых» (владелец 02.12.2026: «добавить возможность поиска по фильтрам как в их
    поиске… он все ещё выдает возраст выше чем указывали менеджеры… сам выводил закономерность и отсекал заведомо не
    подходящие карточки»)."""

    def test_filters_are_hh_codes_and_become_search_params(self):
        from hiring import hh_base
        filters = hh_base.clean_filters(OWNER_FILTERS)
        self.assertEqual(filters, {
            'job_search_status': ['active_search'], 'employment_form': ['FULL', 'PART_TIME'], 'work_format': ['ON_SITE'],
            'experience': ['noExperience', 'between1And3', 'between3And6'],
            'age': {'from': 16, 'to': 26, 'only_with': True}, 'salary': {'from': None, 'to': 500000, 'only_with': False},
            'gender': {'value': None, 'only_with': True}})
        self.assertEqual(hh_base.clean_filters({}), {})
        self.assertEqual(hh_base.clean_filters({'age': {'from': '', 'to': None}, 'gender': {'value': 'другой'},
                                                'experience': 'noExperience'}), {})
        for bad, text in (({'age': {'from': 30, 'to': 20}}, '«от» больше'), ({'age': {'from': 27, 'to': 26}}, '«от» больше'),
                          ({'age': {'from': 10}}, 'от 14 до 99'), ({'salary': {'to': 'много'}}, 'целым числом'),
                          ({'age': {'to': True}}, 'целым числом'), ({'salary': {'to': -5}}, 'от 1 до 100 000 000')):
            with self.assertRaises(hh_base.FilterError) as caught:
                hh_base.clean_filters(bad)
            self.assertIn(text, str(caught.exception))
        self.assertEqual(hh_base.clean_filters({'age': {'from': 20, 'to': 20}})['age'], {'from': 20, 'to': 20, 'only_with': False})
        # Кривое тело — понятный отказ или пропуск, а не 500 (разбор 02.12): «²» — isdigit, но не число; пол и коды
        # групп не строкой (список, словарь) не роняют проверку «in».
        with self.assertRaises(hh_base.FilterError) as caught:
            hh_base.clean_filters({'age': {'from': '²'}})
        self.assertIn('целым числом', str(caught.exception))
        self.assertEqual(hh_base.clean_filters({'gender': {'value': ['male']}, 'experience': [{'a': 1}, ['x'], 'moreThan6'],
                                                'work_format': [None, 5]}),
                         {'experience': ['moreThan6']})
        self.assertEqual(hh_base.clean_filters({'gender': {'value': {'x': 1}, 'only_with': True}}),
                         {'gender': {'value': None, 'only_with': True}})
        self.assertEqual(hh_base.clean_filters({'salary': {'to': '500 000'}})['salary']['to'], 500000)
        # Новый мост (hh/1.7) — как страница поиска hh: списки кодов, диапазоны, label=only_with_*.
        self.assertEqual(hh_base.filter_params(filters), {
            'job_search_status': ['active_search'], 'employment_form': ['FULL', 'PART_TIME'], 'work_format': ['ON_SITE'],
            'experience': ['noExperience', 'between1And3', 'between3And6'], 'age_from': '16', 'age_to': '26',
            'salary_to': '500000', 'label': ['only_with_age', 'only_with_gender']})
        # Прежний мост привёл бы список к строке «['FULL', …]» — ему только одиночные значения, без label.
        self.assertEqual(hh_base.filter_params(filters, multi=False), {
            'job_search_status': 'active_search', 'age_from': '16', 'age_to': '26', 'salary_to': '500000'})
        two = dict(filters, job_search_status=['active_search', 'looking_for_offers'], gender={'value': 'female', 'only_with': False})
        self.assertNotIn('job_search_status', hh_base.filter_params(two, multi=False))
        self.assertEqual(hh_base.filter_params(two, multi=False)['gender'], 'female')
        profile = {'enabled': True, 'keywords': ['оператор'], 'last_run_at': None, 'area_id': 160, 'filters': filters}
        task = hh_base.search_task(profile, datetime(2026, 12, 2, 12, 0), multi=True)
        self.assertEqual((task['params']['text'], task['params']['area'], task['params']['experience'],
                          task['params']['label']), ('оператор', '160', ['noExperience', 'between1And3', 'between3And6'],
                                                     ['only_with_age', 'only_with_gender']))
        self.assertNotIn('label', hh_base.search_task(profile, datetime(2026, 12, 2, 12, 0))['params'])   # по умолчанию — прежний
        self.assertEqual(hh_base.search_task(dict(profile, filters={}), datetime(2026, 12, 2, 12, 0), multi=True)['params'],
                         hh_base.search_task(dict(profile, filters=None), datetime(2026, 12, 2, 12, 0))['params'])
        for version, multi in (('hh/1.6.0/3.12.14', False), ('hh/1.7.0/3.12.14', True), ('hh/2.0.0', True), (None, False),
                               ('olx/9.9', False)):
            self.assertIs(hh_base.bridge_multi(version), multi, version)

    def test_screen_reason_by_short_card(self):
        from hiring import hh_base
        filters = hh_base.clean_filters(OWNER_FILTERS)

        def card(**fields):
            return dict({'age': 21, 'gender': 'женщина', 'salary': {'amount': 250000, 'currency': 'KZT'},
                         'experience_months': 14, 'job_status': 'active_search'}, **fields)

        self.assertIsNone(hh_base.screen_reason(card(), filters))
        for edge in (16, 26):                                        # границы диапазона — проходят, как на hh
            self.assertIsNone(hh_base.screen_reason(card(age=edge), filters), edge)
        self.assertEqual(hh_base.screen_reason(card(age=27), filters), '27 лет, нужно от 16 до 26 лет')
        self.assertEqual(hh_base.screen_reason(card(age=34), filters), '34 года, нужно от 16 до 26 лет')
        self.assertEqual(hh_base.screen_reason(card(age=15), filters), '15 лет, нужно от 16 до 26 лет')
        self.assertEqual(hh_base.screen_reason(card(age=None), filters), 'возраст не указан')
        self.assertIsNone(hh_base.screen_reason(card(age=None), dict(filters, age={'from': 16, 'to': 26, 'only_with': False})))
        self.assertEqual(hh_base.screen_reason(card(gender=None), filters), 'пол не указан')
        self.assertEqual(hh_base.screen_reason(card(), dict(filters, gender={'value': 'male', 'only_with': False})),
                         'женщина, нужен пол «мужской»')
        self.assertEqual(hh_base.screen_reason(card(salary={'amount': 600000, 'currency': 'KZT'}), filters),
                         'ожидает 600 000 ₸, нужно до 500 000 ₸')
        self.assertIsNone(hh_base.screen_reason(card(salary={'amount': 5000, 'currency': 'USD'}), filters))  # не тенге
        self.assertIsNone(hh_base.screen_reason(card(salary={'amount': 700000, 'currency': 'RUR'}), filters))  # рубли — тоже
        self.assertIsNone(hh_base.screen_reason(card(salary={'amount': 500000, 'currency': 'KZT'}), filters))  # ровно предел
        self.assertIsNone(hh_base.screen_reason(card(salary=None), filters))
        self.assertEqual(hh_base.screen_reason(card(salary=None), dict(filters, salary={'to': 500000, 'only_with': True})),
                         'зарплата не указана')
        # Общий опыт: на границах групп — проходит (как hh округляет стаж, портал не знает); пропуска нет — не отсев.
        for months in (0, 7, 12, 36, 40, 72, None):
            self.assertIsNone(hh_base.screen_reason(card(experience_months=months), filters), months)
        self.assertEqual(hh_base.screen_reason(card(experience_months=90), filters),
                         'опыт 7 лет 6 мес., нужно: нет опыта, от 1 года до 3 лет, от 3 до 6 лет')
        self.assertEqual(hh_base.screen_reason(card(experience_months=0), {'experience': ['moreThan6']}),
                         'без опыта, нужно: более 6 лет')
        # Меньше года — и «Нет опыта», и «От 1 года до 3 лет»; ровно 3 и 6 лет — обе соседние группы.
        for months, wanted in ((7, 'noExperience'), (7, 'between1And3'), (36, 'between1And3'), (36, 'between3And6'),
                               (72, 'between3And6'), (72, 'moreThan6')):
            self.assertIsNone(hh_base.screen_reason(card(experience_months=months), {'experience': [wanted]}), (months, wanted))
        for months, wanted in ((0, 'between1And3'), (12, 'noExperience'), (35, 'between3And6'), (73, 'between3And6'),
                               (71, 'moreThan6')):
            self.assertIsNotNone(hh_base.screen_reason(card(experience_months=months), {'experience': [wanted]}),
                                 (months, wanted))
        self.assertEqual(hh_base.screen_reason(card(job_status=None), filters),
                         '«Без статуса поиска», нужно: активно ищет работу')
        self.assertEqual(hh_base.screen_reason(card(job_status='looking_for_offers'), filters),
                         '«Рассматривает предложения», нужно: активно ищет работу')
        self.assertIsNone(hh_base.screen_reason(card(job_status=None), {'job_search_status': ['unknown']}))
        self.assertIsNone(hh_base.screen_reason(card(age=60), {}))                       # без фильтров — никого
        self.assertEqual([hh_base.age_words(rule) for rule in ({'from': 21}, {'to': 31}, {'from': 18, 'to': 21}, {'to': 26})],
                         ['от 21 года', 'до 31 года', 'от 18 до 21 года', 'до 26 лет'])
        self.assertEqual(hh_base.salary_words({'from': 200000, 'to': 500000}), 'от 200 000 до 500 000 ₸')

    def test_screen_state_is_the_bot_floor_only_and_keeps_human_decisions(self):
        """Карточки прячет только порог бота: фильтры поиска уходят в поиск на hh (владелец 02.12.2026: «нужно что бы
        фильтровались не карточки у нас а фильтр применялся к hh»). Кого берут, кого оценили и кого вернули — не трогает."""
        from hiring import hh_base
        row = {'status': 'new', 'rating': None, 'screen_keep': False, 'score': 12, 'snippet': {'age': 40}}
        self.assertEqual(hh_base.screen_state(row, 30), ('floor', 'балл 12 — ниже порога 30'))
        self.assertEqual(hh_base.screen_state(row, None), (None, None))
        self.assertEqual(hh_base.screen_state(dict(row, score=None), 30), (None, None))   # балла ещё нет
        self.assertEqual(hh_base.screen_state(dict(row, score=30), 30), (None, None))
        self.assertEqual(hh_base.screen_state(dict(row, score=90), 30), (None, None))      # 40 лет — не повод прятать
        for human in ({'status': 'taking'}, {'status': 'rejected'}, {'rating': 'fit'}, {'rating': 'unfit'},
                      {'screen_keep': True}):
            self.assertEqual(hh_base.screen_state(dict(row, **human), 30), (None, None), human)


    def test_floor_is_learned_only_when_low_scores_never_fit(self):
        """Порог отсева — из оценок рекрутеров: ниже него оценено не меньше 30 и подошедших почти нет (граница 95 % не
        выше 10 %), и он не отсекает больше 3 % всех подошедших; иначе порога нет."""
        from hiring import hh_base

        def rows(count, score, rating):
            return [{'rating': rating, 'rating_score': score} for _n in range(count)]

        self.assertAlmostEqual(hh_base.fit_share_upper(0, 37), 0.0941, places=4)
        self.assertAlmostEqual(hh_base.fit_share_upper(1, 49), 0.1069, places=4)
        self.assertEqual(hh_base.fit_share_upper(0, 0), 1.0)
        good = rows(100, 85, 'fit')
        few = hh_base.screen_floor(rows(29, 10, 'unfit') + good)
        self.assertEqual((few['floor'], few['probe']), (None, {'step': 30, 'below': 29, 'fit': 0}))
        base = rows(37, 10, 'unfit') + rows(12, 32, 'unfit') + rows(1, 33, 'fit') + good
        calibration = hh_base.screen_floor(base)
        # Ниже 30 — 37 оценок и ни одного подошедшего; ниже 35 уже 50 и один подошёл — граница 10,5 %: порог 30.
        self.assertEqual((calibration['floor'], calibration['below'], calibration['fit'], calibration['rated'],
                          calibration['fit_total']), (30, 37, 0, 150, 101))
        # Оценок ниже стало больше — граница сузилась: порог поднимается, но не выше 50.
        self.assertEqual(hh_base.screen_floor(base + rows(60, 40, 'unfit') + rows(40, 45, 'unfit'))['floor'], 50)
        # Доля подошедших внизу мала, но это треть всех подошедших — порог отсёк бы хороших: порога нет.
        self.assertIsNone(hh_base.screen_floor(rows(300, 10, 'unfit') + rows(5, 10, 'fit') + rows(10, 80, 'fit'))['floor'])
        self.assertIsNone(hh_base.screen_floor([{'rating': 'unfit', 'rating_score': None}, {'rating': None}])['floor'])
        meta = hh_base.floor_meta(dict(calibration, at='2026-12-02T12:00', лишнее=1))
        self.assertEqual(set(meta), {'floor', 'below', 'fit', 'rated', 'fit_total', 'probe'})


if __name__ == '__main__':
    unittest.main()
