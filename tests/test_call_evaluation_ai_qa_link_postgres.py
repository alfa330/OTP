# -*- coding: utf-8 -*-
"""IC-361: «В ИИ-оценке» в «Журнале оценок» — на настоящем Postgres.

Постановка (СВ СЗоВ, 07.12.2026): «При отправке звонка на переоценку должна быть возможность
сразу перейти к нему в разделе «ИИ-оценка» и выставить новую оценку, без необходимости вручную
искать этот звонок».

Кнопка открывает разговор оценки ИИ (calls.ai_subject_kind / ai_subject_id) в «ИИ-оценке».
Журнал получает его в строке журнала (db.get_call_evaluations — было и раньше), «Журнал
запросов» — в списке запросов (db.get_call_reevaluation_requests — новое). Здесь оба списка
собираются настоящими методами на своей базе, а решение «есть ли кнопка и куда она ведёт»
принимает сам src/call_evaluation/aiQaLink.js (node) по их ответу — так сверяются сервер и
страница, а не две копии правила.

Строки ИИ — своим INSERT, как call_qa.ai_journal; переоценка людей — db.add_call_evaluation;
запросы на переоценку — UPDATE полей sv_request*, как их ставят ручки журнала.

Opt-in: CALL_EVAL_AI_QA_LINK_TEST_PORT — порт локального кластера (initdb -A trust), пароль —
PGPASSWORD. Тест заводит свою базу и удаляет её в конце.

    CALL_EVAL_AI_QA_LINK_TEST_PORT=55537 python -m pytest tests/test_call_evaluation_ai_qa_link_postgres.py
"""
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

psycopg2 = pytest.importorskip('psycopg2')

PORT = os.environ.get('CALL_EVAL_AI_QA_LINK_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (CALL_EVAL_AI_QA_LINK_TEST_PORT)')
ROOT = Path(__file__).resolve().parents[1]

_SCENARIO = r'''
import json, time
time.tzset = getattr(time, 'tzset', lambda: None)
import database

db = database.db
MONTH = '2026-12'
out = {}

with db._get_cursor() as cur:
    cur.execute("SELECT id FROM departments WHERE code = 'szov'")
    dept = cur.fetchone()[0]

    def user(name, role, login, supervisor=None):
        cur.execute("""INSERT INTO users (name, role, department_id, login, is_active, supervisor_id)
                       VALUES (%s, %s, %s, %s, TRUE, %s) RETURNING id""", (name, role, dept, login, supervisor))
        return cur.fetchone()[0]

    admin = user('Глава Переоценки', 'admin', 'ic361_admin')
    sv = user('СВ Переоценки', 'sv', 'ic361_sv')
    op = user('Оператор Переоценки', 'operator', 'ic361_op', sv)

    def ai_row(phone, appeal, score, created, kind, subject_id):
        # Строка ИИ (SZOV-7): своим INSERT, как call_qa.ai_journal._upsert.
        cur.execute("""INSERT INTO calls (evaluator_id, operator_id, month, phone_number, appeal_date, score,
                                          comment, is_draft, created_at, scores, criterion_comments,
                                          ai_subject_kind, ai_subject_id)
                       VALUES (%s, %s, %s, %s, %s, %s, NULL, FALSE, %s, '["Correct"]', '["ИИ"]', %s, %s)
                       RETURNING id""", (sv, op, MONTH, phone, appeal, score, created, kind, subject_id))
        return cur.fetchone()[0]

    pending_ai = ai_row('77010000001', '2026-12-01T10:00:00', 40, '2026-12-02 05:00:00', 'imported_call', 910001)
    approved_ai = ai_row('77010000002', '2026-12-01T11:00:00', 50, '2026-12-02 06:00:00', 'imported_call', 910002)
    chat_ai = ai_row('77010000003', '2026-12-01T12:00:00', 55, '2026-12-02 07:00:00', 'c2d_snapshot', 4101)
    done_ai = ai_row('77010000004', '2026-12-01T13:00:00', 30, '2026-12-02 08:00:00', 'imported_call', 910004)
    rejected_ai = ai_row('77010000005', '2026-12-01T14:00:00', 45, '2026-12-02 09:00:00', 'imported_call', 910005)


def evaluate(evaluator, phone, appeal, score, comment, **extra):
    return db.add_call_evaluation(
        evaluator_id=evaluator, operator_id=op, phone_number=phone, score=score, comment=comment,
        month=MONTH, appeal_date=appeal, scores=['Correct'], criterion_comments=[''], **extra)


human = evaluate(sv, '77010000006', '2026-12-01T15:00:00', 90.0, 'оценка СВ')


def dispute(call_id, decision=None):
    """Запрос оператора на переоценку и решение руководителя — поля, которые ставят ручки журнала."""
    with db._get_cursor() as cur:
        cur.execute("""UPDATE calls SET sv_request = TRUE, sv_request_by = %s, sv_request_by_role = 'operator',
                                        sv_request_comment = 'не согласен', sv_request_at = NOW()
                        WHERE id = %s""", (op, call_id))
        if decision == 'approved':
            cur.execute("""UPDATE calls SET sv_request_approved = TRUE, sv_request_approved_by = %s,
                                            sv_request_approved_at = NOW() WHERE id = %s""", (admin, call_id))
        elif decision == 'rejected':
            cur.execute("""UPDATE calls SET sv_request_rejected = TRUE, sv_request_rejected_by = %s,
                                            sv_request_rejected_at = NOW() WHERE id = %s""", (admin, call_id))


dispute(pending_ai)
dispute(approved_ai, 'approved')
dispute(chat_ai, 'approved')
dispute(done_ai, 'approved')
dispute(rejected_ai, 'rejected')
dispute(human, 'approved')
# Переоценка по одобренному запросу — новая версия поверх строки ИИ («Моя оценка» пишет так же).
done = evaluate(sv, '77010000004', '2026-12-01T13:00:00', 80.0, 'переоценка ИИ',
                is_correction=True, previous_version_id=done_ai)
with db._get_cursor() as cur:
    cur.execute("UPDATE calls SET created_at = '2026-12-03 08:00:00' WHERE id = %s", (done,))

out['ids'] = {'pending_ai': pending_ai, 'approved_ai': approved_ai, 'chat_ai': chat_ai, 'done_ai': done_ai,
              'rejected_ai': rejected_ai, 'human': human, 'done': done}
out['requests'] = db.get_call_reevaluation_requests(month=MONTH)
out['journal'] = db.get_call_evaluations(op, MONTH)
print('RESULT_JSON:' + json.dumps(out, default=str, ensure_ascii=False), flush=True)
'''

