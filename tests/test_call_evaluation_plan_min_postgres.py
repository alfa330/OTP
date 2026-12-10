# -*- coding: utf-8 -*-
"""План прослушки: минимум 10 звонков в отделе продаж (IC-363) — на настоящем Postgres.

Ешан Алмас, 08.12.2026: «если оператор работал в текущем месяце (выходил на смены, часы
считались) минимально 10 зв ставилось»; владелец: «если по формуле выходит больше, то ставить
больше». Здесь — то, чего не видит расчёт без базы (tests/test_call_evaluation_plan_min.py):
  * SQL источника плана приносит код отдела сотрудника (users.department_id → departments.code);
  * итог доходит туда, где его видят и берут: план месяца для «Аналитики», «Деления звонков»
    и добора пула (get_operator_call_evaluation_targets_for_month), журнал оператора
    (get_call_evaluations с include_target) и столбец «План» выгрузки (настоящая ручка
    bot_schedule2.handle_monthly_report, вырезана через ast; права — заглушки «глобальный админ»);
  * СЗоВ, ноябрь и сотрудник без часов — как раньше.

Opt-in: CALL_EVAL_PLAN_MIN_TEST_PORT — порт локального кластера (initdb -A trust, builtin
C.UTF-8), пароль — PGPASSWORD. Тест заводит свою базу и удаляет её в конце.

    CALL_EVAL_PLAN_MIN_TEST_PORT=55611 python -m pytest tests/test_call_evaluation_plan_min_postgres.py
"""
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

psycopg2 = pytest.importorskip('psycopg2')
pytest.importorskip('openpyxl')

PORT = os.environ.get('CALL_EVAL_PLAN_MIN_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (CALL_EVAL_PLAN_MIN_TEST_PORT)')
ROOT = Path(__file__).resolve().parents[1]

