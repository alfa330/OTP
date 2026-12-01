# -*- coding: utf-8 -*-
"""Журнал оценок: переоценка «без изменений» и повтор сохранения — на настоящем Postgres и database.py.

01.12.2026 супервайзеры получали «Ошибка: Internal server error» по 7–12 раз подряд: при переоценке
окно заполнено прежними баллами и комментарием, и СВ, оставивший итог как был, писал новую версию с
тем же ключом журнала (проверяющий, оператор, месяц, номер, дата обращения, балл, комментарий,
черновик), что и прошлая. Уникальное ограничение отвергало вставку, ручка отвечала 500, а одобренный
запрос на переоценку закрыть было нечем (второй круг спора — то же самое на собственной переоценке).

Здесь — настоящая схема (импорт database.py разворачивает пустую базу), затем состояние прода до
правки (старое ограничение без previous_version_id, без частичного индекса), повторный старт
(миграция) и шаги журнала настоящим db.add_call_evaluation. В конце — DO-блок старого образа: при
откате он обязан пройти, хотя переоценки «без изменений» его старое ограничение уже нарушают.

Opt-in: CALL_EVAL_REPEAT_TEST_PORT — порт локального кластера (initdb -A trust, builtin C.UTF-8),
пароль — PGPASSWORD. Тест заводит свою базу (~1–2 мин на разворот схемы) и удаляет её в конце.

    CALL_EVAL_REPEAT_TEST_PORT=55867 python -m pytest tests/test_call_evaluation_repeat_postgres.py
"""
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

psycopg2 = pytest.importorskip('psycopg2')

PORT = os.environ.get('CALL_EVAL_REPEAT_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (CALL_EVAL_REPEAT_TEST_PORT)')
ROOT = Path(__file__).resolve().parents[1]

# Как ключ стоял до правки: на проде — именованное ограничение без previous_version_id (сверено
# 01.12.2026), на базах, развёрнутых с нуля (dev, стенды), — ещё и безымянное с тем же ключом
# из UNIQUE в CREATE TABLE calls.
_OLD_STATE = """
    ALTER TABLE calls DROP CONSTRAINT calls_unique_eval_with_appeal_date;
    DROP INDEX IF EXISTS calls_unique_eval_original;
    ALTER TABLE calls ADD CONSTRAINT calls_unique_eval_with_appeal_date
        UNIQUE (evaluator_id, operator_id, month, phone_number, appeal_date, score, comment, is_draft);
    ALTER TABLE calls ADD UNIQUE (evaluator_id, operator_id, month, phone_number, appeal_date, score, comment, is_draft);
"""

_START = r'''
import json, time
time.tzset = getattr(time, 'tzset', lambda: None)
import database
with database.db._get_cursor() as cur:
    cur.execute("""SELECT oid::bigint, pg_get_constraintdef(oid), obj_description(oid, 'pg_constraint')
                     FROM pg_constraint WHERE conrelid = 'calls'::regclass
                      AND conname = 'calls_unique_eval_with_appeal_date'""")
    con = cur.fetchone()
    cur.execute("SELECT indexdef FROM pg_indexes WHERE indexname = 'calls_unique_eval_original'")
    idx = cur.fetchone()
    cur.execute("""SELECT conname FROM pg_constraint
                    WHERE conrelid = 'calls'::regclass AND contype = 'u' ORDER BY 1""")
    unique = [row[0] for row in cur.fetchall()]
print('RESULT_JSON:' + json.dumps({'oid': con[0] if con else None, 'constraint': con[1] if con else None,
                                   'fingerprint': con[2] if con else None,
                                   'index': idx[0] if idx else None, 'unique': unique}), flush=True)
'''

