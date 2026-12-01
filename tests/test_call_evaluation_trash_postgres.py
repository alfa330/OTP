# -*- coding: utf-8 -*-
"""«Недавно удалённые» журнала оценок — на настоящем Postgres и настоящем database.py.

Владелец 01.12.2026: руководитель отдела удаляет оценку, она попадает в «Недавно удалённые», уже не
влияет на показатели и качество, лежит там 15 дней и потом удаляется насовсем.

Шаги — настоящими методами: оценки и переоценка через db.add_call_evaluation, обратная связь и
«Контроль» по ней, строка ИИ (SZOV-7) с переоценкой человека; перенос в удалённые, средний балл
(get_average_scores_for_period — последняя версия по ключу журнала), журнал (get_call_evaluations),
возврат с теми же id, окончательное удаление через 15 дней и метки для синхронизации ИИ.

Opt-in: CALL_EVAL_TRASH_TEST_PORT — порт локального кластера (initdb -A trust, builtin C.UTF-8),
пароль — PGPASSWORD. Тест заводит свою базу и удаляет её в конце.

    CALL_EVAL_TRASH_TEST_PORT=55867 python -m pytest tests/test_call_evaluation_trash_postgres.py
"""
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

psycopg2 = pytest.importorskip('psycopg2')

PORT = os.environ.get('CALL_EVAL_TRASH_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (CALL_EVAL_TRASH_TEST_PORT)')
ROOT = Path(__file__).resolve().parents[1]

