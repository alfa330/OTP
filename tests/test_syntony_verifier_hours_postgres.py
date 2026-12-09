# -*- coding: utf-8 -*-
"""Часы верификаторов ОП по статусам Syntony на настоящем Postgres и настоящем database.py.

Владелец 09.12.2026: «сделать чтобы у верификаторов подтягивались часы из синтони по их статусам в
учете часов и графике работы»; с 08.12 («давай с вчерашнего дня»), в часы — только «Онлайн».

Каждый шаг — настоящий метод: смена (save_shift), нажатия кнопки смены «Архивных чатов» (события
wzws-, append_operator_status_event — с пересборкой и пересчётом), интервалы сторожа статусов,
перенос (verifier_hours.refresh → save_operator_status_import → _recalculate_auto_daily_hours_tx),
лента «Графиков работы» (get_operators_with_shifts), чьи сутки не трогает выгрузка Oktell
(owned_days). Сутки — вчерашние от сегодняшнего дня: пересборка по событиям не ходит старше
STATUS_EVENTS_RETENTION_DAYS, и тест не должен стареть.

Opt-in: VERIFIER_HOURS_TEST_PORT — порт локального кластера, пароль — PGPASSWORD (контейнер
otp-verify: 55433 / verify). Тест заводит свою базу, разворачивает схему импортом database.py
(~1 мин) и удаляет базу в конце.

    VERIFIER_HOURS_TEST_PORT=55433 PGPASSWORD=verify python -m pytest tests/test_syntony_verifier_hours_postgres.py
"""
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

psycopg2 = pytest.importorskip('psycopg2')

PORT = os.environ.get('VERIFIER_HOURS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (VERIFIER_HOURS_TEST_PORT)')
ROOT = Path(__file__).resolve().parents[1]

