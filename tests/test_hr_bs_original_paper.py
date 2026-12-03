"""Оригинал заявления на Б/С и приостановление (порядок HR, 03.12.2026).

Сотрудник пишет заявление от руки на листе А4 и несёт в отдел кадров; кадровик правит табель только
после оригинала. Поэтому Б/С, поставленный не отделом кадров (СВ, глава, утверждение заявки), в табеле
«Кадров» до отметки «Оригинал получен» — пустой день с пометкой, не «А»; закрыть месяц с таким днём
нельзя, пока кадровик не отметит оригинал или не поставит значение дня сам. Старые периоды (до правила)
и Б/С от самого отдела кадров оригинала не ждут."""
import inspect
import os
import re
import unittest
import uuid
from datetime import date, datetime
from pathlib import Path

from db.schedules import SchedulesMixin
from hr_office import queries, rules, service, timesheet
from leave_requests import notify

ROOT = Path(__file__).resolve().parents[1]
DECEMBER = rules.month_days(date(2026, 12, 1), date(2026, 12, 31))
HOLIDAYS = {date(2026, 12, 16), date(2026, 12, 17)}
PERSON = {'user_id': 5, 'name': 'Оператор Анна', 'status': 'working', 'employment_type': 'gph'}


def original(period_id=7, received_at=None, received_by=None):
    return {'period_id': period_id, 'received_at': received_at, 'received_by': received_by,
            'created_by': 618, 'created_at': datetime(2026, 12, 3, 14, 39)}


def row(periods, edits=None, person=None):
    person = {**PERSON, **(person or {})}
    plan, _source, _pattern = timesheet.person_plan(person, DECEMBER, HOLIDAYS, None, set(), {},
                                                    date(2026, 12, 31), periods)
    return timesheet.build_person_row(person, DECEMBER, holidays=HOLIDAYS, until=date(2026, 12, 31),
                                      fact_until=date(2026, 12, 31), plan=plan, plan_source='calendar',
                                      pattern='5/2', periods=periods, facts={}, edits=edits or {}, note=None,
                                      original_names={618: 'Супервайзер Вера', 456: 'Кадровик Дина'},
                                      original_requests={7: 12})


WAITING = [(rules.ORIGINAL_WAIT, date(2026, 12, 8), date(2026, 12, 10), original())]