_SCENARIO = r'''
import json, time
from datetime import datetime, timedelta
time.tzset = getattr(time, 'tzset', lambda: None)
import database
from call_evaluation import trash

db = database.db
out = {}
MONTH = '2026-11'

with db._get_cursor() as cur:
    cur.execute("SELECT id FROM departments WHERE code = 'szov'")
    dept = cur.fetchone()[0]
    cur.execute("""INSERT INTO users (name, role, department_id, login, is_active)
                   VALUES ('СВ Корзина', 'sv', %s, 'trash_sv', TRUE) RETURNING id""", (dept,))
    sv = cur.fetchone()[0]
    cur.execute("""INSERT INTO users (name, role, department_id, login, is_active)
                   VALUES ('Глава Корзина', 'sv', %s, 'trash_head', TRUE) RETURNING id""", (dept,))
    head = cur.fetchone()[0]
    cur.execute("""INSERT INTO users (name, role, department_id, login, is_active, supervisor_id)
                   VALUES ('Оператор Корзина', 'operator', %s, 'trash_op', TRUE, %s) RETURNING id""",
                (dept, sv))
    op = cur.fetchone()[0]
    cur.execute("""INSERT INTO imported_calls (external_id, operator_name, operator_id, month, datetime_raw,
                                               phone_number, phone_normalized, status)
                   VALUES ('trash-ext-1', 'Оператор Корзина', %s, %s, '2026-11-21 09:00:00+00',
                           '77000000303', '77000000303', 'not_evaluated') RETURNING id""", (op, MONTH))
    imported = cur.fetchone()[0]


def evaluate(phone, appeal, score, comment, **extra):
    return db.add_call_evaluation(
        evaluator_id=sv, operator_id=op, phone_number=phone, score=score, comment=comment,
        month=MONTH, appeal_date=appeal, scores=['Correct'], criterion_comments=[''], **extra)


def average():
    data = db.get_average_scores_for_period('2026-01-01', '2099-12-31', [op])
    item = (data.get('operators') or {}).get(op) or (data.get('operators') or {}).get(str(op)) or {}
    return {'count': item.get('count'), 'avg': round(item.get('avg_score') or 0, 2)}


def journal():
    rows = db.get_call_evaluations(op, MONTH, include_not_evaluated=False)
    return sorted((r['phone_number'], int(r['id']), float(r['score'])) for r in rows)


def call_ids():
    with db._get_cursor() as cur:
        cur.execute("SELECT id FROM calls WHERE operator_id = %s ORDER BY id", (op,))
        return [r[0] for r in cur.fetchall()]


a = evaluate('77000000101', '2026-11-19T10:00:00', 60.0, 'первая')
b = evaluate('77000000101', '2026-11-19T10:00:00', 80.0, 'переоценка', is_correction=True, previous_version_id=a)
e = evaluate('77000000202', '2026-11-20T11:00:00', 100.0, '')
with db._get_cursor() as cur:
    cur.execute("""INSERT INTO call_feedbacks (call_id, operator_id, supervisor_id, feedback_comment,
                                               delivery_comment, feedback_date, start_time, end_time)
                   VALUES (%s, %s, %s, 'разобрали', 'лично', '2026-11-22', '10:00', '10:15') RETURNING id""",
                (b, op, sv))
    feedback = cur.fetchone()[0]
    cur.execute("""INSERT INTO operator_checkpoints (operator_id, supervisor_id, feedback_id, call_id, kind,
                                                     reason, due_date, focus)
                   VALUES (%s, %s, %s, %s, 'quality', 'просел', '2026-12-05', 'уточнять вопрос') RETURNING id""",
                (op, sv, feedback, b))
    checkpoint = cur.fetchone()[0]
    # Строка ИИ (SZOV-7): своим INSERT, как call_qa.ai_journal, и человек поверх неё.
    cur.execute("""INSERT INTO calls (evaluator_id, operator_id, month, phone_number, appeal_date, score,
                                      comment, is_draft, created_at, scores, criterion_comments,
                                      imported_call_id, ai_subject_kind, ai_subject_id)
                   VALUES (%s, %s, %s, '77000000303', '2026-11-21T14:00:00', 50, NULL, FALSE,
                           '2026-11-22 03:00:00', '["Error"]', '["ИИ"]', %s, 'imported_call', %s)
                   RETURNING id""", (sv, op, MONTH, imported, imported))
    ai_row = cur.fetchone()[0]
human_over_ai = evaluate('77000000303', '2026-11-21T14:00:00', 90.0, '', is_correction=True,
                         previous_version_id=ai_row)
out['ids'] = {'a': a, 'b': b, 'e': e, 'ai': ai_row, 'human_over_ai': human_over_ai,
              'feedback': feedback, 'checkpoint': checkpoint, 'imported': imported, 'head': head}
out['before'] = {'average': average(), 'journal': journal(), 'calls': call_ids()}

# 1. Руководитель удаляет оценку (её последнюю версию B — уходят обе версии, ОС и «Контроль»).
with db._get_cursor() as cur:
    moved = trash.move_to_trash(cur, b, deleted_by=head)
out['moved'] = {'call_ids': moved['call_ids']}
with db._get_cursor() as cur:
    cur.execute("SELECT count(*) FROM call_feedbacks WHERE id = %s", (feedback,))
    fb_left = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM operator_checkpoints WHERE id = %s", (checkpoint,))
    cp_left = cur.fetchone()[0]
    listed = trash.list_trash(cur)
out['after_delete'] = {'average': average(), 'journal': journal(), 'calls': call_ids(),
                       'feedback_left': fb_left, 'checkpoint_left': cp_left,
                       'listed': [{k: item.get(k) for k in ('score', 'versions', 'evaluator_name',
                                                           'deleted_by_name', 'operator_name',
                                                           'phone_number', 'is_ai')}
                                  for item in listed]}

# 2. Возврат — как было, с теми же id.
with db._get_cursor() as cur:
    restored = trash.restore(cur, moved['trash_id'])
with db._get_cursor() as cur:
    cur.execute("SELECT previous_version_id FROM calls WHERE id = %s", (b,))
    prev_of_b = cur.fetchone()[0]
    cur.execute("SELECT call_id FROM call_feedbacks WHERE id = %s", (feedback,))
    fb_back = cur.fetchone()
    cur.execute("SELECT feedback_id FROM operator_checkpoints WHERE id = %s", (checkpoint,))
    cp_back = cur.fetchone()
    cur.execute("SELECT count(*) FROM call_evaluation_trash")
    trash_rows = cur.fetchone()[0]
out['after_restore'] = {'restored': restored['call_ids'], 'average': average(), 'journal': journal(),
                        'calls': call_ids(), 'prev_of_b': prev_of_b,
                        'feedback_call': fb_back[0] if fb_back else None,
                        'checkpoint_feedback': cp_back[0] if cp_back else None, 'trash_rows': trash_rows}

# 3. Оценка поверх строки ИИ: уходит вместе со строкой ИИ, и синхронизация ИИ её не вернёт.
with db._get_cursor() as cur:
    moved_ai = trash.move_to_trash(cur, human_over_ai, deleted_by=head)
    marks = trash.removed_marks(cur)
plan_row = {'operator_id': op, 'month': MONTH, 'phone_number': '77000000303',
            'appeal_date': '2026-11-21T14:00:00', 'imported_call_id': imported, 'c2d_snapshot_id': None}
other_row = {'operator_id': op, 'month': MONTH, 'phone_number': '77000000999',
             'appeal_date': '2026-11-21T14:00:00', 'imported_call_id': imported + 1000, 'c2d_snapshot_id': None}
out['ai'] = {'moved': moved_ai['call_ids'], 'journal': journal(),
             'plan_by_subject': trash.is_removed(marks, {}, ('imported_call', imported)),
             'plan_by_link': trash.is_removed(marks, dict(plan_row, phone_number='другой')),
             'plan_by_key': trash.is_removed(marks, dict(plan_row, imported_call_id=None)),
             'other_call': trash.is_removed(marks, other_row)}

# 4. Через 15 дней — насовсем: копии стёрты, вернуть нельзя, метка для ИИ осталась.
later = datetime.utcnow() + timedelta(days=16)
with db._get_cursor() as cur:
    purged = trash.purge_expired(cur, now=later)
    listed_later = trash.list_trash(cur, now=later)
    cur.execute("SELECT rows IS NULL, feedbacks IS NULL, purged_at IS NOT NULL FROM call_evaluation_trash WHERE id = %s",
                (moved_ai['trash_id'],))
    wiped = cur.fetchone()
try:
    with db._get_cursor() as cur:
        trash.restore(cur, moved_ai['trash_id'])
    restore_after_purge = 'restored'
except trash.TrashError as exc:
    restore_after_purge = exc.http_status
with db._get_cursor() as cur:
    marks_later = trash.removed_marks(cur)
    purged_again = trash.purge_expired(cur, now=later)
out['purge'] = {'purged': purged, 'listed': len(listed_later), 'wiped': list(wiped),
                'restore': restore_after_purge, 'still_marked': trash.is_removed(marks_later, plan_row),
                'purged_again': purged_again}

# 5. Звонок оценили заново, пока старая оценка лежала в удалённых, — вернуть её нельзя.
with db._get_cursor() as cur:
    moved_e = trash.move_to_trash(cur, e, deleted_by=head)
again = evaluate('77000000202', '2026-11-20T11:00:00', 70.0, 'заново')
try:
    with db._get_cursor() as cur:
        trash.restore(cur, moved_e['trash_id'])
    out['conflict'] = 'restored'
except trash.TrashError as exc:
    out['conflict'] = [exc.http_status, str(exc)]
try:
    with db._get_cursor() as cur:
        trash.restore(cur, 987654)
    out['missing'] = 'restored'
except trash.TrashError as exc:
    out['missing'] = exc.http_status
with db._get_cursor() as cur:
    out['missing_move'] = trash.move_to_trash(cur, 987654, deleted_by=head)
print('RESULT_JSON:' + json.dumps(out, default=str, ensure_ascii=False), flush=True)
'''


