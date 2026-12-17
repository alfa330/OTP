"""Раздел «Табло СЗоВ» (задача #108): доступ, SQL к Oktell, сборка показателей, кэш.

Функции бэкенда вытаскиваем из bot_schedule2.py через ast и исполняем в подготовленном
namespace — так проверяется настоящая логика, а не строковое совпадение. Импортировать сам
модуль нельзя: он на старте поднимает пул к боевой БД и падает на Windows (time.tzset).
"""
import ast
import contextlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from tests import source_cache


ROOT = Path(__file__).resolve().parents[1]


def _load_names(source, names, namespace, label="<szov-wallboard>"):
    """Исполняет в namespace перечисленные функции и присваивания модульного уровня."""
    tree = source_cache.parse(source)
    wanted = set(names)
    body = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted:
            body.append(node)
        elif isinstance(node, ast.Assign):
            targets = {t.id for t in node.targets if isinstance(t, ast.Name)}
            if targets & wanted:
                body.append(node)
    module = ast.Module(body=body, type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, label, "exec"), namespace)
    missing = sorted(name for name in wanted if name not in namespace)
    if missing:
        raise AssertionError(f"не найдено в bot_schedule2.py: {missing}")
    return namespace


class _FakeDb:
    """Минимальный db: отделы, отдел пользователя, состав отдела, сохранённый снимок табло."""

    def __init__(self, departments=None, user_departments=None, members=None,
                 wallboard_snapshot=None, snapshot_error=False):
        self.departments = departments if departments is not None else [{'id': 1, 'code': 'szov'}]
        self.user_departments = user_departments or {}
        self.members = members or {}
        self.wallboard_snapshot = wallboard_snapshot  # (payload, captured_at)
        self.snapshot_error = snapshot_error
        self.saved_snapshots = []

    def get_departments(self):
        return self.departments

    def get_user_department_id(self, user_id):
        return self.user_departments.get(int(user_id))

    def get_department_member_ids(self, department_id):
        return self.members.get(int(department_id), set())

    def get_szov_wallboard_snapshot(self, direction='osnova'):
        if self.snapshot_error:
            raise RuntimeError("БД недоступна")
        return self.wallboard_snapshot or (None, None)

    def save_szov_wallboard_snapshot(self, payload, captured_at, direction='osnova'):
        if self.snapshot_error:
            raise RuntimeError("БД недоступна")
        self.saved_snapshots.append((payload, captured_at))
        self.wallboard_snapshot = (payload, captured_at)


class SzovWallboardBackendGuardTests(unittest.TestCase):
    """Доступ: глобальные админы, глава СЗоВ, СВ СЗоВ. Чужие отделы — 403."""

    def _guard(self, *, role, requester_id, headed_department_id=None, user_department_id=None,
               departments=None, global_admin=None, guard='_szov_wallboard_guard'):
        source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")
        calls = {}

        def jsonify(payload):
            return payload

        ns = {
            'time': time,
            'jsonify': jsonify,
            'db': _FakeDb(
                departments=departments,
                user_departments={requester_id: user_department_id} if user_department_id else {},
            ),
            '_get_authenticated_requester': lambda: (requester_id, (requester_id, None, None, role), None),
            '_normalize_user_role': lambda value: str(value or '').strip().lower(),
            '_is_global_admin_requester': (
                global_admin if global_admin is not None
                else (lambda r, rid: r in ('admin', 'super_admin') and headed_department_id is None)
            ),
            '_is_supervisor_role': lambda r: str(r or '').lower() == 'sv',
            '_headed_department_id': lambda rid: headed_department_id,
            # Гейт отбивки с 16.09.2026 смотрит на направление запроса: «Табло ОП» — третье
            # направление со своим хозяином. Здесь запрос без направления = «Линия».
            'request': type('Req', (), {'method': 'GET',
                                        'get_json': staticmethod(lambda silent=True: None)})(),
            'SZOV_BROADCAST_DIRECTION_LINE': 'osnova',
            'SZOV_BROADCAST_DIRECTION_OP': 'op',
            'SZOV_BROADCAST_DIRECTION_TEZ': 'tez',
            'SZOV_BROADCAST_DIRECTION_OP_CHAT': 'op_chat',
            '_szov_broadcast_direction_arg': lambda payload=None: 'osnova',
        }
        _load_names(source, {
            'SZOV_WALLBOARD_DEPARTMENT_CODE',
            '_SZOV_WALLBOARD_DEPARTMENT_CACHE',
            '_SZOV_WALLBOARD_DEPARTMENT_CACHE_TTL',
            '_szov_wallboard_department_id',
            '_szov_wallboard_guard',
            '_szov_broadcast_guard',
        }, ns)
        # Кэш отдела статический на модуль — сбрасываем, чтобы тесты не влияли друг на друга.
        ns['_SZOV_WALLBOARD_DEPARTMENT_CACHE'].update(ts=0.0, id=None)
        ns['_calls'] = calls
        return ns[guard]()

    def test_global_admin_allowed(self):
        requester_id, err = self._guard(role='admin', requester_id=7)
        self.assertIsNone(err)
        self.assertEqual(requester_id, 7)

    def test_super_admin_allowed(self):
        _, err = self._guard(role='super_admin', requester_id=1)
        self.assertIsNone(err)

    def test_szov_department_head_allowed(self):
        _, err = self._guard(role='admin', requester_id=9, headed_department_id=1)
        self.assertIsNone(err)

    def test_head_of_another_department_forbidden(self):
        """Глава ОП с базовой admin-ролью не должен видеть табло СЗоВ (строгая граница отдела)."""
        _, err = self._guard(role='admin', requester_id=11, headed_department_id=367)
        self.assertIsNotNone(err)
        payload, status = err
        self.assertEqual(status, 403)
        self.assertEqual(payload, {"error": "forbidden"})

    def test_szov_supervisor_allowed(self):
        _, err = self._guard(role='sv', requester_id=21, user_department_id=1)
        self.assertIsNone(err)

    def test_supervisor_of_another_department_forbidden(self):
        _, err = self._guard(role='sv', requester_id=22, user_department_id=367)
        self.assertIsNotNone(err)
        self.assertEqual(err[1], 403)

    def test_operator_forbidden(self):
        _, err = self._guard(role='operator', requester_id=33, user_department_id=1)
        self.assertIsNotNone(err)
        self.assertEqual(err[1], 403)

    def test_missing_szov_department_forbids_non_admins(self):
        """Если отдела с кодом szov нет — СВ/главе отказ, а не случайный доступ."""
        _, err = self._guard(role='sv', requester_id=21, user_department_id=1,
                             departments=[{'id': 367, 'code': 'op'}])
        self.assertIsNotNone(err)
        self.assertEqual(err[1], 403)


class SzovBroadcastGuardTests(SzovWallboardBackendGuardTests):
    """Настройка отбивки строже табло: СВ табло видит, а получателей не меняет."""

    def _guard(self, **kwargs):
        kwargs.setdefault('guard', '_szov_broadcast_guard')
        return super()._guard(**kwargs)

    def test_szov_supervisor_allowed(self):
        """Перекрывает родительский тест: СВ настройку отбивки как раз НЕ получает."""
        _, err = self._guard(role='sv', requester_id=21, user_department_id=1)
        self.assertIsNotNone(err)
        self.assertEqual(err[1], 403)

    def test_department_head_still_manages_the_broadcast(self):
        _, err = self._guard(role='admin', requester_id=9, headed_department_id=1)
        self.assertIsNone(err)


class SzovWallboardSqlTests(unittest.TestCase):
    """SQL должен повторять формулы биллинга и корректно определять «сейчас»."""

    @classmethod
    def setUpClass(cls):
        source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")
        cls.ns = _load_names(source, {
            '_OKTELL_GREETING_ABANDON',
            '_OKTELL_FAILED_CALL',
            '_SZOV_WALLBOARD_QUEUE_LOOKBACK_HOURS',
            '_SZOV_WALLBOARD_TALK_LOOKBACK_HOURS',
            '_oktell_wallboard_totals_sql',
            '_oktell_wallboard_operator_states_sql',
            '_oktell_wallboard_snapshot_sql',
        }, {})
        cls.totals_sql = cls.ns['_oktell_wallboard_totals_sql'](20)
        cls.states_sql = cls.ns['_oktell_wallboard_operator_states_sql']()
        cls.snapshot_sql = cls.ns['_oktell_wallboard_snapshot_sql'](20)

    def test_single_statement_only(self):
        """Прокси Oktell отклоняет несколько запросов в одной строке."""
        for sql in (self.totals_sql, self.states_sql, self.snapshot_sql):
            self.assertNotIn(';', sql)

    def test_no_write_keywords_beyond_whitelisted_column(self):
        """У прокси наивный блоклист по подстроке. Разрешена только колонка dt_insert."""
        for sql in (self.totals_sql, self.states_sql, self.snapshot_sql):
            lowered = sql.lower()
            self.assertNotIn('update', lowered)
            self.assertNotIn('delete', lowered)
            self.assertNotIn(' insert', lowered)
            # 'insert' встречается только как часть имени колонки dt_insert
            self.assertEqual(lowered.count('insert'), lowered.count('dt_insert'))

    def test_day_window_is_oktell_local_day(self):
        """Границу суток берём у самого Oktell, иначе табло и источник разойдутся."""
        self.assertIn("x.dt_insert >= CONVERT(date, GETDATE())", self.totals_sql)
        self.assertIn("x.dt_insert < DATEADD(day, 1, CONVERT(date, GETDATE()))", self.totals_sql)

    def test_totals_reuse_billing_formulas(self):
        grt = self.ns['_OKTELL_GREETING_ABANDON']
        fail = self.ns['_OKTELL_FAILED_CALL']
        self.assertIn("x.route = 'incoming'", self.totals_sql)
        self.assertIn("x.taxi_park <> ''", self.totals_sql)
        self.assertIn(f"x.result_call <> N'{fail}'", self.totals_sql)
        # arrived / served / lost — те же коды результата, что в _oktell_billing_sql
        self.assertIn(f"x.result_call <> N'{grt}' AND x.call_result IN (13,19,5) THEN 1", self.totals_sql)
        self.assertIn(f"x.result_call <> N'{grt}' AND x.call_result IN (5) THEN 1", self.totals_sql)
        self.assertIn(f"x.result_call <> N'{grt}' AND x.call_result IN (13,19) THEN 1", self.totals_sql)
        self.assertIn(f"x.result_call = N'{grt}' THEN 1", self.totals_sql)
        # SL по порогу секунд ожидания в очереди
        self.assertIn("x.LenQueue <= 20", self.totals_sql)

    def test_queue_counts_only_chains_that_never_reached_an_operator(self):
        """Открытый лег ct=4/IVR без ЛЮБОГО лега ct=5 — иначе поймаем пост-обработку."""
        self.assertIn("a.ConnectionType = 4 AND a.BLineNum = N'IVR' AND a.TimeStop IS NULL", self.totals_sql)
        self.assertIn("NOT EXISTS (SELECT 1 FROM oktell.dbo.A_Stat_Connections_1x1 d "
                      "WHERE d.IdChain = a.IdChain AND d.ConnectionType = 5)", self.totals_sql)
        self.assertIn("GROUP BY a.IdChain", self.totals_sql)
        hours = self.ns['_SZOV_WALLBOARD_QUEUE_LOOKBACK_HOURS']
        self.assertIn(f"DATEADD(hour, -{hours}, GETDATE())", self.totals_sql)

    def test_talking_counts_open_operator_legs(self):
        self.assertIn("COUNT(DISTINCT c.IdChain) AS talking_now", self.totals_sql)
        self.assertIn("c.ConnectionType = 5 AND c.TimeStop IS NULL", self.totals_sql)

    def test_states_take_latest_row_per_user_and_skip_offline(self):
        self.assertIn("ROW_NUMBER() OVER (PARTITION BY h.UserId ORDER BY h.Enumerator DESC)", self.states_sql)
        self.assertIn("x.rn = 1", self.states_sql)
        # 0 Выключен и 7 Без телефона — не на линии
        self.assertIn("x.State NOT IN (0, 7)", self.states_sql)
        self.assertIn("oktell_cc_temp.dbo.A_Cube_CC_Cat_OperatorInfo", self.states_sql)

    def test_snapshot_sql_merges_both_fragments(self):
        """Итоги и статусы должны уехать одним запросом: у прокси дорого само обращение."""
        self.assertIn(self.totals_sql, self.snapshot_sql)
        self.assertIn(self.states_sql, self.snapshot_sql)
        self.assertEqual(self.snapshot_sql.count('SELECT'), self.totals_sql.count('SELECT')
                         + self.states_sql.count('SELECT') + 1)

    def test_snapshot_sql_keeps_totals_without_operators(self):
        """LEFT JOIN, а не CROSS JOIN: ночью операторов нет, а итоги дня всё равно нужны."""
        self.assertIn("LEFT JOIN (", self.snapshot_sql)
        self.assertIn(") s ON 1 = 1", self.snapshot_sql)
        self.assertNotIn("CROSS JOIN (SELECT oi.Name", self.snapshot_sql)

    def test_states_fragment_has_no_inner_order_by(self):
        """Производной таблице сортировка запрещена — ORDER BY только снаружи."""
        self.assertNotIn("ORDER BY oi.Name", self.states_sql)
        self.assertTrue(self.snapshot_sql.endswith("ORDER BY s.operator_name"))

    def test_snapshot_sql_selects_every_totals_column(self):
        """Колонки итогов перечислены явно — потеря любой из них обнулит показатель на табло."""
        for column in ('oktell_now', 'queue_now', 'queue_max_wait_seconds', 'talking_now',
                       'arrived', 'served', 'lost', 'greet_drop', 'served_sl',
                       'wait_seconds', 'wait_served_seconds', 'max_wait_seconds', 'talk_seconds'):
            self.assertIn(f"t.{column}", self.snapshot_sql)
        for column in ('operator_name', 'state', 'icode', 'since', 'in_state_seconds'):
            self.assertIn(f"s.{column}", self.snapshot_sql)