_SCENARIO = r'''
import json, time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
time.tzset = getattr(time, 'tzset', lambda: None)
import database
from op_wallboard.routes import load_chat_verifier_days
from syntony_chats import statuses, store, verifier_hours

db = database.db
ALMATY = ZoneInfo('Asia/Almaty')
DAY = datetime.now(ALMATY).date() - timedelta(days=1)
BEFORE = DAY - timedelta(days=1)
AFTER = DAY + timedelta(days=1)
out = {'day': DAY.isoformat()}


def at(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute)


def aware(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ALMATY)


def iso_z(moment):
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


def hours(op, day):
    with db._get_cursor() as cur:
        cur.execute("""SELECT work_time, break_time, late_minutes, early_leave_minutes, overtime_minutes,
                              talk_time, training_time
                         FROM daily_hours WHERE operator_id = %s AND day = %s""", (op, day))
        row = cur.fetchone()
    if row is None:
        return None
    return {'work': round(float(row[0] or 0), 4), 'break': round(float(row[1] or 0), 4),
            'late': int(row[2] or 0), 'early': int(row[3] or 0), 'overtime': int(row[4] or 0),
            'talk': round(float(row[5] or 0), 4), 'training': round(float(row[6] or 0), 4)}


def segments(op, day):
    with db._get_cursor() as cur:
        cur.execute("""SELECT start_at, end_at, status_key, COALESCE(is_authoritative, FALSE)
                         FROM operator_status_segments
                        WHERE operator_id = %s AND status_date = %s ORDER BY start_at, id""", (op, day))
        return [[s.strftime('%H:%M'), (e.strftime('%H:%M') if e.date() == day else '24:00'), k, a]
                for s, e, k, a in cur.fetchall()]


def button_events(op, day):
    with db._get_cursor() as cur:
        cur.execute("""SELECT count(*) FROM operator_status_events
                        WHERE operator_id = %s AND event_date = %s AND client_event_id LIKE 'wzws-%%'""",
                    (op, day))
        return cur.fetchone()[0]


def press(op, moment, key, tag):
    """Нажатие кнопки смены «Архивных чатов» — как wazzup/shift.py: живое событие wzws-."""
    db.append_operator_status_event(op, moment, key, client_event_id='wzws-%s-%s' % (op, tag))


def syntony(number, partner, name, key, start, end=None):
    row = statuses.interval_row({
        'id': 'st-%d' % number, 'operator': {'id': 'syn-%d' % number, 'fullName': name,
                                             'partnerUserIds': [str(partner)] if partner else []},
        'park': {'id': 'park-1', 'name': 'Центр регистрации'},
        'status': {'key': key, 'label': statuses.STATUS_LABELS.get(key, key)},
        'startedAt': iso_z(start), 'endedAt': iso_z(end) if end else None}, datetime.now(timezone.utc))
    with db._get_cursor() as cur:
        statuses.upsert(cur, row)


with db._get_cursor() as cur:
    cur.execute("""INSERT INTO departments (code, slug, name) VALUES ('op', 'op', 'Отдел продаж')
                   ON CONFLICT (code) DO NOTHING""")
    cur.execute("SELECT id FROM departments WHERE code = 'op'")
    dept = cur.fetchone()[0]
    cur.execute("""INSERT INTO users (name, role, department_id, login, is_active)
                   VALUES ('СВ Верификаторов', 'sv', %s, 'verifier_hours_sv', TRUE) RETURNING id""", (dept,))
    sv = cur.fetchone()[0]
    ids = {}
    for code, name in (('a', 'Тестова Айгерим Болатқызы'), ('b', 'Проверкин Ержан Серикұлы'),
                       ('c', 'Основа Тестовый')):
        cur.execute("""INSERT INTO users (name, role, department_id, login, is_active, supervisor_id)
                       VALUES (%s, 'operator', %s, %s, TRUE, %s) RETURNING id""",
                    (name, dept, 'verifier_hours_' + code, sv))
        ids[code] = cur.fetchone()[0]
    cur.execute("""INSERT INTO groups (name, department_id, calculation_model_code)
                   VALUES ('Группа Верификаторы', %s, 'op_verificator') RETURNING id""", (dept,))
    verifiers_group = cur.fetchone()[0]
    cur.execute("""INSERT INTO groups (name, department_id, calculation_model_code)
                   VALUES ('Группа Основа', %s, 'op_osnova') RETURNING id""", (dept,))
    osnova_group = cur.fetchone()[0]
    for code, group in (('a', verifiers_group), ('b', verifiers_group), ('c', osnova_group)):
        cur.execute("""INSERT INTO group_operator_memberships (group_id, operator_id, start_date)
                       VALUES (%s, %s, %s)""", (group, ids[code], BEFORE - timedelta(days=7)))
A, B, C = ids['a'], ids['b'], ids['c']

# Смены 09:00–18:00 накануне и в сутки перехода у всех троих.
for op in (A, B, C):
    for day in (BEFORE, DAY):
        db.save_shift(op, day.isoformat(), '09:00', '18:00', actor_id=sv)

# Кнопка смены: A — накануне 09:00–18:00, в сутки перехода 09:00–20:00; B — 09:00–17:00; C — 09:00–18:00.
press(A, at(BEFORE, 9), 'готов', 'b1'); press(A, at(BEFORE, 18), 'выключен', 'b2')
press(A, at(DAY, 9), 'готов', 'd1'); press(A, at(DAY, 20), 'выключен', 'd2')
press(B, at(DAY, 9), 'готов', 'd1'); press(B, at(DAY, 17), 'выключен', 'd2')
press(C, at(DAY, 9), 'готов', 'd1'); press(C, at(DAY, 18), 'выключен', 'd2')
out['before'] = {'a': hours(A, DAY), 'b': hours(B, DAY), 'c': hours(C, DAY), 'a_prev': hours(A, BEFORE)}

# Статусы Syntony (сторож): A — накануне весь день «Онлайн» (до дня перехода — не трогается), в
# сутки перехода с 09:10, перерыв, «Занят» и «Онлайн» после смены; C (не верификатор) — тоже есть.
syntony(1, A, 'Айгерим Тестова', 'available', aware(BEFORE, 8), aware(BEFORE, 19))
syntony(2, A, 'Айгерим Тестова', 'available', aware(DAY, 9, 10), aware(DAY, 12))
syntony(3, A, 'Айгерим Тестова', 'break', aware(DAY, 12), aware(DAY, 12, 30))
syntony(4, A, 'Айгерим Тестова', 'available', aware(DAY, 12, 30), aware(DAY, 17))
syntony(5, A, 'Айгерим Тестова', 'busy', aware(DAY, 17), aware(DAY, 17, 30))
syntony(6, A, 'Айгерим Тестова', 'available', aware(DAY, 18), aware(DAY, 18, 20))
syntony(7, C, 'Основа Тестовый', 'available', aware(DAY, 9), aware(DAY, 18))
with db._get_cursor() as cur:
    store.set_mark(cur, statuses.MARK_STATUSES_FROM, aware(BEFORE - timedelta(days=5), 10))
    store.set_mark(cur, statuses.MARK_STATUSES, aware(AFTER, 0, 20))


def matcher(names):
    return lambda author: None


ARGS = {'roster_by_day': load_chat_verifier_days, 'name_matcher': matcher, 'first_day': DAY}
NOW = aware(AFTER, 0, 45)

out['owned_before_run'] = {k.isoformat(): sorted(v) for k, v in verifier_hours.owned_days(
    db, [BEFORE, DAY, AFTER], **ARGS).items()}
out['run1'] = verifier_hours.refresh(db, now=NOW, **ARGS)
out['after'] = {'a': hours(A, DAY), 'b': hours(B, DAY), 'c': hours(C, DAY), 'a_prev': hours(A, BEFORE)}
out['segments_a'] = segments(A, DAY)
out['segments_b'] = segments(B, DAY)
out['segments_c'] = segments(C, DAY)
out['segments_a_prev'] = segments(A, BEFORE)
out['button_events_a'] = button_events(A, DAY)

# Поздние нажатия кнопки — в те же сутки после последнего статуса и на следующий день: пересборка
# по событиям сутки Syntony не дорисовывает.
press(A, at(DAY, 21), 'готов', 'late')
press(A, at(AFTER, 9), 'готов', 'next')
out['after_presses'] = {'hours': hours(A, DAY), 'segments': segments(A, DAY)}
out['run2'] = verifier_hours.refresh(db, now=NOW, **ARGS)

# Лента «Графиков работы».
rows = db.get_operators_with_shifts(DAY.isoformat(), DAY.isoformat(), include_imported_statuses=True,
                                    include_all_staff=True)
person = next(item for item in rows if int(item['id']) == A)
out['timeline_a'] = [[item['stateKey'], item['stateName'], item['isWork'], item['isBreak']]
                     for item in (person.get('importedStatusTimelineDays') or {}).get(DAY.isoformat()) or []]

# Syntony больше не отдаёт за сутки статусов A — сутки возвращаются к кнопке смены.
with db._get_cursor() as cur:
    cur.execute("DELETE FROM syntony_operator_statuses WHERE id IN ('st-2', 'st-3', 'st-4', 'st-5', 'st-6')")
out['run3'] = verifier_hours.refresh(db, now=NOW, **ARGS)
out['restored'] = {'hours': hours(A, DAY), 'segments': segments(A, DAY)}
out['ids'] = {'a': A, 'b': B, 'c': C}
print('RESULT_JSON:' + json.dumps(out, default=str, ensure_ascii=False), flush=True)
'''


