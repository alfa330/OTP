# -*- coding: utf-8 -*-
"""Раздел «Удаленный КЦ»: «Время работы» — сколько часов отработали на обзвоне (владелец, 17.12.2026).

Что защищаем:
  * отработано считается от звонков: телефон, стоявший в «Исходе» без звонков, рабочего времени не даёт;
  * пауза рядом со звонком — работа не дольше трёх минут подряд (правило телефона), остальное — простой, перерыв и
    прочее по отдельности, и всё вместе сходится с отрезком от первого до последнего звонка;
  * правило сверено с посекундной разметкой дня на случайных днях — другим способом, а не тем же кодом;
  * ключи рабочих статусов — те же, что в «Учёте часов»;
  * книга: итог над шапкой — сумма строк и записан значением (виден без пересчёта), тёзки различимы, имя — не формула;
  * ручки: права как у «Детализации», глава «Регионов» — только свои группы, пусто — 404 с кодом.

Настоящий SQL на настоящей схеме — tests/test_dial_list_work_time_postgres.py.
"""
import ast
import io
import os
import random
import re
import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from openpyxl import load_workbook

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dial_list import routes as dial_routes  # noqa: E402
from dial_list import service as dial_service  # noqa: E402
from dial_list import work_time, work_time_export  # noqa: E402
from dial_list.work_time import BREAK, OFF, OFFLINE, TECH, TRAINING, WORKING, Call, Timeline  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DAY = date(2026, 12, 10)
MIDNIGHT = work_time.day_start(DAY)
SHIFT = [(MIDNIGHT + 10 * 3600, MIDNIGHT + 20 * 3600)]
NINE = 9 * 3600


def at(clock):
    """'10:05' или '10:05:30' → секунда дня DAY от EPOCH."""
    parts = [int(x) for x in clock.split(':')] + [0]
    return MIDNIGHT + parts[0] * 3600 + parts[1] * 60 + parts[2]


def line(*changes):
    return Timeline([(at(clock), code) for clock, code in changes])


def call(start, end, **over):
    return Call(at(start), at(end), **{'answered': True, 'talk': 60, 'counted': True, **over})


def spent(calls, phone, other=None, shifts=SHIFT):
    return work_time.day_time(MIDNIGHT, calls, phone, other or Timeline(), shifts)