class SzovWallboardOperatorMappingTests(unittest.TestCase):
    """Раскладка статусов Oktell по ведрам и отделение «Перезвона» от «Перерыва»."""

    def _build(self, rows, *, matched_names=None, members=None):
        source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")
        matched = matched_names or {}

        ns = {
            'time': time,
            'db': _FakeDb(members={1: members if members is not None else {10, 11, 12, 13, 14, 15}}),
            '_status_import_build_operator_lookup': lambda restrict_to_ids=None: {'lookup': True},
            '_status_import_resolve_operator_matches': (
                lambda name, lookup: ([matched[name]] if name in matched else [])
            ),
        }
        _load_names(source, {
            'SZOV_WALLBOARD_DEPARTMENT_CODE',
            '_SZOV_WALLBOARD_DEPARTMENT_CACHE',
            '_SZOV_WALLBOARD_DEPARTMENT_CACHE_TTL',
            '_SZOV_WALLBOARD_STATE_BUCKETS',
            '_SZOV_WALLBOARD_BREAK_REASONS',
            '_SZOV_WALLBOARD_DEFAULT_BREAK',
            '_SZOV_WALLBOARD_RECALL_ICODE',
            '_szov_wallboard_department_id',
            '_szov_wallboard_int',
            '_szov_wallboard_operator_lookup',
            '_szov_wallboard_build_operators',
        }, ns)
        ns['_SZOV_WALLBOARD_DEPARTMENT_CACHE'].update(ts=0.0, id=None)
        return ns['_szov_wallboard_build_operators'](rows)

    def test_buckets_and_online_total(self):
        rows = [
            {'operator_name': 'Готовый', 'state': 1, 'icode': -1, 'in_state_seconds': 10},
            {'operator_name': 'Занятый', 'state': 5, 'icode': -1, 'in_state_seconds': 20},
            {'operator_name': 'Перерывный', 'state': 2, 'icode': 4, 'in_state_seconds': 30},
            {'operator_name': 'Перезвонный', 'state': 2, 'icode': 2, 'in_state_seconds': 40},
            {'operator_name': 'Тренинговый', 'state': 2, 'icode': 3, 'in_state_seconds': 45},
            {'operator_name': 'Технический', 'state': 2, 'icode': 1, 'in_state_seconds': 55},
            {'operator_name': 'Резервный', 'state': 6, 'icode': -1, 'in_state_seconds': 50},
            {'operator_name': 'Отошедший', 'state': 3, 'icode': -1, 'in_state_seconds': 60},
        ]
        matched = {row['operator_name']: {'id': 10 + idx, 'name': row['operator_name']}
                   for idx, row in enumerate(rows)}
        result = self._build(rows, matched_names=matched)
        self.assertEqual(result['free'], 1)
        self.assertEqual(result['talking'], 1)
        self.assertEqual(result['other'], 2)  # резерв + нет на месте
        # Каждая причина перерыва — свой счётчик
        self.assertEqual(result['on_break'], 1)
        self.assertEqual(result['on_training'], 1)
        self.assertEqual(result['on_tech'], 1)
        self.assertEqual(result['on_recall'], 1)
        # Онлайн — только свободные + в разговоре: перерывы и «нет на месте» не в счёт
        self.assertEqual(result['online'], 2)

    def test_online_excludes_every_break_reason(self):
        """Решение владельца: перерыв, тренинг, тех.причина и перезвон — это НЕ онлайн."""
        rows = [
            {'operator_name': 'free', 'state': 1, 'icode': -1, 'in_state_seconds': 1},
            {'operator_name': 'talk', 'state': 5, 'icode': -1, 'in_state_seconds': 1},
            {'operator_name': 'brk', 'state': 2, 'icode': 4, 'in_state_seconds': 1},
            {'operator_name': 'trn', 'state': 2, 'icode': 3, 'in_state_seconds': 1},
            {'operator_name': 'tech', 'state': 2, 'icode': 1, 'in_state_seconds': 1},
            {'operator_name': 'rec', 'state': 2, 'icode': 2, 'in_state_seconds': 1},
            {'operator_name': 'away', 'state': 3, 'icode': -1, 'in_state_seconds': 1},
            {'operator_name': 'resv', 'state': 6, 'icode': -1, 'in_state_seconds': 1},
        ]
        matched = {row['operator_name']: {'id': 10 + i, 'name': row['operator_name']}
                   for i, row in enumerate(rows)}
        result = self._build(rows, matched_names=matched)
        # 8 операторов в системе, но онлайн держат линию только двое
        self.assertEqual(result['online'], 2)
        self.assertEqual(result['online'], result['free'] + result['talking'])

    def test_online_is_zero_when_everyone_is_on_a_break(self):
        rows = [
            {'operator_name': f'op{i}', 'state': 2, 'icode': icode, 'in_state_seconds': 5}
            for i, icode in enumerate([4, 3, 1, 2])
        ]
        matched = {row['operator_name']: {'id': 10 + i, 'name': row['operator_name']}
                   for i, row in enumerate(rows)}
        result = self._build(rows, matched_names=matched)
        self.assertEqual(result['online'], 0)
        self.assertEqual(result['on_break'] + result['on_training']
                         + result['on_tech'] + result['on_recall'], 4)

    def test_each_break_reason_counted_separately(self):
        """Перерыв / тренинг / тех.причина больше не сваливаются в один счётчик."""
        rows = [
            {'operator_name': f'op{i}', 'state': 2, 'icode': icode, 'in_state_seconds': 10 * i}
            for i, icode in enumerate([4, 4, 3, 1, 1, 1, 2])
        ]
        matched = {row['operator_name']: {'id': 10 + i, 'name': row['operator_name']}
                   for i, row in enumerate(rows)}
        result = self._build(rows, matched_names=matched)
        self.assertEqual(result['on_break'], 2)
        self.assertEqual(result['on_training'], 1)
        self.assertEqual(result['on_tech'], 3)
        self.assertEqual(result['on_recall'], 1)

    def test_recall_is_separated_from_break(self):
        """«Перезвон» — под-причина перерыва (ICode=2), но на табло это отдельный список."""
        rows = [
            {'operator_name': 'A', 'state': 2, 'icode': 2, 'in_state_seconds': 5},
            {'operator_name': 'B', 'state': 2, 'icode': 4, 'in_state_seconds': 7},
        ]
        matched = {'A': {'id': 10, 'name': 'Оператор А'}, 'B': {'id': 11, 'name': 'Оператор Б'}}
        result = self._build(rows, matched_names=matched)
        self.assertEqual([item['name'] for item in result['recall_list']], ['Оператор А'])
        self.assertEqual(result['recall_list'][0]['reason'], 'Перезвон')
        self.assertEqual(result['recall_list'][0]['reason_key'], 'recall')
        self.assertEqual([item['name'] for item in result['break_list']], ['Оператор Б'])
        self.assertEqual(result['break_list'][0]['reason'], 'Перерыв')
        self.assertEqual(result['break_list'][0]['reason_key'], 'break')

    def test_training_and_tech_stay_in_the_break_list_with_their_reason(self):
        """Список «Перерывы» показывает причину, поэтому тренинг и тех.причина остаются в нём."""
        rows = [
            {'operator_name': 'A', 'state': 2, 'icode': 3, 'in_state_seconds': 100},
            {'operator_name': 'B', 'state': 2, 'icode': 1, 'in_state_seconds': 50},
        ]
        matched = {'A': {'id': 10, 'name': 'Оператор А'}, 'B': {'id': 11, 'name': 'Оператор Б'}}
        result = self._build(rows, matched_names=matched)
        self.assertEqual(
            [(item['reason'], item['reason_key']) for item in result['break_list']],
            [('Тренинг', 'training'), ('Тех.причина', 'tech')],
        )
        self.assertEqual(result['recall_list'], [])

    def test_unknown_icode_falls_back_to_plain_break(self):
        """ICode вне справочника (служебный 1003, автопереход -1) — это всё ещё перерыв."""
        rows = [
            {'operator_name': 'A', 'state': 2, 'icode': 1003, 'in_state_seconds': 5},
            {'operator_name': 'B', 'state': 2, 'icode': -1, 'in_state_seconds': 6},
        ]
        matched = {'A': {'id': 10, 'name': 'А'}, 'B': {'id': 11, 'name': 'Б'}}
        result = self._build(rows, matched_names=matched)
        self.assertEqual(result['on_break'], 2)
        self.assertEqual(result['on_training'], 0)
        self.assertEqual(result['on_tech'], 0)
        self.assertTrue(all(item['reason'] == 'Перерыв' for item in result['break_list']))

    def test_unmatched_technical_accounts_are_excluded(self):
        """admin/supervisor в Oktell — служебные учётки; они не должны завышать «свободных»."""
        rows = [
            {'operator_name': 'admin', 'state': 1, 'icode': -1, 'in_state_seconds': 9000},
            {'operator_name': 'supervisor', 'state': 1, 'icode': -1, 'in_state_seconds': 100},
            {'operator_name': 'Настоящий', 'state': 1, 'icode': -1, 'in_state_seconds': 10},
        ]
        result = self._build(rows, matched_names={'Настоящий': {'id': 10, 'name': 'Настоящий'}})
        self.assertEqual(result['free'], 1)
        self.assertEqual(result['online'], 1)
        self.assertEqual(result['unmatched_names'], ['admin', 'supervisor'])

    def test_break_lists_are_sorted_by_time_in_status_desc(self):
        rows = [
            {'operator_name': 'A', 'state': 2, 'icode': 4, 'in_state_seconds': 30},
            {'operator_name': 'B', 'state': 2, 'icode': 4, 'in_state_seconds': 300},
            {'operator_name': 'C', 'state': 2, 'icode': 4, 'in_state_seconds': 120},
        ]
        matched = {name: {'id': 10 + i, 'name': name} for i, name in enumerate(['A', 'B', 'C'])}
        result = self._build(rows, matched_names=matched)
        self.assertEqual([item['seconds'] for item in result['break_list']], [300, 120, 30])

    def test_no_szov_department_yields_empty_counts(self):
        rows = [{'operator_name': 'X', 'state': 1, 'icode': -1, 'in_state_seconds': 1}]
        result = self._build(rows, members=set())
        self.assertEqual(result['online'], 0)


class _SnapshotHarness:
    """Общий стенд для тестов снимка: поддельные Oktell и БД в подготовленном namespace."""

    TOTALS_ROW = {
        'oktell_now': '2026-08-03 12:07:18',
        'queue_now': 3,
        'queue_max_wait_seconds': 42,
        'talking_now': 5,
        'arrived': 424,
        'served': 392,
        'lost': 32,
        'greet_drop': 18,
        'served_sl': 309,
        'wait_seconds': 10000.0,
        'wait_served_seconds': 5000.7,
        'max_wait_seconds': 376.063,
        'talk_seconds': 107708.0,
    }

    def _namespace(self, totals_row=None, state_rows=None, fail=False, db=None):
        source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")
        state = {'calls': 0, 'timeouts': []}

        def fake_query(sql, timeout=None):
            state['calls'] += 1
            state['timeouts'].append(timeout)
            if fail:
                raise RuntimeError("Oktell proxy HTTP 500")
            # Прокси отдаёт склеенный ответ: итоги дня продублированы в каждой строке статуса.
            totals = dict(totals_row if totals_row is not None else self.TOTALS_ROW)
            rows = [dict(totals, **row) for row in (state_rows or [])]
            return rows or [dict(totals)]

        ns = {
            'time': time,
            'datetime': datetime,
            'logging': logging,
            'threading': threading,
            # Константы модуля читаются через _env_int; в тесте берём значения по умолчанию.
            '_env_int': lambda name, default, minimum=None, maximum=None: default,
            'OKTELL_BILLING_SL_DEFAULT_SECONDS': 20,
            '_oktell_query': fake_query,
            'db': db if db is not None else _FakeDb(members={1: {10, 11}}),
            '_status_import_build_operator_lookup': lambda restrict_to_ids=None: {'lookup': True},
            '_status_import_resolve_operator_matches': lambda name, lookup: [],
            # Линия ещё в Oktell: табло станции не поднято, и снимок обязан быть ровно прежним.
            '_szov_line_board_snapshot': None,
        }
        _load_names(source, {
            '_szov_line_wallboard_fetch',
            'SZOV_WALLBOARD_DEPARTMENT_CODE',
            'SZOV_WALLBOARD_CACHE_TTL_SECONDS',
            'SZOV_WALLBOARD_STALE_MAX_SECONDS',
            'SZOV_WALLBOARD_OKTELL_TIMEOUT_SECONDS',
            'SZOV_WALLBOARD_LOCK_WAIT_SECONDS',
            'SZOV_WALLBOARD_RETRY_AFTER_FAIL_SECONDS',
            'SZOV_WALLBOARD_PERSIST_INTERVAL_SECONDS',
            '_SZOV_WALLBOARD_DEPARTMENT_CACHE',
            '_SZOV_WALLBOARD_DEPARTMENT_CACHE_TTL',
            '_SZOV_WALLBOARD_QUEUE_LOOKBACK_HOURS',
            '_SZOV_WALLBOARD_TALK_LOOKBACK_HOURS',
            '_SZOV_WALLBOARD_STATE_BUCKETS',
            '_SZOV_WALLBOARD_BREAK_REASONS',
            '_SZOV_WALLBOARD_DEFAULT_BREAK',
            '_SZOV_WALLBOARD_RECALL_ICODE',
            '_OKTELL_GREETING_ABANDON',
            '_OKTELL_FAILED_CALL',
            '_szov_wallboard_cache',
            '_szov_wallboard_lock',
            '_szov_wallboard_int',
            '_szov_wallboard_ratio',
            '_szov_wallboard_asa',
            '_szov_wallboard_department_id',
            '_szov_wallboard_operator_lookup',
            '_szov_wallboard_build_operators',
            '_oktell_wallboard_totals_sql',
            '_oktell_wallboard_operator_states_sql',
            '_oktell_wallboard_snapshot_sql',
            '_wallboard_snapshot_with_cache',
            # Общие для всех табло, а не только для СЗоВ: снимков в БД стало больше одного
            # (задача #292), и направление стало ключом строки.
            '_wallboard_restore_cache',
            '_wallboard_persist_cache',
            '_szov_wallboard_restore_cache',
            '_szov_wallboard_persist_cache',
            '_szov_wallboard_fetch_snapshot',
            '_szov_wallboard_snapshot',
        }, ns)
        ns['_SZOV_WALLBOARD_DEPARTMENT_CACHE'].update(ts=0.0, id=None)
        ns['_szov_wallboard_cache'].update(ts=0.0, payload=None, failed_at=0.0, error=None,
                                           restored=False, persisted_at=0.0)
        ns['_query_state'] = state
        return ns