def _connect(dbname='postgres'):
    return psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('PGUSER', 'postgres'),
                            password=os.environ.get('PGPASSWORD', ''), dbname=dbname, connect_timeout=5)


@pytest.fixture(scope='module')
def result():
    name = 'otp_eval_trash_' + uuid.uuid4().hex[:10]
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


def test_deleted_evaluation_leaves_quality_and_journal_at_once(result):
    ids, before, after = result['ids'], result['before'], result['after_delete']
    assert before['average'] == {'count': 3, 'avg': 90.0}          # 80 (последняя A/B), 100, 90 (над ИИ)
    assert sorted(result['moved']['call_ids']) == sorted([ids['a'], ids['b']])
    assert after['average'] == {'count': 2, 'avg': 95.0}
    assert '77000000101' not in [phone for phone, _, _ in after['journal']]
    assert ids['a'] not in after['calls'] and ids['b'] not in after['calls']
    assert after['feedback_left'] == 0 and after['checkpoint_left'] == 0   # ушли каскадом, копии — в удалённых


def test_recently_deleted_lists_the_latest_version(result):
    listed = result['after_delete']['listed']
    assert listed == [{'score': 80, 'versions': 2, 'evaluator_name': 'СВ Корзина',
                       'deleted_by_name': 'Глава Корзина', 'operator_name': 'Оператор Корзина',
                       'phone_number': '77000000101', 'is_ai': False}]


def test_restore_puts_everything_back_with_the_same_ids(result):
    ids, before, restored = result['ids'], result['before'], result['after_restore']
    assert sorted(restored['restored']) == sorted([ids['a'], ids['b']])
    assert restored['average'] == before['average']
    assert restored['journal'] == before['journal']
    assert restored['calls'] == before['calls']
    assert restored['prev_of_b'] == ids['a']
    assert restored['feedback_call'] == ids['b']
    assert restored['checkpoint_feedback'] == ids['feedback']
    assert restored['trash_rows'] == 0


def test_ai_row_goes_with_the_human_evaluation_and_is_not_synced_back(result):
    ids, ai = result['ids'], result['ai']
    assert sorted(ai['moved']) == sorted([ids['ai'], ids['human_over_ai']])
    assert '77000000303' not in [phone for phone, _, _ in ai['journal']]
    assert ai['plan_by_subject'] is True
    assert ai['plan_by_link'] is True
    assert ai['plan_by_key'] is True
    assert ai['other_call'] is False


def test_after_fifteen_days_it_is_gone_for_good(result):
    purge = result['purge']
    assert purge['purged'] == 1
    assert purge['listed'] == 0
    assert purge['wiped'] == [True, True, True]
    assert purge['restore'] == 410
    assert purge['still_marked'] is True          # синхронизация ИИ не вернёт оценку и после
    assert purge['purged_again'] == 0


def test_restore_refuses_when_the_call_was_evaluated_again(result):
    status, message = result['conflict']
    assert status == 409 and 'оценили заново' in message
    assert result['missing'] == 404
    assert result['missing_move'] is None