class RuleTests(unittest.TestCase):
    def test_calls_and_short_pauses_are_work(self):
        s = spent([call('10:00', '10:05'), call('10:07', '10:10')], line(('09:59', WORKING), ('10:11', OFF)))
        # Минута до первого звонка, 5 + 2 + 3 минуты и минута после — до «выключен».
        self.assertEqual((s['work'], s['in_calls'], s['idle'], s['away']), (12 * 60, 8 * 60, 0, 0))
        self.assertEqual((s['start'], s['end']), (at('09:59'), at('10:11')))
        self.assertEqual((s['calls'], s['answered'], s['dials'], s['talk']), (2, 2, 2, 120))

    def test_phone_left_in_outbound_is_not_work(self):
        """Телефон стоял в «Исходе» весь день и ночь — работа только рядом со звонками (за этим отчёт и считается от них)."""
        s = spent([call('12:00', '12:05'), call('18:00', '18:05')], line(('00:00', WORKING)))
        self.assertEqual(s['work'], 10 * 60 + 3 * 60 * 3)  # до первого, после первого, после последнего — по 3 минуты
        self.assertEqual(s['idle'], at('18:00') - at('12:08'))
        self.assertEqual(s['end'], at('18:08'))

    def test_long_pause_counts_three_minutes_once(self):
        s = spent([call('10:00', '10:01'), call('10:11', '10:12')], line(('10:00', WORKING), ('10:12', OFF)))
        self.assertEqual((s['work'], s['idle']), (2 * 60 + 180, 7 * 60))
        # Ровно три минуты — ещё вся работа, простоя нет.
        s = spent([call('10:00', '10:01'), call('10:04', '10:05')], line(('10:00', WORKING), ('10:05', OFF)))
        self.assertEqual((s['work'], s['idle']), (5 * 60, 0))

    def test_break_and_return_before_the_next_call(self):
        phone = line(('10:00', WORKING), ('10:06', BREAK), ('10:30', WORKING), ('10:41', OFF))
        s = spent([call('10:00', '10:05'), call('10:40', '10:41')], phone)
        # После звонка минута, перерыв 24, вернулся за 10 минут до звонка: 3 — работа, 7 — простой.
        self.assertEqual((s['work'], s['break'], s['idle'], s['away']), (6 * 60 + 60 + 180, 24 * 60, 7 * 60, 0))

    def test_other_states_go_to_their_columns(self):
        phone = line(('10:00', WORKING), ('10:01', TRAINING), ('10:11', TECH), ('10:21', OFFLINE), ('10:31', OFF),
                     ('10:41', WORKING), ('10:43', OFF))
        s = spent([call('10:00', '10:01'), call('10:42', '10:43')], phone)
        self.assertEqual((s['training'], s['tech'], s['offline'], s['away'], s['idle']), (600, 600, 600, 600, 0))
        self.assertEqual(s['work'], 60 + 60 + 60)

    def test_work_in_the_other_program_is_not_idle(self):
        """Телефон забыт в «Исходе», а человек принимает звонки в Oktell: это не простой на обзвоне."""
        s = spent([call('10:00', '10:01'), call('11:00', '11:01')], line(('10:00', WORKING), ('11:01', OFF)),
                  other=line(('10:10', WORKING), ('10:50', OFF)))
        self.assertEqual((s['idle'], s['away']), (at('11:00') - at('10:04') - 40 * 60, 40 * 60))

    def test_phone_restart_inside_a_short_pause_is_work_but_a_long_absence_is_not(self):
        phone = line(('10:00', WORKING), ('10:01', OFF), ('10:02', WORKING), ('10:03', OFF))
        s = spent([call('10:00', '10:01'), call('10:02', '10:03')], phone)
        self.assertEqual(s['work'], 3 * 60)
        s = spent([call('10:00', '10:01'), call('12:00', '12:01')], line(('10:00', WORKING), ('10:01', OFF)))
        self.assertEqual((s['work'], s['away']), (2 * 60, at('12:00') - at('10:01')))

    def test_break_status_inside_a_short_pause_is_not_work(self):
        phone = line(('10:00', WORKING), ('10:01', BREAK), ('10:02:30', WORKING), ('10:04', OFF))
        s = spent([call('10:00', '10:01'), call('10:03', '10:04')], phone)
        self.assertEqual((s['work'], s['break']), (2 * 60 + 30, 90))

    def test_calls_of_another_campaign_take_their_own_pauses(self):
        phone = line(('10:00', WORKING), ('10:20', OFF))
        s = spent([call('10:00', '10:01'), call('10:03', '10:10', ours=False), call('10:12', '10:13')], phone)
        # Наши звонки, две минуты после первого и три после последнего; пауза после чужого звонка — его.
        self.assertEqual((s['work'], s['calls']), (2 * 60 + 2 * 60 + 180, 2))
        self.assertEqual((s['idle'], s['away']), (0, at('10:12') - at('10:03')))
        self.assertIsNone(spent([call('10:00', '10:01', ours=False)], phone))

    def test_refused_attempts(self):
        phone = line(('10:00', WORKING), ('10:10', OFF))
        self.assertIsNone(spent([call('10:00', '10:01', dialed=False, answered=False, talk=0, counted=False)], phone))
        # Отказ АТС рядом со звонками — время ушло, но звонком не стал.
        s = spent([call('10:00', '10:01'), call('10:02', '10:03', dialed=False, answered=False, talk=0, counted=False)], phone)
        self.assertEqual((s['calls'], s['in_calls'], s['work']), (1, 60, 3 * 60 + 180))

    def test_shift_bounds(self):
        phone = line(('19:50', WORKING), ('21:10', OFF))
        s = spent([call('19:50', '19:58'), call('21:00', '21:10')], phone)
        self.assertEqual(s['work'], 18 * 60 + 180)
        self.assertEqual(s['outside_shift'], 10 * 60 + 60)  # второй звонок и минута паузы после 20:00
        # Простой — только внутри смены: после неё телефон стоял, а не человек.
        self.assertEqual((s['idle'], s['away']), (0, at('21:00') - at('20:01')))
        # Смены в графике нет — простой считается, а всё отработанное — вне смены.
        s = spent([call('19:50', '19:58'), call('21:00', '21:10')], phone, shifts=[])
        self.assertEqual((s['idle'], s['outside_shift']), (at('21:00') - at('20:01'), s['work']))

    def test_overlapping_and_midnight_calls(self):
        # Следующий звонок начался — прежний кончился: время не считается дважды.
        s = spent([call('10:00', '10:30'), call('10:10', '10:20')], line(('10:00', WORKING), ('10:20', OFF)))
        self.assertEqual((s['work'], s['in_calls']), (20 * 60, 20 * 60))
        late = Call(at('23:59'), at('23:59') + 300, answered=True, talk=200)
        s = spent([late], Timeline([(at('23:59'), WORKING), (at('23:59') + 300, OFF)]))
        self.assertEqual(s['work'], 300)

    def test_running_day_stops_now(self):
        phone = line(('10:00', WORKING))
        phone.stop_at(at('10:02'))
        self.assertEqual(spent([call('10:00', '10:01')], phone)['work'], 2 * 60)

    def test_timeline_keeps_the_last_state_of_a_second(self):
        t = line(('10:00', WORKING), ('10:00', BREAK), ('10:05', OFF))
        self.assertEqual(t.runs(at('09:59'), at('10:06')),
                         [(at('09:59'), at('10:00'), OFF), (at('10:00'), at('10:05'), BREAK), (at('10:05'), at('10:06'), OFF)])
        self.assertEqual(t.runs(at('10:01'), at('10:01')), [])

    def test_merged_shifts(self):
        self.assertEqual(work_time.merged([(5, 9), (1, 3), (3, 4), (8, 12), (20, 20)]), [(1, 4), (5, 12)])


