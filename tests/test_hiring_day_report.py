# -*- coding: utf-8 -*-
"""Отчёт за день «Воронки найма» (HR-3): чистые правила без базы — канал карточки, строка «из них» на конец дня, этап
на момент касания, день из запроса, подписи. Расчёт целиком на Postgres — tests/test_hiring_day_report_postgres.py."""

import unittest
from datetime import date, datetime

from hiring import day_report, rules


class ChannelTests(unittest.TestCase):
    def test_owner_channels(self):
        # hh и «Таргет» — по источнику, даже внесённые руками (до моста hh рекрутеры заводили отклики hh сами).
        self.assertEqual(day_report.channel_of('hh'), 'hh')
        self.assertEqual(day_report.channel_of('hh', created_by=5), 'hh')
        self.assertEqual(day_report.channel_of('target'), 'target')
        self.assertEqual(day_report.channel_of('target', created_by=5), 'target')
        # «Вручную» — внесённое человеком с любым другим источником: Kaspi, OLX, «Вручную», «Приведи друга».
        for code in ('kaspi', 'olx', 'manual', 'referral', 'whatsapp'):
            self.assertEqual(day_report.channel_of(code, created_by=7), 'manual', code)
        # Само пришедшее: номер WhatsApp найма без рекламы — свой канал, прочие площадки — «Другие».
        self.assertEqual(day_report.channel_of('whatsapp'), 'whatsapp')
        self.assertEqual(day_report.channel_of('kaspi'), 'other')
        self.assertEqual(day_report.channel_of('olx'), 'other')
        self.assertEqual(day_report.channel_of(None), 'other')
        # Загруженная база — по партии, хотя её грузит человек.
        self.assertEqual(day_report.channel_of('base_bought', created_by=3, batch_id=9), 'base')

    def test_always_shown_and_labels(self):
        self.assertEqual(day_report.ALWAYS_SHOWN, ('hh', 'target', 'whatsapp', 'manual'))
        self.assertEqual(set(day_report.CHANNEL_LABELS), set(day_report.CHANNELS))


class BucketTests(unittest.TestCase):
    def test_end_of_day_bucket(self):
        bucket = day_report.end_of_day_bucket
        self.assertEqual(bucket('invited_office', 'expected'), 'office')
        self.assertEqual(bucket('invited_office', 'came'), 'office')
        # Собеседование онлайн (схема владельца 04.12.2026) — тоже «Приглашены на собеседование».
        self.assertEqual(bucket('online_interview', 'expected'), 'office')
        self.assertEqual(bucket('online_interview', 'done'), 'office')
        for stage in ('invited_training', 'on_training', 'on_line', 'hired', 'hired_10', 'dropped'):
            self.assertEqual(bucket(stage), 'training', stage)
        self.assertEqual(bucket('refused', 'ours'), 'refused_ours')
        self.assertEqual(bucket('refused', 'candidate'), 'refused_candidate')
        self.assertEqual(bucket('refused', None), 'refused_ours')
        self.assertEqual(bucket('no_response'), 'no_answer')
        self.assertEqual(bucket('in_work', None, 'no_answer', False), 'no_answer')
        self.assertEqual(bucket('in_work', None, 'no_answer', True), 'in_work')     # написал в WhatsApp после звонка
        self.assertEqual(bucket('in_work', None, 'dial'), 'in_work')
        self.assertEqual(bucket('in_work'), 'in_work')                             # не звонили — на связи в WhatsApp
        for stage in ('responses', 'contacts', None):
            self.assertIsNone(bucket(stage), stage)                                 # вернулся в пул — в отчёте нет

    def test_rows_and_parts(self):
        parts = [key for key, _label, part, _hint in day_report.ROWS if part == 'done']
        self.assertEqual(tuple(parts), day_report.BUCKETS)
        self.assertEqual(day_report.ROW_KEYS[:2], ('arrived', 'done'))
        # Решение владельца 04.12.2026: «Провели собеседование» — офис и онлайн вместе, под строкой — разбивка.
        self.assertEqual(day_report.ROW_KEYS[-3:], ('interviews', 'interviews_office', 'interviews_online'))
        self.assertEqual([(key, label) for key, label, part, _hint in day_report.ROWS if part == 'interviews'],
                         [('interviews_office', 'в офисе'), ('interviews_online', 'онлайн')])
        self.assertEqual(day_report.MEETING_ROWS, {'office': 'interviews_office', 'online': 'interviews_online'})
        keys = {key for key, _label, _hint in day_report.RESULT_COLUMNS}
        self.assertEqual(keys, {'done'} | set(day_report.BUCKETS))
        self.assertEqual([key for key, _l, _h in day_report.EFFICIENCY_COLUMNS],
                         ['calls', 'talked', 'avg_talk_sec', 'talk_sec', 'whatsapp', 'interviews', 'interviews_office',
                          'interviews_online'])
        self.assertEqual(day_report.EFFICIENCY_CARD_COLUMNS, ('interviews', 'interviews_office', 'interviews_online'))
        # Подсказка «В работе» отвечает на вопрос владельца, когда карточка получает этот статус.
        hint = dict((key, hint) for key, _label, _part, hint in day_report.ROWS)['in_work']
        self.assertIn('Взять в работу', hint)