_SCENARIO = r'''
import ast, calendar, copy, io, json, logging, re, time
from datetime import datetime, date as dt_date
from io import BytesIO
from types import SimpleNamespace
time.tzset = getattr(time, 'tzset', lambda: None)
import openpyxl
import xlsxwriter
import database

db = database.db
out = {}
DEC, NOV = '2026-12', '2026-11'

with db._get_cursor() as cur:
    cur.execute("""INSERT INTO departments (code, slug, name) VALUES ('op', 'op', 'Отдел продаж')
                   ON CONFLICT (code) DO NOTHING""")
    cur.execute("SELECT code, id FROM departments WHERE code IN ('op', 'szov')")
    dept = dict(cur.fetchall())

    def user(name, role, department, login, hire='2025-01-01', supervisor=None):
        cur.execute("""INSERT INTO users (name, role, department_id, login, is_active, supervisor_id, hire_date)
                       VALUES (%s, %s, %s, %s, TRUE, %s, %s) RETURNING id""",
                    (name, role, dept.get(department), login, supervisor, hire))
        return cur.fetchone()[0]

    def hours(operator, month, regular):
        cur.execute("INSERT INTO work_hours (operator_id, month, regular_hours) VALUES (%s, %s, %s)",
                    (operator, month, regular))

    admin = user('Админ Плана', 'admin', None, 'plan_min_admin')
    sv_op = user('СВ Продаж', 'sv', 'op', 'plan_min_sv_op')
    sv_szov = user('СВ СЗоВ', 'sv', 'szov', 'plan_min_sv_szov')
    ids = {
        # Стаж 6+ (база 5): 40 ч из 176 — формула 2.
        'op_veteran': user('Продажи Ветеран', 'operator', 'op', 'plan_min_op_vet', supervisor=sv_op),
        # Стаж 1 мес. (база 20): полный месяц — формула 20, больше минимума.
        'op_newcomer': user('Продажи Новичок', 'operator', 'op', 'plan_min_op_new', hire='2026-11-20',
                            supervisor=sv_op),
        # В декабре не работал: ни часов, ни обучения.
        'op_idle': user('Продажи Без Смен', 'operator', 'op', 'plan_min_op_idle', supervisor=sv_op),
        # Только обучение в счёт часов — тоже «часы считались».
        'op_training': user('Продажи Обучение', 'operator', 'op', 'plan_min_op_trn', supervisor=sv_op),
        'szov_veteran': user('СЗоВ Ветеран', 'operator', 'szov', 'plan_min_szov_vet', supervisor=sv_szov),
        # Без отдела — правило отдела к нему не относится.
        'no_department': user('Без Отдела', 'operator', None, 'plan_min_nodept', supervisor=sv_szov),
    }
    for key in ('op_veteran', 'szov_veteran', 'no_department'):
        hours(ids[key], DEC, 40.0)
        hours(ids[key], NOV, 40.0)
    hours(ids['op_newcomer'], DEC, 176.0)
    cur.execute("""INSERT INTO trainings (operator_id, training_date, start_time, end_time, reason, count_in_hours)
                   VALUES (%s, '2026-12-03', '10:00', '14:00', 'Тренинг по продукту', TRUE)""",
                (ids['op_training'],))

out['ids'] = ids
keys = ('department_code', 'accounted_hours', 'base_call_target', 'required_calls_raw',
        'formula_required_calls', 'min_required_calls', 'required_calls')
with db._get_cursor() as cur:
    out['source_department'] = {
        key: db._fetch_operator_call_evaluation_target_source(cur, op_id, DEC)['department_code']
        for key, op_id in ids.items()
    }
for month in (DEC, NOV):
    targets = db.get_operator_call_evaluation_targets_for_month(list(ids.values()), month)
    out[month] = {key: {k: targets[op_id].get(k) for k in keys if k != 'department_code'}
                  for key, op_id in ids.items()}
out['single'] = db.get_operator_call_evaluation_target(ids['op_veteran'], DEC)['required_calls']
out['journal_target'] = db.get_call_evaluations(ids['op_veteran'], month=DEC, include_target=True)[
    'evaluation_target']['required_calls']

# ── Выгрузка: настоящая ручка, вырезанная из монолита ──
tree = ast.parse(open('bot_schedule2.py', encoding='utf-8').read())
node = copy.deepcopy(next(n for n in tree.body
                          if isinstance(n, ast.FunctionDef) and n.name == 'handle_monthly_report'))
node.decorator_list = []
ns = {
    'BytesIO': BytesIO, 'calendar': calendar, 'datetime': datetime, 'dt_date': dt_date, 're': re,
    'logging': logging, 'xlsxwriter': xlsxwriter, 'db': db,
    'jsonify': lambda payload: payload,
    'send_file': lambda output, **kw: {'bytes': output.getvalue(), 'name': kw.get('download_name')},
    '_normalize_user_role': lambda role: str(role or '').strip().lower(),
    '_headed_department_id': lambda user_id: None,
    '_is_global_admin_requester': lambda role, user_id: True,
    '_is_super_admin_role': lambda role: False,
    '_department_scope_id_for_requester': lambda user_id: None,
}
exec(compile(ast.Module(body=[node], type_ignores=[]), 'bot_schedule2.py', 'exec'), ns)


def export(month, fmt):
    ns['request'] = SimpleNamespace(args={'month': month, 'format': fmt},
                                    headers={'X-User-Id': str(admin)})
    result = ns['handle_monthly_report']()
    if not isinstance(result, dict) or 'bytes' not in result:
        raise AssertionError(f'выгрузка {fmt}: {result!r}')
    book = openpyxl.load_workbook(io.BytesIO(result['bytes']))
    return {ws.title: [[cell for cell in row] for row in ws.iter_rows(values_only=True)] for ws in book.worksheets}


out['standard_dec'] = export(DEC, 'standard')
out['standard_nov'] = export(NOV, 'standard')
out['dates_dec'] = export(DEC, 'dates')
print('RESULT_JSON:' + json.dumps(out, default=str, ensure_ascii=False), flush=True)
'''


