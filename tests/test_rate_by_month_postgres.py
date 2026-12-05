"""Помесячная ставка на настоящем Postgres (задача IC-359, 05.12.2026).

Жалоба: «при смене ставки в новом месяце (например, с 0,75 на 1 в декабре) та же
ставка меняется и в ноябре». На проде нашлось две причины:

1. смена ставки якорила «текущий месяц» по CURRENT_DATE базы, а сессия пула — в UTC:
   с 00:00 до 05:00 первого числа по Алматы это ещё прошлый месяц. Оператор меняет
   ставку сам только 1-го, окно открывается в полночь — 01.12 трое (в 00:04, 00:34
   и 01:23) получили новую ставку в ноябре;
2. «Графики работы» и «Отчёт по сотрудникам» за расчётный месяц показывали ставку
   из карточки, то есть сегодняшнюю, в любом прошлом месяце.

Тест собирает Database из настоящих миксинов на соединении с поясом UTC, как на
проде, и время портала подставляет явно. Без переменной окружения пропускается:

    RATE_MONTH_TEST_PORT=55491 python -m pytest tests/test_rate_by_month_postgres.py
"""
import ast
import io
import os
import threading
import time
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

time.tzset = getattr(time, 'tzset', lambda: None)  # db/core.py зовёт его при импорте; на Windows его нет
psycopg2 = pytest.importorskip('psycopg2')
from psycopg2.pool import ThreadedConnectionPool  # noqa: E402

from common.pg_session import UtcConnection  # noqa: E402
from db import core  # noqa: E402
from db.reports import ReportsMixin  # noqa: E402
from db.shifts import ShiftsMixin  # noqa: E402
from db.users import UsersMixin  # noqa: E402
from db.work_hours import WorkHoursMixin  # noqa: E402

PORT = os.environ.get('RATE_MONTH_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='нужен локальный Postgres: RATE_MONTH_TEST_PORT')
ROOT = Path(__file__).resolve().parents[1]
ALMATY = ZoneInfo('Asia/Almaty')
DB_NAME = 'otp_rate_month_test'


def _database_class_constant(name):
    """Множество полей профиля — из настоящего класса Database (database.py), без импорта
    модуля: импорт поднимал бы пул к боевой базе."""
    tree = ast.parse((ROOT / 'database.py').read_text(encoding='utf-8-sig'))
    database = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Database')
    for node in database.body:
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == name for t in node.targets):
            return eval(compile(ast.Expression(node.value), 'database.py', 'eval'), {'frozenset': frozenset})
    raise AssertionError(f'{name} не найдено в Database')


class RateDb(core.CoreMixin, UsersMixin, WorkHoursMixin, ShiftsMixin, ReportsMixin):
    _OPERATOR_PROFILE_FIELDS = _database_class_constant('_OPERATOR_PROFILE_FIELDS')
    _HR_PROFILE_FIELDS = _database_class_constant('_HR_PROFILE_FIELDS')

    def __init__(self):
        self.now = datetime(2026, 12, 5, 18, 0, tzinfo=ALMATY)

    def _almaty_now(self):
        return self.now


SCHEMA = """
CREATE TABLE departments (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE directions (id INTEGER PRIMARY KEY, name TEXT, calculation_model_code TEXT);
CREATE TABLE users (
    id INTEGER PRIMARY KEY, name TEXT, login TEXT, role TEXT, status TEXT DEFAULT 'working',
    rate NUMERIC, hire_date DATE, department_id INTEGER, direction_id INTEGER, supervisor_id INTEGER,
    phone TEXT, email TEXT, personal_email TEXT, instagram TEXT, telegram_nick TEXT,
    study_place TEXT, study_specialty TEXT, study_course TEXT, company_name TEXT, employment_type TEXT,
    has_proxy BOOLEAN, proxy_card_number TEXT, proxy_status TEXT, has_driver_license BOOLEAN,
    sip_number TEXT, close_contact_1_relation TEXT, close_contact_1_full_name TEXT,
    close_contact_1_phone TEXT, close_contact_2_relation TEXT, close_contact_2_full_name TEXT,
    close_contact_2_phone TEXT, card_number TEXT, city TEXT, internship_in_company BOOLEAN,
    front_office_training BOOLEAN, front_office_training_date DATE, taxipro_id TEXT,
    gender TEXT, birth_date DATE
);
CREATE TABLE operator_profiles (user_id INTEGER PRIMARY KEY, rate NUMERIC);
CREATE TABLE user_hr_profiles (user_id INTEGER PRIMARY KEY);
CREATE TABLE user_history (
    id SERIAL PRIMARY KEY, user_id INTEGER, changed_by INTEGER, field_changed TEXT,
    old_value TEXT, new_value TEXT,
    changed_at TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
);
CREATE TABLE work_hours (
    id SERIAL PRIMARY KEY, operator_id INTEGER NOT NULL, month VARCHAR(7) NOT NULL,
    rate NUMERIC, norm_hours DOUBLE PRECISION DEFAULT 0, regular_hours DOUBLE PRECISION DEFAULT 0,
    UNIQUE (operator_id, month)
);
CREATE TABLE operator_schedule_status_periods (
    id SERIAL PRIMARY KEY, operator_id INTEGER, status_code TEXT, start_date DATE, end_date DATE,
    dismissal_reason TEXT, comment TEXT, is_blacklist BOOLEAN
);
"""