def brute_force(calls, phone, other, shifts, width):
    """То же правило посекундной разметкой — независимая запись, чтобы проверять не код самим собой."""
    state, busy = [OFF] * width, [False] * width
    for timeline, target, value in ((phone, state, None), (other, busy, WORKING)):
        for index, start in enumerate(timeline.times):
            stop = timeline.times[index + 1] if index + 1 < len(timeline.times) else MIDNIGHT + width
            for s in range(max(0, start - MIDNIGHT), min(width, stop - MIDNIGHT)):
                target[s] = timeline.codes[index] if value is None else timeline.codes[index] == value
    in_shift = [any(a <= MIDNIGHT + s < b for a, b in shifts) for s in range(width)]
    kind = [None] * width  # None | 'work' | 'taken' | 'gap'
    iv = []
    for index, c in enumerate(calls):
        stop = min(c.end, calls[index + 1].start) if index + 1 < len(calls) else c.end
        iv.append((c.start - MIDNIGHT, max(c.start, stop) - MIDNIGHT, c.ours))
    for index, (a, b, ours) in enumerate(iv):
        for s in range(a, b):
            kind[s] = 'work' if ours else 'taken'
        if index + 1 < len(iv) and ours and iv[index + 1][2]:
            for s in range(b, iv[index + 1][0]):
                kind[s] = 'gap'
    limit = work_time.PAUSE_MAX_SEC
    for index in range(-1, len(iv)):
        a = iv[index][1] if index >= 0 else 0
        b = iv[index + 1][0] if index + 1 < len(iv) else width
        reached = a
        if index >= 0:
            short = index + 1 < len(iv) and b - a <= limit
            while reached < min(b, a + limit) and (state[reached] == WORKING or (short and state[reached] == OFF)):
                reached += 1
            if iv[index][2]:
                for s in range(a, reached):
                    kind[s] = 'work'
        if index + 1 < len(iv) and iv[index + 1][2] and b > reached:
            back = b
            while back > reached and state[back - 1] == WORKING:
                back -= 1
            if back > reached or index < 0:
                for s in range(max(back, b - limit), b):
                    kind[s] = 'work'
    count = {'work': 0, 'idle': 0, 'break': 0, 'training': 0, 'tech': 0, 'offline': 0, 'outside_shift': 0}
    names = {BREAK: 'break', TRAINING: 'training', TECH: 'tech', OFFLINE: 'offline'}
    for s in range(width):
        if kind[s] == 'work':
            count['work'] += 1
            count['outside_shift'] += not in_shift[s]
        elif kind[s] == 'gap' and not busy[s]:
            if state[s] == WORKING:
                count['idle'] += in_shift[s] or not any(in_shift)
            elif state[s] in names:
                count[names[state[s]]] += 1
    return count


class BruteForceTests(unittest.TestCase):
    WIDTH = 5400  # полтора часа: пауз и смен состояния хватает, а посекундный разбор быстрый

    def random_day(self, rng):
        def timeline(codes, step):
            t, out = MIDNIGHT - 100, []
            while t < MIDNIGHT + self.WIDTH:
                out.append((t, rng.choice(codes)))
                t += rng.choice((0, 1, rng.randint(2, 40), rng.randint(41, step)))
            return Timeline(out)
        calls, t = [], MIDNIGHT + rng.randint(0, 600)
        while t < MIDNIGHT + self.WIDTH - 400 and len(calls) < 12:
            length = rng.randint(0, 240)
            calls.append(Call(t, t + length, ours=rng.random() < .8, dialed=rng.random() < .9))
            t += max(0, length - rng.choice((0, 0, 30))) + rng.choice((0, 5, 60, 179, 180, 181, rng.randint(0, 1500)))
        shifts = [] if rng.random() < .3 else work_time.merged(
            (MIDNIGHT + a, MIDNIGHT + a + rng.randint(1, 3000)) for a in rng.sample(range(self.WIDTH), 2))
        return calls, timeline((OFF, WORKING, WORKING, WORKING, BREAK, TRAINING, TECH, OFFLINE), 700), timeline((OFF, OFF, WORKING), 900), shifts

    def test_rule_matches_second_by_second_marking(self):
        rng, checked = random.Random(17122026), 0
        with mock.patch.object(work_time, 'WINDOW_SEC', self.WIDTH):
            for number in range(250):
                calls, phone, other, shifts = self.random_day(rng)
                got = work_time.day_time(MIDNIGHT, calls, phone, other, shifts)
                if got is None:
                    self.assertFalse(any(c.ours and c.dialed for c in calls))
                    continue
                checked += 1
                expected = brute_force(calls, phone, other, shifts, self.WIDTH)
                self.assertEqual({key: got[key] for key in expected}, expected, f'день №{number}')
                self.assertGreaterEqual(got['away'], 0, f'день №{number}')
        self.assertGreater(checked, 200)


