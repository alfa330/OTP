# -*- coding: utf-8 -*-
"""Очередь записей звонков на настоящем Postgres: кто едет первым и что видит человек.

CDR_RECORDINGS_TEST_PORT — порт локального кластера. Правила и ручки без базы — в
tests/test_cdr_recordings.py; здесь — настоящие DDL и запросы cdr/queries.py:
  * на боевой базе таблица заказов уже есть — колонка priority добавляется миграцией;
  * первым едет тот, кого ждут у экрана, потом взятые в журнал, потом ночная партия;
  * «Касания» берут готовую запись, чей бы заказ её ни привёз, едущую выводят вперёд, чужие
    заказы не переписывают;
  * свежий отказ сам в очередь не возвращается, «Повторить» возвращает любой;
  * брошенный заказ человека выдаётся снова через две минуты, ночной — через пятнадцать;
  * «с записью» — только звонки с разговором.

Ни боевых учёток, ни сети: только 127.0.0.1, своя схема со случайным именем, в конце она
удаляется. Номера выдуманы.

    CDR_RECORDINGS_TEST_PORT=55491 python -m pytest tests/test_cdr_recording_queue_postgres.py
"""

import os
import sys
import uuid
from datetime import date, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PORT = os.environ.get('CDR_RECORDINGS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (CDR_RECORDINGS_TEST_PORT)')

URL = 'http://station.test/recordings/2026/12/15/out-4242*+77015550001-6740-20261215-141100-%s.wav'
DAY = date(2026, 12, 15)

# Таблица заказов в том виде, в каком она живёт на боевой базе с 16.09.2026.
OLD_JOBS = """
CREATE TABLE cdr_audio_jobs (
    id BIGSERIAL PRIMARY KEY, linkedid VARCHAR(64) NOT NULL, recording_url TEXT NOT NULL,
    imported_call_id INTEGER,
    status TEXT NOT NULL DEFAULT 'pending'
           CHECK (status IN ('pending', 'running', 'done', 'error', 'missing')),
    attempts INTEGER NOT NULL DEFAULT 0, requested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    requested_by INTEGER, claimed_at TIMESTAMPTZ, claimed_by TEXT, finished_at TIMESTAMPTZ,
    error TEXT, audio_path TEXT, audio_bytes INTEGER
);
INSERT INTO cdr_audio_jobs (linkedid, recording_url, imported_call_id) VALUES ('old.1', 'http://x/a.wav', 900);
"""


@pytest.fixture()
def cursor():
    import psycopg2
    from cdr import schema

    name = 'cdr_rec_%s' % uuid.uuid4().hex[:10]
    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres')
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute('CREATE SCHEMA %s' % name)
    cur.execute('SET search_path TO %s' % name)
    cur.execute("SET client_encoding TO 'UTF8'")
    cur.execute('CREATE TABLE test_phone_numbers (phone_key TEXT PRIMARY KEY)')
    cur.execute(OLD_JOBS)
    schema.init_cdr_schema(cur)
    try:
        yield cur
    finally:
        cur.execute('DROP SCHEMA %s CASCADE' % name)
        conn.close()


def row(cursor, job_id):
    cursor.execute("SELECT status, attempts, priority, error, requested_by, claimed_at IS NULL FROM cdr_audio_jobs "
                   "WHERE id = %s", (job_id,))
    return cursor.fetchone()


def shift(cursor, job_id, column, minutes):
    cursor.execute("UPDATE cdr_audio_jobs SET " + column + " = NOW() - make_interval(mins => %s) WHERE id = %s",
                   (minutes, job_id))


def claimed(cursor, limit=1):
    from cdr import queries as q
    return [job['id'] for job in q.claim_audio_jobs(cursor, 'gw', limit)]


def drain(cursor):
    cursor.execute("DELETE FROM cdr_audio_jobs")


def test_migration_keeps_old_orders_and_runs_twice(cursor):
    from cdr import schema
    cursor.execute("SELECT linkedid, status, priority FROM cdr_audio_jobs")
    assert cursor.fetchall() == [('old.1', 'pending', 0)]
    schema.init_cdr_schema(cursor)       # второй старт — без ошибок
    cursor.execute("SELECT count(*) FROM pg_indexes WHERE schemaname = current_schema() "
                   "AND indexname = 'idx_cdr_audio_jobs_linkedid'")
    assert cursor.fetchone() == (1,)


