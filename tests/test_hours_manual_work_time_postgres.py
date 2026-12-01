# -*- coding: utf-8 -*-
"""Ручные часы «Учёта часов» на настоящем Postgres и настоящем database.py (01.12.2026).

Случай прода: СВ чатников СЗоВ вписывала «Отработано» за 18–20.11 руками (статусы шли из
Chat2Desk, а люди работали в Syntony, автоподсчёт давал ≈0). Пересчёт дня — перенос статусов
Syntony 26.11 и 27.11, правка смены, «Подтвердить» в «Контроле» — молча возвращал автоподсчёт.
Теперь число, введённое вручную, пересчёт не трогает, а «Вернуть авто» снимает его.

Каждый шаг — настоящий метод: импорт статусов готовыми отрезками (как перенос Syntony),
сохранение смены, решение по флагу, запись окна ячейки, «Вернуть авто», чтение месяца группы.

Opt-in: HOURS_MANUAL_TEST_PORT — порт локального кластера, пароль — PGPASSWORD (контейнер
otp-verify: 55433 / verify). Тест заводит свою базу, разворачивает схему импортом database.py
(~1 мин) и удаляет базу в конце.

    HOURS_MANUAL_TEST_PORT=55433 PGPASSWORD=verify python -m pytest tests/test_hours_manual_work_time_postgres.py
"""
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

psycopg2 = pytest.importorskip('psycopg2')

PORT = os.environ.get('HOURS_MANUAL_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (HOURS_MANUAL_TEST_PORT)')
ROOT = Path(__file__).resolve().parents[1]