class KeysTests(unittest.TestCase):
    """Набор статусов — копия «Учёта часов» (db/core.py): разойдутся — два отчёта назовут работой разное."""

    @staticmethod
    def core(name):
        tree = ast.parse((ROOT / 'db/core.py').read_text(encoding='utf-8'))
        node = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') == name)
        return ast.literal_eval(node.value)

    def test_same_keys_as_hours(self):
        self.assertEqual(set(work_time.WORK_KEYS), self.core('SCHEDULE_AUTO_WORK_STATUS_KEYS'))
        self.assertEqual(set(work_time.BREAK_KEYS), self.core('SCHEDULE_AUTO_BREAK_STATUS_KEYS'))
        self.assertEqual(set(work_time.TRAINING_KEYS), {self.core('SCHEDULE_AUTO_TRAINING_STATUS_KEY')})
        # Работа чатника в своей программе — тоже «не простой на обзвоне».
        self.assertLessEqual(self.core('CHAT_MANAGER_WORK_STATUS_KEYS'), set(work_time.OTHER_WORK_KEYS))

    def test_retention_and_pause_are_the_portal_numbers(self):
        core = (ROOT / 'db/core.py').read_text(encoding='utf-8')
        days = re.search(r"STATUS_EVENTS_RETENTION_DAYS = _env_int\('(\w+)', (\d+), minimum=30\)", core)
        self.assertEqual((work_time.RETENTION_ENV, work_time.RETENTION_DEFAULT_DAYS), (days.group(1), int(days.group(2))))
        self.assertEqual(work_time.PAUSE_MAX_SEC, 180)