def test_human_goes_before_the_night_batch(cursor):
    from cdr import queries as q
    drain(cursor)
    night = [q.enqueue_audio_job(cursor, 'n.%d' % i, URL % i, 100 + i, None) for i in range(3)]
    taken = [q.enqueue_audio_job(cursor, 'h.%d' % i, URL % 'h1', 200 + i, 7, priority=q.AUDIO_ORDERED)
             for i in range(3)]
    listening = q.order_recording(cursor, 'h.9', URL % 'h2', 7)['id']
    order = [claimed(cursor)[0] for _ in range(7)]
    assert order == [listening] + taken + night
    assert claimed(cursor) == [], 'выданное второй раз не выдаётся'


def test_opened_call_overtakes_the_others_taken_with_it(cursor):
    """Взяли в журнал несколько звонков разом и открыли последний — он едет первым."""
    from cdr import queries as q
    drain(cursor)
    taken = [q.enqueue_audio_job(cursor, 'h.%d' % i, URL % i, 200 + i, 7, priority=q.AUDIO_ORDERED)
             for i in range(4)]
    assert q.hurry_audio_job(cursor, 203)
    assert [claimed(cursor)[0] for _ in range(4)] == [taken[3], taken[0], taken[1], taken[2]]


def test_order_uses_what_is_already_there(cursor):
    from cdr import queries as q
    drain(cursor)
    # Заказ журнала ещё ждёт в ночной партии — «Касания» выводят вперёд его, а не ставят второй.
    journal = q.enqueue_audio_job(cursor, '1.1', URL % 1, 101, None)
    job = q.order_recording(cursor, '1.1', URL % 1, 7)
    assert job['id'] == journal
    assert row(cursor, journal)[:3] == ('pending', 0, 2)
    q.claim_audio_jobs(cursor, 'gw', 1)
    assert q.order_recording(cursor, '1.1', URL % 1, 7)['id'] == journal, 'уже едет — ждём его же'
    q.mark_audio_done(cursor, journal, 'bucket/freepbx-1.1.wav', 100)
    ready = q.order_recording(cursor, '1.1', URL % 1, 8)
    assert (ready['id'], ready['status'], ready['audio_path']) == (journal, 'done', 'bucket/freepbx-1.1.wav')
    cursor.execute("SELECT count(*) FROM cdr_audio_jobs WHERE linkedid = '1.1'")
    assert cursor.fetchone() == (1,)


def test_again_starts_its_own_order_and_leaves_the_journal_alone(cursor):
    from cdr import queries as q
    drain(cursor)
    journal = q.enqueue_audio_job(cursor, '1.1', URL % 1, 101, None)
    q.claim_audio_jobs(cursor, 'gw', 1)
    q.mark_audio_done(cursor, journal, 'bucket/gone.wav', 100)
    own = q.order_recording(cursor, '1.1', URL % 1, 7, again=True)
    assert own['id'] != journal and own['status'] == 'pending'
    assert row(cursor, journal)[0] == 'done', 'заказ журнала не переписан'
    assert row(cursor, own['id'])[:5] == ('pending', 0, 2, None, 7)
    q.claim_audio_jobs(cursor, 'gw', 1)
    # Ещё раз — тот же свой заказ с начала, даже если он числится «в работе».
    again = q.order_recording(cursor, '1.1', URL % 1, 8, again=True)
    assert again['id'] == own['id']
    assert row(cursor, own['id']) == ('pending', 0, 2, None, 8, True)