@pytest.fixture
def db(monkeypatch):
    admin = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres')
    admin.autocommit = True
    with admin.cursor() as cursor:
        cursor.execute(f'DROP DATABASE IF EXISTS {DB_NAME}')
        cursor.execute(f'CREATE DATABASE {DB_NAME}')
    # Пояс сессии — UTC, как у пула прода (UtcConnection): именно в нём CURRENT_DATE
    # первого числа до 05:00 по Алматы ещё в прошлом месяце.
    pool = ThreadedConnectionPool(1, 2, host='127.0.0.1', port=int(PORT), dbname=DB_NAME,
                                  user='postgres', connection_factory=UtcConnection)
    monkeypatch.setattr(core, 'POOL', pool)
    monkeypatch.setattr(core, 'POOL_SEMAPHORE', threading.BoundedSemaphore(2))
    database = RateDb()
    with database._get_cursor() as cursor:
        cursor.execute(SCHEMA)
        cursor.execute("INSERT INTO departments VALUES (1, 'СЗоВ — Служба заботы о водителях')")
        cursor.execute("INSERT INTO directions VALUES (1, 'Основа', 'operator')")
    yield database
    pool.closeall()
    with admin.cursor() as cursor:
        cursor.execute(f'DROP DATABASE IF EXISTS {DB_NAME}')
    admin.close()


def _operator(db, user_id, rate, name=None, hire_date=date(2026, 1, 10)):
    with db._get_cursor() as cursor:
        cursor.execute(
            "INSERT INTO users (id, name, login, role, rate, hire_date, department_id, direction_id) "
            "VALUES (%s, %s, %s, 'operator', %s, %s, 1, 1)",
            (user_id, name or f'Оператор {user_id}', f'op{user_id}', rate, hire_date),
        )
        cursor.execute("INSERT INTO operator_profiles (user_id, rate) VALUES (%s, %s)", (user_id, rate))


def _month_row(db, user_id, month, rate=None, regular_hours=100.0):
    with db._get_cursor() as cursor:
        cursor.execute(
            "INSERT INTO work_hours (operator_id, month, rate, regular_hours) VALUES (%s, %s, %s, %s)",
            (user_id, month, rate, regular_hours),
        )


def _stored(db, user_id):
    with db._get_cursor() as cursor:
        cursor.execute("SELECT month, rate FROM work_hours WHERE operator_id = %s ORDER BY month", (user_id,))
        return {month: (float(rate) if rate is not None else None) for month, rate in cursor.fetchall()}


def _rates(db, user_id, months):
    with db._get_cursor() as cursor:
        found = db._operator_month_rates_tx(cursor, [user_id], months)
    return {month: found.get((user_id, month)) for month in months}


def _change_rate(db, user_id, rate, at):
    db.now = at
    assert db.update_user(user_id, 'rate', rate, changed_by=user_id) is True


# ── Смена ставки сразу после полуночи 1-го числа ────────────────────────────

def test_change_at_0004_on_december_1st_leaves_november_alone(db):
    """Прод, 01.12.2026 00:04: оператор сам сменил 0,75 → 0,5. Ноябрь был без своей
    ставки (переносом с октябрьской 0,75) — после смены он обязан остаться 0,75."""
    _operator(db, 101, 0.75)
    _month_row(db, 101, '2026-10', 0.75)
    _month_row(db, 101, '2026-11', None)

    _change_rate(db, 101, 0.5, datetime(2026, 12, 1, 0, 4, tzinfo=ALMATY))

    assert _stored(db, 101) == {'2026-10': 0.75, '2026-11': 0.75, '2026-12': 0.5}
    assert _rates(db, 101, ['2026-10', '2026-11', '2026-12', '2027-01']) == {
        '2026-10': 0.75, '2026-11': 0.75, '2026-12': 0.5, '2027-01': 0.5}