class PeriodTests(unittest.TestCase):
    TODAY = date(2026, 12, 17)

    def days(self, a, b):
        return work_time.parse_days(a, b, today=self.TODAY)

    def test_two_months_fit_and_future_is_cut(self):
        self.assertEqual(self.days('2026-11-01', '2026-12-31'), (date(2026, 11, 1), self.TODAY))
        self.assertEqual(work_time.MAX_DAYS, 92)
        with self.assertRaisesRegex(ValueError, r'^Не больше 92 дней'):
            self.days('2026-09-10', '2026-12-17')

    def test_days_without_statuses_are_refused_in_words(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(work_time.RETENTION_ENV, None)
            floor = work_time.first_day(self.TODAY)
            # Событие до первого дня нужно ещё за два дня до него, и оно обязано лежать в базе.
            self.assertEqual(floor, self.TODAY - timedelta(days=117))
            self.assertEqual(self.days(floor.isoformat(), floor.isoformat()), (floor, floor))
            with self.assertRaisesRegex(ValueError, f'выберите период с {floor:%d.%m.%Y}'):
                self.days((floor - timedelta(days=1)).isoformat(), floor.isoformat())
        with mock.patch.dict(os.environ, {work_time.RETENTION_ENV: '40'}):
            self.assertEqual(work_time.first_day(self.TODAY), self.TODAY - timedelta(days=37))
        with mock.patch.dict(os.environ, {work_time.RETENTION_ENV: 'много'}):
            self.assertEqual(work_time.first_day(self.TODAY), floor)


def person(operator_id, name, department_id=1, department='СЗоВ — Служба заботы', role='operator'):
    return work_time.Person(operator_id, name, role, department_id, department)


def row(who, day, work=3600, **over):
    base = {**dict.fromkeys(work_time.SPENT + work_time.COUNTS, 0), 'person': who, 'day': day,
            'shifts': [(10 * 3600, 20 * 3600)], 'work': work, 'in_calls': work // 2, 'talk': work // 4, 'calls': 10,
            'answered': 5, 'dials': 4, 'start': 10 * 3600, 'end': 10 * 3600 + work}
    return {**base, **over}


def book(rows, **kwargs):
    kwargs.setdefault('day_from', date(2026, 11, 1))
    kwargs.setdefault('day_to', date(2026, 12, 16))
    kwargs.setdefault('generated_at', datetime(2026, 12, 17, 22, 30))
    stream, written = work_time_export.build_workbook(rows, **kwargs)
    raw = stream.read()
    # data_only — значения, записанные рядом с формулами: их видно и там, где книгу не пересчитывают.
    return load_workbook(io.BytesIO(raw), data_only=True), load_workbook(io.BytesIO(raw)), written


def table(sheet):
    head = [c.value for c in sheet[4]]
    return head, dict(zip(head, [c.value for c in sheet[3]])), [dict(zip(head, [c.value for c in r]))
                                                               for r in sheet.iter_rows(min_row=5)]


def sec(value):
    """Клетка времени → секунды (openpyxl отдаёт длительность, время суток или долю суток)."""
    if isinstance(value, timedelta):
        return round(value.total_seconds())
    if hasattr(value, 'hour'):
        return value.hour * 3600 + value.minute * 60 + value.second
    return round(float(value or 0) * 86400)


class BookTests(unittest.TestCase):
    def setUp(self):
        self.anna, self.boris = person(7, 'Аннова Анна'), person(8, 'Борисов Борис', role='sv')
        self.rows = [row(self.anna, date(2026, 11, 20), 7200), row(self.anna, date(2026, 12, 9), 3600, idle=600),
                     row(self.boris, date(2026, 12, 10), 1800, shifts=[], outside_shift=1800)]

    def test_sheets_and_written_totals(self):
        values, formulas, written = book(self.rows, home='СЗоВ — Служба заботы', generated_by='Руководителева Раиса')
        self.assertEqual((values.sheetnames, written), (['Итоги', 'Операторы', 'По дням', 'Детализация'], 3))
        head, total, people = table(values['Операторы'])
        self.assertEqual(head[:7], ['Оператор', 'Ноябрь, дней', 'Ноябрь, отработано', 'Декабрь, дней',
                                    'Декабрь, отработано', 'Всего дней', 'Всего отработано'])
        self.assertNotIn('Отдел', head)  # отдел один — колонка была бы одинаковой во всех строках
        self.assertEqual([p['Оператор'] for p in people], ['Аннова Анна', 'Борисов Борис (СВ)'])  # больше часов — выше
        self.assertEqual([sec(p['Всего отработано']) for p in people], [10800, 1800])
        self.assertEqual((sec(total['Всего отработано']), total['Всего дней'], total['Звонков']), (12600, 3, 30))
        self.assertEqual((sec(total['Средний разговор']), sec(people[0]['Средний разговор'])), (210, 270))
        self.assertAlmostEqual(total['Звонков в час'], 30 / 3.5)
        self.assertAlmostEqual(total['То же в часах'], 3.5)
        # Итог — формула по видимым строкам: отфильтровали людей — итог их.
        sheet = formulas['Операторы']
        self.assertEqual(sheet['G3'].value, '=SUBTOTAL(109,G5:G6)')
        self.assertEqual((sheet.auto_filter.ref, sheet.freeze_panes), ('A4:U6', 'B5'))
        self.assertTrue(str(sheet['I3'].value).startswith('=IFERROR(G3/F3'))

    def test_days_and_details(self):
        values, formulas, _ = book(self.rows)
        head, total, people = table(values['По дням'])
        self.assertEqual([h if isinstance(h, str) else h.strftime('%d.%m') for h in head],
                         ['Оператор', '20.11', 'Ноябрь', '09.12', '10.12', 'Декабрь', 'Всего'])
        self.assertEqual([sec(x) for x in list(total.values())[1:]], [7200, 7200, 3600, 1800, 5400, 12600])
        _head, total, rows = table(values['Детализация'])
        self.assertEqual([(r['Оператор'], r['Дата'].date(), r['Смена по графику']) for r in rows],
                         [('Аннова Анна', date(2026, 11, 20), '10:00–20:00'), ('Аннова Анна', date(2026, 12, 9), '10:00–20:00'),
                          ('Борисов Борис (СВ)', date(2026, 12, 10), 'нет в графике')])
        self.assertEqual((sec(total['Отработано']), sec(total['Простой']), sec(total['Вне смены'])), (12600, 600, 1800))
        self.assertEqual((sec(rows[0]['Начал']), sec(rows[0]['Паузы до 3 мин'])), (36000, 3600))
        self.assertEqual(formulas['Детализация'].freeze_panes, 'C5')

    def test_summary(self):
        values, _, _ = book(self.rows, home='СЗоВ — Служба заботы', generated_by='Руководителева Раиса')
        sheet = values['Итоги']
        self.assertEqual(sheet['A2'].value, 'СЗоВ — Служба заботы · 01.11.2026 — 16.12.2026')
        lines = {r[0].value: [c.value for c in r[1:4]] for r in sheet.iter_rows(min_row=4) if r[0].value}
        self.assertEqual(lines['Показатель'], ['Ноябрь', 'Декабрь', 'Всего'])
        self.assertEqual([sec(x) for x in lines['Отработано на обзвоне']], [7200, 5400, 12600])
        self.assertEqual(lines['Операторов'], [1, 2, 2])
        text = ' '.join(str(c.value) for r in sheet.iter_rows() for c in r if c.value)
        self.assertIn('Собрано 17.12.2026 22:30 (Алматы), Руководителева Раиса.', text)
        self.assertIn('До 16.11.2026 телефон за простой не выбрасывал', text)
        self.assertNotIn('Отдел', [c.value for c in sheet['A']])

    def test_one_month_has_no_month_columns(self):
        values, _, _ = book(self.rows[1:], day_from=date(2026, 12, 1))
        head, _total, _people = table(values['Операторы'])
        self.assertEqual(head[:3], ['Оператор', 'Дней', 'Отработано'])
        self.assertFalse([h for h in head if 'екабрь' in str(h)])
        self.assertEqual([c.value for c in values['Итоги'][4]][:3], ['Показатель', 'Всего', None])
        text = ' '.join(str(c.value) for r in values['Итоги'].iter_rows() for c in r if c.value)
        self.assertNotIn('не выбрасывал', text)  # правило «Офлайн» весь период уже действовало

    def test_several_departments(self):
        moved = person(7, 'Аннова Анна', 1954, 'Удаленный КЦ')
        values, _, _ = book([*self.rows, row(moved, date(2026, 12, 11), 600)])
        head, total, people = table(values['Операторы'])
        self.assertEqual(head[:2], ['Оператор', 'Отдел'])
        # Переведённая посреди периода — по строке в каждом отделе, а человек один.
        self.assertEqual([(p['Оператор'], p['Отдел']) for p in people],
                         [('Аннова Анна', 'СЗоВ'), ('Борисов Борис (СВ)', 'СЗоВ'), ('Аннова Анна', 'Удаленный КЦ')])
        self.assertEqual(sec(total['Всего отработано']), 13200)
        lines = [[c.value for c in r] for r in values['Итоги'].iter_rows(min_row=4)]
        at_departments = next(i for i, r in enumerate(lines) if r[0] == 'Отдел')
        self.assertEqual([(r[0], r[1], sec(r[2])) for r in lines[at_departments + 1:at_departments + 3]],
                         [('СЗоВ', 2, 12600), ('Удаленный КЦ', 1, 600)])
        self.assertEqual(next(r for r in lines if r[0] == 'Операторов')[3], 2)
        self.assertEqual(values['Итоги']['A2'].value, 'Все отделы · 01.11.2026 — 16.12.2026')

    def test_namesakes_and_hostile_names(self):
        rows = [row(person(7, 'Аннова Анна'), DAY), row(person(9, 'Аннова Анна'), DAY, 1200),
                row(person(10, '=HYPERLINK("http://x")'), DAY, 600), row(person(11, ''), DAY, 300)]
        values, formulas, _ = book(rows, selected_operators=4, groups=['Группа Регионы'])
        names = [r['Оператор'] for r in table(values['Операторы'])[2]]
        self.assertEqual(names, ['Аннова Анна · №7', 'Аннова Анна · №9', '=HYPERLINK("http://x")', '№11'])
        self.assertEqual(formulas['Операторы']['A7'].data_type, 's')
        self.assertEqual(values['Итоги']['A2'].value, 'Группа Регионы · 01.11.2026 — 16.12.2026 · выбрано сотрудников: 4')

    def test_empty_and_file_name(self):
        self.assertEqual(work_time_export.build_workbook([], day_from=DAY, day_to=DAY), (None, 0))
        name = work_time_export.report_filename
        self.assertEqual(name(date(2026, 11, 1), date(2026, 12, 16)), 'Время на обзвоне 01.11.2026 — 16.12.2026.xlsx')
        self.assertEqual(name(DAY, DAY, 'СЗоВ — Служба заботы о водителях'), 'Время на обзвоне, СЗоВ 10.12.2026.xlsx')
        self.assertEqual(name(DAY, DAY, 'ООЗ - Отдел: "Запросы"'), 'Время на обзвоне, ООЗ 10.12.2026.xlsx')
        self.assertEqual(name(DAY, DAY, 'Фронт / офисы?'), 'Время на обзвоне, Фронт офисы 10.12.2026.xlsx')


class PeopleTests(unittest.TestCase):
    def test_options_and_choice(self):
        people = [person(7, 'Борисов Борис'), person(8, 'Аннова Анна'), person(8, 'Аннова Анна', 1954, 'Удаленный КЦ'),
                  person(9, 'Ничей Никита', None, '')]
        self.assertEqual(work_time.options(people), [
            {'id': 1, 'name': 'СЗоВ — Служба заботы', 'operators': [{'id': 8, 'name': 'Аннова Анна'}, {'id': 7, 'name': 'Борисов Борис'}]},
            {'id': 1954, 'name': 'Удаленный КЦ', 'operators': [{'id': 8, 'name': 'Аннова Анна'}]},
            {'id': None, 'name': 'Без отдела', 'operators': [{'id': 9, 'name': 'Ничей Никита'}]}])
        ids = lambda found: [(p.operator_id, p.department_id) for p in found]  # noqa: E731
        self.assertEqual(ids(work_time.chosen(people)), [(7, 1), (8, 1), (8, 1954), (9, None)])
        self.assertEqual(ids(work_time.chosen(people, 1954)), [(8, 1954)])
        self.assertEqual(ids(work_time.chosen(people, 1, [8, 9])), [(8, 1)])
        self.assertEqual(ids(work_time.chosen(people, 0)), [])  # нулевой отдел — не «все»

    def test_call_row(self):
        def made(**over):
            base = dict(op=7, start=datetime(2026, 12, 10, 10, 0, 0, 400000), phone_end=None, finished=None, state='finished',
                        disposition='ANSWER', billsec=50, waitsec=10, cancelled=False, hangup='', talk=None, ours=True, paid=True)
            return work_time._call(tuple({**base, **over}.values()))
        c = made(phone_end=datetime(2026, 12, 10, 10, 1, 5, 600000))
        self.assertEqual((c.start, c.end, c.talk, c.answered, c.counted, c.dialed), (at('10:00'), at('10:01:06'), 50, True, True, True))
        # Телефон конца не прислал: сколько ждали и говорили, но не позже, чем попытку закрыли.
        self.assertEqual(made().end, at('10:01'))
        self.assertEqual(made(finished=datetime(2026, 12, 10, 10, 0, 30)).end, at('10:00:30'))
        # Отказ АТС — не дольше двух минут, даже если попытку закрыли через час.
        c = made(state='failed', disposition='', billsec=0, waitsec=0, finished=datetime(2026, 12, 10, 11, 0), paid=False)
        self.assertEqual((c.end, c.dialed, c.answered, c.counted), (at('10:02'), False, False, False))
        # Сообщение сети с длительностью автоответчика — не разговор; короткий разговор — не дозвон.
        self.assertEqual((made(hangup='announcement').answered, made(hangup='announcement').talk), (False, 0))
        self.assertEqual((made(billsec=9).answered, made(billsec=9).counted), (True, False))
        # Чужой обзвон время занимает, но его разговор и звонки — не наши.
        c = made(ours=False, paid=False)
        self.assertEqual((c.ours, c.talk, c.answered), (False, 0, False))


RCC, FRONT_OFFICE, OP = 1954, 909, 367


class _Svc:
    """Сервис раздела без базы: зона — как на проде (admin — всё, глава удалённого КЦ — свой отдел)."""

    def __init__(self, written=3):
        self.seen, self.written = [], written

    def manager_scope(self, is_admin, heads, login=None, supervisor_department_code=None):
        return None if is_admin else [d for d in heads if d == RCC]

    def report_groups(self, heads):
        return [{'id': 37, 'name': 'Группа Регионы', 'active': True}] if FRONT_OFFICE in list(heads) else []

    def list_departments(self, ids=None, profile=None):
        return [{'department_id': RCC, 'profile': 'remote_cc'}]

    def work_time_options(self, department_id, day_from, day_to, groups=None):
        self.seen.append(('options', department_id, day_from, day_to, groups))
        return [{'id': 1, 'name': 'СЗоВ', 'operators': []}]

    def work_time_export(self, department_id, day_from, day_to, **kwargs):
        self.seen.append(('export', department_id, day_from, day_to, kwargs))
        return (io.BytesIO(b'xlsx'), self.written, 'СЗоВ — Служба') if self.written else (None, 0, '')


def client(svc, role='admin', heads=()):
    import flask
    requester = (5, 111, 'Руководителева Раиса', role, None, None, None, 'login5')
    bp = dial_routes.build_dial_list_blueprint(
        db=None, require_api_key=lambda fn: fn, build_cors_preflight_response=lambda: ('', 204),
        resolve_requester=lambda: (5, requester, None), is_admin_role=lambda r: r in ('admin', 'super_admin'),
        is_super_admin_role=lambda r: r == 'super_admin', headed_department_ids=lambda rid: list(heads), service=svc)
    app = flask.Flask(f'dial_list_work_time_{role}_{"_".join(map(str, heads))}')
    app.register_blueprint(bp)
    return app.test_client()


class RouteTests(unittest.TestCase):
    URL = f'/api/dial_list/departments/{RCC}/work_time'

    def setUp(self):
        # «Сегодня» — внутри хранения статусов, каким бы числом ни гоняли тесты.
        patch = mock.patch.object(dial_service, '_today', lambda: date(2026, 12, 17))
        patch.start()
        self.addCleanup(patch.stop)

    DAYS = '?date_from=2026-11-01&date_to=2026-12-16'
    PERIOD = (date(2026, 11, 1), date(2026, 12, 16))

    def test_file_with_choice(self):
        svc = _Svc()
        resp = client(svc).get(f'{self.URL}/export{self.DAYS}&home_department_id=1&operator_ids=7,%208')
        self.assertEqual((resp.status_code, resp.mimetype), (200, dial_routes.XLSX_MIME))
        self.assertEqual(svc.seen, [('export', RCC, *self.PERIOD, {
            'home_department_id': 1, 'operator_ids': [7, 8], 'generated_by': 'Руководителева Раиса', 'groups': None})])
        from urllib.parse import unquote
        self.assertIn('Время на обзвоне, СЗоВ 01.11.2026 — 16.12.2026.xlsx', unquote(resp.headers['Content-Disposition']))

    def test_everyone_by_default_and_options(self):
        svc = _Svc()
        client(svc).get(f'{self.URL}/export{self.DAYS}')
        self.assertEqual((svc.seen[0][4]['home_department_id'], svc.seen[0][4]['operator_ids']), (None, []))
        body = client(svc).get(f'{self.URL}/options{self.DAYS}').get_json()
        self.assertEqual(body['departments'], [{'id': 1, 'name': 'СЗоВ', 'operators': []}])
        self.assertEqual(body['first_day'], work_time.first_day(date(2026, 12, 17)).isoformat())

    def test_bad_choice_is_refused_not_ignored(self):
        """Мусор в отборе — отказ: молча отдать отчёт по всем значило бы отдать не то, что просили."""
        svc = _Svc()
        for tail in ('&home_department_id=СЗоВ', '&home_department_id=1,2', '&operator_ids=7;8', '&operator_ids=7,,8',
                     '&operator_ids=-7', '&operator_ids=²'):
            resp = client(svc).get(f'{self.URL}/export{self.DAYS}{tail}')
            self.assertEqual(resp.status_code, 400, tail)
        self.assertEqual(svc.seen, [])
        for query, text in (('?date_from=2026-08-01&date_to=2026-12-16', 'Не больше 92 дней'),
                            ('?date_from=2026-08-01&date_to=2026-08-02', 'уже не хранятся'), ('', 'Выберите период')):
            for route in ('options', 'export'):
                resp = client(svc).get(f'{self.URL}/{route}{query}')
                self.assertEqual(resp.status_code, 400, query)
                self.assertIn(text, resp.get_json()['error'])

    def test_nobody_called(self):
        resp = client(_Svc(written=0)).get(f'{self.URL}/export{self.DAYS}')
        self.assertEqual((resp.status_code, resp.get_json()['code']), (404, 'DIAL_LIST_WORK_TIME_EMPTY'))

    def test_access(self):
        groups = [{'id': 37, 'name': 'Группа Регионы', 'active': True}]
        for route in ('options', 'export'):
            url = f'{self.URL}/{route}{self.DAYS}'
            svc = _Svc()
            self.assertEqual(client(svc, role='operator').get(url).status_code, 403)
            self.assertEqual(client(svc, role='admin', heads=[OP]).get(url).status_code, 403)
            self.assertEqual(svc.seen, [])
            self.assertEqual(client(svc, role='sv', heads=[RCC]).get(url).status_code, 200)
            # Глава «Регионов» — только люди своих групп и только в отделах «Удаленного КЦ».
            self.assertEqual(client(svc, role='admin', heads=[FRONT_OFFICE]).get(url).status_code, 200)
            last = svc.seen[-1][4]
            self.assertEqual(last['groups'] if route == 'export' else last, groups)
            other = url.replace(f'/{RCC}/', '/560/')
            self.assertEqual(client(svc, role='admin', heads=[FRONT_OFFICE]).get(other).status_code, 403)


class ServiceTests(unittest.TestCase):
    def test_other_profiles_have_no_report(self):
        svc = dial_service.DialListService(db=None)
        for profile in ('tez', 'activation'):
            with mock.patch.object(svc, 'department_settings', lambda _id, p=profile: {'profile': p}):
                with self.assertRaises(dial_service.DialListError) as refused:
                    svc.work_time_export(560, DAY, DAY)
                self.assertEqual((refused.exception.status, str(refused.exception)), (409, work_time.NOT_REMOTE_CC))


if __name__ == '__main__':
    unittest.main()