class SzovWallboardSnapshotTests(_SnapshotHarness, unittest.TestCase):
    """Сборка показателей и общий TTL-кэш."""

    def test_today_metrics_match_billing_definitions(self):
        ns = self._namespace()
        snap = ns['_szov_wallboard_fetch_snapshot']()
        today = snap['today']
        # Тождество источника: дошедшие до очереди = принятые + потерянные
        self.assertEqual(today['arrived'], today['served'] + today['lost'])
        # Всего входящих включает сброшенных на приветствии
        self.assertEqual(today['total'], 424 + 18)
        self.assertAlmostEqual(today['ar_ratio'], 32 / 424)
        self.assertAlmostEqual(today['sl_ratio'], 309 / 424)
        self.assertAlmostEqual(today['avg_wait_seconds'], 10000.0 / 424)
        # ASA — только на принятых (5000,7 / 392 = 12,76), секунды усечением
        self.assertEqual(today['asa_seconds'], 12)
        self.assertEqual(today['max_wait_seconds'], 376)
        self.assertEqual(snap['sl_threshold_seconds'], 20)

    def test_asa_is_the_owners_formula(self):
        """Пример владельца: ответили через 5, 10, 15 и 30 с — ASA = 60 / 4 = 15."""
        asa = self._namespace()['_szov_wallboard_asa']
        self.assertEqual(asa(5 + 10 + 15 + 30, 4), 15)
        self.assertEqual(asa(59.9, 4), 14)          # 14,975 — усечение, как у среднего разговора
        self.assertIsNone(asa(0, 0))                # нет принятых — прочерк, а не ноль
        self.assertIsNone(asa(None, 0))

    def test_asa_counts_only_answered_calls(self):
        """Потерянные ждали дольше всех, и в ASA они не входят — в отличие от «Ср. ожидания»."""
        sql = self._namespace()['_oktell_wallboard_totals_sql'](20)
        self.assertIn("x.call_result IN (5) THEN x.LenQueue ELSE 0 END), 0) AS wait_served_seconds", sql)
        self.assertIn("x.call_result IN (13,19,5) THEN x.LenQueue ELSE 0 END), 0) AS wait_seconds", sql)

    def test_now_block_carries_queue_and_operator_counts(self):
        ns = self._namespace()
        snap = ns['_szov_wallboard_fetch_snapshot']()
        self.assertEqual(snap['now']['queue'], 3)
        self.assertEqual(snap['now']['queue_max_wait_seconds'], 42)
        self.assertEqual(snap['now']['talking_calls'], 5)
        self.assertEqual(snap['oktell_now'], '2026-08-03 12:07:18')

    def test_empty_day_does_not_divide_by_zero(self):
        empty = {key: 0 for key in self.TOTALS_ROW}
        empty['oktell_now'] = '2026-08-03 00:01:00'
        empty['max_wait_seconds'] = None
        ns = self._namespace(totals_row=empty)
        today = ns['_szov_wallboard_fetch_snapshot']()['today']
        self.assertIsNone(today['ar_ratio'])
        self.assertIsNone(today['sl_ratio'])
        self.assertIsNone(today['avg_wait_seconds'])
        self.assertIsNone(today['asa_seconds'])
        self.assertIsNone(today['max_wait_seconds'])
        self.assertIsNone(today['avg_talk_seconds'])
        self.assertEqual(today['total'], 0)

    def test_single_oktell_query_per_snapshot(self):
        """Снимок стоит ровно ОДНО обращение к прокси: у него дорого само соединение.

        Табло опрашивается круглосуточно, поэтому второй запрос здесь — это лишние 5,7 тыс.
        HTTP-соединений и столько же ODBC-логинов на стороне прокси в сутки."""
        ns = self._namespace()
        ns['_szov_wallboard_fetch_snapshot']()
        self.assertEqual(ns['_query_state']['calls'], 1)

    def test_totals_survive_when_nobody_is_on_the_line(self):
        """Ночью статусных строк нет — LEFT JOIN отдаёт одну строку с итогами и пустым именем."""
        ns = self._namespace(state_rows=[{'operator_name': None, 'state': None, 'icode': None,
                                          'since': None, 'in_state_seconds': None}])
        snap = ns['_szov_wallboard_fetch_snapshot']()
        self.assertEqual(snap['today']['served'], 392)
        self.assertEqual(snap['now']['queue'], 3)
        self.assertEqual(snap['now']['operators_online'], 0)
        self.assertEqual(snap['diagnostics']['unmatched_oktell_names'], [])

    def test_cache_coalesces_concurrent_viewers(self):
        ns = self._namespace()
        first = ns['_szov_wallboard_snapshot']()
        self.assertFalse(first['stale'])
        calls_after_first = ns['_query_state']['calls']
        for _ in range(5):
            again = ns['_szov_wallboard_snapshot']()
            self.assertFalse(again['stale'])
        # Пять «зрителей» внутри TTL не должны добавить ни одного запроса к Oktell
        self.assertEqual(ns['_query_state']['calls'], calls_after_first)

    def test_stale_snapshot_served_when_oktell_fails(self):
        """Табло на стене не должно гаснуть из-за одной ошибки Oktell."""
        ns = self._namespace()
        good = ns['_szov_wallboard_snapshot']()
        self.assertFalse(good['stale'])

        broken_calls = {'n': 0}

        def broken(sql, timeout=None):
            broken_calls['n'] += 1
            raise RuntimeError("Oktell proxy HTTP 500")

        ns['_oktell_query'] = broken
        ns['_szov_wallboard_cache']['ts'] = time.time() - 60  # кэш просрочен, но в пределах stale-окна
        stale = ns['_szov_wallboard_snapshot']()
        self.assertTrue(stale['stale'])
        self.assertEqual(stale['today']['served'], 392)
        self.assertIn('500', stale['error'])
        self.assertGreaterEqual(stale['age_seconds'], 60)


    def test_error_propagates_when_no_snapshot_ever_succeeded(self):
        ns = self._namespace(fail=True)
        with self.assertRaises(RuntimeError):
            ns['_szov_wallboard_snapshot']()

    def test_wallboard_uses_its_own_short_oktell_timeout(self):
        """Прокси иногда висит на установке соединения десятки секунд; экрану ждать минуту нельзя."""
        ns = self._namespace()
        seen = []

        def capturing(sql, timeout=None):
            seen.append(timeout)
            return [dict(self.TOTALS_ROW)]

        ns['_oktell_query'] = capturing
        ns['_szov_wallboard_fetch_snapshot']()
        self.assertEqual(seen, [ns['SZOV_WALLBOARD_OKTELL_TIMEOUT_SECONDS']])
        self.assertLess(ns['SZOV_WALLBOARD_OKTELL_TIMEOUT_SECONDS'], 60)

    def test_second_viewer_does_not_queue_behind_a_slow_refresh(self):
        """Если снимок уже обновляется, второй зритель получает кэш, а не ждёт прокси."""
        ns = self._namespace()
        ns['_szov_wallboard_snapshot']()  # прогреваем кэш
        ns['_szov_wallboard_cache']['ts'] = time.time() - 60  # кэш просрочен
        ns['_szov_wallboard_lock'].acquire()  # имитируем «сосед уже тянет данные»
        try:
            started = time.time()
            result = ns['_szov_wallboard_snapshot']()
            waited = time.time() - started
        finally:
            ns['_szov_wallboard_lock'].release()
        self.assertTrue(result['stale'])
        self.assertEqual(result['today']['served'], 392)
        self.assertIn('Обновление', result['error'])
        # Ждём не дольше настроенного лимита, а не таймаута прокси
        self.assertLess(waited, ns['SZOV_WALLBOARD_LOCK_WAIT_SECONDS'] + 2)

    def test_failure_backoff_stops_hammering_a_dead_proxy(self):
        """Прокси может лежать минутами — в это время к нему не ходим, отдаём кэш сразу."""
        ns = self._namespace()
        ns['_szov_wallboard_snapshot']()  # успешный снимок в кэше
        calls_after_success = ns['_query_state']['calls']

        attempts = {'n': 0}

        def broken(sql, timeout=None):
            attempts['n'] += 1
            raise RuntimeError("Oktell proxy connect timeout")

        ns['_oktell_query'] = broken
        ns['_szov_wallboard_cache']['ts'] = time.time() - 60  # кэш просрочен
        first = ns['_szov_wallboard_snapshot']()
        self.assertTrue(first['stale'])
        self.assertEqual(attempts['n'], 1, "первая попытка после просрочки должна состояться")

        # Дальше — пауза: сколько бы ни спрашивали, к прокси не идём
        for _ in range(5):
            again = ns['_szov_wallboard_snapshot']()
            self.assertTrue(again['stale'])
        self.assertEqual(attempts['n'], 1, "во время паузы новых обращений к Oktell быть не должно")
        self.assertEqual(ns['_query_state']['calls'], calls_after_success)

    def test_backoff_expires_and_lets_the_snapshot_recover(self):
        """После паузы попытка повторяется, и удачный ответ снимает признак сбоя."""
        ns = self._namespace()
        ns['_szov_wallboard_snapshot']()
        ns['_szov_wallboard_cache']['ts'] = time.time() - 60
        ns['_szov_wallboard_cache'].update(
            failed_at=time.time() - (ns['SZOV_WALLBOARD_RETRY_AFTER_FAIL_SECONDS'] + 1),
            error='Oktell не отвечает',
        )
        recovered = ns['_szov_wallboard_snapshot']()
        self.assertFalse(recovered['stale'])
        self.assertEqual(ns['_szov_wallboard_cache']['failed_at'], 0.0)
        self.assertIsNone(ns['_szov_wallboard_cache']['error'])

    def test_lock_is_released_even_when_oktell_fails(self):
        """Иначе первая же ошибка навсегда заблокировала бы обновление снимка."""
        ns = self._namespace(fail=True)
        with self.assertRaises(RuntimeError):
            ns['_szov_wallboard_snapshot']()
        self.assertTrue(ns['_szov_wallboard_lock'].acquire(blocking=False), "лок не отпущен")
        ns['_szov_wallboard_lock'].release()

    def test_stale_window_expiry_raises_instead_of_showing_ancient_data(self):
        ns = self._namespace()
        ns['_szov_wallboard_snapshot']()

        def broken(sql, timeout=None):
            raise RuntimeError("Oktell proxy HTTP 500")

        ns['_oktell_query'] = broken
        ns['_szov_wallboard_cache']['ts'] = time.time() - (ns['SZOV_WALLBOARD_STALE_MAX_SECONDS'] + 5)
        with self.assertRaises(RuntimeError):
            ns['_szov_wallboard_snapshot']()


class SzovWallboardPersistedSnapshotTests(_SnapshotHarness, unittest.TestCase):
    """Снимок переживает рестарт процесса: деплой не должен гасить экран в зале."""

    def test_cold_start_serves_snapshot_from_db_while_oktell_is_down(self):
        """Ровно тот случай, ради которого копия и заведена: рестарт в момент недоступности."""
        saved = {'today': {'served': 111}, 'now': {'queue': 2}, 'generated_at': '2026-08-07 09:00:00'}
        fake_db = _FakeDb(members={1: {10, 11}}, wallboard_snapshot=(saved, time.time() - 30))
        ns = self._namespace(fail=True, db=fake_db)
        snap = ns['_szov_wallboard_snapshot']()
        self.assertTrue(snap['stale'])
        self.assertEqual(snap['today']['served'], 111)
        self.assertGreaterEqual(snap['age_seconds'], 30)

    def test_cold_start_ignores_snapshot_older_than_stale_window(self):
        """Данные часовой давности на табло опаснее пустого экрана — их не поднимаем."""
        saved = {'today': {'served': 111}, 'now': {'queue': 2}}
        fake_db = _FakeDb(members={1: {10, 11}}, wallboard_snapshot=(saved, time.time() - 4000))
        ns = self._namespace(fail=True, db=fake_db)
        with self.assertRaises(RuntimeError):
            ns['_szov_wallboard_snapshot']()

    def test_successful_snapshot_is_persisted_once_per_interval(self):
        """Копия нужна только на холодный старт, поэтому пишем не на каждый опрос."""
        fake_db = _FakeDb(members={1: {10, 11}})
        ns = self._namespace(db=fake_db)
        ns['_szov_wallboard_snapshot']()
        self.assertEqual(len(fake_db.saved_snapshots), 1)
        self.assertEqual(fake_db.saved_snapshots[0][0]['today']['served'], 392)
        # Следующий опрос за пределами TTL, но внутри интервала записи — второй записи нет.
        ns['_szov_wallboard_cache']['ts'] = time.time() - 20
        ns['_szov_wallboard_snapshot']()
        self.assertEqual(ns['_query_state']['calls'], 2)
        self.assertEqual(len(fake_db.saved_snapshots), 1)

    def test_db_failure_never_breaks_the_wallboard(self):
        """Ни чтение, ни запись копии не имеют права уронить живое табло."""
        fake_db = _FakeDb(members={1: {10, 11}}, snapshot_error=True)
        ns = self._namespace(db=fake_db)
        snap = ns['_szov_wallboard_snapshot']()
        self.assertFalse(snap['stale'])
        self.assertEqual(snap['today']['served'], 392)

    def test_restore_reads_the_db_only_once_per_process(self):
        """Пустая таблица не должна превращаться в запрос к БД на каждый опрос табло."""
        reads = {'n': 0}
        fake_db = _FakeDb(members={1: {10, 11}})
        original = fake_db.get_szov_wallboard_snapshot

        def counted(direction='osnova'):
            reads['n'] += 1
            return original(direction)

        fake_db.get_szov_wallboard_snapshot = counted
        ns = self._namespace(fail=True, db=fake_db)
        for _ in range(3):
            with contextlib.suppress(RuntimeError):
                ns['_szov_wallboard_snapshot']()
        self.assertEqual(reads['n'], 1)


