# -*- coding: utf-8 -*-
"""Выгрузка «Журнал строками» (IC-375) — на настоящем Postgres.

Постановка: «добавить возможность выгрузки журнала в Excel, аналогично тому, как реализована
выгрузка в разделе «Аналитика». В выгрузке: номер телефона водителя, балл за консультацию, ФИО
оператора, ФИО супервайзера, дата и время обращения. С возможностью выгрузки по месяцам и
супервайзерам, в том числе по всем супервайзерам сразу. Никаких дополнительных расчётов».
Супервайзер — нынешний СВ оператора (владелец 11.12.2026: «св нынешний»).

Оценки — настоящими методами (db.add_call_evaluation; строки ИИ и «Тестирование знаний» — так же,
как их пишут call_qa.ai_journal и _upsert_knowledge_test_evaluation_tx); выгрузка — настоящая ручка
bot_schedule2.handle_monthly_report (вырезана через ast, без декораторов; права — заглушки:
глобальный админ или СВ отдела), файл разбирается openpyxl, разметка листа — из самого xlsx.

Opt-in: CALL_EVAL_JOURNAL_EXPORT_TEST_PORT — порт локального кластера (initdb -A trust, builtin
C.UTF-8), пароль — PGPASSWORD. Тест заводит свою базу и удаляет её в конце.

    CALL_EVAL_JOURNAL_EXPORT_TEST_PORT=55375 python -m pytest tests/test_call_evaluation_journal_export_postgres.py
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

PORT = os.environ.get('CALL_EVAL_JOURNAL_EXPORT_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (CALL_EVAL_JOURNAL_EXPORT_TEST_PORT)')
ROOT = Path(__file__).resolve().parents[1]

HEADERS = ['Номер телефона водителя', 'Балл за консультацию', 'ФИО оператора', 'ФИО супервайзера',
           'Дата и время обращения']

_SCENARIO = r'''
import ast, calendar, copy, io, json, logging, re, time, zipfile
from datetime import datetime, date as dt_date
from io import BytesIO
from types import SimpleNamespace
time.tzset = getattr(time, 'tzset', lambda: None)
import openpyxl
import xlsxwriter
import database

db = database.db
out = {}
MONTH = '2026-11'

with db._get_cursor() as cur:
    cur.execute("SELECT id FROM departments WHERE code = 'szov'")
    dept = cur.fetchone()[0]
    cur.execute("""INSERT INTO departments (name, code, slug) VALUES ('Отдел продаж (тест)', 'ic375_sales', 'ic375_sales')
                   RETURNING id""")
    other_dept = cur.fetchone()[0]

    def user(name, role, login, supervisor=None, department=None, status='working'):
        cur.execute("""INSERT INTO users (name, role, department_id, login, is_active, supervisor_id, status)
                       VALUES (%s, %s, %s, %s, TRUE, %s, %s) RETURNING id""",
                    (name, role, department or dept, login, supervisor, status))
        return cur.fetchone()[0]

    admin = user('Админ Выгрузки', 'admin', 'ic375_admin')
    sv_b = user('Бекова Айгерим', 'sv', 'ic375_sv_b')
    sv_a = user('Ахметов Ерлан', 'sv', 'ic375_sv_a')
    sv_other = user('Сидоров Пётр', 'sv', 'ic375_sv_other', department=other_dept)
    op_z = user('Жанова Дана', 'operator', 'ic375_op_z', sv_a)
    op_a = user('Абенова Сауле', 'operator', 'ic375_op_a', sv_a)
    op_fired = user('Ёлкина Мария', 'operator', 'ic375_op_fired', sv_a, status='fired')
    op_b = user('Иванов Иван', 'operator', 'ic375_op_b', sv_b)
    op_a_other_dept = user('Чужой Отдел', 'operator', 'ic375_op_a_other', sv_a, department=other_dept)
    op_other = user('Оператор Продаж', 'operator', 'ic375_op_other', sv_other, department=other_dept)
    trainee = user('Стажёр Сауле', 'trainee', 'ic375_trainee', sv_a)

    cur.execute("""INSERT INTO test_phone_numbers (phone_key, phone_display) VALUES ('7019998877', '+7 701 999 88 77')""")


def evaluate(evaluator, operator, phone, appeal, score, **extra):
    return db.add_call_evaluation(
        evaluator_id=evaluator, operator_id=operator, phone_number=phone, score=score, comment='',
        month=extra.pop('month', MONTH), appeal_date=appeal, scores=['Correct'], criterion_comments=[''],
        **extra)


ids = {}
# Абенова: оценка и её переоценка — одна строка с баллом переоценки.
ids['first'] = evaluate(sv_a, op_a, '87011112233', '2026-11-05T09:15:00', 60.0)
ids['first_fix'] = evaluate(sv_a, op_a, '87011112233', '2026-11-05T09:15:00', 85.0,
                            is_correction=True, previous_version_id=ids['first'])
# Чистовая оценка; черновик переоценки поверх неё — ниже, своим INSERT.
ids['final'] = evaluate(sv_a, op_a, '+77012223344', '2026-11-03T18:40:00', 90.0)
# Тестовый номер — не идёт, как и в журнале.
ids['test_number'] = evaluate(sv_a, op_a, '8 701 999 88 77', '2026-11-08T10:00:00', 100.0)
# Другой месяц — не идёт.
ids['october'] = evaluate(sv_a, op_a, '87014445566', '2026-10-30T10:00:00', 70.0, month='2026-10')
# Жанова — после Абеновой в алфавите, раньше по дате: порядок СВ → оператор → дата.
ids['z_early'] = evaluate(sv_a, op_z, '87015556677', '2026-11-01T08:00:00', 100.0)
ids['z_late'] = evaluate(sv_a, op_z, '87015556677', '2026-11-20T08:00:00', 95.5)
# Ёлкина уволена, но оценка месяца остаётся — сортируется как «Елкина».
ids['fired'] = evaluate(sv_a, op_fired, '87016667788', '2026-11-02T12:00:00', 75.0)
# Сам СВ — в своей группе, как в остальных выгрузках «Аналитики».
ids['sv_self'] = evaluate(admin, sv_a, '87017778899', '2026-11-09T11:30:00', 88.0)
# Стажёр — не оператор группы: в выгрузках «Аналитики» его нет.
ids['trainee'] = evaluate(sv_a, trainee, '87018889900', '2026-11-10T11:30:00', 50.0)
# Группа другого СВ того же отдела.
ids['b'] = evaluate(sv_b, op_b, '87010001122', '2026-11-11T16:05:00', 80.0)
# Оператор СВ А из другого отдела и оператор другого отдела.
ids['a_other_dept'] = evaluate(sv_a, op_a_other_dept, '87010002233', '2026-11-12T10:00:00', 65.0)
ids['other'] = evaluate(sv_other, op_other, '87010003344', '2026-11-13T10:00:00', 55.0)

with db._get_cursor() as cur:
    def ai_row(operator, phone, appeal, score, created, subject_id):
        # Строка ИИ (SZOV-7): своим INSERT, как call_qa.ai_journal._upsert.
        cur.execute("""INSERT INTO calls (evaluator_id, operator_id, month, phone_number, appeal_date, score,
                                          comment, is_draft, created_at, scores, criterion_comments,
                                          ai_subject_kind, ai_subject_id)
                       VALUES (%s, %s, %s, %s, %s, %s, NULL, FALSE, %s, '["Error"]', '["ИИ"]',
                               'imported_call', %s)
                       RETURNING id""", (sv_a, operator, MONTH, phone, appeal, score, created, subject_id))
        return cur.fetchone()[0]

    def draft_row(phone, appeal, score, created, previous=None):
        # Черновик (переоценки) — более поздняя версия того же ключа журнала.
        cur.execute("""INSERT INTO calls (evaluator_id, operator_id, month, phone_number, appeal_date, score,
                                          comment, is_draft, is_correction, previous_version_id, created_at)
                       VALUES (%s, %s, %s, %s, %s, %s, '', TRUE, %s, %s, %s)
                       RETURNING id""", (sv_a, op_a, MONTH, phone, appeal, score, previous is not None,
                                          previous, created))
        return cur.fetchone()[0]

    # Черновик поверх чистовой — в выгрузке чистовая; черновик без чистовой — не идёт.
    ids['draft_over'] = draft_row('+77012223344', '2026-11-03T18:40:00', 10, '2026-11-25 10:00:00', ids['final'])
    ids['draft_only'] = draft_row('87013334455', '2026-11-07T10:00:00', 40, '2026-11-07 12:00:00')

    ids['ai'] = ai_row(op_a, '87019990011', '2026-11-14T10:00:00', 45, '2026-11-15 05:00:00', 375001)
    ids['ai_disputed'] = ai_row(op_a, '87019990022', '2026-11-15T10:00:00', 30, '2026-11-16 05:00:00', 375002)

    # «Тестирование знаний» — отдельная запись журнала, не консультация.
    cur.execute("INSERT INTO surveys (title, created_by) VALUES ('Тест по тарифам', %s) RETURNING id", (sv_a,))
    survey = cur.fetchone()[0]
    cur.execute("INSERT INTO survey_responses (survey_id, operator_id) VALUES (%s, %s) RETURNING id", (survey, op_a))
    response = cur.fetchone()[0]
    ids['knowledge'] = db._upsert_knowledge_test_evaluation_tx(
        cur, survey_id=survey, survey_title='Тест по тарифам', survey_created_by=sv_a, operator_id=op_a,
        response_id=response, score_percent=77)
    cur.execute("UPDATE calls SET month = %s, appeal_date = '2026-11-16 09:00:00' WHERE id = %s",
                (MONTH, ids['knowledge']))

# Переоценка оценки ИИ человеком — балл уже его, строка идёт на лист людей.
ids['ai_fixed'] = evaluate(sv_a, op_a, '87019990022', '2026-11-15T10:00:00', 70.0,
                           is_correction=True, previous_version_id=ids['ai_disputed'])

# Порядок версий — по времени оценки, как в журнале: переоценки и черновик позже исходных.
with db._get_cursor() as cur:
    for key, at in (('first', '2026-11-05 10:00:00'), ('first_fix', '2026-11-06 10:00:00'),
                    ('final', '2026-11-04 10:00:00'), ('ai_fixed', '2026-11-17 10:00:00')):
        cur.execute("UPDATE calls SET created_at = %s WHERE id = %s", (at, ids[key]))

out['ids'] = ids
out['people'] = {'admin': admin, 'sv_a': sv_a, 'sv_b': sv_b, 'sv_other': sv_other, 'dept': dept,
                 'other_dept': other_dept}

# ── Выгрузка: настоящая ручка, вырезанная из монолита ──
tree = ast.parse(open('bot_schedule2.py', encoding='utf-8').read())
node = copy.deepcopy(next(n for n in tree.body
                          if isinstance(n, ast.FunctionDef) and n.name == 'handle_monthly_report'))
node.decorator_list = []


class SentFile(dict):
    # send_file Flask: ответ с заголовками — ручка дописывает Expose-Headers.
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.headers = {}


ns = {
    'BytesIO': BytesIO, 'calendar': calendar, 'datetime': datetime, 'dt_date': dt_date, 're': re,
    'logging': logging, 'xlsxwriter': xlsxwriter, 'db': db,
    'jsonify': lambda payload: payload,
    'send_file': lambda output, **kw: SentFile(bytes=output.getvalue(), name=kw.get('download_name')),
    '_normalize_user_role': lambda role: str(role or '').strip().lower(),
    '_headed_department_id': lambda user_id: None,
    '_is_global_admin_requester': lambda role, user_id: role == 'admin',
    '_is_super_admin_role': lambda role: False,
    # СВ видит свой отдел — как _department_scope_id_for_requester для члена отдела.
    '_department_scope_id_for_requester': lambda user_id: dept,
}
exec(compile(ast.Module(body=[node], type_ignores=[]), 'bot_schedule2.py', 'exec'), ns)


def call(args, as_user=None):
    ns['request'] = SimpleNamespace(args={'month': MONTH, 'format': 'journal', **args},
                                    headers={'X-User-Id': str(as_user or admin)})
    return ns['handle_monthly_report']()


def export(args, as_user=None):
    result = call(args, as_user)
    if not isinstance(result, dict) or 'bytes' not in result:
        raise AssertionError(f'выгрузка {args}: {result!r}')
    data = result['bytes']
    book = openpyxl.load_workbook(io.BytesIO(data))
    sheets = {}
    for ws in book.worksheets:
        rows = [list(row) for row in ws.iter_rows(values_only=True)]
        date_formats = sorted({ws.cell(row=i, column=5).number_format for i in range(2, ws.max_row + 1)
                               if isinstance(ws.cell(row=i, column=5).value, datetime)})
        phone_types = sorted({type(ws.cell(row=i, column=1).value).__name__ for i in range(2, ws.max_row + 1)})
        sheets[ws.title] = {'rows': rows, 'freeze': ws.freeze_panes, 'filter': ws.auto_filter.ref,
                            'date_formats': date_formats, 'phone_types': phone_types}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        xml = {name: archive.read(name).decode('utf-8') for name in archive.namelist()
               if name.startswith('xl/worksheets/sheet')}
    for idx, title in enumerate(sheets, start=1):
        sheets[title]['ignored_errors'] = '<ignoredErrors>' in xml.get(f'xl/worksheets/sheet{idx}.xml', '')
    return {'name': result['name'], 'expose': result.headers.get('Access-Control-Expose-Headers'),
            'sheet_order': [ws.title for ws in book.worksheets], 'sheets': sheets}


out['all'] = export({})
out['all_explicit'] = export({'supervisor_id': 'all'})
out['sv_a'] = export({'supervisor_id': str(sv_a)})
out['sv_b'] = export({'supervisor_id': str(sv_b)})
out['dept_a'] = export({'department_id': str(dept)})
out['dept_a_sv_a'] = export({'department_id': str(dept), 'supervisor_id': str(sv_a)})
out['empty_month'] = export({'month': '2026-09'})
out['bad_sv'] = call({'supervisor_id': 'abc'})
out['sv_other_from_dept_a'] = call({'department_id': str(dept), 'supervisor_id': str(sv_other)})
# Супервайзер отдела СЗоВ: «Все» — свой отдел, чужого СВ выгрузить нельзя.
out['as_sv_all'] = export({}, as_user=sv_b)
out['as_sv_foreign'] = call({'supervisor_id': str(sv_other)}, as_user=sv_b)
print('RESULT_JSON:' + json.dumps(out, default=str, ensure_ascii=False), flush=True)
'''


def _connect(dbname='postgres'):
    return psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('PGUSER', 'postgres'),
                            password=os.environ.get('PGPASSWORD', ''), dbname=dbname, connect_timeout=5)


@pytest.fixture(scope='module')
def result():
    name = 'otp_eval_journal_export_' + uuid.uuid4().hex[:10]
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


def _body(export, sheet='Оценки'):
    rows = export['sheets'][sheet]['rows']
    assert rows[0] == HEADERS
    return [row[:4] + [row[4][:16] if row[4] else None] for row in rows[1:]]


SV_A_PEOPLE = [
    # Абенова: чистовая под черновиком (90), переоценка вместо исходной (85), переоценка ИИ (70).
    ['+77012223344', 90, 'Абенова Сауле', 'Ахметов Ерлан', '2026-11-03 18:40'],
    ['87011112233', 85, 'Абенова Сауле', 'Ахметов Ерлан', '2026-11-05 09:15'],
    ['87019990022', 70, 'Абенова Сауле', 'Ахметов Ерлан', '2026-11-15 10:00'],
    # Сам СВ в своей группе: оператор — он же.
    ['87017778899', 88, 'Ахметов Ерлан', 'Ахметов Ерлан', '2026-11-09 11:30'],
    # Ёлкина — как «Елкина»: после Ахметова, перед Жановой.
    ['87016667788', 75, 'Ёлкина Мария', 'Ахметов Ерлан', '2026-11-02 12:00'],
    ['87015556677', 100, 'Жанова Дана', 'Ахметов Ерлан', '2026-11-01 08:00'],
    ['87015556677', 95.5, 'Жанова Дана', 'Ахметов Ерлан', '2026-11-20 08:00'],
]
SV_A_OTHER_DEPT = ['87010002233', 65, 'Чужой Отдел', 'Ахметов Ерлан', '2026-11-12 10:00']
SV_B_PEOPLE = [['87010001122', 80, 'Иванов Иван', 'Бекова Айгерим', '2026-11-11 16:05']]
SV_OTHER_PEOPLE = [['87010003344', 55, 'Оператор Продаж', 'Сидоров Пётр', '2026-11-13 10:00']]
AI_ROWS = [['87019990011', 45, 'Абенова Сауле', 'Ахметов Ерлан', '2026-11-14 10:00']]


def _sorted_sv_a(with_other_dept):
    rows = list(SV_A_PEOPLE)
    if with_other_dept:
        # «Чужой Отдел» — после «Жановой» по алфавиту.
        rows.append(SV_A_OTHER_DEPT)
    return rows


def test_one_supervisor_rows_are_journal_latest_final_versions(result):
    """Одна строка на оценку: переоценка вместо исходной, чистовая под черновиком, без черновиков,
    тестового номера, теста знаний, стажёра и другого месяца; сам СВ — в своей группе."""
    assert _body(result['sv_a']) == _sorted_sv_a(with_other_dept=True)


def test_ai_scores_go_to_second_sheet(result):
    export = result['sv_a']
    assert export['sheet_order'] == ['Оценки', 'Оценки ИИ']
    assert _body(export, 'Оценки ИИ') == AI_ROWS


def test_all_supervisors_of_all_departments(result):
    expected = _sorted_sv_a(with_other_dept=True) + SV_B_PEOPLE + SV_OTHER_PEOPLE
    # Порядок групп — по ФИО СВ: Ахметов, Бекова, Сидоров.
    assert _body(result['all']) == expected
    assert _body(result['all_explicit']) == expected
    assert _body(result['all'], 'Оценки ИИ') == AI_ROWS


def test_department_filter_keeps_only_its_operators(result):
    assert _body(result['dept_a']) == _sorted_sv_a(with_other_dept=False) + SV_B_PEOPLE
    assert _body(result['dept_a_sv_a']) == _sorted_sv_a(with_other_dept=False)


def test_other_supervisor_only(result):
    export = result['sv_b']
    assert _body(export) == SV_B_PEOPLE
    assert export['sheet_order'] == ['Оценки'], 'без оценок ИИ второго листа нет'


def test_sheet_layout_phone_text_real_dates_filter(result):
    sheet = result['all']['sheets']['Оценки']
    assert sheet['freeze'] == 'A2'
    assert sheet['filter'] == 'A1:E11'
    assert sheet['phone_types'] == ['str'], 'номер — текстом, с ведущими 8 и +7'
    assert sheet['date_formats'] == ['dd.mm.yyyy hh:mm']
    assert sheet['ignored_errors'] is True, 'без зелёных уголков «число сохранено как текст»'


def test_file_names(result):
    assert result['all']['name'] == 'Журнал оценок 2026-11 — Все отделы.xlsx'
    # Портал и API на разных адресах: имя файла доходит до страницы только так.
    assert result['all']['expose'] == 'Content-Disposition'
    assert result['sv_a']['name'] == 'Журнал оценок 2026-11 — Ахметов Ерлан.xlsx'
    assert result['dept_a']['name'] == 'Журнал оценок 2026-11 — СЗоВ — Служба заботы о водителях.xlsx'


def test_empty_month_has_note_and_no_ai_sheet(result):
    export = result['empty_month']
    assert export['sheet_order'] == ['Оценки']
    rows = export['sheets']['Оценки']['rows']
    assert rows[0] == HEADERS
    assert rows[1][0] == 'Нет оценок за выбранный месяц'
    assert export['sheets']['Оценки']['filter'] is None


def test_bad_and_foreign_supervisor_are_refused(result):
    assert result['bad_sv'] == [{'error': 'Неверный супервайзер'}, 400]
    assert result['sv_other_from_dept_a'] == [{'error': 'Этого супервайзера нельзя выгрузить'}, 404]


def test_supervisor_requester_sees_only_own_department(result):
    assert _body(result['as_sv_all']) == _sorted_sv_a(with_other_dept=False) + SV_B_PEOPLE
    assert result['as_sv_foreign'] == [{'error': 'Этого супервайзера нельзя выгрузить'}, 404]
