# -*- coding: utf-8 -*-
"""«С какого момента робот ведёт кабинет» на настоящем PostgreSQL (queries.tracked_since).

От этого момента робот «Лиды OLX» догоняет новые чаты после простоя
(service.new_thread_edge): ошибись запрос — и робот либо снова теряет отклики,
пришедшие, пока он стоял (25.11.2026 так пропали три формы с телефоном), либо на
первом опросе нового кабинета поднимает его историю. Поэтому проверяется сам SQL:
самый РАННИЙ первый взгляд на чат этого кабинета, чужие кабинеты не в счёт, пустой
кабинет — None.

Ни боевых учёток, ни сети: только 127.0.0.1, своя схема со случайным именем, в конце
она удаляется. Запуск:
    OLX_AMO_TEST_PORT=55471 python -m pytest tests/test_olx_amo_tracked_postgres.py
"""
import os
import sys
import uuid
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from olx_amo import queries, schema  # noqa: E402

PORT = os.environ.get('OLX_AMO_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (OLX_AMO_TEST_PORT)')


@pytest.fixture()
def cursor():
    import psycopg2
    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres',
                            dbname='postgres', connect_timeout=3)
    name = 'olx_tracked_' + uuid.uuid4().hex[:10]
    cur = conn.cursor()
    cur.execute('CREATE SCHEMA ' + name)
    cur.execute('SET search_path TO ' + name)
    schema.init_olx_amo_schema(cur)
    try:
        yield cur
    finally:
        conn.rollback()
        cur.execute('DROP SCHEMA IF EXISTS ' + name + ' CASCADE')
        conn.commit()
        conn.close()


def _seen(cur, cabinet, thread_id, at):
    queries.upsert_thread(cur, cabinet, thread_id)
    cur.execute('UPDATE olx_threads SET first_seen_at = %s WHERE cabinet_code = %s AND thread_id = %s',
                (at, cabinet, thread_id))


def test_earliest_first_sight_of_the_cabinet(cursor):
    _seen(cursor, 'jana', '6487762215', datetime(2026, 9, 2, 15, 8))
    _seen(cursor, 'jana', '6565789314', datetime(2026, 12, 4, 11, 34))
    _seen(cursor, 'noltaxi', '6467327927', datetime(2026, 8, 31, 9, 0))   # чужой кабинет раньше
    assert queries.tracked_since(cursor, 'jana') == datetime(2026, 9, 2, 15, 8)


def test_cabinet_without_threads_is_not_tracked_yet(cursor):
    _seen(cursor, 'jana', '6487762215', datetime(2026, 9, 2, 15, 8))
    assert queries.tracked_since(cursor, 'adal') is None