def test_change_at_0123_keeps_the_november_anchor(db):
    """Прод: 03.11 ставку подняли до 1,0 (якорь ноября), 01.12 в 01:23 оператор сам
    поставил 0,75. Раньше это переписало якорь ноября на 0,75."""
    _operator(db, 102, 0.75)
    _month_row(db, 102, '2026-10', 0.75)
    _change_rate(db, 102, 1.0, datetime(2026, 11, 3, 12, 13, tzinfo=ALMATY))
    _change_rate(db, 102, 0.75, datetime(2026, 12, 1, 1, 23, tzinfo=ALMATY))

    assert _stored(db, 102) == {'2026-10': 0.75, '2026-11': 1.0, '2026-12': 0.75}
    assert _rates(db, 102, ['2026-11', '2026-12']) == {'2026-11': 1.0, '2026-12': 0.75}


def test_month_comes_from_the_portal_clock_not_from_the_database(db):
    """Последняя минута ноября по Алматы — это ещё ноябрь, хотя в базе (UTC) сегодня
    другое число: месяц смены задаёт часы портала."""
    _operator(db, 501, 0.75)
    _month_row(db, 501, '2026-10', None)

    _change_rate(db, 501, 1.0, datetime(2026, 11, 30, 23, 59, tzinfo=ALMATY))

    assert _stored(db, 501) == {'2026-10': 0.75, '2026-11': 1.0}


def test_change_in_december_keeps_november_without_its_own_row(db):
    """0,75 → 1 в декабре (пример из карточки задачи). Строки ноября со
    своей ставкой нет — ноябрь читается переносом с октября и остаётся 0,75."""
    _operator(db, 103, 0.75)
    _month_row(db, 103, '2026-10', 0.75)

    _change_rate(db, 103, 1.0, datetime(2026, 12, 1, 8, 59, tzinfo=ALMATY))

    assert _rates(db, 103, ['2026-10', '2026-11', '2026-12']) == {
        '2026-10': 0.75, '2026-11': 0.75, '2026-12': 1.0}


def test_second_change_in_the_same_month_rewrites_only_that_month(db):
    _operator(db, 106, 1.0)
    _month_row(db, 106, '2026-11', None)
    _change_rate(db, 106, 0.5, datetime(2026, 12, 1, 15, 24, tzinfo=ALMATY))
    _change_rate(db, 106, 1.0, datetime(2026, 12, 1, 15, 40, tzinfo=ALMATY))

    assert _stored(db, 106) == {'2026-11': 1.0, '2026-12': 1.0}


def test_history_records_every_change(db):
    _operator(db, 104, 0.75)
    _change_rate(db, 104, 0.5, datetime(2026, 12, 5, 18, 0, tzinfo=ALMATY))
    with db._get_cursor() as cursor:
        cursor.execute("SELECT field_changed, old_value, new_value FROM user_history WHERE user_id = 104")
        assert cursor.fetchall() == [('rate', '0.75', '0.5')]


# ── «История»: ставка по месяцам ───────────────────────────────────────────

def test_rate_by_month_lists_accounted_months_newest_first(db):
    """Прод, 05.12.2026 18:00: 0,75 → 0,5. В «Истории» — по месяцу на строку учёта
    часов и текущий; ноябрь 0,75, декабрь 0,5."""
    _operator(db, 104, 0.75)
    _month_row(db, 104, '2026-09', 0.5)
    _month_row(db, 104, '2026-10', 0.5)
    _month_row(db, 104, '2026-11', 0.75)
    _change_rate(db, 104, 0.5, datetime(2026, 12, 5, 18, 0, tzinfo=ALMATY))

    assert db.get_user_rate_by_month(104) == [
        {'month': '2026-12', 'rate': 0.5},
        {'month': '2026-11', 'rate': 0.75},
        {'month': '2026-10', 'rate': 0.5},
        {'month': '2026-09', 'rate': 0.5},
    ]
    assert db.get_user_rate_by_month(104, months_back=2) == [
        {'month': '2026-12', 'rate': 0.5},
        {'month': '2026-11', 'rate': 0.75},
    ]