_SCENARIO = r'''
import json, time
time.tzset = getattr(time, 'tzset', lambda: None)
import database

db = database.db
Conflict = getattr(database, 'CallEvaluationConflict', None)
out = {}

with db._get_cursor() as cur:
    cur.execute("SELECT id FROM departments WHERE code = 'szov'")
    dept = cur.fetchone()[0]
    cur.execute("""INSERT INTO users (name, role, department_id, login, is_active)
                   VALUES ('СВ Повтор', 'sv', %s, 'repeat_eval_sv', TRUE) RETURNING id""", (dept,))
    sv = cur.fetchone()[0]
    cur.execute("""INSERT INTO users (name, role, department_id, login, is_active)
                   VALUES ('Админ Повтор', 'admin', %s, 'repeat_eval_admin', TRUE) RETURNING id""", (dept,))
    admin = cur.fetchone()[0]
    cur.execute("""INSERT INTO users (name, role, department_id, login, is_active, supervisor_id)
                   VALUES ('Оператор Повтор', 'operator', %s, 'repeat_eval_op', TRUE, %s) RETURNING id""",
                (dept, sv))
    op = cur.fetchone()[0]


def save(**kw):
    """Шаг журнала: id и создана ли строка — или конфликт/ошибка текстом."""
    args = dict(evaluator_id=sv, operator_id=op, phone_number='77000000001', score=70.0, comment='',
                month='2026-11', appeal_date='2026-11-19T10:00:26', scores=['Correct', 'Incorrect'],
                criterion_comments=['', 'не уточнил вопрос'])
    args.update(kw)
    report = {}
    try:
        try:
            call_id = db.add_call_evaluation(report=report, **args)
        except TypeError:  # код до правки: без report
            call_id = db.add_call_evaluation(**args)
        return {'id': call_id, 'created': report.get('created', True)}
    except Exception as exc:  # noqa: BLE001
        kind = 'conflict' if Conflict is not None and isinstance(exc, Conflict) else 'error'
        return {kind: '%s: %s' % (type(exc).__name__, str(exc).splitlines()[0][:160])}


original = save()
out['original'] = original
out['original_again'] = save()
first = save(is_correction=True, previous_version_id=original.get('id'))
out['correction_same'] = first
out['correction_again'] = save(is_correction=True, previous_version_id=original.get('id'))
second = save(is_correction=True, previous_version_id=first.get('id'))
out['second_round_same'] = second
out['by_admin_same'] = save(evaluator_id=admin, is_correction=True, previous_version_id=second.get('id'))
out['original_after_corrections'] = save()
out['other_call'] = save(phone_number='77000000002')
out['other_call_again'] = save(phone_number='77000000002', comment='')
out['empty_comment_is_null'] = save(phone_number='77000000003', comment=None)
out['empty_comment_is_null_again'] = save(phone_number='77000000003', comment=None)

evaluations = db.get_call_evaluations(op, '2026-11', include_not_evaluated=False)
out['journal'] = sorted((e['phone_number'], int(e['id']), e['is_correction']) for e in evaluations)
with db._get_cursor() as cur:
    cur.execute("SELECT count(*) FROM calls WHERE operator_id = %s", (op,))
    out['rows'] = cur.fetchone()[0]
    cur.execute("SELECT id, previous_version_id, evaluator_id FROM calls WHERE operator_id = %s ORDER BY id", (op,))
    out['chain'] = cur.fetchall()

# Откат на образ до правки: его DO-блок ключа журнала (дословно) на базе, где переоценки
# «без изменений» уже лежат. Он ищет старое ограничение по имени — и не должен ни падать,
# ни возвращать старое ограничение.
OLD_BLOCK = """
    DO $$
    DECLARE
        old_con text;
    BEGIN
        SELECT con.conname INTO old_con
        FROM pg_constraint con
        WHERE con.conrelid = 'calls'::regclass
          AND con.contype = 'u'
          AND (
              SELECT array_agg(a.attname ORDER BY a.attname)
              FROM unnest(con.conkey) AS k
              JOIN pg_attribute a
                ON a.attrelid = con.conrelid AND a.attnum = k
          ) = ARRAY['comment','evaluator_id','is_draft','month','operator_id','phone_number','score']::name[];

        IF old_con IS NOT NULL THEN
            EXECUTE format('ALTER TABLE calls DROP CONSTRAINT %I', old_con);
        END IF;

        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint
            WHERE conrelid = 'calls'::regclass
              AND conname = 'calls_unique_eval_with_appeal_date'
        ) THEN
            ALTER TABLE calls
            ADD CONSTRAINT calls_unique_eval_with_appeal_date
            UNIQUE (evaluator_id, operator_id, month, phone_number, appeal_date, score, comment, is_draft);
        END IF;
    END $$;
"""
try:
    with db._get_cursor() as cur:
        cur.execute(OLD_BLOCK)
        cur.execute("""SELECT pg_get_constraintdef(oid) FROM pg_constraint
                        WHERE conrelid = 'calls'::regclass AND conname = 'calls_unique_eval_with_appeal_date'""")
        out['old_image_block'] = cur.fetchone()[0]
except Exception as exc:  # noqa: BLE001
    out['old_image_block'] = 'error: %s' % type(exc).__name__
out['ids'] = {'sv': sv, 'admin': admin, 'op': op}
print('RESULT_JSON:' + json.dumps(out, default=str, ensure_ascii=False), flush=True)
'''


def _connect(dbname='postgres'):
    return psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('PGUSER', 'postgres'),
                            password=os.environ.get('PGPASSWORD', ''), dbname=dbname, connect_timeout=5)


def _run(script, env):
    run = subprocess.run([sys.executable, '-X', 'utf8', '-c', script], cwd=ROOT, env=env,
                         capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=900)
    line = next((item for item in run.stdout.splitlines() if item.startswith('RESULT_JSON:')), None)
    assert run.returncode == 0 and line, (run.stdout[-2000:], run.stderr[-4000:])
    return json.loads(line[len('RESULT_JSON:'):]), run.stderr