class StageAtTests(unittest.TestCase):
    def test_stage_at_moment(self):
        history = [(datetime(2026, 11, 20, 9, 0), 'responses', None), (datetime(2026, 11, 20, 9, 5), 'in_work', None),
                   (datetime(2026, 11, 21, 10, 0), 'invited_office', 'expected')]
        self.assertIsNone(day_report.stage_at(history, datetime(2026, 11, 20, 8, 59)))
        self.assertEqual(day_report.stage_at(history, datetime(2026, 11, 20, 9, 5))[1], 'in_work')   # в ту же секунду
        self.assertEqual(day_report.stage_at(history, datetime(2026, 11, 21, 9, 59))[1], 'in_work')
        self.assertEqual(day_report.stage_at(history, datetime(2026, 11, 22))[1], 'invited_office')
        self.assertIsNone(day_report.stage_at([], datetime(2026, 11, 22)))


class DayTests(unittest.TestCase):
    def test_parse_day(self):
        today = date(2026, 11, 23)
        self.assertEqual(day_report.parse_day('2026-11-20', today), date(2026, 11, 20))
        self.assertEqual(day_report.parse_day('2026-11-20T10:00', today), date(2026, 11, 20))
        self.assertEqual(day_report.parse_day('2026-12-01', today), today)           # отчёта за будущее нет
        for value in (None, '', 'вчера', '2026-13-40'):
            self.assertEqual(day_report.parse_day(value, today), today, value)

    def test_titles_and_clock(self):
        self.assertEqual(day_report.day_title(date(2026, 11, 23)), '23 ноября 2026, понедельник')
        self.assertEqual(day_report.day_title(date(2026, 3, 1)), '1 марта 2026, воскресенье')
        self.assertIsNone(day_report.talk_clock(None))
        self.assertEqual(day_report.talk_clock(0), '0:00')
        self.assertEqual(day_report.talk_clock(89), '1:29')
        self.assertEqual(day_report.talk_clock(89.6), '1:30')
        self.assertEqual(day_report.talk_clock(3725), '1:02:05')

    def test_note_limit_matches_rules_style(self):
        self.assertEqual(day_report.NOTE_MAX, 2000)
        self.assertEqual(rules.STAGE_LABELS['in_work'], 'В работе')


class PeriodTests(unittest.TestCase):
    """Отчёт за период (владелец 01.12.2026): разбор «с — по», заголовок, подписи."""

    TODAY = date(2026, 12, 1)

    def test_parse_period(self):
        parse = day_report.parse_period
        self.assertEqual(parse('2026-11-01', '2026-11-30', self.TODAY), (date(2026, 11, 1), date(2026, 11, 30)))
        self.assertEqual(parse('2026-11-30', '2026-11-01', self.TODAY), (date(2026, 11, 1), date(2026, 11, 30)))
        self.assertEqual(parse('2026-11-20', '', self.TODAY), (date(2026, 11, 20), date(2026, 11, 20)))
        self.assertEqual(parse('2026-11-20', '2027-01-05', self.TODAY), (date(2026, 11, 20), self.TODAY))
        self.assertEqual(parse('мусор', None, self.TODAY), (self.TODAY, self.TODAY))
        first, last = parse('2020-01-01', '2026-12-01', self.TODAY)
        self.assertEqual(((last - first).days + 1, last), (day_report.MAX_PERIOD_DAYS, self.TODAY))

    def test_period_title(self):
        title = day_report.period_title
        self.assertEqual(title(date(2026, 11, 23), date(2026, 11, 23)), '23 ноября 2026, понедельник')
        self.assertEqual(title(date(2026, 11, 1), date(2026, 11, 30)), '1 — 30 ноября 2026')
        self.assertEqual(title(date(2026, 11, 25), date(2026, 12, 3)), '25 ноября — 3 декабря 2026')
        self.assertEqual(title(date(2026, 12, 29), date(2027, 1, 4)), '29 декабря 2026 — 4 января 2027')

    def test_period_text(self):
        text = day_report.period_text
        self.assertEqual(text('Новые отклики и контакты дня в общем пуле'), 'Новые отклики и контакты за эти дни в общем пуле')
        self.assertEqual(text('работал в этот день. Строки — к концу дня'), 'работал за эти дни. Строки — к концу периода')
        self.assertEqual(text('Сколько всего длились разговоры за день'), 'Сколько всего длились разговоры за эти дни')
        self.assertIsNone(text(None))


if __name__ == '__main__':
    unittest.main()