class TimesheetTests(unittest.TestCase):
    def test_waiting_days_are_empty_marked_and_not_counted(self):
        result = row(WAITING)
        days = result['cells'][7:10]                                   # 08–10.12
        self.assertEqual([cell['v'] for cell in days], ['', '', ''])
        self.assertTrue(all(cell['original'] == {'id': 7, 'wait': True} for cell in days))
        self.assertNotIn('original', result['cells'][6])               # 07.12 — обычный день
        self.assertEqual(result['totals']['absences'], 0)
        self.assertEqual(result['totals']['shifts'], 18)                # 21 рабочий день декабря без трёх дней Б/С
        info, = result['originals']
        self.assertEqual((info['id'], info['wait'], info['label'], info['by'], info['request_id']),
                         (7, True, 'Приостановление договора', 'Супервайзер Вера', 12))
        self.assertEqual((info['start'], info['end'], info['received_by']), ('2026-12-08', '2026-12-10', ''))

    def test_waiting_days_keep_calendar_norm_in_plan_like_bs(self):
        waiting = row(WAITING)
        received = row([('bs', date(2026, 12, 8), date(2026, 12, 10), original(received_at=datetime(2026, 12, 4)))])
        self.assertEqual((waiting['plan_days'], waiting['plan_hours']), (received['plan_days'], received['plan_hours']))

    def test_received_original_puts_a_and_tells_who(self):
        result = row([('bs', date(2026, 12, 8), date(2026, 12, 10),
                       original(received_at=datetime(2026, 12, 4, 10, 15), received_by=456))])
        self.assertEqual([cell['v'] for cell in result['cells'][7:10]], ['А', 'А', 'А'])
        self.assertEqual(result['cells'][7]['original'], {'id': 7, 'wait': False})
        info, = result['originals']
        self.assertEqual((info['wait'], info['received_by'], info['received_at']),
                         (False, 'Кадровик Дина', '2026-12-04T10:15:00'))
        self.assertEqual(result['totals']['absences'], 3)

    def test_old_bs_without_the_rule_stays_a(self):
        result = row([('bs', date(2026, 12, 8), date(2026, 12, 10))])
        self.assertEqual([cell['v'] for cell in result['cells'][7:10]], ['А', 'А', 'А'])
        self.assertNotIn('original', result['cells'][7])
        self.assertEqual(result['originals'], [])

    def test_type_of_employment_names_the_period(self):
        result = row(WAITING, person={'employment_type': 'of', 'contract_employment_type': 'of'})
        self.assertEqual(result['originals'][0]['label'], 'Отпуск без содержания')

    def test_close_is_blocked_until_hr_decides_every_waiting_day(self):
        model = {'groups': [{'name': 'СЗоВ', 'people': [row(WAITING)]}]}
        self.assertEqual(timesheet.unresolved_originals(model), ['Оператор Анна'])
        # Кадровик поставил значения сам (например, «А» по скану или часы) — день решён.
        edits = {date(2026, 12, day): {'value': 'А', 'minutes': None} for day in (8, 9, 10)}
        model = {'groups': [{'name': 'СЗоВ', 'people': [row(WAITING, edits=edits)]}]}
        self.assertEqual(timesheet.unresolved_originals(model), [])
        # Правка одних минут значение дня не решает.
        edits = {date(2026, 12, 8): {'value': None, 'minutes': '-5'}}
        model = {'groups': [{'name': 'СЗоВ', 'people': [row(WAITING, edits=edits)]}]}
        self.assertEqual(timesheet.unresolved_originals(model), ['Оператор Анна'])

    def test_block_text_names_people(self):
        text = service.originals_block_text(['А', 'Б', 'В', 'Г', 'Д'])
        self.assertIn('А, Б, В и ещё 2', text)
        self.assertIn('«Оригинал получен»', text)


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.sql = []

    def execute(self, sql, params=None):
        self.sql.append(sql)

    def fetchall(self):
        return self.rows


class QueryTests(unittest.TestCase):
    def test_status_periods_mark_waiting_bs_only(self):
        rows = [
            (5, 'bs', date(2026, 12, 8), date(2026, 12, 10), 7, True, None, None, 618, datetime(2026, 12, 3)),
            (5, 'bs', date(2026, 12, 14), date(2026, 12, 14), 8, True, datetime(2026, 12, 4), 456, 618, None),
            (5, 'bs', date(2026, 12, 21), date(2026, 12, 22), 9, False, None, None, 456, None),
            (5, 'annual_leave', date(2026, 12, 28), date(2026, 12, 31), 10, False, None, None, 618, None),
        ]
        periods = queries.status_periods(FakeCursor(rows), [5], date(2026, 12, 1), date(2026, 12, 31))[5]
        self.assertEqual([period[0] for period in periods], [rules.ORIGINAL_WAIT, 'bs', 'bs', 'annual_leave'])
        self.assertEqual([len(period) for period in periods], [4, 4, 3, 3])
        self.assertEqual(periods[1][3]['received_by'], 456)

    def test_creation_time_is_shown_in_almaty(self):
        cursor = FakeCursor([])
        queries.status_periods(cursor, [5], date(2026, 12, 1), date(2026, 12, 31))
        queries.waiting_originals(cursor)
        for sql in cursor.sql:
            self.assertIn("AT TIME ZONE 'Asia/Almaty'", sql)


class EmployeeMessageTests(unittest.TestCase):
    def test_approval_tells_to_bring_handwritten_original(self):
        sent = []
        original_send = notify._send
        notify._send = lambda cursor, outbox, ids, text, **kwargs: sent.append(text)
        try:
            raw = {'id': 1, 'operator_id': 620, 'operator_name': 'Оператор Борис', 'supervisor_id': None, 'kind': 'bs',
                   'start_date': date(2026, 12, 15), 'end_date': date(2026, 12, 16), 'status': 'approved'}
            notify.on_decided(None, [], raw, approved=True, actor_id=618, comment=None, today=date(2026, 12, 3),
                              base_url=None, original_needed=True)
            notify.on_decided(None, [], raw, approved=True, actor_id=618, comment=None, today=date(2026, 12, 3),
                              base_url=None)
        finally:
            notify._send = original_send
        self.assertIn('от руки на листе А4', sent[0])
        self.assertIn('отдел кадров', sent[0])
        self.assertNotIn('А4', sent[1])


