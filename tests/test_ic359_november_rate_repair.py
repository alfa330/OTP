# -*- coding: utf-8 -*-
"""IC-359: разовая правка ставки ноября 2026, записанной ночью 1 декабря.

Ночная смена ставки (1-го числа с 00:00 до 05:00 по Алматы) якорила прошлый месяц: CURRENT_DATE
сессии базы — UTC. Якорь с efa9ac61 считает месяц по Алматы, уже записанное — правит эта правка.
Владелец 07.12.2026 выбрал «Только ноябрь»: три строки ноября, и только если в них всё ещё ночная
ставка; закрытые месяцы (июнь–октябрь) не трогаются.

Первая часть — без базы (идёт и в CI). Вторая — настоящим SQL на локальном Postgres:

    IC359_REPAIR_TEST_PORT=55433 PGPASSWORD=… python -m pytest tests/test_ic359_november_rate_repair.py
"""
import ast
import os
import textwrap
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = (ROOT / 'db' / 'schema.py').read_text(encoding='utf-8')
FLAT = source_cache.database_flat_path().read_text(encoding='utf-8-sig')


def _repair(name='_repair_ic359_november_rates_tx'):
    database = next(node for node in source_cache.parse(FLAT).body
                    if isinstance(node, ast.ClassDef) and node.name == 'Database')
    node = next(item for item in database.body
                if isinstance(item, ast.FunctionDef) and item.name == name)
    lines = FLAT.splitlines(keepends=True)
    source = textwrap.dedent(''.join(lines[node.lineno - 1:node.end_lineno]))
    scope = {'logging': SimpleNamespace(info=lambda *a, **k: None)}
    exec(source, scope)
    return source, scope[name]


class NovemberRepairPlacementTests(unittest.TestCase):
    def test_runs_on_start_right_after_the_history_backfill(self):
        init = SCHEMA[SCHEMA.index('self._backfill_work_hours_rate_from_history_tx(cursor)'):]
        self.assertEqual(init.split('\n', 2)[1].strip(), 'self._repair_ic359_november_rates_tx(cursor)')
        self.assertLess(SCHEMA.index('CREATE TABLE IF NOT EXISTS app_one_time_jobs'),
                        SCHEMA.index('self._repair_ic359_november_rates_tx(cursor)'))

    def test_once_and_only_november_rows_still_holding_the_night_rate(self):
        body, _ = _repair()
        self.assertIn("('work_hours_rate_ic359_november',)", body)
        self.assertIn('ON CONFLICT (job_key) DO NOTHING RETURNING job_key', body)
        self.assertIn('WHERE operator_id = %s AND month = %s AND rate = %s::numeric', body)
        months = {f'2026-{m:02d}' for m in range(1, 13) if f"'2026-{m:02d}'" in body}
        self.assertEqual(months, {'2026-11'}, 'закрытые месяцы владелец трогать не велел')
        for row in ("(326, '2026-11', '0.50', '0.75')", "(384, '2026-11', '0.50', '0.75')",
                    "(388, '2026-11', '0.75', '1.00')"):
            self.assertIn(row, body)


class DecemberRepairPlacementTests(unittest.TestCase):
    """Правка ноября сняла с декабря перенесённую ставку: декабрь своей не имел (07.12.2026)."""

    def test_runs_right_after_the_november_repair(self):
        init = SCHEMA[SCHEMA.index('self._repair_ic359_november_rates_tx(cursor)'):]
        self.assertEqual(init.split('\n', 2)[1].strip(), 'self._repair_ic359_december_rates_tx(cursor)')

    def test_once_and_only_where_december_has_no_rate_of_its_own(self):
        body, _ = _repair('_repair_ic359_december_rates_tx')
        self.assertIn("('work_hours_rate_ic359_december',)", body)
        self.assertIn('WHERE operator_id = %s AND month = %s AND rate IS NULL', body)
        self.assertIn("(326, '2026-12', '0.50')", body)
        self.assertIn("(388, '2026-12', '0.75')", body)
        self.assertNotIn('(384,', body, 'у 384 декабрь записан явно дневной сменой')


PORT = os.environ.get('IC359_REPAIR_TEST_PORT')


@pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (IC359_REPAIR_TEST_PORT)')
def test_november_repair_once_and_only_where_still_wrong():
    import psycopg2

    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres',
                            password=os.environ.get('PGPASSWORD'))
    cur = conn.cursor()
    try:
        schema = 't_ic359_repair_' + uuid.uuid4().hex
        cur.execute('CREATE SCHEMA ' + schema)
        cur.execute('SET LOCAL search_path TO ' + schema)
        cur.execute('''
            CREATE TABLE app_one_time_jobs (job_key TEXT PRIMARY KEY, done_at TIMESTAMPTZ NOT NULL DEFAULT NOW());
            CREATE TABLE work_hours (operator_id integer NOT NULL, month VARCHAR(7) NOT NULL, rate DECIMAL(3,2),
                                     UNIQUE (operator_id, month));
            INSERT INTO work_hours (operator_id, month, rate) VALUES
                (326, '2026-11', 0.50), (326, '2026-10', 0.75), (326, '2026-12', 0.50),
                (384, '2026-11', 0.50), (384, '2026-08', 0.50),
                (388, '2026-11', 1.00);  -- уже поправили руками — не трогать
        ''')
        _, repair = _repair()
        repair(None, cur)
        cur.execute("SELECT operator_id, month, rate::float FROM work_hours ORDER BY 1, 2")
        assert cur.fetchall() == [
            (326, '2026-10', 0.75), (326, '2026-11', 0.75), (326, '2026-12', 0.5),
            (384, '2026-08', 0.5), (384, '2026-11', 0.75),
            (388, '2026-11', 1.0),
        ]
        # Второй старт ничего не делает, даже если ставку снова «испортили».
        cur.execute("UPDATE work_hours SET rate = 0.50 WHERE operator_id = 326 AND month = '2026-11'")
        repair(None, cur)
        cur.execute("SELECT rate::float FROM work_hours WHERE operator_id = 326 AND month = '2026-11'")
        assert cur.fetchone() == (0.5,)
    finally:
        conn.rollback()
        conn.close()


CARRIED = """
    SELECT COALESCE((SELECT wr.rate FROM work_hours wr
                     WHERE wr.operator_id = %s AND wr.rate IS NOT NULL AND wr.month <= %s
                     ORDER BY wr.month DESC LIMIT 1), -1)::float
"""


@pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (IC359_REPAIR_TEST_PORT)')
def test_both_repairs_keep_december_on_the_chosen_rate():
    """Прод 07.12: ноябрь — ночная ставка, у декабря строка нормы без ставки (перенос из ноября)."""
    import psycopg2

    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres',
                            password=os.environ.get('PGPASSWORD'))
    cur = conn.cursor()
    try:
        cur.execute('CREATE SCHEMA t_ic359_dec_' + uuid.uuid4().hex)
        cur.execute('SET LOCAL search_path TO ' + cur.query.decode().split()[-1])
        cur.execute('''
            CREATE TABLE app_one_time_jobs (job_key TEXT PRIMARY KEY, done_at TIMESTAMPTZ NOT NULL DEFAULT NOW());
            CREATE TABLE work_hours (operator_id integer NOT NULL, month VARCHAR(7) NOT NULL, rate DECIMAL(3,2),
                                     norm_hours FLOAT NOT NULL DEFAULT 0, UNIQUE (operator_id, month));
            INSERT INTO work_hours (operator_id, month, rate, norm_hours) VALUES
                (326, '2026-10', 0.75, 132), (326, '2026-11', 0.50, 126), (326, '2026-12', NULL, 88),
                (388, '2026-10', 0.75, 132), (388, '2026-11', 0.75, 168), (388, '2026-12', NULL, 132),
                (384, '2026-11', 0.50, 126), (384, '2026-12', 0.50, 88);
        ''')
        _, november = _repair()
        _, december = _repair('_repair_ic359_december_rates_tx')
        november(None, cur)
        december(None, cur)
        seen = {}
        for uid in (326, 384, 388):
            for month in ('2026-11', '2026-12'):
                cur.execute(CARRIED, (uid, month))
                seen[(uid, month)] = cur.fetchone()[0]
        assert seen == {
            (326, '2026-11'): 0.75, (326, '2026-12'): 0.5,
            (384, '2026-11'): 0.75, (384, '2026-12'): 0.5,
            (388, '2026-11'): 1.0, (388, '2026-12'): 0.75,
        }
        # Декабрь, поставленный с тех пор руками, правка не трогает; второй старт — тоже.
        cur.execute("UPDATE work_hours SET rate = 1.00 WHERE operator_id = 326 AND month = '2026-12'")
        cur.execute("DELETE FROM app_one_time_jobs WHERE job_key = 'work_hours_rate_ic359_december'")
        december(None, cur)
        cur.execute("SELECT rate::float FROM work_hours WHERE operator_id = 326 AND month = '2026-12'")
        assert cur.fetchone() == (1.0,)
    finally:
        conn.rollback()
        conn.close()