def _connect(dbname='postgres'):
    return psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('PGUSER', 'postgres'),
                            password=os.environ.get('PGPASSWORD', ''), dbname=dbname, connect_timeout=5)


@pytest.fixture(scope='module')
def result():
    name = 'otp_verifier_hours_' + uuid.uuid4().hex[:10]
    admin = _connect()
    admin.autocommit = True
    admin.cursor().execute('CREATE DATABASE ' + name)
    try:
        env = dict(os.environ, POSTGRES_HOST='127.0.0.1', POSTGRES_PORT=str(PORT), POSTGRES_DB=name,
                   POSTGRES_USER=os.environ.get('PGUSER', 'postgres'),
                   POSTGRES_PASSWORD=os.environ.get('PGPASSWORD', ''),
                   POSTGRES_POOL_MIN_CONN='1', POSTGRES_POOL_MAX_CONN='4',
                   RAG_TRACE_REQUIRED='false', PYTHONUTF8='1', TZ='Asia/Almaty')
        env.pop('OP_VERIFIER_HOURS_SYNTONY_FROM', None)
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


def test_before_the_transfer_hours_come_from_the_shift_button(result):
    assert result['before']['a']['work'] == pytest.approx(9.0)
    assert result['before']['b']['work'] == pytest.approx(8.0)
    assert result['before']['a_prev']['work'] == pytest.approx(9.0)