_SCENARIO = r'''
import json, time
from datetime import date, datetime
time.tzset = getattr(time, 'tzset', lambda: None)
import database
from syntony_chats import employees

db = database.db
DAY = date(2026, 11, 19)
out = {}


def day_row(op):
    with db._get_cursor() as cur:
        cur.execute("""SELECT work_time, work_time_auto, work_time_manual, work_time_manual_by,
                              work_time_manual_at IS NOT NULL
                         FROM daily_hours WHERE operator_id = %s AND day = %s""", (op, DAY))
        row = cur.fetchone()
    return None if row is None else {
        'work_time': round(float(row[0]), 4),
        'auto': None if row[1] is None else round(float(row[1]), 4),
        'manual': bool(row[2]), 'by': row[3], 'has_at': bool(row[4])}


def month_regular(op):
    with db._get_cursor() as cur:
        cur.execute("SELECT regular_hours FROM work_hours WHERE operator_id = %s AND month = '2026-11'", (op,))
        row = cur.fetchone()
    return None if row is None or row[0] is None else round(float(row[0]), 4)


def syntony_statuses(op, pieces):
    """Как перенос статусов Syntony (SZOV-11): готовые отрезки суток, пересчёт D-1..D."""
    events, segments = employees.import_rows(DAY, {op: pieces})
    db.save_operator_status_import(
        events=events, segments=segments, imported_by=None,
        summary={'meta': {'api': 'syntony_statuses', 'segments_authoritative': True}},
        keep_live_events=True)


with db._get_cursor() as cur:
    cur.execute("SELECT id FROM departments WHERE code = 'szov'")
    dept = cur.fetchone()[0]
    cur.execute("""INSERT INTO users (name, role, department_id, login, is_active)
                   VALUES ('СВ Проверка', 'sv', %s, 'manual_hours_sv', TRUE) RETURNING id""", (dept,))
    sv = cur.fetchone()[0]
    cur.execute("""INSERT INTO users (name, role, department_id, login, is_active, supervisor_id)
                   VALUES ('Чатник Проверка', 'operator', %s, 'manual_hours_op', TRUE, %s) RETURNING id""",
                (dept, sv))
    op = cur.fetchone()[0]
    cur.execute("""INSERT INTO groups (name, department_id, calculation_model_code)
                   VALUES ('Группа чат менеджер', %s, 'chat_manager') RETURNING id""", (dept,))
    group = cur.fetchone()[0]
    cur.execute("""INSERT INTO group_operator_memberships (group_id, operator_id, start_date)
                   VALUES (%s, %s, '2026-11-01')""", (group, op))

# 1. Смена 10:00–18:00 и «Онлайн» 10:00–12:00: автоподсчёт — 2 ч.
db.save_shift(op, DAY.isoformat(), '10:00', '18:00', actor_id=sv)
syntony_statuses(op, [(datetime(2026, 11, 19, 10, 0), datetime(2026, 11, 19, 12, 0), 'онлайн')])
out['auto'] = day_row(op)

# 2. СВ вписала 8 ч в окне ячейки — ручное число. Строка — как до выкладки 01.12: автоподсчёт
#    без work_time_auto; его число запоминается при первой ручной правке.
with db._get_cursor() as cur:
    cur.execute("UPDATE daily_hours SET work_time_auto = NULL WHERE operator_id = %s AND day = %s", (op, DAY))
db.insert_or_update_daily_hours(op, DAY.isoformat(), work_time=8.0, break_time=0.0, talk_time=0.0,
                                calls=0, efficiency=0.0, group_id=group,
                                work_time_manual=True, actor_id=sv)
db.aggregate_month_from_daily(op, '2026-11')
out['manual'] = day_row(op)
out['manual_month'] = month_regular(op)

# 3. Перенос статусов Syntony по-новой (как 26.11 и 27.11): «Онлайн» 10:00–13:00.
syntony_statuses(op, [(datetime(2026, 11, 19, 10, 0), datetime(2026, 11, 19, 13, 0), 'онлайн')])
out['after_statuses'] = day_row(op)

# 4. Правка смены того же дня (пересчёт дня) — ручное число остаётся.
db.save_shift(op, DAY.isoformat(), '10:00', '19:00', previous_start_time='10:00',
              previous_end_time='18:00', actor_id=sv)
out['after_shift'] = day_row(op)
out['after_shift_month'] = month_regular(op)

# 5. Решение в «Контроле» (сначала пересчитывает день) — ручное число остаётся.
try:
    db.resolve_auto_schedule_flag(op, DAY.isoformat(), 'early_leave', 'confirm')
    out['flag'] = 'ok'
except ValueError as exc:
    out['flag'] = 'value_error: %s' % exc
out['after_flag'] = day_row(op)

# 6. Сохранение окна без нового числа (штраф): кто и когда — прежние.
with db._get_cursor() as cur:
    cur.execute("UPDATE daily_hours SET work_time_manual_at = TIMESTAMP '2026-11-26 17:44' "
                "WHERE operator_id = %s AND day = %s", (op, DAY))
db.insert_or_update_daily_hours(op, DAY.isoformat(), work_time=8.0, break_time=0.0, talk_time=0.0,
                                calls=0, efficiency=0.0, fine_amount=500.0, fine_reason='Другое',
                                group_id=group, work_time_manual=True, actor_id=op)
with db._get_cursor() as cur:
    cur.execute("SELECT work_time_manual_by, work_time_manual_at FROM daily_hours "
                "WHERE operator_id = %s AND day = %s", (op, DAY))
    by, at = cur.fetchone()
out['same_value_keeps_author'] = {'by': by, 'at': at.isoformat()}

# 7. Чтение месяца группы — пометка, автоподсчёт и автор у дня.
hours = db.get_daily_hours_by_group_month(group, '2026-11')
person = next(item for item in hours['operators'] if item['operator_id'] == op)
out['api_day'] = {k: v for k, v in person['daily']['19'].items()
                  if k.startswith('work_time')}
out['api_other_day_keys'] = sorted(k for k in person['daily'].get('20', {}) if k.startswith('work_time'))

# 8. «Вернуть авто»: снова автоподсчёт по статусам.
out['reset'] = db.reset_manual_work_time(op, DAY.isoformat())
out['after_reset'] = day_row(op)
out['after_reset_month'] = month_regular(op)
out['reset_again'] = db.reset_manual_work_time(op, DAY.isoformat())

# 9. Ручное число и очистка ячейки (False): пометка снимается, пересчёт снова владеет днём.
db.insert_or_update_daily_hours(op, DAY.isoformat(), work_time=6.0, group_id=group,
                                work_time_manual=True, actor_id=sv)
db.insert_or_update_daily_hours(op, DAY.isoformat(), work_time=0.0, group_id=group,
                                work_time_manual=False, actor_id=sv)
out['cleared'] = day_row(op)
syntony_statuses(op, [(datetime(2026, 11, 19, 10, 0), datetime(2026, 11, 19, 14, 0), 'онлайн')])
out['cleared_then_statuses'] = day_row(op)

# 10. Без пометки (None) — как было: число пишется, пересчёт его перезапишет.
db.insert_or_update_daily_hours(op, DAY.isoformat(), work_time=5.0, group_id=group)
out['legacy_write'] = day_row(op)
syntony_statuses(op, [(datetime(2026, 11, 19, 10, 0), datetime(2026, 11, 19, 11, 0), 'онлайн')])
out['legacy_then_statuses'] = day_row(op)

out['ids'] = {'sv': sv, 'op': op}
print('RESULT_JSON:' + json.dumps(out, default=str, ensure_ascii=False), flush=True)
'''