@pytest.fixture(scope='module')
def result():
    name = 'otp_eval_repeat_' + uuid.uuid4().hex[:10]
    admin = _connect()
    admin.autocommit = True
    admin.cursor().execute('CREATE DATABASE ' + name)
    try:
        env = dict(os.environ, POSTGRES_HOST='127.0.0.1', POSTGRES_PORT=str(PORT), POSTGRES_DB=name,
                   POSTGRES_USER=os.environ.get('PGUSER', 'postgres'),
                   POSTGRES_PASSWORD=os.environ.get('PGPASSWORD', ''),
                   POSTGRES_POOL_MIN_CONN='1', POSTGRES_POOL_MAX_CONN='4',
                   RAG_TRACE_REQUIRED='false', PYTHONUTF8='1')
        env.pop('OTP_SCHEMA_GUARD', None)
        fresh, _ = _run(_START, env)                   # пустая база → схема целиком
        conn = _connect(name)
        with conn.cursor() as cur:                     # как стояло на проде до правки
            cur.execute(_OLD_STATE)
        conn.commit()
        conn.close()
        migrated, _ = _run(_START, env)                # старт пода с правкой на старой схеме
        again, stderr = _run(_START, env)              # следующий старт — ничего не пересобирает
        scenario, _ = _run(_SCENARIO, env)
        return {'fresh': fresh, 'migrated': migrated, 'again': again, 'again_stderr': stderr,
                'scenario': scenario}
    finally:
        with admin.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (name,))
            cur.execute('DROP DATABASE IF EXISTS ' + name)
        admin.close()


NEW_KEY = ('UNIQUE (evaluator_id, operator_id, month, phone_number, appeal_date, score, comment, '
           'is_draft, previous_version_id)')


def test_fresh_schema_has_versioned_key(result):
    fresh = result['fresh']
    assert fresh['unique'] == ['calls_unique_eval_with_appeal_date']
    assert fresh['constraint'] == NEW_KEY
    assert fresh['fingerprint'] and fresh['fingerprint'].startswith('otp-ddl:')
    assert 'WHERE (previous_version_id IS NULL)' in fresh['index']
    assert '(evaluator_id, operator_id, month, phone_number, appeal_date, score, comment, is_draft)' in fresh['index']


def test_old_prod_key_is_migrated_once(result):
    migrated, again = result['migrated'], result['again']
    assert migrated['unique'] == ['calls_unique_eval_with_appeal_date']   # безымянный дубль снят
    assert migrated['constraint'] == NEW_KEY
    assert migrated['index'] and 'previous_version_id IS NULL' in migrated['index']
    # Третий старт ограничение не трогает: тот же oid (пересборка дала бы новый) и отпечаток.
    assert again['oid'] == migrated['oid']
    assert again['fingerprint'] == migrated['fingerprint']
    assert re.search(r'Схема: \d+ DDL сверены с каталогом без блокировки таблиц', result['again_stderr'])


def test_repeat_of_the_same_save_returns_the_saved_row(result):
    s = result['scenario']
    assert s['original'].get('created') is True
    assert s['original_again'] == {'id': s['original']['id'], 'created': False}
    assert s['other_call_again'] == {'id': s['other_call']['id'], 'created': False}


def test_reevaluation_without_changes_is_a_new_version(result):
    """Тот же СВ, тот же балл, пустой комментарий — раньше UniqueViolation и 500."""
    s = result['scenario']
    first = s['correction_same']
    assert first.get('created') is True and first['id'] != s['original']['id']
    assert s['correction_again'] == {'id': first['id'], 'created': False}
    second = s['second_round_same']                # второй круг спора: переоценка своей переоценки
    assert second.get('created') is True and second['id'] not in (first['id'], s['original']['id'])
    assert s['by_admin_same'].get('created') is True


def test_old_version_saved_again_is_a_clear_conflict(result):
    """Исходная оценка «ещё раз», когда звонок уже переоценили: не молчаливый успех, а понятный отказ."""
    conflict = result['scenario']['original_after_corrections'].get('conflict', '')
    assert conflict.startswith('CallEvaluationConflict:')
    assert 'переоценивали' in conflict


def test_journal_shows_the_last_version(result):
    s = result['scenario']
    by_phone = {phone: (call_id, corr) for phone, call_id, corr in s['journal']}
    assert by_phone['77000000001'] == (s['by_admin_same']['id'], True)
    assert by_phone['77000000002'] == (s['other_call']['id'], False)


def test_null_comment_rows_stay_as_before(result):
    """comment NULL в ключе не сталкивается (так пишутся строки ИИ) — поведение прежнее."""
    s = result['scenario']
    assert s['empty_comment_is_null'].get('created') is True
    assert s['empty_comment_is_null_again'].get('created') is True
    assert s['empty_comment_is_null_again']['id'] != s['empty_comment_is_null']['id']


def test_old_image_startup_block_still_passes(result):
    assert result['scenario']['old_image_block'] == NEW_KEY