def _connect(dbname='postgres'):
    return psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('PGUSER', 'postgres'),
                            password=os.environ.get('PGPASSWORD', ''), dbname=dbname, connect_timeout=5)


@pytest.fixture(scope='module')
def result():
    name = 'otp_eval_plan_min_' + uuid.uuid4().hex[:10]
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


def _plan_column(sheet):
    """{ФИО: План} первой таблицы листа «Обычный с количеством»."""
    header = sheet[0]
    plan_col = header.index('План')
    rows = {}
    for row in sheet[1:]:
        if not row or all(cell in (None, '') for cell in row):
            break
        rows[row[0]] = row[plan_col]
    return rows


# ── Источник и расчёт ──────────────────────────────────────────────────────

def test_source_brings_the_department_code(result):
    assert result['source_department'] == {
        'op_veteran': 'op', 'op_newcomer': 'op', 'op_idle': 'op', 'op_training': 'op',
        'szov_veteran': 'szov', 'no_department': None,
    }


def test_sales_operator_who_worked_gets_ten(result):
    plan = result['2026-12']['op_veteran']
    assert plan == {'accounted_hours': 40.0, 'base_call_target': 5, 'required_calls_raw': 1.14,
                    'formula_required_calls': 2, 'min_required_calls': 10, 'required_calls': 10}


def test_formula_above_ten_stays(result):
    plan = result['2026-12']['op_newcomer']
    assert (plan['base_call_target'], plan['formula_required_calls'], plan['required_calls']) == (20, 20, 20)


def test_training_hours_count_as_work(result):
    plan = result['2026-12']['op_training']
    assert plan['accounted_hours'] == 4.0
    assert (plan['formula_required_calls'], plan['required_calls']) == (1, 10)


def test_no_hours_no_plan(result):
    plan = result['2026-12']['op_idle']
    assert (plan['accounted_hours'], plan['min_required_calls'], plan['required_calls']) == (0.0, 0, 0)


def test_other_departments_and_november_are_unchanged(result):
    for key in ('szov_veteran', 'no_department'):
        assert (result['2026-12'][key]['min_required_calls'], result['2026-12'][key]['required_calls']) == (0, 2)
    for key in ('op_veteran', 'szov_veteran', 'no_department'):
        assert (result['2026-11'][key]['min_required_calls'], result['2026-11'][key]['required_calls']) == (0, 2)


def test_single_target_and_operator_journal_use_the_same_plan(result):
    assert result['single'] == 10
    assert result['journal_target'] == 10


# ── Выгрузка ───────────────────────────────────────────────────────────────

def test_export_plan_column_shows_the_minimum(result):
    sales = _plan_column(result['standard_dec']['СВ Продаж'])
    assert sales == {'Продажи Без Смен': 0, 'Продажи Ветеран': 10, 'Продажи Новичок': 20,
                     'Продажи Обучение': 10}
    szov = _plan_column(result['standard_dec']['СВ СЗоВ'])
    assert szov == {'Без Отдела': 2, 'СЗоВ Ветеран': 2}


def test_november_export_is_as_before(result):
    sales = _plan_column(result['standard_nov']['СВ Продаж'])
    assert sales['Продажи Ветеран'] == 2


def test_dates_export_plan_column_shows_the_minimum(result):
    sheet = result['dates_dec']['СВ Продаж']
    at = next(i for i, row in enumerate(sheet) if row and str(row[0] or '').startswith('Оценки по датам'))
    header = list(sheet[at + 1])
    while header and header[-1] is None:
        header.pop()
    plan_col = header.index('План')
    plans = {}
    for row in sheet[at + 2:]:
        if not row or all(cell in (None, '') for cell in row):
            break
        plans[row[0]] = row[plan_col]
    assert plans['Продажи Ветеран'] == 10
    assert plans['Продажи Новичок'] == 20