def _method_source(name):
    source = (ROOT / 'db' / 'schedules.py').read_text(encoding='utf-8')
    start = source.index(f'    def {name}(')
    end = source.index('\n    def ', start + 10)
    return source[start:end]


class WiringTests(unittest.TestCase):
    def test_split_remainder_and_new_period_carry_original_fields(self):
        body = _method_source('_save_schedule_status_period_tx')
        inserts = re.findall(r'INSERT INTO operator_schedule_status_periods \((.*?)\)', body, re.S)
        self.assertEqual(len(inserts), 2)
        for columns in inserts:
            for column in ('needs_original', 'original_received_at', 'original_received_by'):
                self.assertIn(column, columns)
        self.assertIn('bool(existing_needs_original)', body)
        self.assertIn('existing_received_at', body)
        # Оригинал нужен только Б/С; None — решает вид.
        self.assertIn("needs_original_norm = status_code_norm == 'bs' and (needs_original is None or bool(needs_original))", body)

    def test_public_save_passes_flag_through(self):
        self.assertIn('needs_original=needs_original', _method_source('save_schedule_status_period'))

    def test_schedule_route_and_leave_approval_ask_hr_membership(self):
        source = (ROOT / 'bot_schedule2.py').read_text(encoding='utf-8')
        route = source[source.index('def save_work_schedule_status_period'):]
        route = route[:route.index('\n@app.route')]
        self.assertIn('needs_original=not _is_employee_accounting_manager(requester_id)', route)
        leave = source[source.index('def _leave_requests_apply_period'):]
        leave = leave[:leave.index('\n\n\n')]
        self.assertIn('needs_original=not _is_employee_accounting_manager(created_by)', leave)

    def test_hr_routes_expose_list_mark_and_close_block(self):
        from hr_office import routes
        source = inspect.getsource(routes)
        self.assertIn("@route('/originals')", source)
        self.assertIn("@route('/originals/<int:period_id>', methods=('POST',))", source)
        self.assertIn("service.require(ctx, 'timesheet')\n        received", source)
        self.assertIn("code='HR_TIMESHEET_ORIGINALS'", source)

    def test_migration_adds_columns_without_users_foreign_key(self):
        source = (ROOT / 'db' / 'schema.py').read_text(encoding='utf-8')
        block = source[source.index("ADD COLUMN IF NOT EXISTS needs_original"):]
        block = block[:block.index('END IF;')]
        self.assertNotIn('REFERENCES', block)
        self.assertIn('original_received_by INTEGER NULL', block)


# ── Запись периода на настоящем Postgres ────────────────────────────────────
# Порт — тот же локальный Postgres, что у тестов заявок: LEAVE_TEST_PORT=55481 python -m pytest …
PG_PORT = os.environ.get('LEAVE_TEST_PORT')

PERIODS_DDL = """
CREATE TABLE operator_schedule_status_periods (
    id SERIAL PRIMARY KEY, operator_id INTEGER NOT NULL, status_code TEXT NOT NULL,
    start_date DATE NOT NULL, end_date DATE, dismissal_reason TEXT, comment TEXT, created_by INTEGER,
    is_blacklist BOOLEAN DEFAULT FALSE, exclude_from_tenure BOOLEAN DEFAULT FALSE,
    needs_original BOOLEAN NOT NULL DEFAULT FALSE, original_received_at TIMESTAMP, original_received_by INTEGER,
    created_at TIMESTAMP, updated_at TIMESTAMP)
"""