def _connect(dbname='postgres'):
    return psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('PGUSER', 'postgres'),
                            password=os.environ.get('PGPASSWORD', ''), dbname=dbname, connect_timeout=5)


@pytest.fixture(scope='module')
def result():
    name = 'otp_manual_hours_' + uuid.uuid4().hex[:10]
    admin = _connect()
    admin.autocommit = True
    admin.cursor().execute('CREATE DATABASE ' + name)
    try:
        env = dict(os.environ, POSTGRES_HOST='127.0.0.1', POSTGRES_PORT=str(PORT), POSTGRES_DB=name,
                   POSTGRES_USER=os.environ.get('PGUSER', 'postgres'),
                   POSTGRES_PASSWORD=os.environ.get('PGPASSWORD', ''),
                   POSTGRES_POOL_MIN_CONN='1', POSTGRES_POOL_MAX_CONN='4',
                   RAG_TRACE_REQUIRED='false', PYTHONUTF8='1')
        run = subprocess.run([sys.executable, '-X', 'utf8', '-c', _SCENARIO], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=900)
        line = next((item for item in run.stdout.splitlines() if item.startswith('RESULT_JSON:')), None)
        assert run.returncode == 0 and line, (run.stdout[-2000:], run.stderr[-4000:])
        return json.loads(line[len('RESULT_JSON:'):])
    finally:
        with admin.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (name,))
            cur.execute('DROP DATABASE IF EXISTS ' + name)
        admin.close()


def test_auto_count_writes_its_own_number(result):
    assert result['auto']['work_time'] == pytest.approx(2.0)
    assert result['auto']['auto'] == pytest.approx(2.0)
    assert result['auto']['manual'] is False


def test_hand_entered_hours_are_marked_with_author(result):
    sv = result['ids']['sv']
    assert result['manual'] == {'work_time': 8.0, 'auto': 2.0, 'manual': True, 'by': sv, 'has_at': True}
    assert result['manual_month'] == pytest.approx(8.0)


def test_status_transfer_keeps_hand_entered_hours(result):
    # Перенос статусов пересчитал день: автоподсчёт обновился (3 ч), ручные 8 ч — на месте.
    assert result['after_statuses']['work_time'] == pytest.approx(8.0)
    assert result['after_statuses']['auto'] == pytest.approx(3.0)
    assert result['after_statuses']['manual'] is True


def test_shift_edit_and_control_decision_keep_hand_entered_hours(result):
    assert result['after_shift']['work_time'] == pytest.approx(8.0)
    assert result['after_shift']['manual'] is True
    assert result['after_shift_month'] == pytest.approx(8.0)
    assert result['after_flag']['work_time'] == pytest.approx(8.0)
    assert result['after_flag']['manual'] is True


def test_saving_same_number_keeps_author_and_time(result):
    assert result['same_value_keeps_author']['by'] == result['ids']['sv']
    assert result['same_value_keeps_author']['at'].startswith('2026-11-26T17:44')


def test_month_reader_shows_mark_only_on_marked_day(result):
    day = result['api_day']
    assert day['work_time'] == pytest.approx(8.0)
    assert day['work_time_manual'] is True
    assert day['work_time_auto'] == pytest.approx(3.0)
    assert day['work_time_manual_by'] == 'СВ Проверка'
    assert day['work_time_manual_at'].startswith('2026-11-26T17:44')
    # У дня без пометки ключей пометки нет — ответ месяца не растёт.
    assert result['api_other_day_keys'] in ([], ['work_time'])


def test_return_to_auto_recounts_the_day(result):
    assert result['reset']['reset'] is True
    assert result['reset']['work_time'] == pytest.approx(3.0)
    assert result['after_reset'] == {'work_time': 3.0, 'auto': 3.0, 'manual': False, 'by': None, 'has_at': False}
    assert result['after_reset_month'] == pytest.approx(3.0)
    assert result['reset_again'] == {'reset': False}


def test_clearing_the_cell_unmarks_and_recount_owns_the_day_again(result):
    assert result['cleared']['work_time'] == pytest.approx(0.0)
    assert result['cleared']['manual'] is False
    assert result['cleared']['by'] is None
    assert result['cleared_then_statuses']['work_time'] == pytest.approx(4.0)


def test_write_without_mark_behaves_as_before(result):
    assert result['legacy_write']['work_time'] == pytest.approx(5.0)
    assert result['legacy_write']['manual'] is False
    assert result['legacy_then_statuses']['work_time'] == pytest.approx(1.0)