def test_failed_orders_are_started_over_by_a_click(cursor):
    from cdr import queries as q
    drain(cursor)
    own = q.order_recording(cursor, '1.1', URL % 1, 7)['id']
    q.claim_audio_jobs(cursor, 'gw', 1)
    q.mark_audio_failed(cursor, own, 'сервер записей ответил 502')
    assert row(cursor, own)[:2] == ('pending', 1)
    assert claimed(cursor) == [], 'сам мост повторит через пять минут'
    assert q.audio_job(cursor, own)['error'] == 'сервер записей ответил 502'
    assert q.order_recording(cursor, '1.1', URL % 1, 7)['id'] == own, 'новое нажатие — новый заход сразу'
    assert claimed(cursor) == [own]
    q.mark_audio_failed(cursor, own, 'файла нет', missing=True)
    assert q.order_recording(cursor, '1.1', URL % 1, 7)['status'] == 'pending'
    # Отказ в чужом заказе («Маркетинг» ИИ-оценки: ни строки журнала, ни человека) не переписывается.
    cursor.execute("INSERT INTO cdr_audio_jobs (linkedid, recording_url, status) VALUES ('2.2', 'u', 'missing') "
                   "RETURNING id")
    marketing = cursor.fetchone()[0]
    mine = q.order_recording(cursor, '2.2', URL % 2, 7)['id']
    assert mine != marketing and row(cursor, marketing)[0] == 'missing'


def test_abandoned_orders_return_by_their_own_clock(cursor):
    from cdr import queries as q
    drain(cursor)
    night = q.enqueue_audio_job(cursor, 'n.1', URL % 1, 101, None)
    human = q.order_recording(cursor, 'h.1', URL % 2, 7)['id']
    assert claimed(cursor, 5) == [human, night] or set((human, night))
    for minutes, back in ((1, []), (3, [human])):
        shift(cursor, night, 'claimed_at', minutes)
        shift(cursor, human, 'claimed_at', minutes)
        assert claimed(cursor, 5) == back, minutes
    shift(cursor, night, 'claimed_at', 16)
    assert claimed(cursor, 5) == [night]


def test_journal_retry_rests_after_a_fresh_refusal(cursor):
    from cdr import queries as q
    drain(cursor)
    job = q.enqueue_audio_job(cursor, '1.1', URL % 1, 101, None)
    q.claim_audio_jobs(cursor, 'gw', 1)
    q.mark_audio_failed(cursor, job, 'файла нет', missing=True)
    # Экран журнала опрашивает ручку каждые полторы секунды — «файла нет» обязано остаться видимым.
    assert not q.retry_audio_job(cursor, 101)
    assert q.audio_job_status_for_imported(cursor, 101) == {
        'status': 'missing', 'error': 'файла нет', 'recording_url': URL % 1, 'attempts': 1, 'audio_path': None}
    assert q.retry_audio_job(cursor, 101, force=True), '«Повторить» не ждёт'
    assert row(cursor, job)[:4] == ('pending', 0, 2, None)
    q.claim_audio_jobs(cursor, 'gw', 1)
    q.mark_audio_failed(cursor, job, '502')
    assert not q.retry_audio_job(cursor, 101), 'ждёт своего повтора'
    assert q.retry_audio_job(cursor, 101, force=True)
    q.claim_audio_jobs(cursor, 'gw', 1)
    q.mark_audio_failed(cursor, job, 'файла нет', missing=True)
    shift(cursor, job, 'finished_at', 3)
    assert q.retry_audio_job(cursor, 101), 'открыли позже — попробуем снова'


def test_opened_record_overtakes_its_batch(cursor):
    from cdr import queries as q
    drain(cursor)
    jobs = [q.enqueue_audio_job(cursor, 'n.%d' % i, URL % i, 100 + i, None) for i in range(3)]
    assert q.hurry_audio_job(cursor, 102)
    assert not q.hurry_audio_job(cursor, 102), 'второй раз менять нечего'
    assert [claimed(cursor)[0] for _ in range(3)] == [jobs[2], jobs[0], jobs[1]]


def test_recordings_are_counted_only_where_there_was_talk(cursor):
    from cdr import queries as q
    for index, (talk, measured, url) in enumerate(
            ((42, None, 'u1'), (0, None, 'u2'), (28, 0, 'u3'), (15, 9, None))):
        cursor.execute("""
            INSERT INTO cdr_touches (linkedid, phone, call_day, started_at, call_type, result, talk_seconds,
                                     talk_measured_seconds, recording_url)
            VALUES (%s, %s, %s, %s, 'Исходящий', 'Разговор', %s, %s, %s)
        """, ('t.%d' % index, '701555000%d' % index, DAY, datetime(2026, 12, 15, 10, index), talk, measured, url))
    assert q.summary(cursor, DAY, DAY)['with_recording'] == 1
    rows = q.select_touches(cursor, DAY, DAY)
    assert [item['has_recording'] for item in rows] == [True, False, False, False]