# Решение страницы — настоящим модулем журнала по ответу сервера.
_NODE = r'''
import { readFileSync } from 'node:fs';
import { aiQaTargetOf, requestAwaitsAiQaReevaluation } from './src/call_evaluation/aiQaLink.js';
// node -e: первый аргумент после кода — process.argv[1].
const data = JSON.parse(readFileSync(process.argv.at(-1), 'utf8'));
const requests = Object.fromEntries(data.requests.map((r) => [r.id, {
    target: aiQaTargetOf(r), awaits: requestAwaitsAiQaReevaluation(r),
}]));
const journal = Object.fromEntries(data.journal.map((r) => [r.phone_number, aiQaTargetOf(r)]));
console.log(JSON.stringify({ requests, journal }));
'''


def _connect(dbname='postgres'):
    return psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('PGUSER', 'postgres'),
                            password=os.environ.get('PGPASSWORD', ''), dbname=dbname, connect_timeout=5)


@pytest.fixture(scope='module')
def result(tmp_path_factory):
    name = 'otp_eval_ai_qa_link_' + uuid.uuid4().hex[:10]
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
        data = json.loads(line[len('RESULT_JSON:'):])
    finally:
        with admin.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (name,))
            cur.execute('DROP DATABASE IF EXISTS ' + name)
        admin.close()

    node = shutil.which('node')
    if node:
        payload = tmp_path_factory.mktemp('ic361') / 'payload.json'
        payload.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        page = subprocess.run([node, '--input-type=module', '-e', _NODE, str(payload)], cwd=ROOT,
                              capture_output=True, text=True, encoding='utf-8', timeout=60)
        assert page.returncode == 0, page.stderr[-2000:]
        data['page'] = json.loads(page.stdout)
    return data


def _request(result, key):
    call_id = result['ids'][key]
    return next(item for item in result['requests'] if int(item['id']) == call_id)


def test_requests_list_names_the_ai_conversation(result):
    approved = _request(result, 'approved_ai')
    assert (approved['is_ai'], approved['ai_subject_kind'], approved['ai_subject_id']) == (True, 'imported_call', 910002)
    chat = _request(result, 'chat_ai')
    assert (chat['ai_subject_kind'], chat['ai_subject_id']) == ('c2d_snapshot', 4101)
    # Оспорена оценка человека — разговора «ИИ-оценки» у запроса нет.
    human = _request(result, 'human')
    assert (human['is_ai'], human['ai_subject_kind'], human['ai_subject_id']) == (False, None, None)


def test_page_shows_the_button_only_on_approved_ai_requests_awaiting_reevaluation(result):
    if 'page' not in result:
        pytest.skip('node не найден — решение страницы не проверить')
    page = {int(call_id): value for call_id, value in result['page']['requests'].items()}
    ids = result['ids']
    shown = {key for key in ('pending_ai', 'approved_ai', 'chat_ai', 'done_ai', 'rejected_ai', 'human')
             if page[ids[key]]['target'] and page[ids[key]]['awaits']}
    assert shown == {'approved_ai', 'chat_ai'}
    assert page[ids['approved_ai']]['target'] == {'subject': 'imported_call', 'id': 910002}
    assert page[ids['chat_ai']]['target'] == {'subject': 'c2d_snapshot', 'id': 4101}
    # Переоценённый по запросу — «Переоценено», кнопки нет; ждущий решения и отклонённый — тоже без неё.
    assert page[ids['done_ai']]['awaits'] is False
    assert _request(result, 'done_ai')['correction_call_id'] == ids['done']
    assert page[ids['pending_ai']]['awaits'] is False
    assert page[ids['rejected_ai']]['awaits'] is False


def test_journal_rows_lead_to_the_conversation_while_the_ai_score_stands(result):
    if 'page' not in result:
        pytest.skip('node не найден — решение страницы не проверить')
    journal = result['page']['journal']
    assert journal['77010000002'] == {'subject': 'imported_call', 'id': 910002}
    assert journal['77010000003'] == {'subject': 'c2d_snapshot', 'id': 4101}
    # Переоценённая человеком строка: балл его, переоценивают в журнале — разговора нет.
    assert journal['77010000004'] is None
    rows = {row['phone_number']: row for row in result['journal']}
    assert (rows['77010000004']['is_ai'], rows['77010000004']['ai_origin']) == (False, True)
    assert journal['77010000006'] is None
