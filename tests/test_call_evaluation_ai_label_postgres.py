# -*- coding: utf-8 -*-
"""Метка ИИ после переоценки и оценки ИИ второй таблицей выгрузки — на настоящем Postgres.

Владелец 03.12.2026: «Когда супервайзер делает переоценку оценки, которую сделала ИИ, то метка ИИ
исчезает. Надо, чтобы метка оставалась. Так же при выгрузке отчёта сейчас не понятно, где оценка ИИ,
а где оценка супера, поэтому оценки ИИ лучше отображать во второй таблице в выгрузке».

Шаги — настоящими методами: строки ИИ — своим INSERT, как call_qa.ai_journal; оценки и переоценки
людей — db.add_call_evaluation (переоценка по запросу, «Оценить» тот же звонок из АТС, вторая
переоценка поверх первой); список журнала — db.get_call_evaluations; выгрузка — настоящая ручка
bot_schedule2.handle_monthly_report (вырезана через ast, без декораторов; права — заглушки
«глобальный админ»), файл разбирается openpyxl во всех трёх форматах.

Opt-in: CALL_EVAL_AI_LABEL_TEST_PORT — порт локального кластера (initdb -A trust, builtin C.UTF-8),
пароль — PGPASSWORD. Тест заводит свою базу и удаляет её в конце.

    CALL_EVAL_AI_LABEL_TEST_PORT=55873 python -m pytest tests/test_call_evaluation_ai_label_postgres.py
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

PORT = os.environ.get('CALL_EVAL_AI_LABEL_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (CALL_EVAL_AI_LABEL_TEST_PORT)')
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
MONTH = '2026-11'

with db._get_cursor() as cur:
    cur.execute("SELECT id FROM departments WHERE code = 'szov'")
    dept = cur.fetchone()[0]

    def user(name, role, login, supervisor=None):
        cur.execute("""INSERT INTO users (name, role, department_id, login, is_active, supervisor_id)
                       VALUES (%s, %s, %s, %s, TRUE, %s) RETURNING id""", (name, role, dept, login, supervisor))
        return cur.fetchone()[0]

    admin = user('Админ Выгрузки', 'admin', 'ai_label_admin')
    sv = user('СВ Метка', 'sv', 'ai_label_sv')
    head = user('Глава Метка', 'sv', 'ai_label_head')
    sv_plain = user('СВ Без ИИ', 'sv', 'ai_label_sv_plain')
    op = user('Оператор Метка', 'operator', 'ai_label_op', sv)
    op_plain = user('Оператор Без ИИ', 'operator', 'ai_label_op_plain', sv_plain)

    def imported(ext, phone, at):
        cur.execute("""INSERT INTO imported_calls (external_id, operator_name, operator_id, month, datetime_raw,
                                                   phone_number, phone_normalized, status)
                       VALUES (%s, 'Оператор Метка', %s, %s, %s, %s, %s, 'not_evaluated') RETURNING id""",
                    (ext, op, MONTH, at, phone, phone))
        return cur.fetchone()[0]

    # Звонок из АТС, который потом «Оценить» в журнале, и ещё один — так и не оценённый.
    pbx = imported('ai-label-ext-1', '77000000404', '2026-11-12 09:30:00+00')
    imported('ai-label-ext-2', '77000000505', '2026-11-13 10:00:00+00')

    def ai_row(phone, appeal, score, created, subject_id, imported_call_id=None):
        # Строка ИИ (SZOV-7): своим INSERT, как call_qa.ai_journal._upsert.
        cur.execute("""INSERT INTO calls (evaluator_id, operator_id, month, phone_number, appeal_date, score,
                                          comment, is_draft, created_at, scores, criterion_comments,
                                          imported_call_id, ai_subject_kind, ai_subject_id)
                       VALUES (%s, %s, %s, %s, %s, %s, NULL, FALSE, %s, '["Error"]', '["ИИ"]', %s,
                               'imported_call', %s)
                       RETURNING id""", (sv, op, MONTH, phone, appeal, score, created, imported_call_id,
                                          subject_id))
        return cur.fetchone()[0]

    pure_ai = ai_row('77000000101', '2026-11-10T10:00:00', 60, '2026-11-11 05:00:00', 900001)
    disputed_ai = ai_row('77000000202', '2026-11-10T11:00:00', 50, '2026-11-11 06:00:00', 900002)
    pbx_ai = ai_row('77000000404', '2026-11-12T09:30:00', 40, '2026-11-13 04:00:00', pbx, pbx)
    twice_ai = ai_row('77000000606', '2026-11-14T12:00:00', 30, '2026-11-15 04:00:00', 900004)


def evaluate(evaluator, operator, phone, appeal, score, comment, **extra):
    return db.add_call_evaluation(
        evaluator_id=evaluator, operator_id=operator, phone_number=phone, score=score, comment=comment,
        month=MONTH, appeal_date=appeal, scores=['Correct'], criterion_comments=[''], **extra)


human = evaluate(sv, op, '77000000303', '2026-11-16T09:00:00', 90.0, 'своя оценка')
# Переоценка оценки ИИ по запросу (окно «Переоценка»: previous_version_id = строка ИИ).
disputed = evaluate(sv, op, '77000000202', '2026-11-10T11:00:00', 85.0, 'переоценка ИИ',
                    is_correction=True, previous_version_id=disputed_ai)
# «Оценить» звонок из АТС, который уже оценил ИИ: сервер сам кладёт оценку переоценкой строки ИИ.
pbx_human = evaluate(sv, op, '77000000404', '2026-11-12T09:30:00', 70.0, 'оценил звонок',
                     imported_call_id=pbx)
# Переоценка поверх переоценки: метка ИИ всё равно на месте.
twice_first = evaluate(sv, op, '77000000606', '2026-11-14T12:00:00', 75.0, 'первая переоценка',
                       is_correction=True, previous_version_id=twice_ai)
twice_second = evaluate(head, op, '77000000606', '2026-11-14T12:00:00', 80.0, 'вторая переоценка',
                        is_correction=True, previous_version_id=twice_first)
plain = evaluate(sv_plain, op_plain, '77000000707', '2026-11-17T09:00:00', 100.0, 'без ИИ')

# Даты оценок людей — внутри месяца выгрузки и в том же порядке (выгрузка «По датам» кладёт балл в
# день оценки; переоценка — позже строки ИИ).
evaluated_at = {human: '2026-11-16 08:00:00', disputed: '2026-11-18 08:00:00', pbx_human: '2026-11-19 08:00:00',
                twice_first: '2026-11-20 08:00:00', twice_second: '2026-11-21 08:00:00',
                plain: '2026-11-17 08:00:00'}
with db._get_cursor() as cur:
    for call_id, at in evaluated_at.items():
        cur.execute("UPDATE calls SET created_at = %s WHERE id = %s", (at, call_id))
    cur.execute("SELECT id, previous_version_id, is_correction FROM calls WHERE id = %s", (pbx_human,))
    out['pbx_human_row'] = list(cur.fetchone())

out['ids'] = {'pure_ai': pure_ai, 'disputed_ai': disputed_ai, 'pbx_ai': pbx_ai, 'twice_ai': twice_ai,
              'human': human, 'disputed': disputed, 'pbx_human': pbx_human, 'twice_first': twice_first,
              'twice_second': twice_second}
out['journal'] = {
    r['phone_number']: {k: r.get(k) for k in ('id', 'score', 'is_ai', 'ai_origin', 'ai_score', 'evaluator',
                                               'is_imported')}
    for r in db.get_call_evaluations(op, MONTH)
}
out['journal_plain'] = {r['phone_number']: {k: r.get(k) for k in ('is_ai', 'ai_origin', 'ai_score')}
                        for r in db.get_call_evaluations(op_plain, MONTH)}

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


def export(fmt, **args):
    ns['request'] = SimpleNamespace(args={'month': MONTH, 'format': fmt, **args},
                                    headers={'X-User-Id': str(admin)})
    result = ns['handle_monthly_report']()
    if not isinstance(result, dict) or 'bytes' not in result:
        raise AssertionError(f'выгрузка {fmt}: {result!r}')
    book = openpyxl.load_workbook(io.BytesIO(result['bytes']))
    return {ws.title: [[cell for cell in row] for row in ws.iter_rows(values_only=True)] for ws in book.worksheets}


out['standard'] = export('standard')
out['dates'] = export('dates')
out['group'] = export('group', supervisor_id=str(sv))
out['group_plain'] = export('group', supervisor_id=str(sv_plain))
print('RESULT_JSON:' + json.dumps(out, default=str, ensure_ascii=False), flush=True)
'''


def _connect(dbname='postgres'):
    return psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('PGUSER', 'postgres'),
                            password=os.environ.get('PGPASSWORD', ''), dbname=dbname, connect_timeout=5)


@pytest.fixture(scope='module')
def result():
    name = 'otp_eval_ai_label_' + uuid.uuid4().hex[:10]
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


def _rows_from(sheet, first_cell):
    """Строки таблицы листа, начиная со строки, где первая ячейка — first_cell, до пустой строки."""
    start = next(i for i, row in enumerate(sheet) if row and row[0] == first_cell)
    rows = []
    for row in sheet[start:]:
        if not row or all(cell in (None, '') for cell in row):
            break
        rows.append(row)
    return rows


def _scores(row, upto):
    return [cell for cell in row[1:upto] if cell not in (None, '')]


# ── Журнал ────────────────────────────────────────────────────────────────

def test_reevaluated_ai_evaluation_keeps_the_ai_label(result):
    journal = result['journal']
    # По запросу: балл и оценщик — человека, метка ИИ и балл ИИ — на месте.
    assert journal['77000000202'] == {'id': str(result['ids']['disputed']), 'score': 85.0, 'is_ai': False,
                                      'ai_origin': True, 'ai_score': 50.0, 'evaluator': 'СВ Метка',
                                      'is_imported': False}
    # Вторая переоценка поверх первой — метка не теряется, балл ИИ — исходный.
    assert journal['77000000606']['score'] == 80.0
    assert journal['77000000606']['evaluator'] == 'Глава Метка'
    assert (journal['77000000606']['is_ai'], journal['77000000606']['ai_origin'],
            journal['77000000606']['ai_score']) == (False, True, 30.0)


def test_evaluate_a_pbx_call_the_ai_already_scored_is_a_reevaluation_with_the_label(result):
    # «Оценить» звонок из АТС, который уже оценил ИИ, — переоценка строки ИИ (SZOV-7).
    assert result['pbx_human_row'] == [result['ids']['pbx_human'], result['ids']['pbx_ai'], True]
    assert {k: result['journal']['77000000404'][k] for k in ('score', 'is_ai', 'ai_origin', 'ai_score')} == \
        {'score': 70.0, 'is_ai': False, 'ai_origin': True, 'ai_score': 40.0}


def test_pure_ai_and_people_rows_are_as_before(result):
    journal = result['journal']
    assert {k: journal['77000000101'][k] for k in ('score', 'is_ai', 'ai_origin', 'ai_score', 'evaluator')} == \
        {'score': 60.0, 'is_ai': True, 'ai_origin': True, 'ai_score': 60.0, 'evaluator': 'ИИ'}
    assert {k: journal['77000000303'][k] for k in ('is_ai', 'ai_origin', 'ai_score')} == \
        {'is_ai': False, 'ai_origin': False, 'ai_score': None}
    # Не оценённый звонок из АТС — без метки.
    assert {k: journal['77000000505'][k] for k in ('is_imported', 'is_ai', 'ai_origin', 'ai_score')} == \
        {'is_imported': True, 'is_ai': False, 'ai_origin': False, 'ai_score': None}
    assert result['journal_plain'] == {'77000000707': {'is_ai': False, 'ai_origin': False, 'ai_score': None}}


# ── Выгрузка «Обычный с количеством» ──────────────────────────────────────

def test_standard_export_puts_ai_evaluations_into_the_second_table(result):
    sheet = result['standard']['СВ Метка']
    header = sheet[0]
    avg_col = header.index('Средний балл')
    assert header[avg_col:] == ['Средний балл', 'Кол-во оцененных звонков', 'План']

    people = _rows_from(sheet, 'ФИО')
    assert [row[0] for row in people] == ['ФИО', 'Оператор Метка']
    # Люди: своя оценка 90 и три переоценки оценок ИИ (85, 70, 80) — по дате оценки; ИИ (60) здесь нет.
    assert _scores(people[1], avg_col) == [90, 85, 70, 80]
    assert people[1][avg_col] == pytest.approx(81.25)
    assert people[1][avg_col + 1] == 4

    title_at = next(i for i, row in enumerate(sheet) if row and row[0] == 'Оценки ИИ')
    assert title_at == len(people) + 1, 'таблица ИИ — второй, сразу под оценками людей'
    ai = _rows_from(sheet[title_at + 1:], 'ФИО')
    assert ai[0][avg_col:avg_col + 3] == ['Средний балл', 'Кол-во оценок ИИ', None]
    assert [row[0] for row in ai] == ['ФИО', 'Оператор Метка']
    assert _scores(ai[1], avg_col) == [60]
    assert ai[1][avg_col] == 60 and ai[1][avg_col + 1] == 1
    assert ai[1][avg_col + 2] is None, 'у ИИ нет плана прослушки'

    # Таблица проверяющего — как прежде, внизу: та же шапка, что у первой.
    rest = sheet[title_at + 1 + len(ai):]
    checker = _rows_from(rest, 'ФИО')
    assert checker[0] == header
    assert [row[0] for row in checker] == ['ФИО', 'Оператор Метка']
    assert _scores(checker[1], avg_col) == []


def test_standard_export_without_ai_has_no_empty_ai_table(result):
    sheet = result['standard']['СВ Без ИИ']
    assert not any(row and row[0] == 'Оценки ИИ' for row in sheet)
    assert [row[0] for row in sheet if row and row[0] == 'ФИО'] == ['ФИО', 'ФИО'], 'люди и проверяющий'
    people = _rows_from(sheet, 'ФИО')
    avg_col = people[0].index('Средний балл')
    assert _scores(people[1], avg_col) == [100]


# ── Выгрузка «По датам» ────────────────────────────────────────────────────

def test_dates_export_has_an_ai_matrix_between_people_and_checker(result):
    sheet = result['dates']['СВ Метка']
    titles = [row[0] for row in sheet if row and isinstance(row[0], str) and row[0].startswith('Оценки ')]
    assert titles == ['Оценки по датам · Все отделы', 'Оценки ИИ · Все отделы',
                      'Оценки проверяющего 169 · Все отделы']

    def matrix(title):
        # openpyxl добивает строку пустыми ячейками до ширины листа — хвост срезаем.
        at = next(i for i, row in enumerate(sheet) if row and row[0] == title)
        header = list(sheet[at + 1])
        while header and header[-1] is None:
            header.pop()
        return header, sheet[at + 2]

    header, people = matrix('Оценки по датам · Все отделы')
    cells = {header[i]: people[i] for i in range(1, len(header)) if people[i] not in (None, '')}
    assert cells['16.11'] == '90' and cells['18.11'] == '85' and cells['19.11'] == '70' and cells['21.11'] == '80'
    assert '11.11' not in cells, 'балл ИИ не в таблице людей'
    assert header[-3:] == ['Средний балл', 'Кол-во', 'План']

    header, ai = matrix('Оценки ИИ · Все отделы')
    cells = {header[i]: ai[i] for i in range(1, len(header)) if ai[i] not in (None, '')}
    assert header[-2:] == ['Средний балл', 'Кол-во'], 'без плана'
    assert cells == {'11.11': '60', 'Средний балл': 60, 'Кол-во': 1}


def test_dates_export_without_ai_has_no_ai_matrix(result):
    sheet = result['dates']['СВ Без ИИ']
    titles = [row[0] for row in sheet if row and isinstance(row[0], str) and row[0].startswith('Оценки ')]
    assert titles == ['Оценки по датам · Все отделы', 'Оценки проверяющего 169 · Все отделы']


# ── Выгрузка «По группе» ───────────────────────────────────────────────────

def test_group_export_lists_ai_evaluations_in_their_own_table(result):
    sheet = result['group']['Оператор Метка']
    assert sheet[1][0].endswith('Оценок: 4  ·  Средний балл: 81.2')
    people = _rows_from(sheet, '#')
    statuses = {row[3]: row[1] for row in people[1:]}
    assert statuses == {'77000000303': 'Оценён', '77000000202': 'Оценён ИИ, переоценён',
                        '77000000404': 'Оценён ИИ, переоценён', '77000000606': 'Оценён ИИ, переоценён',
                        '77000000505': 'Не оценён'}
    title_at = next(i for i, row in enumerate(sheet) if row and str(row[0] or '').startswith('Оценки ИИ'))
    assert sheet[title_at][0] == 'Оценки ИИ  ·  Оценок: 1  ·  Средний балл: 60.0'
    ai = _rows_from(sheet[title_at + 1:], '#')
    assert [(row[1], row[3], row[4]) for row in ai[1:]] == [('Оценён ИИ', '77000000101', 60)]


def test_group_export_without_ai_has_no_ai_table(result):
    sheet = result['group_plain']['Оператор Без ИИ']
    assert sheet[1][0].endswith('Оценок: 1  ·  Средний балл: 100.0')
    assert not any(row and str(row[0] or '').startswith('Оценки ИИ') for row in sheet)