def test_rate_by_month_shows_the_current_month_without_its_row(db):
    """Ставку не меняли, строки декабря ещё нет — декабрь в «Истории» всё равно есть,
    переносом с ноября."""
    _operator(db, 105, 0.75)
    _month_row(db, 105, '2026-10', 0.75)
    _month_row(db, 105, '2026-11', None)
    db.now = datetime(2026, 12, 5, 12, 0, tzinfo=ALMATY)
    assert db.get_user_rate_by_month(105) == [
        {'month': '2026-12', 'rate': 0.75},
        {'month': '2026-11', 'rate': 0.75},
        {'month': '2026-10', 'rate': 0.75},
    ]


def test_rate_by_month_of_a_person_without_any_rate_is_empty(db):
    _operator(db, 700, None)
    assert db.get_user_rate_by_month(700) == []


# ── «Графики работы»: ставка открытого месяца ──────────────────────────────

def _schedule_rows(db, ids, start, end):
    rows = [{'id': user_id, 'rate': 9.0} for user_id in ids]
    with db._get_cursor() as cursor:
        db._apply_schedule_month_rates_tx(cursor, rows, start, end)
    return {row['id']: row for row in rows}


def test_november_opened_in_december_shows_the_november_rate(db):
    """Сетка грузит месяц с запасом в день по краям: 31.10–01.12 — это ноябрь."""
    _operator(db, 103, 0.75)
    _month_row(db, 103, '2026-10', 0.75)
    _change_rate(db, 103, 1.0, datetime(2026, 12, 1, 8, 59, tzinfo=ALMATY))

    row = _schedule_rows(db, [103], date(2026, 10, 31), date(2026, 12, 1))[103]
    assert row['rate'] == 0.75
    assert row['rateByMonth'] == {'2026-10': 0.75, '2026-11': 0.75, '2026-12': 1.0}

    december = _schedule_rows(db, [103], date(2026, 11, 30), date(2027, 1, 1))[103]
    assert december['rate'] == 1.0


def test_week_across_months_takes_the_month_of_its_thursday(db):
    _operator(db, 103, 0.75)
    _month_row(db, 103, '2026-10', 0.75)
    _change_rate(db, 103, 1.0, datetime(2026, 12, 1, 8, 59, tzinfo=ALMATY))

    # Неделя 30.11–06.12 (запрос 29.11–07.12): четверг 03.12 — декабрь.
    assert _schedule_rows(db, [103], date(2026, 11, 29), date(2026, 12, 7))[103]['rate'] == 1.0
    # Неделя 23.11–29.11: ноябрь.
    assert _schedule_rows(db, [103], date(2026, 11, 22), date(2026, 11, 30))[103]['rate'] == 0.75


def test_person_without_any_rate_keeps_the_old_value(db):
    _operator(db, 700, None)
    assert _schedule_rows(db, [700], date(2026, 11, 1), date(2026, 11, 30))[700] == {
        'id': 700, 'rate': 9.0, 'rateByMonth': {}}


def test_no_period_means_the_current_month(db):
    _operator(db, 103, 0.75)
    _month_row(db, 103, '2026-10', 0.75)
    _change_rate(db, 103, 1.0, datetime(2026, 12, 1, 8, 59, tzinfo=ALMATY))
    db.now = datetime(2026, 12, 5, 12, 0, tzinfo=ALMATY)
    row = _schedule_rows(db, [103], None, None)[103]
    assert row['rate'] == 1.0 and row['rateByMonth'] == {'2026-12': 1.0}


# ── «Отчёт по сотрудникам» за расчётный месяц ──────────────────────────────

def _report_rates(db, period_month):
    from openpyxl import load_workbook
    filename, content = db.generate_users_report(period_month=period_month, sheet_mode='summary')
    assert filename and content
    sheet = load_workbook(io.BytesIO(content)).worksheets[0]
    header = [cell.value for cell in sheet[1]]
    name_col, rate_col = header.index('ФИО'), header.index('Ставка')
    return {row[name_col]: row[rate_col] for row in sheet.iter_rows(min_row=2, values_only=True) if row[name_col]}


def test_users_report_for_november_shows_the_november_rate(db):
    _operator(db, 103, 0.75, name='Оператор Тестовый')
    _month_row(db, 103, '2026-10', 0.75)
    _change_rate(db, 103, 1.0, datetime(2026, 12, 1, 8, 59, tzinfo=ALMATY))

    assert _report_rates(db, '2026-11') == {'Оператор Тестовый': 0.75}
    assert _report_rates(db, '2026-12') == {'Оператор Тестовый': 1.0}
    # Без расчётного месяца — как раньше, ставка из карточки.
    assert _report_rates(db, None) == {'Оператор Тестовый': 1.0}
