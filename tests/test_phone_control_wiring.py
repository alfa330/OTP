# -*- coding: utf-8 -*-
"""Пульс iCORE Phone в монолите: ручка событий статуса не пишет события вытесненного компьютера, права
руководителя — по отделу оператора. Код монолита исполняется вырезанными функциями (source_cache), без импорта
bot_schedule2."""
import ast
import unittest
from pathlib import Path

from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]
BOT_PATH = ROOT / 'bot_schedule2.py'


def _function_source(name):
    node = source_cache.function_node(BOT_PATH, name)
    return ast.get_source_segment(source_cache.read(BOT_PATH), node)


def _function(name, namespace):
    node = source_cache.function_copy(BOT_PATH, name)
    node.decorator_list = []
    module = ast.Module(body=[node], type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, str(BOT_PATH), 'exec'), namespace)
    return namespace[name]


class StatusEventGateTests(unittest.TestCase):
    def test_gate_runs_before_the_event_is_written(self):
        body = _function_source('operator_status_event_endpoint')
        gate_at = body.index('_phone_control_device_gate.device_gate(')
        self.assertLess(gate_at, body.index('db.append_operator_status_event('))
        # Момент события — тот же, что уйдёт в часы: вытесненному пускаем только историю до вытеснения.
        self.assertIn('db, requester_id, device_header, event_at_value)', body)
        self.assertIn("request.headers.get('X-ICore-Device')", body)
        self.assertIn('_phone_control_device_gate.replaced_payload(replaced)), 409', body)
        # Старый телефон (без заголовка) идёт прежним путём: до шлюза дело не доходит.
        self.assertIn('if device_header and _phone_control_device_gate is not None:', body)

    def test_blueprints_are_registered_with_department_rights(self):
        text = source_cache.read(BOT_PATH)
        self.assertIn('_phone_control_routes.build_phone_control_blueprints(', text)
        self.assertIn('can_control=_phone_control_can_control', text)
        self.assertIn('allowed_ids=_phone_control_allowed_ids', text)
        self.assertIn('_phone_control_schema.ensure_schema(db)', text)


class _Cursor:
    def __init__(self, departments):
        self.departments = departments
        self.rows = []

    def execute(self, sql, params):
        ids = params[0]
        self.rows = [(user_id, self.departments.get(user_id)) for user_id in ids]

    def fetchall(self):
        return self.rows


class _Db:
    def __init__(self, departments, headed=None):
        self.departments = departments
        self.headed = headed or {}

    def get_headed_departments_for_user(self, user_id):
        return [{'id': d} for d in self.headed.get(user_id, [])]

    def get_user_department_id(self, user_id):
        return self.departments.get(user_id)

    def _get_cursor(self):
        db = self

        class _Ctx:
            def __enter__(self_inner):
                return _Cursor(db.departments)

            def __exit__(self_inner, *exc):
                return False
        return _Ctx()


class AllowedIdsTests(unittest.TestCase):
    """Кто вправе управлять чьим телефоном: глобальный админ — всеми, глава — своих отделов, СВ — своего."""

    DEPARTMENTS = {1: 560, 2: 560, 3: 367, 50: 560, 60: 367, 70: None}

    def _allowed(self, requester_id, role, ids, global_admin=False, headed=None):
        import logging
        namespace = {
            'db': _Db(self.DEPARTMENTS, headed),
            'logging': logging,
            '_normalize_user_role': lambda role: role,
            '_is_global_admin_requester': lambda role, rid: global_admin,
            '_is_supervisor_role': lambda role: role == 'sv',
        }
        fn = _function('_phone_control_allowed_ids', namespace)
        return fn(requester_id, (requester_id, 'Имя', 'login', role), ids)

    def test_global_admin_controls_everyone_but_himself(self):
        self.assertEqual(self._allowed(99, 'admin', [1, 2, 3, 99], global_admin=True), {1, 2, 3})

    def test_supervisor_controls_only_own_department(self):
        self.assertEqual(self._allowed(50, 'sv', [1, 2, 3, 50]), {1, 2})

    def test_head_controls_every_headed_department(self):
        self.assertEqual(self._allowed(70, 'admin', [1, 3], headed={70: [560, 367]}), {1, 3})
        self.assertEqual(self._allowed(70, 'admin', [1, 3], headed={70: [367]}), {3})

    def test_operator_controls_nobody(self):
        self.assertEqual(self._allowed(2, 'operator', [1, 3]), set())

    def test_garbage_ids_give_nothing(self):
        self.assertEqual(self._allowed(50, 'sv', ['x']), set())
        self.assertEqual(self._allowed(50, 'sv', []), set())


if __name__ == '__main__':
    unittest.main()