def test_verifier_day_with_syntony_statuses_is_counted_by_online_only(result):
    a = result['after']['a']
    # «Онлайн» внутри смены 09:10–12:00 и 12:30–17:00 = 7 ч 20 мин; «Занят» 17:00–17:30 — не работа.
    assert a['work'] == pytest.approx(7 + 20 / 60, abs=1e-3)
    assert a['break'] == pytest.approx(0.5)
    assert a['talk'] == 0 and a['training'] == 0
    assert a['late'] == 10                       # «Онлайн» с 09:10
    assert a['early'] == 60                      # последний «Онлайн» в смене кончился в 17:00
    assert a['overtime'] == 20                   # «Онлайн» 18:00–18:20 после смены
    assert result['run1'] == [{'day': result['day'], 'replaced': 1, 'restored': 0}]


def test_verifier_day_segments_are_syntony_and_cover_the_whole_day(result):
    assert result['segments_a'] == [
        ['00:00', '09:10', 'не в сети', True], ['09:10', '12:00', 'онлайн', True],
        ['12:00', '12:30', 'перерыв', True], ['12:30', '17:00', 'онлайн', True],
        ['17:00', '17:30', 'занят в syntony', True], ['17:30', '18:00', 'не в сети', True],
        ['18:00', '18:20', 'онлайн', True], ['18:20', '24:00', 'не в сети', True]]
    # События кнопки остаются — их читает «Отчёт по сменам · Чат».
    assert result['button_events_a'] == 2


def test_others_and_days_before_the_transfer_are_untouched(result):
    # B в Syntony не выходил — сутки по кнопке; C — не верификатор; накануне — до дня перехода.
    assert result['after']['b'] == result['before']['b']
    assert result['after']['c'] == result['before']['c']
    assert result['after']['a_prev'] == result['before']['a_prev']
    for name in ('segments_b', 'segments_c', 'segments_a_prev'):
        assert result[name] and not any(segment[3] for segment in result[name]), name
    assert ['09:00', '17:00', 'готов', False] in result['segments_b']


def test_oktell_skips_exactly_the_syntony_days(result):
    assert result['owned_before_run'] == {result['day']: [result['ids']['a']]}


def test_later_button_presses_do_not_redraw_the_syntony_day_and_rerun_is_quiet(result):
    assert result['after_presses']['segments'] == result['segments_a']
    assert result['after_presses']['hours'] == result['after']['a']
    assert result['run2'] == []


def test_schedule_timeline_shows_syntony_words_and_work_flags(result):
    timeline = result['timeline_a']
    assert [item[1] for item in timeline] == ['Не в сети', 'Онлайн', 'Перерыв', 'Онлайн', 'Занят',
                                              'Не в сети', 'Онлайн', 'Не в сети']
    assert [item[2] for item in timeline] == [False, True, False, True, False, False, True, False]
    assert timeline[2][3] is True


def test_retracted_statuses_return_the_day_to_the_shift_button(result):
    assert result['run3'] == [{'day': result['day'], 'replaced': 0, 'restored': 1}]
    restored = result['restored']
    assert restored['hours']['work'] == pytest.approx(9.0)
    assert ['09:00', '20:00', 'готов', False] in restored['segments']
    assert not any(segment[3] for segment in restored['segments'])