class PeriodsOnly(SchedulesMixin):
    """Только запись периодов: смены, история и часы графика в этих тестах не участвуют."""

    def _schedule_change_actor(self, cursor, **kwargs):
        return None

    def _snapshot_schedule_days_tx(self, cursor, days):
        return {}

    def _schedule_days_with_records_tx(self, cursor, *args, **kwargs):
        return []

    def _schedule_days_with_worked_time_tx(self, **kwargs):
        return set()

    def _delete_shifts_for_period_tx(self, **kwargs):
        return {}

    def _record_schedule_day_changes_tx(self, *args, **kwargs):
        return None

    def _recalculate_auto_daily_hours_tx(self, **kwargs):
        return None

    def _sync_user_statuses_from_schedule_periods_tx(self, *args, **kwargs):
        return None


@unittest.skipUnless(PG_PORT, 'needs local PostgreSQL (LEAVE_TEST_PORT)')
class PeriodSavePostgresTests(unittest.TestCase):
    """Карточка «Сотрудники» пересохраняет период при каждом сохранении, СВ правит комментарий:
    пересохранение внутри прежних дат не должно ни терять полученный оригинал, ни требовать
    бумагу за Б/С, который её не ждал (от отдела кадров или старше правила)."""

    def setUp(self):
        import psycopg2
        self.conn = psycopg2.connect(host='127.0.0.1', port=int(PG_PORT), user='postgres', dbname='postgres',
                                     connect_timeout=3)
        self.cur = self.conn.cursor()
        schema = 'bs_original_' + uuid.uuid4().hex[:10]
        # Всё в одной незакоммиченной транзакции: откат в tearDown убирает и схему.
        self.cur.execute(f'CREATE SCHEMA {schema}')
        self.cur.execute(f'SET LOCAL search_path TO {schema}')
        self.cur.execute("SET LOCAL TIME ZONE 'UTC'")
        self.cur.execute(PERIODS_DDL)
        self.db = PeriodsOnly()

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    def save(self, start, end, *, needs_original=True, comment=None):
        return self.db._save_schedule_status_period_tx(self.cur, 5, 'bs', start, end_date=end, comment=comment,
                                                       created_by=618, needs_original=needs_original)

    def rows(self):
        self.cur.execute('SELECT start_date, end_date, needs_original, original_received_by '
                         'FROM operator_schedule_status_periods ORDER BY start_date, id')
        return [(start.day, end.day, needs, by) for start, end, needs, by in self.cur.fetchall()]

    def test_resave_inside_received_dates_keeps_the_mark(self):
        first = self.save('2026-12-08', '2026-12-10')
        self.assertTrue(first['waitsOriginal'])
        queries.set_original_received(self.cur, first['id'], True, 456)
        again = self.save('2026-12-08', '2026-12-10', comment='Уточнили причину')
        self.assertFalse(again['waitsOriginal'])
        self.assertEqual(self.rows(), [(8, 10, True, 456)])
        # Внутри прежних дат (один день посередине) — тоже не новое заявление.
        middle = self.save('2026-12-09', '2026-12-09')
        self.assertFalse(middle['waitsOriginal'])
        self.assertEqual(self.rows(), [(8, 8, True, 456), (9, 9, True, 456), (10, 10, True, 456)])

    def test_extension_beyond_the_paper_waits_again(self):
        first = self.save('2026-12-08', '2026-12-10')
        queries.set_original_received(self.cur, first['id'], True, 456)
        longer = self.save('2026-12-08', '2026-12-12')
        self.assertTrue(longer['waitsOriginal'])
        self.assertEqual(self.rows(), [(8, 12, True, None)])

    def test_resave_of_bs_that_never_needed_paper_does_not_start_waiting(self):
        # Б/С поставил отдел кадров (бумага у него) — карточку потом сохранил СВ.
        self.save('2026-12-08', '2026-12-10', needs_original=False)
        again = self.save('2026-12-08', '2026-12-10')
        self.assertFalse(again['waitsOriginal'])
        self.assertEqual(self.rows(), [(8, 10, False, None)])

    def test_waiting_stays_waiting_and_hr_needs_no_paper(self):
        self.save('2026-12-08', '2026-12-10')
        self.assertTrue(self.save('2026-12-08', '2026-12-09')['waitsOriginal'])
        self.assertEqual(self.rows(), [(8, 9, True, None), (10, 10, True, None)])
        self.assertFalse(self.save('2026-12-21', '2026-12-22', needs_original=False)['waitsOriginal'])


if __name__ == '__main__':
    unittest.main()