class SzovWallboardArCorridorTests(unittest.TestCase):
    """AR — коридор, а не «чем меньше, тем лучше». Проверяем НАСТОЯЩИЙ js через node.

    Правило владельца: выше 5% и ниже 3,9% — красный, 4…4,9 — зелёный.
    Узкие зоны 3,9…4,0 и 4,9…5,0 остаются янтарными («у границы»).
    """

    @classmethod
    def setUpClass(cls):
        # Пороги и функции тона живут в общем модуле: их читают и раздел, и виджет «поверх окон».
        cls.view_path = ROOT / "src" / "components" / "monitoring" / "szovWallboardShared.js"
        cls.source = cls.view_path.read_text(encoding="utf-8-sig")
        if shutil.which("node") is None:
            raise unittest.SkipTest("node недоступен")

    def _run_tone(self, fn_name, const_prefix, expected_consts, values, divisor):
        """Вырезает пороги и функцию тона из общего модуля и гоняет их настоящим node."""
        consts = re.findall(rf"^(?:export )?const {const_prefix}[A-Z_]+ = [\d.]+;$", self.source,
                            flags=re.MULTILINE)
        self.assertEqual(len(consts), expected_consts, f"ожидались {expected_consts} константы порогов {const_prefix}")
        fn = re.search(rf"^(?:export )?const {fn_name} = \(ratio\) => \{{.*?^\}};$", self.source,
                       flags=re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(fn, f"не нашли функцию {fn_name}")
        script = "\n".join(consts) + "\n" + fn.group(0) + "\n" + (
            f"console.log(JSON.stringify({json.dumps(values)}"
            f".map((p) => {fn_name}(p === null ? null : p / {divisor}))));"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False, encoding="utf-8") as fh:
            fh.write(script)
            path = fh.name
        try:
            out = subprocess.run([shutil.which("node"), path], capture_output=True,
                                 text=True, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            return json.loads(out.stdout.strip())
        finally:
            os.unlink(path)

    def _tone(self, percents):
        return self._run_tone("arTone", "AR_", 2, percents, 100)

    def _sl_tone(self, percents):
        return self._run_tone("slTone", "SL_", 2, percents, 100)

    def test_sl_thresholds(self):
        """SL: от 80% зелёный, от 60% янтарный, ниже — красный (как в «Биллинге»)."""
        cases = [
            (100.0, 'good'), (85.0, 'good'), (80.0, 'good'),
            (79.9, 'warn'), (70.0, 'warn'), (60.0, 'warn'),
            (59.9, 'bad'), (30.0, 'bad'), (0.0, 'bad'),
        ]
        got = self._sl_tone([percent for percent, _ in cases])
        for (percent, expected), actual in zip(cases, got):
            self.assertEqual(actual, expected, f"SL {percent}% -> {actual}, ожидали {expected}")

    def test_sl_is_neutral_before_any_calls(self):
        self.assertEqual(self._sl_tone([None]), ['neutral'])

    def test_deviation_thresholds_match_the_wallboard_tiles(self):
        """Отбивка ругается ровно на то, что на табло перестало быть зелёным.

        Иначе одна и та же цифра была бы «в норме» на экране и «отклонением» в отбивке,
        а чат с режимом «только при отклонениях» получал бы письма невпопад."""
        api = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")

        def backend(name):
            return float(re.search(rf"{name} = float\(os\.getenv\('{name}'\) or ([\d.]+)\)", api).group(1))

        def frontend(name):
            return float(re.search(rf"^(?:export )?const {name} = ([\d.]+);$", self.source,
                                   flags=re.MULTILINE).group(1))

        self.assertEqual(backend('SZOV_SL_MIN_PERCENT') / 100, frontend('SL_GOOD_RATIO'))
        self.assertEqual(backend('SZOV_AR_MIN_PERCENT'), frontend('AR_MIN_PERCENT'))
        self.assertEqual(backend('SZOV_AR_MAX_PERCENT'), frontend('AR_MAX_PERCENT'))

    def test_sl_thresholds_match_the_billing_report(self):
        """Одна цифра не должна гореть на табло и в отчёте разными цветами."""
        billing = (ROOT / "src" / "components" / "resources" / "ResourceFteView.jsx").read_text(encoding="utf-8-sig")
        self.assertIn("billingSlRatio >= 0.8 ? 'emerald'", billing.replace("\n", " ").replace("  ", " "))
        self.assertIn("export const SL_GOOD_RATIO = 0.8;", self.source)
        self.assertIn("export const SL_WARN_RATIO = 0.6;", self.source)

    def test_corridor_boundaries(self):
        """Коридор владельца 3–5 %: внутри зелёный, снаружи красный, промежуточного нет."""
        cases = [
            (0.0, 'bad'), (1.5, 'bad'), (2.99, 'bad'),
            (3.0, 'good'), (3.5, 'good'), (4.11, 'good'), (5.0, 'good'),
            (5.01, 'bad'), (7.0, 'bad'), (28.6, 'bad'),
        ]
        got = self._tone([percent for percent, _ in cases])
        for (percent, expected), actual in zip(cases, got):
            self.assertEqual(actual, expected, f"AR {percent}% -> {actual}, ожидали {expected}")
        self.assertNotIn('warn', got, "у AR больше нет промежуточного тона")

    def test_missing_ar_is_neutral(self):
        """Ночью, когда звонков ещё не было, AR пустой — красить нечего."""
        self.assertEqual(self._tone([None]), ['neutral'])


class SzovWallboardWiringTests(unittest.TestCase):
    """Раздел должен быть подключён во всех точках App.jsx, иначе он не откроется."""

    @classmethod
    def setUpClass(cls):
        cls.app = (ROOT / "src" / "App.jsx").read_text(encoding="utf-8-sig")
        cls.api = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")
        cls.view = (
            ROOT / "src" / "components" / "monitoring" / "SzovWallboardView.jsx"
        ).read_text(encoding="utf-8-sig")
        # Каталог показателей и снимок: раздел и виджет читают их вместе.
        cls.shared = (
            ROOT / "src" / "components" / "monitoring" / "szovWallboardShared.js"
        ).read_text(encoding="utf-8-sig")
        cls.widget = (
            ROOT / "src" / "components" / "monitoring" / "SzovWallboardWidget.jsx"
        ).read_text(encoding="utf-8-sig")
        # Секция, сетка и плитки — общие кирпичи обоих направлений табло.
        cls.tiles = (
            ROOT / "src" / "components" / "monitoring" / "SzovWallboardTiles.jsx"
        ).read_text(encoding="utf-8-sig")
        cls.faicon = (
            ROOT / "src" / "components" / "common" / "FaIcon.jsx"
        ).read_text(encoding="utf-8-sig")

    def _metric(self, key):
        """Запись каталога показателей — по ней проверяем подпись, значение и тон."""
        block = re.search(rf"\n    \{{\n        key: '{key}',.*?\n    \}},\n", self.shared, flags=re.DOTALL)
        self.assertIsNotNone(block, f"в каталоге нет показателя {key}")
        return block.group(0)

    def _metric_label(self, key):
        return re.search(r"label: '([^']+)'", self._metric(key)).group(1)

    def test_backend_endpoint_is_registered_and_guarded(self):
        self.assertIn("@app.route('/api/szov_wallboard/snapshot', methods=['GET', 'OPTIONS'])", self.api)
        self.assertIn("def api_szov_wallboard_snapshot():", self.api)
        self.assertIn("requester_id, err = _szov_wallboard_guard()", self.api)
        # OPTIONS обязателен: фронт живёт на другом origin
        self.assertIn("return _build_cors_preflight_response()", self.api)

    def test_frontend_gate_matches_department_by_code(self):
        self.assertIn("const SZOV_WALLBOARD_DEPARTMENT_CODE = 'szov';", self.app)
        self.assertIn("const canAccessSzovWallboardForUser = (userLike) => {", self.app)
        # Тот же намеренный вырез, что у ChatApp: глава чужого отдела не проходит как админ
        self.assertIn("if (role === 'admin' && !isDepartmentHead(userLike)) return true;", self.app)
        self.assertIn("isSzovWallboardDepartmentHead(userLike)", self.app)

    def test_all_five_wiring_points_present(self):
        self.assertIn(
            "const SzovWallboardView = lazyWithRetry(() => import('./components/monitoring/SzovWallboardView'));",
            self.app,
        )
        self.assertIn("const canAccessSzovWallboardSection = canAccessSzovWallboardForUser(user);", self.app)
        self.assertIn("handleSidebarViewNavigation(e, 'szov_wallboard')", self.app)
        self.assertIn('view === "szov_wallboard" && canAccessSzovWallboardSection', self.app)
        self.assertIn("szov_wallboard: 'SZoV wallboard',", self.app)

    def test_sidebar_item_present_for_both_admin_and_manager_branches(self):
        """Пункт виден и админам, и главе/СВ — значит <li> должен встречаться дважды."""
        self.assertEqual(self.app.count("handleSidebarViewNavigation(e, 'szov_wallboard')"), 2)
        self.assertEqual(self.app.count('<span className="sidebar-text">Табло СЗоВ</span>'), 2)

    def test_redirect_guards_do_not_bounce_the_view(self):
        self.assertIn("(requestedViewFromUrl !== 'szov_wallboard' || canAccessSzovWallboardSection)", self.app)
        self.assertIn("if (view === 'szov_wallboard' && !canAccessSzovWallboardSection) {", self.app)
        # allowlist отдела не должен уводить с раздела, у него собственный предикат
        self.assertIn("if (view === 'szov_wallboard' && canAccessSzovWallboardSection) return;", self.app)

    def test_icon_token_is_mapped(self):
        """tests/test_faicon_mappings.py падает, если fa-токен не замаплен."""
        for token in ("fa-tachometer-alt", "fa-mug-hot", "fa-phone-volume", "fa-rotate", "fa-expand"):
            self.assertIn(f"'{token}'", self.faicon, token)

    def test_view_polls_without_reloading_and_guards_overlap(self):
        self.assertIn("const POLL_INTERVAL_MS = 15000;", self.shared)
        self.assertIn("if (store.inFlight) return;", self.shared)
        self.assertIn("new AbortController()", self.shared)
        # Скрытую вкладку не опрашиваем
        self.assertIn("visibilitychange", self.shared)

    def test_section_and_widget_share_one_poll(self):
        """Открытые раздел и виджет не должны дёргать низкоконкурентный прокси Oktell вдвое чаще,
        а в один момент времени показывать разные цифры."""
        self.assertIn("useSzovWallboardSnapshot({ apiBaseUrl, withAccessTokenHeader })", self.view)
        # Виджет берёт опрос своего направления из общего описания — свой он не заводит.
        self.assertIn("config.useSnapshot({ apiBaseUrl, withAccessTokenHeader })", self.widget)
        self.assertIn("useSnapshot: useSzovWallboardSnapshot", self.shared)
        self.assertIn("useSnapshot: useSzovChatWallboardSnapshot", self.shared)
        # таймер и запрос живут ровно в одном месте — в общем модуле. Направлений табло два,
        # поэтому опрос заведён фабрикой: механика одна, адреса разные.
        self.assertEqual(self.shared.count("setInterval("), 1)
        self.assertNotIn("setInterval(", self.view)
        self.assertNotIn("setInterval(", self.widget)
        self.assertEqual(self.shared.count("fetch(`${apiBaseUrl}${path}`"), 1)
        self.assertEqual(self.shared.count("path: '/api/szov_wallboard/snapshot'"), 1)
        for source in (self.view, self.widget):
            self.assertNotIn("/api/szov_wallboard/snapshot`", source)
        # опрос останавливается, когда закрыты и раздел, и виджет
        self.assertIn("if (store.subscribers === 0) stopPolling();", self.shared)

    def test_view_renders_every_metric_of_the_layout(self):
        for label in (
            "В очереди", "AR", "Онлайн", "Перерыв",
            "Принято / входящих", "Потеряно", "SL", "ASA",
            "Свободны", "В разговоре", "Ср. разговор", "Перезвон",
        ):
            self.assertIn(label, self.shared, label)

    def test_three_captioned_sections_with_icons(self):
        """Макет владельца: три секции с подписью и иконкой."""
        sections = re.findall(r'<Section icon="(fa-[a-z-]+)" title="([^"]+)"', self.view)
        self.assertEqual(sections, [
            ("fa-bolt", "Ключевые показатели · сейчас"),
            ("fa-chart-bar", "Показатели за день"),
            ("fa-headset", "Операторы"),
        ])

    def test_metric_order(self):
        """Порядок плиток внутри секций — как на макете."""
        keys = re.findall(r'metricKey="([^"]+)"', self.view)
        self.assertEqual([self._metric_label(key) for key in keys], [
            "В очереди", "AR", "Онлайн", "Перерыв",
            "Принято / входящих", "Потеряно", "SL", "ASA",
            "Свободны", "В разговоре", "Ср. разговор", "Перезвон",
        ])

    def test_asa_is_whole_seconds_and_a_dash_without_answered_calls(self):
        """Владелец: «показатель пишется ASA 15» — голое число, не «0:15»."""
        asa = self._metric('asa_seconds')
        self.assertIn("value: formatAsa(today.asa_seconds)", asa)
        self.assertNotIn("formatDuration", asa)
        helper = re.search(r"export const formatAsa = .*?\n\);\n", self.shared, flags=re.DOTALL).group(0)
        # null без проверки превратился бы в 0 — «ответили мгновенно»
        self.assertIn("seconds === null || seconds === undefined", helper)
        self.assertIn("Math.trunc(", helper)

    def test_only_key_tiles_are_coloured(self):
        """Цветные плитки — только в ключевых показателях; день и операторы белые."""
        self.assertEqual(self.view.count("<MetricKeyTile"), 4)
        self.assertEqual(self.view.count("<MetricStatTile"), 8)
        stat = re.search(r"export const StatTile = .*?^\);$", self.tiles,
                         flags=re.MULTILINE | re.DOTALL).group(0)
        self.assertIn("border border-slate-200/80", stat)
        self.assertNotIn("bg-emerald", stat)

    def test_key_tile_tones(self):
        """Очередь и AR оцениваются, онлайн и перерыв носят опознавательный цвет."""
        # пустая очередь это хорошо, очередь без свободных — тревога
        self.assertIn("(Number(now.queue) || 0) === 0", self._metric('queue'))
        self.assertIn("(Number(now.operators_free) === 0 ? 'bad' : 'warn')", self._metric('queue'))
        self.assertIn("tone: arTone(today.ar_ratio)", self._metric('ar_ratio'))
        self.assertIn("tone: 'info'", self._metric('operators_online'))   # онлайн — синий
        self.assertIn("tone: 'warn'", self._metric('operators_on_break'))  # перерыв — оранжевый

    def test_accepted_is_the_main_number_of_the_pair(self):
        """«Принято / входящих»: принятые — главное число, общий поток приглушён."""
        pair = self._metric('served_pair')
        self.assertIn("value: formatInt(today.served)", pair)
        # входящие = дошедшие до очереди, сброшенные на приветствии сюда не идут
        self.assertIn("secondary: formatInt(today.arrived)", pair)
        self.assertNotIn("metricKey=\"total\"", self.view)
        body = re.search(r"export const StatTile = .*?^\);$", self.tiles,
                         flags=re.MULTILINE | re.DOTALL).group(0)
        self.assertIn("text-slate-400", body)

    def test_lost_is_red_and_sl_follows_its_thresholds(self):
        self.assertIn("tone: 'bad'", self._metric('lost'))
        self.assertIn("tone: slTone(today.sl_ratio)", self._metric('sl_ratio'))

    def test_widget_exists_only_as_a_window_above_others(self):
        """Решение владельца: виджет — окно поверх других окон, встроенной карточки в странице нет."""
        self.assertIn("documentPictureInPicture", self.widget)
        self.assertIn("requestWindow({\n            width: PIP_WIDTH", self.widget)
        # ни плавающей карточки, ни перетаскивания внутри страницы
        for stale in ("position: fixed", "handlePointerDown", "FLOATING_", "'floating'"):
            self.assertNotIn(stale, self.widget, stale)
        self.assertEqual(self.widget.count("createPortal("), 1)
        self.assertIn("if (!pipContainer) return null;", self.widget)
        # своё окно = свой документ, без переноса стилей там голый HTML
        self.assertIn("cloneDocumentStyles", self.widget)

    def test_widget_survives_leaving_the_section(self):
        """Виджет нужен, чтобы следить за линией, занимаясь другим, — значит живёт в App.jsx."""
        self.assertIn("import SzovWallboardWidget from './components/monitoring/SzovWallboardWidget';",
                      self.app)
        # Состояние — направление открытого виджета, а не флаг: окно поверх других одно на документ.
        self.assertIn("const [szovWallboardWidget, setSzovWallboardWidget] = useState(null);", self.app)
        # Окно поверх других одно на документ, а табло в продукте два — СЗоВ и Тез КЦ.
        # Поэтому прав спрашивают у того раздела, чьё направление сейчас открыто: направления
        # Тез начинаются с `tez_`. Гарантия прежняя — без доступа к разделу окно не рисуется.
        self.assertIn("String(szovWallboardWidget).startsWith('tez_')", self.app)
        self.assertIn(": canAccessSzovWallboardSection) && (", self.app)
        self.assertIn("onToggleWidget={setSzovWallboardWidget}", self.app)
        self.assertIn("direction={szovWallboardWidget}", self.app)
        # key по направлению: смена направления пересоздаёт окно, а не меняет хук опроса на лету
        self.assertIn("key={szovWallboardWidget}", self.app)
        # закрытое системным крестиком окно не должно оставлять виджет «открытым»
        self.assertIn("pipWindow.addEventListener('pagehide'", self.widget)

    def test_widget_metrics_are_chosen_inside_the_widget(self):
        """Из PiP-окна сайта не видно: набор правится в самом окне и запоминается на пользователя."""
        self.assertIn("const SettingsPanel = ", self.widget)
        self.assertIn('role="switch"', self.widget)
        self.assertIn("Выбрать показатели", self.widget)
        self.assertIn("По умолчанию", self.widget)
        self.assertIn("otp:szov-wallboard-widget", self.widget)
        # сохранённый набор чистится от незнакомых ключей (и старой версии — переводится)
        self.assertIn("restoreWidgetMetrics(parsed, config)", self.widget)
        self.assertIn("return sanitizeWidgetMetrics(keys, config?.metricMap);", self.shared)
        # порядок плиток — порядок каталога, а не порядок нажатий
        self.assertIn("config.metrics.filter((metric) => metric.key === key", self.widget)
        # у направлений свои наборы, поэтому и ключ хранения свой
        self.assertIn("`otp:szov-wallboard-widget:${direction}", self.widget)

    def test_widget_button_promises_only_what_the_browser_can_do(self):
        self.assertIn("canOpenWallboardWidget", self.view)
        self.assertIn("disabled={!supported}", self.view)
        self.assertIn("Окно поверх других программ умеют Chrome и Edge", self.view)
        # чужое PiP-окно (закреплённая задача) не отбираем молча
        self.assertIn("Окно поверх других уже занято другим виджетом", self.widget)

    def test_catalog_covers_the_wall_and_more(self):
        """Каталог — единственный источник подписей: в нём и плитки стены, и то, чего на ней нет."""
        groups = re.findall(r"\{ key: '(\w+)', title: '([^']+)' \}", self.shared)
        # Каталогов два — линии и чатов, у каждого свои группы.
        self.assertEqual([key for key, _ in groups],
                         ['line', 'people', 'today', 'lists', 'now', 'today', 'lists'])
        keys = re.findall(r"^        key: '(\w+)',$", self.shared, flags=re.MULTILINE)
        self.assertEqual(len(keys), len(set(keys)), "дубли ключей в каталоге")
        for key in re.findall(r'metricKey="([^"]+)"', self.view):
            self.assertIn(key, keys, key)
        # показатели, которых на стене не было вовсе, — ради них виджет и настраивают
        # «Ср. ожидание» со стены уступило место ASA (владелец, 17.09.2026), но в виджете осталось.
        for key in ("queue_max_wait", "talking_calls", "max_wait_seconds", "greet_drop",
                    "avg_wait_seconds", "break_list", "recall_list"):
            self.assertIn(key, keys, key)
        for key in re.findall(r"^    '(\w+)',$", self.shared, flags=re.MULTILINE):
            self.assertIn(key, keys, f"набор по умолчанию ссылается на несуществующий {key}")

    def test_training_and_tech_are_not_silently_dropped(self):
        """Своих плиток у них нет, поэтому люди в этих статусах уходят в приглушённую строку."""
        self.assertIn("operators_on_training", self.view)
        self.assertIn("operators_on_tech", self.view)
        self.assertIn("'на тренинге'", self.view)
        self.assertIn("'по тех.причине'", self.view)
        # строка появляется только когда есть кого показать
        self.assertIn("filter(([count]) => count > 0)", self.view)

    def test_statuses_live_in_a_right_hand_column(self):
        """Макет владельца: показатели слева, статусы операторов узкой колонкой справа."""
        self.assertIn("lg:grid-cols-[minmax(0,1fr)_19rem]", self.view)
        self.assertEqual(self.view.count("<StatusColumn now={now}"), 1)
        column = re.search(r"const StatusColumn = .*?^\);$", self.view, flags=re.MULTILINE | re.DOTALL).group(0)
        titles = re.findall(r'title="([^"]+)"', column)
        self.assertEqual(titles, ["На перерыве", "Перезвон"])
        # «Перезвон» прижат к низу карточки и отделён линией
        self.assertIn("mt-auto border-t border-slate-200/70 pt-4", column)
        # список показывается в обоих режимах — никаких условий по fullscreen
        self.assertNotIn("fullscreen", column)

    def test_status_entry_shows_name_with_time_underneath(self):
        """В колонке имя сверху, время в статусе под ним — как на макете."""
        block = re.search(r"const StatusBlock = .*?^\};$", self.view, flags=re.MULTILINE | re.DOTALL).group(0)
        self.assertIn("{item.name}", block)
        self.assertIn("formatDuration(item.seconds)", block)
        self.assertIn("text-slate-400", block)
        # счётчик в подписи не дублируем — он уже есть плиткой «Перерыв»
        self.assertNotIn("items.length}</span>", block)

    def test_reason_chip_only_for_non_break_reasons(self):
        """Тренинг и тех.причина помечаются, обычный перерыв — без лишнего чипа."""
        block = re.search(r"const StatusBlock = .*?^\};$", self.view, flags=re.MULTILINE | re.DOTALL).group(0)
        self.assertIn("item.reason_key !== 'break'", block)

    def test_numbers_are_centred(self):
        for component, closer in (("export const KeyTile", r"^\};$"), ("export const StatTile", r"^\);$")):
            block = re.search(rf"{component} = .*?{closer}", self.tiles, flags=re.MULTILINE | re.DOTALL)
            self.assertIn("text-center", block.group(0), component)
            self.assertIn("items-center", block.group(0), component)

    def test_both_directions_share_one_set_of_tiles(self):
        """Раскладка плиток одна на «Основу» и «Чат»: копия разъедется в размерах и цветах."""
        chat = (ROOT / "src" / "components" / "monitoring" / "SzovChatWallboard.jsx").read_text(encoding="utf-8-sig")
        for source in (self.view, chat):
            self.assertIn("from './SzovWallboardTiles'", source)
            self.assertNotIn("const KEY_PALETTE = {", source)
            self.assertNotIn("const valueFontSize = ", source)

    def test_status_chip_colours_match_the_owners_choice(self):
        """Перерыв оранжевый, тренинг зелёный, тех.причина фиолетовая — в списке причин."""
        self.assertIn("break: { label: 'Перерыв', chip: 'bg-orange-100", self.shared)
        self.assertIn("training: { label: 'Тренинг', chip: 'bg-emerald-100", self.shared)
        self.assertIn("tech: { label: 'Тех.причина', chip: 'bg-violet-100", self.shared)

    def test_old_layout_primitives_are_gone(self):
        """Панелей без зазоров, водяных знаков и полосы статусов в новом макете нет."""
        for stale in ("CellWatermark", "StatusStrip", "StatusTile", "const Panel", "const Row", "const Cell "):
            self.assertNotIn(stale, self.view, stale)

    def test_backend_exposes_every_status_counter(self):
        for field in ("'operators_on_break'", "'operators_on_training'",
                      "'operators_on_tech'", "'operators_on_recall'"):
            self.assertIn(field, self.api, field)

    def test_numbers_use_tabular_nums(self):
        """Требование владельца: цифры не должны «прыгать» при обновлении."""
        self.assertIn("tabular-nums", self.view)

    def test_fullscreen_reuses_the_same_markup(self):
        """Полный экран не должен дублировать разметку — один WallboardBody с масштабом."""
        self.assertEqual(self.view.count("<WallboardBody"), 2)
        scales = [float(value) for value in re.findall(r"<WallboardBody snapshot=\{snapshot\} scale=\{([\d.]+)\}", self.view)]
        self.assertEqual(len(scales), 2, "у обоих режимов должен быть явный масштаб")
        self.assertEqual(min(scales), 1.0, "встроенный режим — масштаб 1")
        self.assertGreater(max(scales), 1.0, "на полном экране цифры должны быть крупнее")




class SzovBroadcastTests(unittest.TestCase):
    """Отбивка показателей в Telegram: почасовая таблица, текст, примечания, расписание."""

    HOURLY_RAW = [
        {'hh': 0, 'served': 35, 'arrived': 35, 'lost': 0, 'greet_drop': 0, 'talk_seconds': 6370,
         'wait_served_seconds': 70.0},
        {'hh': 1, 'served': 6, 'arrived': 25, 'lost': 19, 'greet_drop': 2, 'talk_seconds': 3456,
         'wait_served_seconds': 600.6},
        {'hh': 2, 'served': 9, 'arrived': 10, 'lost': 1, 'greet_drop': 0, 'talk_seconds': 3609,
         'wait_served_seconds': 90.0},
    ]

    def _namespace(self, hourly_raw=None, snapshot=None, shift_rows=None, break_violations=None):
        source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")

        def fake_oktell(sql, timeout=None):
            return list(hourly_raw if hourly_raw is not None else self.HOURLY_RAW)

        def no_snapshot():
            raise RuntimeError("нет данных")

        ns = {
            'os': os, 'time': time, 'logging': logging, 're': re,
            'datetime': datetime, 'ZoneInfo': ZoneInfo, 'timedelta': timedelta,
            '_env_int': lambda name, default, minimum=None, maximum=None: default,
            '_oktell_query': fake_oktell,
            'SZOV_WALLBOARD_OKTELL_TIMEOUT_SECONDS': 20,
            # Линия ещё в Oktell: у станции звонков СЗоВ нет, первого рабочего дня — тоже.
            '_szov_station_read': lambda reader, *args, **kwargs: [],
            '_szov_station_first_day': lambda: None,
            '_szov_wallboard_snapshot': (lambda: snapshot) if snapshot is not None else no_snapshot,
            # смены считает отдельный серверный расчёт — в этих тестах он не участвует
            '_szov_broadcast_shift_rows': lambda day_iso: (shift_rows or {}),
            # журнал перерывов лежит в БД, его наполняет отдельный разбор (задача #114);
            # здесь подставляем готовые строки, а сборку текста проверяем настоящую
            '_szov_broadcast_break_violations': (
                lambda hour_to=None, scheduled=False: list(break_violations or [])
            ),
        }
        _load_names(source, {
            '_OKTELL_GREETING_ABANDON', '_OKTELL_FAILED_CALL',
            'SZOV_BROADCAST_SEND_TIMES', '_SZOV_BROADCAST_HOURLY',
            'SZOV_BROADCAST_TIMEZONE',
            'SZOV_AR_MIN_PERCENT', 'SZOV_AR_MAX_PERCENT', 'SZOV_SL_MIN_PERCENT',
            'SZOV_BROADCAST_MODE_ALWAYS', 'SZOV_BROADCAST_MODE_DEVIATIONS',
            '_szov_wallboard_int', '_szov_wallboard_asa', '_wallboard_format_asa',
            '_szov_render_wallboard_png', '_szov_render_hour_png',
            '_oktell_wallboard_hourly_sql', '_szov_broadcast_hourly_rows',
            '_szov_line_hourly_raw', '_szov_oktell_part', '_szov_oktell_skip', '_SZOV_OKTELL_SKIP_SECONDS',
            '_szov_broadcast_collect', 'OKTELL_BILLING_SL_DEFAULT_SECONDS',
            '_szov_broadcast_hour_block', '_szov_broadcast_safe_hour_block',
            'SZOV_BROADCAST_HOUR_MIN_CALLS', '_szov_broadcast_ar_notes', '_szov_broadcast_sl_note',
            '_szov_broadcast_hour_notes',
            '_szov_plural', '_szov_format_seconds_mmss', '_szov_format_percent',
            '_szov_format_age_ru',
            '_szov_broadcast_stale_note', '_szov_broadcast_deviations',
            '_szov_broadcast_notes', '_szov_broadcast_text',
            '_szov_broadcast_parse_times', '_szov_broadcast_send_times',
            'SZOV_BREAK_NOTE_LIMIT',
            'SZOV_BREAK_KIND_OFF_SCHEDULE', 'SZOV_BREAK_KIND_NOT_PLANNED', 'SZOV_BREAK_KIND_NO_SHIFT',
            '_szov_break_violation_detail', '_szov_break_violation_notes',
        }, ns)
        return ns

    # Час, о котором говорит отбивка, отсчитывается от момента отправки, а с задачи #341 по нему
    # же считаются алерты. Поэтому момент в тестах задаём явно: 10:00 17.09 — значит тревога
    # считается по часу 09:00–10:00.
    NOW = datetime(2026, 9, 17, 10, 0)

    def _collect(self, ns, **kwargs):
        kwargs.setdefault('now', self.NOW)
        return ns['_szov_broadcast_collect'](**kwargs)

    # --- почасовая таблица ---

    def test_hourly_rows_match_the_owner_report(self):
        """Час 1 из отчёта владельца: 6 принято, 25 поступило, AR 76%."""
        ns = self._namespace()
        rows = ns['_szov_broadcast_hourly_rows']()
        hour1 = next(r for r in rows if r['hour'] == 1)
        self.assertEqual(hour1['served'], 6)
        self.assertEqual(hour1['arrived'], 25)
        self.assertEqual(hour1['lost'], 19)
        self.assertAlmostEqual(hour1['ar_ratio'], 19 / 25)

    def test_avg_talk_is_truncated_not_rounded(self):
        """В отчёте владельца секунды усечены: 612,67 -> 612, а не 613."""
        ns = self._namespace(hourly_raw=[
            {'hh': 5, 'served': 3, 'arrived': 3, 'lost': 0, 'greet_drop': 0, 'talk_seconds': 1838},
        ])
        self.assertEqual(ns['_szov_broadcast_hourly_rows']()[0]['avg_talk_seconds'], 612)

    def test_hour_cutoff_is_applied_to_sql(self):
        """Команда «покажи на 14:00» ограничивает выборку часом."""
        ns = self._namespace()
        self.assertIn("DATEPART(HOUR, t.dt_insert) <= 14", ns['_oktell_wallboard_hourly_sql'](14))
        self.assertNotIn("DATEPART(HOUR, t.dt_insert) <=", ns['_oktell_wallboard_hourly_sql'](None))

    def test_hourly_sql_stays_single_readonly_statement(self):
        sql = self._namespace()['_oktell_wallboard_hourly_sql'](None)
        self.assertNotIn(';', sql)
        lowered = sql.lower()
        self.assertNotIn('update', lowered)
        self.assertNotIn('delete', lowered)
        self.assertEqual(lowered.count('insert'), lowered.count('dt_insert'))

    # --- итоги и текст ---

    def test_broadcast_never_touches_chat2desk(self):
        """Чаты уехали в отдельный почасовой отчёт — отбивка табло за ними не ходит."""
        source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")
        section = source[source.index("def _szov_broadcast_collect("):source.index("def _szov_plural(")]
        self.assertNotIn("_chat2desk_", section)

    def test_totals_are_summed_from_hourly_rows(self):
        ns = self._namespace()
        totals = ns['_szov_broadcast_collect']()['totals']
        self.assertEqual(totals['served'], 50)
        self.assertEqual(totals['arrived'], 70)
        self.assertEqual(totals['lost'], 20)
        self.assertEqual(totals['arrived'], totals['served'] + totals['lost'])
        self.assertEqual(totals['total'], 72)

    def test_asa_of_the_day_is_summed_from_hours_not_averaged(self):
        """ASA дня = (70 + 600,6 + 90) / 50 = 15,2 → 15. Среднее средних часов (2, 100, 10)
        дало бы 37 — час с шестью звонками весил бы как час с тридцатью пятью."""
        ns = self._namespace()
        rows = ns['_szov_broadcast_hourly_rows']()
        self.assertEqual([row['asa_seconds'] for row in rows], [2, 100, 10])
        self.assertEqual(ns['_szov_broadcast_collect']()['totals']['asa_seconds'], 15)

    def test_hour_without_answered_calls_has_no_asa(self):
        ns = self._namespace(hourly_raw=[
            {'hh': 3, 'served': 0, 'arrived': 2, 'lost': 2, 'greet_drop': 0, 'talk_seconds': 0,
             'wait_served_seconds': 0},
        ])
        self.assertIsNone(ns['_szov_broadcast_hourly_rows']()[0]['asa_seconds'])
        self.assertIsNone(ns['_szov_broadcast_collect']()['totals']['asa_seconds'])

    def _tiles(self, renderer, data):
        """Какие плитки рисует картинка: рисовальщик подменён, раскладка — настоящая."""
        ns = self._namespace()
        captured = {}
        ns['_szov_render_tiles_png'] = lambda title, subtitle, key_tiles, stat_tiles: captured.update(
            key=key_tiles, stat=stat_tiles) or b'png'
        ns[renderer](data)
        return captured

    def test_day_picture_carries_asa_in_the_day_row(self):
        """Два ряда, как секции экрана: звонки дня с ASA и операторы. Седьмая плитка в одном ряду
        сужала плитку так, что «Принято / входящих» вылезало за край."""
        ns = self._namespace()
        tiles = self._tiles('_szov_render_wallboard_png', ns['_szov_broadcast_collect']())
        self.assertEqual([[label for label, _ in row] for row in tiles['stat']], [
            ['Принято / входящих', 'Потеряно', 'ASA'],
            ['Свободны', 'В разговоре', 'Ср. разговор', 'Перезвон'],
        ])
        self.assertEqual(tiles['stat'][0][2], ('ASA', '15'))

    def test_tile_rows_keep_the_one_row_picture_byte_for_byte(self):
        """Ряды нужны картинкам дня ОП и СЗоВ; «Чат» и картинки часа шлют плоский список, и их
        картинка обязана остаться прежней до байта. Второй ряд удлиняет картинку ровно на ряд."""
        from io import BytesIO
        ns = {'os': os, 'logging': logging, 'BytesIO': BytesIO}
        _load_names((source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig"), {
            '_SZOV_FONT_CANDIDATES', '_szov_font_paths_cache', '_szov_font_paths', '_szov_font',
            '_szov_render_tiles_png',
        }, ns)
        if not ns['_szov_font_paths']()[0]:
            self.skipTest('нет шрифта с кириллицей')
        from PIL import Image
        key = [('Онлайн', '5', '#dbeafe', '#1d4ed8')] * 4
        row = [('SL', '81,0%'), ('ASA', '15'), ('Ср. разговор', '1:41')]
        render = ns['_szov_render_tiles_png']
        flat = render('Табло', 'Линия', key, row)
        self.assertEqual(flat, render('Табло', 'Линия', key, [row]))
        one = Image.open(BytesIO(flat)).size
        two = Image.open(BytesIO(render('Табло', 'Линия', key, [row, row]))).size
        self.assertEqual((two[0], two[1] - one[1]), (one[0], 130 + 16))

    def test_hour_picture_carries_asa_next_to_sl(self):
        ns = self._namespace()
        data = ns['_szov_broadcast_collect'](now=datetime(2026, 9, 17, 2, 30))
        tiles = self._tiles('_szov_render_hour_png', data)
        # час 01:00–02:00: 600,6 с ожидания на 6 принятых
        self.assertEqual(tiles['stat'][1], ('ASA', '100'))
        self.assertEqual([label for label, _ in tiles['stat']], ['SL', 'ASA', 'Ср. разговор'])
        data['hour'] = dict(data['hour'], served=0, asa_seconds=None)
        self.assertEqual(self._tiles('_szov_render_hour_png', data)['stat'][1], ('ASA', '—'))

    def test_text_does_not_repeat_the_numbers_from_the_images(self):
        """Цифры уже есть на двух картинках сообщения — дублировать их текстом не надо."""
        ns = self._namespace()
        text = ns['_szov_broadcast_text'](ns['_szov_broadcast_collect']())
        for gone in ('Общий AR', 'Количество чатов', 'Звонки:', 'Поступило', 'Принято', 'Пропущено'):
            self.assertNotIn(gone, text, gone)
        self.assertIn('<b>Показатели сейчас</b>', text)

    def test_header_says_now_without_an_argument(self):
        ns = self._namespace()
        text = ns['_szov_broadcast_text'](ns['_szov_broadcast_collect']())
        self.assertIn('<b>Показатели сейчас</b>', text)

    def test_header_states_the_requested_hour(self):
        """/tablo 14:00 не должен выглядеть как показатели на текущий момент."""
        ns = self._namespace()
        text = ns['_szov_broadcast_text'](ns['_szov_broadcast_collect'](hour_to=14))
        self.assertIn('<b>Показатели на 14:00</b>', text)
        self.assertIn('не текущее состояние линии', text)
        self.assertNotIn('<b>Показатели сейчас</b>', text)

    def test_now_only_figures_are_dropped_for_a_past_hour(self):
        """Кто был на перерыве в 14:00, восстановить нельзя — текущие за прошлые не выдаём."""
        ns = self._namespace(snapshot={'now': {'operators_on_recall': 2, 'operators_on_break': 2},
                                       'stale': False, 'age_seconds': 0})
        past = ns['_szov_broadcast_collect'](hour_to=14)
        notes = ' '.join(ns['_szov_broadcast_notes'](past))
        self.assertNotIn('перезвон', notes)
        self.assertNotIn('на перерыве', notes)
        # а для «сейчас» они на месте
        live_notes = ' '.join(ns['_szov_broadcast_notes'](ns['_szov_broadcast_collect']()))
        self.assertIn('перезвон', live_notes)

    def test_ar_corridor_is_three_to_five_percent(self):
        ns = self._namespace()
        self.assertEqual(ns['SZOV_AR_MIN_PERCENT'], 3)
        self.assertEqual(ns['SZOV_AR_MAX_PERCENT'], 5)

    def test_notes_flag_ar_outside_the_corridor(self):
        """Час 01:00–02:00 из отчёта владельца: 19 потерянных из 25 дошедших до очереди."""
        ns = self._namespace()
        notes = ' '.join(ns['_szov_broadcast_notes'](self._collect(ns, now=datetime(2026, 9, 17, 2, 30))))
        self.assertIn('Обратите внимание (за час 01:00–02:00): AR выше установленного диапазона', notes)
        self.assertIn('За час потеряно 19 звонков', notes)

    def test_notes_flag_ar_below_the_corridor(self):
        ns = self._namespace(hourly_raw=[
            {'hh': 9, 'served': 980, 'arrived': 1000, 'lost': 20, 'greet_drop': 0, 'served_sl': 900,
             'talk_seconds': 260000},
        ])
        notes = ' '.join(ns['_szov_broadcast_notes'](self._collect(ns)))
        self.assertIn('AR ниже установленного диапазона', notes)

    def test_notes_mention_operators_on_recall_and_break(self):
        ns = self._namespace(snapshot={'now': {'operators_on_recall': 2, 'operators_on_break': 2},
                                       'stale': False, 'age_seconds': 0})
        notes = ' '.join(ns['_szov_broadcast_notes'](ns['_szov_broadcast_collect']()))
        self.assertIn('2 оператора на статусе перезвон', notes)
        self.assertIn('2 на перерыве', notes)

    def test_stale_note_says_how_long_data_is_frozen(self):
        """Владелец просил указывать, сколько именно дашборд не обновляется."""
        ns = self._namespace(snapshot={'now': {}, 'stale': True, 'age_seconds': 3 * 3600 + 5 * 60})
        notes = ' '.join(ns['_szov_broadcast_notes'](ns['_szov_broadcast_collect']()))
        self.assertIn('не обновляются уже 3 часа 5 минут', notes)
        self.assertIn('Oktell', notes)

    def test_stale_note_for_a_short_outage(self):
        ns = self._namespace(snapshot={'now': {}, 'stale': True, 'age_seconds': 12 * 60})
        notes = ' '.join(ns['_szov_broadcast_notes'](ns['_szov_broadcast_collect']()))
        self.assertIn('не обновляются уже 12 минут', notes)

    # --- отклонения от нормы: по ним решается, писать ли «тревожному» чату ---

    NORMAL_HOURLY = [
        # AR = 4 % — внутри коридора 3…5 %, SL = 90 % — выше порога.
        {'hh': 9, 'served': 960, 'arrived': 1000, 'lost': 40, 'greet_drop': 0, 'served_sl': 900,
         'talk_seconds': 260000},
    ]

    def _calm(self, **kwargs):
        """Смена, где всё в норме: AR в коридоре, SL выше порога, снимок свежий."""
        kwargs.setdefault('hourly_raw', self.NORMAL_HOURLY)
        kwargs.setdefault('snapshot', {'now': {}, 'today': {'sl_ratio': 0.9},
                                       'stale': False, 'age_seconds': 0})
        return self._namespace(**kwargs)

    def test_no_deviations_when_everything_is_within_norm(self):
        ns = self._calm()
        self.assertEqual(ns['_szov_broadcast_deviations'](self._collect(ns)), [])

    def test_ar_outside_the_corridor_is_a_deviation(self):
        ns = self._namespace(snapshot={'now': {}, 'today': {'sl_ratio': 0.9},
                                       'stale': False, 'age_seconds': 0})
        deviations = ' '.join(ns['_szov_broadcast_deviations'](
            self._collect(ns, now=datetime(2026, 9, 17, 2, 30))))
        self.assertIn('AR выше установленного диапазона', deviations)

    def test_sl_below_the_norm_is_a_deviation(self):
        """Порог тот же, при котором плитка SL на табло перестаёт быть зелёной. SL берём у часа:
        в снимке он за весь день, а тревога с задачи #341 — только про прошедший час."""
        ns = self._calm(hourly_raw=[dict(self.NORMAL_HOURLY[0], served_sl=720)],
                        snapshot={'now': {}, 'today': {'sl_ratio': 0.95},
                                  'stale': False, 'age_seconds': 0})
        deviations = ' '.join(ns['_szov_broadcast_deviations'](self._collect(ns)))
        self.assertIn('SL ниже нормы', deviations)
        self.assertIn('72,0%', deviations)

    def test_sl_at_the_norm_is_not_a_deviation(self):
        ns = self._calm(hourly_raw=[dict(self.NORMAL_HOURLY[0], served_sl=800)],
                        snapshot={'now': {}, 'today': {'sl_ratio': 0.8},
                                  'stale': False, 'age_seconds': 0})
        self.assertEqual(ns['_szov_broadcast_deviations'](self._collect(ns)), [])

    def test_day_totals_never_raise_an_alert(self):
        """Задача #341: AR, испорченный утром, не должен держать тревогу до вечера.

        Итоги суток вне нормы (AR 11,8 %, SL 40 %), а прошедший час спокоен — значит писать
        не о чем, и слова «за день» в сообщении быть не должно."""
        ns = self._namespace(
            hourly_raw=[
                {'hh': 8, 'served': 10, 'arrived': 100, 'lost': 90, 'greet_drop': 0,
                 'served_sl': 5, 'talk_seconds': 2000},
                dict(self.NORMAL_HOURLY[0]),
            ],
            snapshot={'now': {}, 'today': {'sl_ratio': 0.4}, 'stale': False, 'age_seconds': 0})
        data = self._collect(ns)
        self.assertGreater(data['totals']['ar_ratio'], 0.05)
        self.assertEqual(ns['_szov_broadcast_deviations'](data), [])
        self.assertNotIn('за день', ' '.join(ns['_szov_broadcast_notes'](data)))

    def test_frozen_data_is_a_deviation_too(self):
        """Если Oktell молчит, «тревожный» чат должен узнать об этом, а не промолчать."""
        ns = self._calm(snapshot={'now': {}, 'today': {'sl_ratio': 0.9},
                                  'stale': True, 'age_seconds': 40 * 60})
        deviations = ns['_szov_broadcast_deviations'](self._collect(ns))
        self.assertEqual(len(deviations), 1)
        self.assertIn('не обновляются уже 40 минут', deviations[0])

    def test_routine_notes_are_not_deviations(self):
        """Перерывы и среднее время разговора есть всегда — иначе «тревожный» чат
        получал бы сообщение каждый раз, и режим терял бы смысл."""
        ns = self._calm(snapshot={'now': {'operators_on_recall': 2, 'operators_on_break': 3},
                                  'today': {'sl_ratio': 0.9}, 'stale': False, 'age_seconds': 0})
        data = self._collect(ns)
        self.assertEqual(ns['_szov_broadcast_deviations'](data), [])
        notes = ' '.join(ns['_szov_broadcast_notes'](data))
        self.assertIn('на перерыве', notes)
        self.assertIn('Среднее время разговора', notes)

    def test_break_violations_reach_the_hourly_broadcast(self):
        """Задача #114: уведомление приходит тем же почасовым отчётом, что уже шлёт бот."""
        ns = self._calm(break_violations=[{
            'operator_name': 'Иванов Иван', 'started_at': '2026-08-19T16:30:00',
            'kind': 'off_schedule', 'planned_start_minutes': 14 * 60,
        }])
        text = ns['_szov_broadcast_text'](ns['_szov_broadcast_collect']())
        self.assertIn('Обратите внимание: Иванов Иван вышел(а) на перерыв не по графику', text)
        self.assertIn('по графику в 14:00', text)

    def test_break_violation_is_a_routine_line_not_a_deviation(self):
        """Решение владельца 20.08.2026: нарушения есть почти в каждом часу, и чат в режиме
        «только при отклонениях» получал бы письмо круглые сутки — то есть режим потерял бы
        смысл. Строка в сообщении остаётся, но сообщение из-за неё не рассылается."""
        ns = self._calm(break_violations=[{
            'operator_name': 'Иванов Иван', 'started_at': '2026-08-19T16:30:00',
            'kind': 'not_planned', 'planned_start_minutes': None,
        }])
        data = self._collect(ns)
        self.assertEqual(ns['_szov_broadcast_deviations'](data), [])
        notes = ' '.join(ns['_szov_broadcast_notes'](data))
        self.assertIn('перерывов в графике на этот день нет', notes)

    def test_break_violations_come_before_the_head_count_lines(self):
        """Единственное в сообщении, что требует действия, — выше описания нагрузки."""
        ns = self._calm(
            snapshot={'now': {'operators_on_break': 3}, 'today': {'sl_ratio': 0.9},
                      'stale': False, 'age_seconds': 0},
            break_violations=[{
                'operator_name': 'Иванов Иван', 'started_at': '2026-08-19T16:30:00',
                'kind': 'off_schedule', 'planned_start_minutes': 840,
            }])
        notes = ns['_szov_broadcast_notes'](self._collect(ns))
        joined = '\n'.join(notes)
        self.assertLess(joined.index('не по графику'), joined.index('на перерыве'))
        self.assertLess(joined.index('не по графику'), joined.index('Среднее время разговора'))

    def test_no_break_violations_no_line_at_all(self):
        """Тихий час не должен добавлять в сообщение ни строки о перерывах."""
        ns = self._calm(break_violations=[])
        text = ns['_szov_broadcast_text'](ns['_szov_broadcast_collect']())
        self.assertNotIn('не по графику', text)

    def test_notes_keep_the_frozen_data_line_last(self):
        ns = self._namespace(snapshot={'now': {}, 'today': {'sl_ratio': 0.4},
                                       'stale': True, 'age_seconds': 12 * 60})
        notes = ns['_szov_broadcast_notes'](self._collect(ns, now=datetime(2026, 9, 17, 2, 30)))
        self.assertIn('не обновляются уже 12 минут', notes[-1])
        self.assertEqual(len([note for note in notes if 'не обновляются' in note]), 1)

    # --- показатели за час (владелец, 17.09.2026: «как у Табло ОП») ---

    def test_hourly_sql_counts_sl_the_same_way_as_the_wallboard(self):
        sql = self._namespace()['_oktell_wallboard_hourly_sql'](None)
        self.assertIn("t.LenQueue <= 20 THEN 1 ELSE 0 END), 0) AS served_sl", sql)
        # числитель ASA — тем же правилом, что у снимка табло: ожидание только принятых
        self.assertIn("t.call_result IN (5) THEN t.LenQueue ELSE 0 END), 0) AS wait_served_seconds", sql)
        self.assertIn("t.dt_insert >= CONVERT(date, GETDATE())", sql)

    def test_hourly_sql_for_an_explicit_day_does_not_trust_oktell_clock(self):
        sql = self._namespace()['_oktell_wallboard_hourly_sql'](None, date(2026, 9, 16))
        self.assertIn("t.dt_insert >= '20260916' AND t.dt_insert < '20260917'", sql)
        self.assertNotIn('GETDATE', sql)

    def test_hourly_rows_carry_sl(self):
        ns = self._namespace(hourly_raw=[
            {'hh': 9, 'served': 45, 'arrived': 50, 'lost': 5, 'greet_drop': 1, 'served_sl': 40,
             'talk_seconds': 4500},
        ])
        row = ns['_szov_broadcast_hourly_rows']()[0]
        self.assertAlmostEqual(row['sl_ratio'], 40 / 50)
        self.assertEqual(row['served_sl'], 40)

    HOUR_ROWS = [
        {'hour': 9, 'served': 45, 'arrived': 50, 'lost': 5, 'greet_drop': 1, 'served_sl': 30,
         'avg_talk_seconds': 100, 'ar_ratio': 0.1, 'sl_ratio': 0.6},
        {'hour': 14, 'served': 20, 'arrived': 21, 'lost': 1, 'greet_drop': 0, 'served_sl': 20,
         'avg_talk_seconds': 90, 'ar_ratio': 1 / 21, 'sl_ratio': 20 / 21},
    ]

    def _block(self, hour_to, now, yesterday=None):
        asked = []

        def load(day):
            asked.append(day)
            return yesterday or []
        block = self._namespace()['_szov_broadcast_hour_block'](self.HOUR_ROWS, hour_to, now, load)
        return block, asked

    def test_scheduled_send_reports_the_hour_that_just_ended(self):
        block, asked = self._block(None, datetime(2026, 9, 17, 10, 0, 2))
        self.assertEqual((block['label'], block['day'], block['arrived']), ('09:00–10:00', '17.09', 50))
        self.assertEqual(asked, [])

    def test_manual_send_mid_hour_reports_the_last_full_hour(self):
        block, _ = self._block(None, datetime(2026, 9, 17, 10, 37))
        self.assertEqual(block['label'], '09:00–10:00')

    def test_tablo_slice_reports_the_requested_hour_itself(self):
        # «/tablo 14:00» — показатели на 14-й час: его строка последняя в таблице среза.
        block, _ = self._block(14, datetime(2026, 9, 17, 16, 5))
        self.assertEqual((block['label'], block['arrived']), ('14:00–15:00', 21))

    def test_midnight_reads_the_last_hour_of_the_day_that_ended(self):
        yesterday = [{'hour': 23, 'served': 30, 'arrived': 33, 'lost': 3, 'greet_drop': 0, 'served_sl': 25,
                      'avg_talk_seconds': 80, 'ar_ratio': 3 / 33, 'sl_ratio': 25 / 33}]
        block, asked = self._block(None, datetime(2026, 9, 17, 0, 0, 4), yesterday)
        self.assertEqual(asked, [date(2026, 9, 16)])
        self.assertEqual((block['label'], block['day'], block['arrived']), ('23:00–24:00', '16.09', 33))

    def test_quiet_hour_is_zeros_not_a_missing_block(self):
        block, _ = self._block(None, datetime(2026, 9, 17, 4, 0))
        self.assertEqual((block['label'], block['arrived'], block['sl_ratio'], block['asa_seconds']),
                         ('03:00–04:00', 0, None, None))

    def test_failed_midnight_query_drops_only_the_hour_block(self):
        ns = self._namespace()

        def broken(sql, timeout=None):
            raise RuntimeError('прокси Oktell не ответил')
        ns['_oktell_query'] = broken
        self.assertIsNone(ns['_szov_broadcast_safe_hour_block']([], None, datetime(2026, 9, 17, 0, 0)))

    def _hour_data(self, ns, hour):
        data = ns['_szov_broadcast_collect']()
        data['hour'] = dict(hour, label='09:00–10:00', day='17.09')
        return data

    def test_every_alert_names_the_hour_it_is_about(self):
        """У тревоги один период — прошедший час, и он назван в каждой строке."""
        ns = self._namespace(snapshot={'now': {}, 'today': {'sl_ratio': 0.7}, 'stale': False, 'age_seconds': 0})
        deviations = ns['_szov_broadcast_deviations'](self._collect(ns, now=datetime(2026, 9, 17, 2, 30)))
        self.assertTrue(deviations)
        for note in deviations:
            self.assertTrue(note.startswith('Обратите внимание (за час 01:00–02:00)'), note)
        self.assertIn('AR выше установленного диапазона', ' '.join(deviations))

    def test_hour_deviations_are_marked_with_the_hour_and_shown(self):
        ns = self._calm()
        data = self._hour_data(ns, self.HOUR_ROWS[0])
        notes = ns['_szov_broadcast_notes'](data)
        self.assertIn('Обратите внимание (за час 09:00–10:00): AR выше установленного диапазона (3–5%) — 10,0%. '
                      'За час потеряно 5 звонков.', notes)
        self.assertIn('Обратите внимание (за час 09:00–10:00): SL ниже нормы (80%) — 60,0%.', notes)

    def test_hour_deviations_wake_the_deviations_only_chat(self):
        """Задача #341: тревога — это событие прошедшего часа, ради него режим и заведён."""
        ns = self._calm()
        deviations = ns['_szov_broadcast_deviations'](self._hour_data(ns, self.HOUR_ROWS[0]))
        self.assertIn('Обратите внимание (за час 09:00–10:00): AR выше установленного диапазона (3–5%) — 10,0%. '
                      'За час потеряно 5 звонков.', deviations)

    def test_small_hour_is_not_judged(self):
        """Ночью процент от единиц звонков — случай, а не показатель: ни строки, ни рассылки."""
        ns = self._calm()
        small = dict(self.HOUR_ROWS[0], arrived=19, lost=10, ar_ratio=10 / 19, sl_ratio=0.2)
        data = self._hour_data(ns, small)
        self.assertEqual(ns['_szov_broadcast_hour_notes'](data), [])
        self.assertEqual(ns['_szov_broadcast_deviations'](data), [])

    def test_hour_notes_come_before_the_routine_lines(self):
        ns = self._namespace(snapshot={'now': {}, 'today': {'sl_ratio': 0.9}, 'stale': False, 'age_seconds': 0})
        notes = '\n'.join(ns['_szov_broadcast_notes'](self._hour_data(ns, self.HOUR_ROWS[0])))
        self.assertNotIn('(за день)', notes)
        self.assertLess(notes.index('(за час 09:00–10:00)'), notes.index('Среднее время разговора'))

    def test_hour_picture_goes_third_and_on_its_own(self):
        source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")
        prepare = source[source.index("async def _szov_broadcast_prepare("):]
        prepare = prepare[:prepare.index("\n\n\n")]
        self.assertIn("media = [('table.png', table_png), ('board.png', board_png)]", prepare)
        self.assertIn("media.append(('hour.png'", prepare)
        self.assertLess(prepare.index("('board.png', board_png)"), prepare.index("'hour.png'"))
        preview = source[source.index("def api_szov_wallboard_broadcast_preview"):]
        self.assertIn("'hour': _szov_render_hour_png", preview[:4000])
        renderer = source[source.index("def _szov_render_hour_png("):]
        self.assertIn("_szov_render_tiles_png(", renderer[:2500])

    def test_age_wording(self):
        age = self._namespace()['_szov_format_age_ru']
        self.assertEqual(age(30), 'меньше минуты')
        self.assertEqual(age(60), '1 минуту')
        self.assertEqual(age(2 * 60), '2 минуты')
        self.assertEqual(age(5 * 60), '5 минут')
        self.assertEqual(age(3600), '1 час')
        self.assertEqual(age(2 * 3600 + 60), '2 часа 1 минуту')

    def test_russian_plurals(self):
        plural = self._namespace()['_szov_plural']
        self.assertEqual(plural(1, 'звонок', 'звонка', 'звонков'), 'звонок')
        self.assertEqual(plural(3, 'звонок', 'звонка', 'звонков'), 'звонка')
        self.assertEqual(plural(11, 'звонок', 'звонка', 'звонков'), 'звонков')
        self.assertEqual(plural(21, 'звонок', 'звонка', 'звонков'), 'звонок')

    # --- расписание ---

    def test_broadcast_goes_out_every_hour(self):
        """Владелец перевёл отбивку с четырёх раз в сутки на каждый час."""
        ns = self._namespace()
        self.assertEqual(ns['_szov_broadcast_send_times'](),
                         [(hour, 0) for hour in range(24)])

    def test_broken_send_time_is_skipped_not_fatal(self):
        ns = self._namespace()
        ns['SZOV_BROADCAST_SEND_TIMES'] = '10:00, ерунда, 25:00, 23:55'
        self.assertEqual(ns['_szov_broadcast_send_times'](), [(10, 0), (23, 55)])


class SzovBroadcastWiringTests(unittest.TestCase):
    """Схема, эндпоинты, расписание, команда бота и панель настройки подключены."""

    @classmethod
    def setUpClass(cls):
        cls.api = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")
        cls.db = (source_cache.database_flat_path()).read_text(encoding="utf-8-sig")
        cls.view = (ROOT / "src" / "components" / "monitoring"
                    / "SzovWallboardView.jsx").read_text(encoding="utf-8-sig")
        cls.shared = (ROOT / "src" / "components" / "monitoring"
                      / "szovWallboardShared.js").read_text(encoding="utf-8-sig")

    def test_recipient_and_history_tables_exist(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS szov_wallboard_broadcast_chats", self.db)
        self.assertIn("CREATE TABLE IF NOT EXISTS szov_wallboard_broadcast_history", self.db)
        # режим получателя ограничен на уровне схемы, а не только формой
        self.assertIn("CHECK (mode IN ('always', 'deviations'))", self.db)
        for method in ("def get_szov_broadcast_chats", "def save_szov_broadcast_chat",
                       "def delete_szov_broadcast_chat",
                       "def get_szov_broadcast_history", "def list_bot_group_chats"):
            self.assertIn(method, self.db, method)

    def test_one_chat_is_one_row(self):
        """Дубль получателя = две отбивки в один чат.

        Ключ составной: направлений два, и одна группа вправе получать обе отбивки — но
        каждую по одному разу."""
        self.assertIn("PRIMARY KEY (direction, chat_id)", self.db)
        self.assertIn("ON CONFLICT (direction, chat_id) DO UPDATE SET", self.db)

    def test_direction_is_a_second_key_and_migrates_the_live_table(self):
        """Боевая таблица заводилась с ключом из одного chat_id — перевод обязан быть в схеме,
        иначе ON CONFLICT (direction, chat_id) упадёт на первом сохранении."""
        self.assertIn("ADD COLUMN IF NOT EXISTS direction VARCHAR(16) NOT NULL DEFAULT 'osnova'",
                      self.db)
        self.assertIn("ADD PRIMARY KEY (direction, chat_id)", self.db)
        # Направления прибывают («Табло ОП» 16.09.2026, «Тез КЦ» 22.09.2026, «Табло ОП · Чат»
        # 25.09.2026): список в ограничении растёт, и прежнее ограничение на проде снимается
        # миграцией, а не остаётся навсегда. Ищет она старое по отсутствию САМОГО СВЕЖЕГО ключа.
        self.assertIn("CHECK (direction IN ('osnova', 'chat', 'op', 'tez', 'op_chat'))", self.db)
        self.assertIn("position('''op_chat''' IN pg_get_constraintdef(oid)) = 0", self.db)
        self.assertIn("DROP CONSTRAINT szov_wallboard_broadcast_chats_direction", self.db)
        # Под SAVEPOINT: весь _init_db — одна транзакция, и упавшая смена ключа откатила бы
        # инициализацию всей схемы, то есть уронила бы приложение ради одной таблицы.
        self.assertIn('cursor.execute("SAVEPOINT sp_szov_broadcast_direction")', self.db)
        self.assertIn('cursor.execute("ROLLBACK TO SAVEPOINT sp_szov_broadcast_direction")',
                      self.db)

    def test_single_chat_setting_is_migrated_exactly_once(self):
        """Переезд с singleton на список: удалённый получатель не должен воскресать
        на каждом рестарте, поэтому миграция помечается флагом."""
        self.assertIn("ADD COLUMN IF NOT EXISTS chats_migrated BOOLEAN NOT NULL DEFAULT FALSE",
                      self.db)
        self.assertIn("INSERT INTO szov_wallboard_broadcast_chats", self.db)
        self.assertIn("WHERE id = 1 AND chat_id IS NOT NULL AND NOT chats_migrated", self.db)
        self.assertIn("SET chats_migrated = TRUE", self.db)

    def test_enabling_without_a_chat_is_rejected(self):
        self.assertIn('raise ValueError("Не выбран чат для отбивки")', self.db)

    def test_endpoints_are_registered_and_guarded(self):
        self.assertIn("@app.route('/api/szov_wallboard/broadcast', methods=['GET', 'POST', 'DELETE', 'OPTIONS'])", self.api)
        self.assertIn("@app.route('/api/szov_wallboard/broadcast_test', methods=['POST', 'OPTIONS'])", self.api)
        # табло + настройка + тестовая отправка закрыты одним и тем же гейтом
        self.assertIn("@app.route('/api/szov_wallboard/broadcast_preview', methods=['GET', 'OPTIONS'])", self.api)
        # журнал нарушений перерывов смотрят те же, кто смотрит табло, — гейт табло
        self.assertIn("@app.route('/api/szov_wallboard/break_violations', methods=['GET', 'OPTIONS'])", self.api)
        # статус чатника с табло (09.12.2026) меняют те же, кто смотрит табло, — гейт табло
        self.assertIn("@app.route('/api/szov_wallboard/chat_status', methods=['POST', 'OPTIONS'])", self.api)
        # оба табло (линия и чаты), выгрузка показателей чатов, журнал перерывов и статус чатника —
        # на своём гейте, вся отбивка (настройка, предпросмотр, отправка) — на строгом
        self.assertEqual(self.api.count("requester_id, err = _szov_wallboard_guard()"), 5)
        self.assertEqual(self.api.count("requester_id, err = _szov_broadcast_guard()"), 3)

    def test_preview_never_sends_anything(self):
        """Предпросмотр нужен, чтобы проверить шрифт и вид, не тревожа рабочий чат."""
        pattern = r"def api_szov_wallboard_broadcast_preview.*?(?=@app\.route)"
        block = re.search(pattern, self.api, flags=re.DOTALL).group(0)
        self.assertNotIn("send_media_group", block)
        self.assertNotIn("send_message", block)
        self.assertIn("font_path", block)

    def test_schedule_is_registered_from_the_configured_times(self):
        self.assertIn("for _hour, _minute in _szov_broadcast_send_times():", self.api)
        self.assertIn("szov_broadcast_job,", self.api)
        self.assertIn("id=f'szov_wallboard_broadcast_{_hour:02d}{_minute:02d}'", self.api)
        self.assertIn("timezone=ZoneInfo(SZOV_BROADCAST_TIMEZONE)", self.api)

    RUN_JOB_RE = r"async def _szov_broadcast_run_job\(.*?(?=\nasync def szov_broadcast_job)"

    def test_scheduled_send_collects_once_for_all_recipients(self):
        """Сбор данных один на всех, отправка — по чатам: прокси Oktell низкоконкурентный, а
        квота Chat2Desk общая на компанию. Обход у направлений ОДИН — копии быть не должно."""
        block = re.search(self.RUN_JOB_RE, self.api, flags=re.DOTALL).group(0)
        # Сбор — один на срез получателей (у табло ОП срез — группа), а не на каждый чат;
        # у направлений без групп срез один, и сбор по-прежнему один на всех.
        self.assertEqual(block.count("prepare(group_id=group_id)"), 1)
        self.assertEqual(block.count("else prepare())"), 1)
        self.assertIn("for chat in targets:", block)
        self.assertIn("await _szov_broadcast_deliver(int(chat['chat_id']), text, media)", block)
        self.assertEqual(self.api.count("for chat in targets:"), 1)

    def test_both_directions_are_scheduled_from_their_own_times(self):
        """У чатов своя джоба и своё расписание: источник другой, а получателей может не быть
        вовсе — тогда джоба выходит сразу и Chat2Desk не дёргает."""
        for job in ("async def szov_broadcast_job():", "async def szov_chat_broadcast_job():"):
            self.assertIn(job, self.api, job)
        self.assertIn("prepare=_szov_broadcast_prepare", self.api)
        self.assertIn("prepare=_szov_chat_broadcast_prepare", self.api)
        self.assertIn("for _hour, _minute in _szov_chat_broadcast_send_times():", self.api)
        self.assertIn("id=f'szov_chat_wallboard_broadcast_{_hour:02d}{_minute:02d}'", self.api)

    def test_break_scan_runs_before_the_broadcast_itself(self):
        """Журнал нарушений в iCore наполняется, даже когда отбивку никто не получает:
        разбор стоит в джобе ДО раннера, а тот выходит сразу, если получателей нет."""
        block = re.search(r"async def szov_broadcast_job\(\).*?(?=\n# ===)", self.api,
                          flags=re.DOTALL).group(0)
        self.assertLess(block.index("_szov_break_violations_scan"),
                        block.index("_szov_broadcast_run_job"))

    def test_each_direction_scans_its_own_source(self):
        """В общем раннере разбор запускался бы дважды, поэтому он у каждого направления свой:
        факт линии приезжает из Oktell, факт чата — из Chat2Desk, и путать их нельзя."""
        runner = re.search(r"async def _szov_broadcast_run_job\(.*?(?=\nasync def )", self.api,
                           flags=re.DOTALL).group(0)
        self.assertNotIn("break_violations_scan", runner)
        line_job = re.search(r"async def szov_broadcast_job\(\).*?(?=\n# ===)", self.api,
                             flags=re.DOTALL).group(0)
        self.assertIn("executor_pool, _szov_break_violations_scan", line_job)
        self.assertNotIn("_szov_chat_break_violations_scan", line_job)
        chat_job = re.search(r"async def szov_chat_broadcast_job\(\).*?(?=\n\n\n)", self.api,
                             flags=re.DOTALL).group(0)
        self.assertIn("executor_pool, _szov_chat_break_violations_scan", chat_job)
        self.assertNotIn("executor_pool, _szov_break_violations_scan", chat_job)

    def test_violations_are_marked_reported_only_after_a_successful_send(self):
        """Упавшая отправка не должна проглотить предупреждения молча."""
        runner = re.search(r"async def _szov_broadcast_run_job\(.*?(?=\nasync def )", self.api,
                           flags=re.DOTALL).group(0)
        self.assertIn("if delivered and on_delivered is not None:", runner)
        block = re.search(r"async def _szov_break_violations_mark_reported\(.*?(?=\nasync def )",
                          self.api, flags=re.DOTALL).group(0)
        self.assertIn("db.mark_szov_break_violations_reported", block)
        self.assertIn("on_delivered=_szov_break_violations_mark_reported", self.api)

    def test_scan_touches_oktell_once_per_run(self):
        """Разбор перерывов — ровно один запрос к прокси: он низкоконкурентный."""
        block = re.search(r"def _szov_break_violations_scan\(.*?(?=\ndef )", self.api,
                          flags=re.DOTALL).group(0)
        self.assertEqual(block.count("_oktell_query("), 1)

    def test_one_dead_chat_does_not_stop_the_rest(self):
        block = re.search(r"for chat in targets:.*?(?=\n    except Exception)", self.api,
                          flags=re.DOTALL).group(0)
        self.assertIn("не получил сообщение", block)

    def test_deviation_mode_is_silent_while_everything_is_within_norm(self):
        block = re.search(self.RUN_JOB_RE, self.api, flags=re.DOTALL).group(0)
        self.assertIn("notes = deviations(data)", block)
        self.assertIn("if chat.get('mode') != SZOV_BROADCAST_MODE_DEVIATIONS or notes", block)
        # Правило нормы у направлений своё, а гейт «писать или молчать» — один.
        self.assertIn("deviations=_szov_broadcast_deviations", self.api)
        self.assertIn("deviations=_szov_chat_broadcast_deviations", self.api)

    def test_manual_send_only_targets_a_configured_recipient(self):
        """Кнопка проверяет настроенную рассылку, а не пишет в произвольную группу."""
        block = re.search(r"def api_szov_wallboard_broadcast_test.*?(?=\n# ===)", self.api,
                          flags=re.DOTALL).group(0)
        self.assertIn("for chat in db.get_szov_broadcast_chats(direction)}", block)
        self.assertIn('return jsonify({"error": "Сначала выберите чат"}), 400', block)
        # Кнопка шлёт отбивку ТОГО направления, из которого её нажали; направлений три,
        # и неизвестное падает на «Линию» так же, как раньше.
        self.assertIn("SZOV_BROADCAST_DIRECTION_CHAT: _szov_chat_broadcast_send,", block)
        self.assertIn("SZOV_BROADCAST_DIRECTION_OP: _op_broadcast_send,", block)
        self.assertIn("}.get(direction, _szov_broadcast_send)", block)

    def test_bot_loop_is_captured_for_flask_triggered_sends(self):
        """Из потока Flask нельзя слать через чужой цикл — ссылку берём на старте бота."""
        # on_startup сейчас делает две вещи (цикл + меню), но цикл обязан запоминаться.
        # Запуск — через common/bot_polling.py: недоступный Telegram не роняет worker (26.11.2026).
        self.assertIn("bot_polling.start_polling(dp, skip_updates=True, on_startup=_on_bot_startup)", self.api)
        self.assertNotIn("executor.start_polling(", self.api)
        self.assertIn("await _capture_bot_loop(_dispatcher)", self.api)
        self.assertIn("async def _capture_bot_loop", self.api)
        self.assertIn("asyncio.run_coroutine_threadsafe(send(int(chat_id)), loop)", self.api)

    def test_command_for_arbitrary_time_exists(self):
        self.assertIn("@dp.message_handler(commands=['tablo'])", self.api)
        self.assertIn("async def szov_wallboard_command", self.api)
        self.assertIn("hour_to = int(match.group(1))", self.api)

    def test_incoming_excludes_greeting_drops_everywhere(self):
        """Входящие — только дошедшие до очереди, и на экране, и в картинке отбивки."""
        self.assertIn("f\"{totals['served']}/{totals['arrived']}\"", self.api)
        self.assertNotIn("totals['total']}\"", self.api)
        self.assertIn("secondary: formatInt(today.arrived)", self.shared)

    def test_images_fail_loudly_without_a_cyrillic_font(self):
        """Встроенный шрифт Pillow не умеет кириллицу — молча рисовать квадратики нельзя."""
        self.assertIn("_SZOV_FONT_CANDIDATES", self.api)
        self.assertIn("На сервере нет шрифта с кириллицей", self.api)

    def test_broadcast_survives_image_failure(self):
        """Цифры важнее картинок: без картинок текст всё равно уходит."""
        self.assertIn("отправляю текстом", self.api)
        self.assertIn("await bot.send_message(chat_id, text, parse_mode='HTML')", self.api)

    def test_settings_live_in_a_modal_behind_a_header_button(self):
        """Табло смотрят, а не настраивают: на экране остаётся кнопка, форма — в модалке."""
        self.assertIn("const BroadcastModal = ", self.view)
        self.assertNotIn("const BroadcastPanel = ", self.view)
        self.assertIn("<IosModal", self.view)
        self.assertIn("/api/szov_wallboard/broadcast", self.view)
        self.assertIn("Кто менял", self.view)
        self.assertIn("const [broadcastOpen, setBroadcastOpen] = useState(false);", self.view)

    def test_broadcast_button_follows_the_refresh_button(self):
        """Кнопка отбивки вставляется в общую шапку между «Обновить» и «На весь экран» — и
        теперь у ОБОИХ направлений: форма одна, различается только `direction`."""
        header = self.view[self.view.index("Обновить\n"):self.view.index("На весь экран")]
        self.assertIn("{children}", header)
        # Кнопка вместе с модалкой живут одним компонентом: второй копии в файле нет.
        self.assertEqual(self.view.count("const BroadcastControls = "), 1)
        self.assertEqual(self.view.count("setBroadcastOpen(true)"), 1)
        for section, following in (("const LineWallboard =", "const ChatWallboard ="),
                                   ("const ChatWallboard =",
                                    "export default function SzovWallboardView")):
            block = self.view[self.view.index(section):self.view.index(following)]
            self.assertIn("<BroadcastControls", block, section)

    def test_recipient_row_offers_both_modes_and_removal(self):
        self.assertIn("{ key: 'always'", self.view)
        self.assertIn("{ key: 'deviations'", self.view)
        self.assertIn("<ModeSwitch", self.view)
        self.assertIn("save('DELETE', { chat_id: item.chat_id }", self.view)

    def test_broadcast_is_hidden_from_everyone_but_the_head(self):
        """СВ отдела табло видит, но настройку отбивки — нет; та же граница, что на бэкенде."""
        app = (ROOT / "src" / "App.jsx").read_text(encoding="utf-8-sig")
        self.assertIn("const canManageSzovBroadcastForUser = ", app)
        self.assertIn("canManageBroadcast={canManageSzovBroadcastForUser(user)}", app)
        # СВ проходит в canAccessSzovWallboardForUser, но не в canManageSzovBroadcastForUser
        manage = app[app.index("const canManageSzovBroadcastForUser = "):]
        manage = manage[:manage.index("};")]
        self.assertNotIn("isSupervisorRole", manage)
        # Линия Oktell, линия FreePBX (12.2026) и чат закрыты одним и тем же пропом, а модалка идёт
        # через портал.
        self.assertEqual(self.view.count("{canManageBroadcast ? ("), 3)
        controls = self.view[self.view.index("const BroadcastControls = "):
                             self.view.index("/** Само табло.")]
        self.assertIn("createPortal(", controls)

    def test_a_chat_cannot_be_added_twice(self):
        """Дубль в списке — две одинаковые отбивки в одну группу."""
        self.assertIn("const taken = new Set(recipients.map((item) => String(item.chat_id)));",
                      self.view)



class SzovBroadcastRecipientTests(unittest.TestCase):
    """Нормализация получателей отбивки: методы Database гоняем с поддельным курсором.

    database.py на Windows не импортируется (time.tzset), поэтому берём методы из AST —
    тот же приём, что в SzovShiftGroupingTests."""

    @classmethod
    def setUpClass(cls):
        source = (source_cache.database_flat_path()).read_text(encoding="utf-8-sig")
        tree = source_cache.parse(source)
        db_class = next(node for node in tree.body
                        if isinstance(node, ast.ClassDef) and node.name == "Database")
        wanted = {'save_szov_broadcast_chat', 'delete_szov_broadcast_chat',
                  '_log_szov_broadcast_change', '_szov_broadcast_direction',
                  '_szov_broadcast_group'}
        nodes = [ast.FunctionDef(name=item.name, args=item.args, body=item.body,
                                 decorator_list=[], returns=None, type_comment=None,
                                 type_params=[])
                 for item in db_class.body
                 if isinstance(item, ast.FunctionDef) and item.name in wanted]
        module = ast.Module(body=nodes, type_ignores=[])
        ast.fix_missing_locations(module)
        # Маркер «группу не прислали» — один объект на оба метода, как в модуле.
        ns = {'json': json, '_UNSET_GROUP': object()}
        exec(compile(module, "<broadcast>", "exec"), ns)
        cls.methods = {name: ns[name] for name in wanted}

    def _fake_db(self, rows=(), deleted_row=None):
        methods = self.methods
        recorded = []

        class FakeCursor:
            def execute(self, sql, params=None):
                recorded.append((' '.join(sql.split()), params))
                self._last = sql

            def fetchone(self):
                return deleted_row if 'DELETE' in self._last else None

        class FakeDb:
            SZOV_BROADCAST_MODES = ('always', 'deviations')
            SZOV_BROADCAST_DIRECTIONS = ('osnova', 'chat', 'op')
            SZOV_BROADCAST_DIRECTION_DEFAULT = 'osnova'
            SZOV_BROADCAST_GROUP_DIRECTIONS = ('op',)

            @contextlib.contextmanager
            def _get_cursor(self):
                yield FakeCursor()

            def get_szov_broadcast_chats(self, direction=None):
                return [dict(row) for row in rows]

        for name, fn in methods.items():
            setattr(FakeDb, name, fn)
        return FakeDb(), recorded

    @staticmethod
    def _insert(recorded):
        return next(params for sql, params in recorded
                    if sql.startswith('INSERT INTO szov_wallboard_broadcast_chats'))

    @staticmethod
    def _audit(recorded):
        return next(params for sql, params in recorded
                    if 'broadcast_history' in sql)

    EXISTING = {'chat_id': -100123, 'chat_title': 'Руководство', 'mode': 'deviations',
                'is_enabled': True, 'updated_by': 7, 'updated_by_name': None, 'updated_at': None}

    def test_new_recipient_is_written_as_given(self):
        db, recorded = self._fake_db()
        db.save_szov_broadcast_chat({'chat_id': '-100123', 'chat_title': 'Руководство',
                                     'mode': 'deviations'}, user_id=7)
        self.assertEqual(self._insert(recorded),
                         ('osnova', -100123, 'Руководство', 'deviations', True, None, 7))
        self.assertIn('"action": "added"', self._audit(recorded)[1])

    def test_mode_switch_keeps_title_and_toggle(self):
        """Форма шлёт точечные патчи: пришёл только режим — остальное трогать нельзя."""
        db, recorded = self._fake_db(rows=[self.EXISTING])
        db.save_szov_broadcast_chat({'chat_id': -100123, 'mode': 'always'}, user_id=9)
        self.assertEqual(self._insert(recorded),
                         ('osnova', -100123, 'Руководство', 'always', True, None, 9))
        self.assertIn('"action": "changed"', self._audit(recorded)[1])

    def test_toggle_keeps_the_mode(self):
        db, recorded = self._fake_db(rows=[self.EXISTING])
        db.save_szov_broadcast_chat({'chat_id': -100123, 'is_enabled': False}, user_id=9)
        self.assertEqual(self._insert(recorded),
                         ('osnova', -100123, 'Руководство', 'deviations', False, None, 9))

    # --- направления ---

    def test_direction_defaults_to_the_line(self):
        """Старый бандл фронта о направлениях не знает: без параметра настраивается «Линия»."""
        db, recorded = self._fake_db()
        db.save_szov_broadcast_chat({'chat_id': -1, 'chat_title': 'Ч'}, user_id=1)
        self.assertEqual(self._insert(recorded)[0], 'osnova')

    def test_chat_direction_is_written_as_its_own_row(self):
        """Одна группа вправе получать обе отбивки: ключ составной, строки независимы."""
        db, recorded = self._fake_db()
        db.save_szov_broadcast_chat({'chat_id': -100123, 'chat_title': 'Руководство'},
                                    user_id=7, direction='chat')
        self.assertEqual(self._insert(recorded)[:2], ('chat', -100123))
        self.assertEqual(self._audit(recorded)[2], 'chat')

    def test_direction_travels_with_the_removal_and_its_audit(self):
        db, recorded = self._fake_db(deleted_row=('Руководство', 'always'))
        db.delete_szov_broadcast_chat(-100123, user_id=9, direction='chat')
        delete = next(params for sql, params in recorded if sql.startswith('DELETE'))
        self.assertEqual(delete, ('chat', -100123))
        self.assertEqual(self._audit(recorded)[2], 'chat')

    def test_unknown_direction_is_rejected(self):
        """Иначе строка не прошла бы CHECK и запрос упал бы уже в БД."""
        db, _ = self._fake_db()
        with self.assertRaises(ValueError):
            db.save_szov_broadcast_chat({'chat_id': -1}, direction='видео')

    def test_missing_chat_is_rejected(self):
        db, _ = self._fake_db()
        for payload in ({}, {'chat_id': None}, {'chat_id': ''}, {'chat_id': 'абв'}):
            with self.assertRaises(ValueError, msg=payload):
                db.save_szov_broadcast_chat(payload)

    def test_unknown_mode_is_rejected(self):
        """Иначе строка не прошла бы CHECK и запрос упал бы уже в БД."""
        db, _ = self._fake_db()
        with self.assertRaises(ValueError):
            db.save_szov_broadcast_chat({'chat_id': -1, 'mode': 'иногда'})

    def test_removal_is_audited(self):
        db, recorded = self._fake_db(deleted_row=('Руководство', 'deviations'))
        db.delete_szov_broadcast_chat(-100123, user_id=9)
        self.assertIn('"action": "removed"', self._audit(recorded)[1])

    def test_removing_a_chat_that_was_not_there_writes_nothing(self):
        db, recorded = self._fake_db(deleted_row=None)
        db.delete_szov_broadcast_chat(-999, user_id=9)
        self.assertEqual([sql for sql, _ in recorded if 'broadcast_history' in sql], [])

    def test_op_recipient_stores_its_group(self):
        """Табло ОП: чату можно выбрать группу — «Основа» получает показатели «Основы»."""
        db, recorded = self._fake_db()
        db.save_szov_broadcast_chat({'chat_id': -100123, 'chat_title': 'Основа',
                                     'mode': 'always', 'group_id': 36}, user_id=7, direction='op')
        self.assertEqual(self._insert(recorded), ('op', -100123, 'Основа', 'always', True, 36, 7))

    def test_group_is_kept_when_only_the_toggle_is_sent(self):
        existing = dict(self.EXISTING, group_id=36)
        db, recorded = self._fake_db(rows=[existing])
        db.save_szov_broadcast_chat({'chat_id': -100123, 'is_enabled': False}, user_id=9,
                                    direction='op')
        self.assertEqual(self._insert(recorded)[5], 36, 'тумблер не сбрасывает группу')

    def test_line_ignores_a_group(self):
        """У «Линии» групп нет: прилетевшая группа не должна оседать в базе."""
        db, recorded = self._fake_db()
        db.save_szov_broadcast_chat({'chat_id': -100123, 'mode': 'always', 'group_id': 36}, user_id=7)
        self.assertIsNone(self._insert(recorded)[5])

    def test_audit_keeps_the_whole_recipient_list(self):
        """Снимок целиком: по истории видно, кому уходила отбивка на момент правки."""
        db, recorded = self._fake_db(rows=[self.EXISTING])
        db.save_szov_broadcast_chat({'chat_id': -100123, 'mode': 'always'}, user_id=9)
        stored = json.loads(self._audit(recorded)[1])
        self.assertEqual([chat['chat_id'] for chat in stored['chats']], [-100123])


class SzovShiftGroupingTests(unittest.TestCase):
    """Почасовые план/факт смен: тот же расчёт, что за разделом «Группировка по операторам»."""

    @classmethod
    def setUpClass(cls):
        source = (source_cache.database_flat_path()).read_text(encoding="utf-8-sig")
        tree = source_cache.parse(source)
        cls.db_class = next(node for node in tree.body
                            if isinstance(node, ast.ClassDef) and node.name == "Database")

    def _fn(self, name):
        """Достаёт статический метод Database и исполняет его отдельно."""
        node = next(item for item in self.db_class.body
                    if isinstance(item, ast.FunctionDef) and item.name == name)
        node = ast.FunctionDef(
            name=node.name, args=node.args, body=node.body,
            decorator_list=[], returns=None, type_comment=None, type_params=[],
        )
        module = ast.Module(body=[node], type_ignores=[])
        ast.fix_missing_locations(module)
        ns = {'datetime': datetime, 'date': __import__('datetime').date}
        exec(compile(module, "<shift>", "exec"), ns)
        return ns[name]

    # --- объединение интервалов ---

    def test_merge_does_not_count_overlaps_twice(self):
        merge = self._fn('_hourly_merge_minutes')
        self.assertEqual(merge([(0, 30), (20, 40)]), 40)
        self.assertEqual(merge([(0, 10), (20, 30)]), 20)
        self.assertEqual(merge([]), 0)
        self.assertEqual(merge([(10, 10)]), 0)

    # --- раскладка лота по суткам ---

    def test_day_shift_lands_in_its_own_day(self):
        parts = self._fn('_hourly_lot_parts_for_date')
        lot = {'shift_date': '2026-08-04', 'start_time': '09:00', 'end_time': '18:00'}
        self.assertEqual(parts(lot, '2026-08-04'), [(540, 1080)])
        self.assertEqual(parts(lot, '2026-08-05'), [])

    def test_night_shift_tail_falls_into_the_next_day(self):
        """Ночная смена приходит с датой начала — хвост должен попасть в следующие сутки."""
        parts = self._fn('_hourly_lot_parts_for_date')
        lot = {'shift_date': '2026-08-04', 'start_time': '22:00', 'end_time': '06:00'}
        self.assertEqual(parts(lot, '2026-08-04'), [(1320, 1440)])
        self.assertEqual(parts(lot, '2026-08-05'), [(0, 360)])

    def test_source_minutes_win_over_times(self):
        parts = self._fn('_hourly_lot_parts_for_date')
        lot = {'shift_date': '2026-08-04', 'start_time': '09:00', 'end_time': '18:00',
               'source_start_minute': 600, 'source_end_minute': 1200}
        self.assertEqual(parts(lot, '2026-08-04'), [(600, 1200)])

    def test_broken_lot_is_skipped(self):
        parts = self._fn('_hourly_lot_parts_for_date')
        self.assertEqual(parts({'shift_date': '', 'start_time': '09:00', 'end_time': '18:00'}, '2026-08-04'), [])
        self.assertEqual(parts({'shift_date': '2026-08-04'}, '2026-08-04'), [])

    # --- перевод времени сегмента в минуты суток ---

    def test_segment_minutes_are_relative_to_the_target_day(self):
        to_minutes = self._fn('_hourly_iso_to_minutes')
        day = __import__('datetime').date(2026, 8, 4)
        self.assertEqual(to_minutes('2026-08-04T09:30:00', day), 570)
        self.assertEqual(to_minutes('2026-08-05T00:15:00', day), 1455)
        self.assertIsNone(to_minutes('', day))
        self.assertIsNone(to_minutes('не дата', day))


class SzovShiftColumnsWiringTests(unittest.TestCase):
    """Колонки смен в таблице отбивки и их источник."""

    @classmethod
    def setUpClass(cls):
        cls.api = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")
        cls.db = (source_cache.database_flat_path()).read_text(encoding="utf-8-sig")

    def test_four_shift_columns_are_in_the_table(self):
        titles = re.findall(r"\('(\w+)', '([^']+)', \d+\)", self.api)
        keys = [key for key, _title in titles]
        for key in ('forecast', 'planned', 'fact', 'delta'):
            self.assertIn(key, keys, key)
        self.assertIn("'Прогноз\\nсмен'", self.api)
        self.assertIn("'Запланировано\\nсмен'", self.api)
        self.assertIn("'Факт\\nсмен'", self.api)
        self.assertIn("'Разница факта\\nот прогноза'", self.api)

    def test_delta_is_fact_minus_forecast(self):
        """Правило владельца: разница считается от прогноза, а не от плана."""
        self.assertIn("delta = None if forecast is None or fact is None else fact - forecast", self.api)

    def test_missing_shift_data_shows_a_dash_not_a_zero(self):
        """Ноль смен и «нет данных» — разные вещи, путать их в отчёте нельзя."""
        self.assertIn("'forecast': '—' if forecast is None else str(forecast)", self.api)
        self.assertIn("'fact': '—' if fact is None else str(fact)", self.api)

    def test_shortfall_is_red(self):
        self.assertIn("key == 'delta' and delta is not None and delta < 0", self.api)

    def test_plan_and_fact_come_from_one_backend_calculation(self):
        self.assertIn("def get_hourly_shift_grouping", self.db)
        self.assertIn("def get_hourly_shift_grouping_range", self.db)
        # Отбивка и «Биллинг Oktell → Группировка» берут смены из одного расчёта за период.
        self.assertIn("grouping = db.get_hourly_shift_grouping_range(\n"
                      "            start_day, end_day, _szov_wallboard_department_id())", self.api)
        self.assertIn("return _szov_shift_rows_for_range(day, day).get(day_iso) or {}", self.api)

    def test_on_shift_rule_matches_the_section(self):
        """«На смене» — всё, кроме отключения: перерыв и тренинг сменой считаются."""
        self.assertIn("_HOURLY_NOT_ON_SHIFT_STATUS_KEYS", self.db)
        for key in ("'выключен'", "'нет на месте'", "'нет статуса'"):
            self.assertIn(key, self.db, key)
        self.assertIn("_HOURLY_FACT_MIN_MINUTES = 30", self.db)
        # перерыв/перезвон/тренинг в список исключений попасть НЕ должны
        block = re.search(r"_HOURLY_NOT_ON_SHIFT_STATUS_KEYS = \{.*?\}", self.db, flags=re.DOTALL).group(0)
        for present in ("перерыв", "перезвон", "тренинг"):
            self.assertNotIn(present, block, present)

    def test_hours_without_status_data_are_not_reported_as_zero(self):
        """Синк статусов отстаёт; «0 на смене» и «данных ещё нет» путать нельзя."""
        self.assertIn("data_until_minute", self.db)
        self.assertIn("'fact': len(fact_by_hour[hour]) if has_data else None", self.db)
        self.assertIn("has_data = data_until_minute >= hour * 60 + self._HOURLY_FACT_MIN_MINUTES", self.db)

    def test_chat_managers_are_excluded_from_fact(self):
        self.assertIn("CALCULATION_MODEL_CHAT_MANAGER", self.db)

    def test_shifts_only_diagnostic_does_not_touch_oktell(self):
        """Сверять план/факт с разделом надо и когда прокси Oktell лежит."""
        block = re.search(r"if \(request\.args\.get\('shifts_only'\).*?return jsonify\(\{\"date\".*?\]\}\)",
                          self.api, flags=re.DOTALL).group(0)
        self.assertNotIn("_szov_broadcast_collect", block)
        self.assertNotIn("_oktell_query", block)

if __name__ == "__main__":
    unittest.main()
