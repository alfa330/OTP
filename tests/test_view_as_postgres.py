"""«Посмотреть как»: запрос сеанса просмотра идёт в настоящий Postgres транзакцией только для чтения,
и это не остаётся на соединении пула для следующих запросов.

Нужен локальный Postgres: VIEW_AS_TEST_PORT=55433 PGPASSWORD=verify (без переменной тест пропускается).
"""
import os
import threading

import pytest

psycopg2 = pytest.importorskip('psycopg2')
from psycopg2.pool import ThreadedConnectionPool  # noqa: E402

from common.pg_session import UtcConnection  # noqa: E402
from db import core  # noqa: E402

PORT = os.environ.get('VIEW_AS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='нужен локальный Postgres: VIEW_AS_TEST_PORT')


@pytest.fixture
def database(monkeypatch):
    admin = psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('VIEW_AS_TEST_USER', 'postgres'),
                             dbname='postgres')
    admin.autocommit = True
    with admin.cursor() as cursor:
        cursor.execute('DROP DATABASE IF EXISTS otp_view_as_test')
        cursor.execute('CREATE DATABASE otp_view_as_test')
    # Одно соединение в пуле: следующий запрос получает ровно то, на котором стоял запрет.
    pool = ThreadedConnectionPool(1, 1, host='127.0.0.1', port=int(PORT), dbname='otp_view_as_test',
                                  user=os.environ.get('VIEW_AS_TEST_USER', 'postgres'),
                                  connection_factory=UtcConnection)
    monkeypatch.setattr(core, 'POOL', pool)
    monkeypatch.setattr(core, 'POOL_SEMAPHORE', threading.BoundedSemaphore(1))
    db = core.CoreMixin()
    with db._get_cursor() as cursor:
        cursor.execute('CREATE TABLE marks (id SERIAL PRIMARY KEY, who TEXT)')
    yield db
    core.set_read_only_check(None)
    pool.closeall()
    with admin.cursor() as cursor:
        cursor.execute('DROP DATABASE IF EXISTS otp_view_as_test')
    admin.close()


def test_view_as_request_cannot_write_and_the_connection_stays_clean(database):
    state = {'view_as': True}
    core.set_read_only_check(lambda: state['view_as'])

    with database._get_cursor() as cursor:
        cursor.execute('SELECT COUNT(*) FROM marks')
        assert cursor.fetchone()[0] == 0
    with pytest.raises(psycopg2.errors.ReadOnlySqlTransaction):
        with database._get_cursor() as cursor:
            cursor.execute("INSERT INTO marks (who) VALUES ('просмотр')")

    # Следующий обычный запрос на том же соединении пишет как всегда.
    state['view_as'] = False
    with database._get_cursor() as cursor:
        cursor.execute("INSERT INTO marks (who) VALUES ('сотрудник')")
    with database._get_cursor() as cursor:
        cursor.execute('SELECT who FROM marks')
        assert cursor.fetchall() == [('сотрудник',)]


def test_broken_check_does_not_block_the_portal(database):
    def broken():
        raise RuntimeError('нет контекста запроса')
    core.set_read_only_check(broken)
    with database._get_cursor() as cursor:
        cursor.execute("INSERT INTO marks (who) VALUES ('обычный')")
