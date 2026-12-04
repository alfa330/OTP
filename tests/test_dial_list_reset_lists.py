# -*- coding: utf-8 -*-
"""Ручки «Сбросить список» (владелец, 04.12.2026: «надо добавить возможность сбросить операторам их текущий
список»): кто их видит, что уходит в сервис, что отбивается до сервиса. Сам сброс — на настоящем PostgreSQL в
test_dial_list_reset_lists_postgres.py. Люди выдуманы."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dial_list import routes as dial_routes  # noqa: E402

OWN, FOREIGN = 1, 1954
LISTS = f'/api/dial_list/departments/{OWN}/operators/lists'
RESET = LISTS + '/reset'


class _Svc:
    def __init__(self, scope=None):
        self.scope = scope
        self.calls = []

    def manager_scope(self, is_admin, heads, login=None, supervisor_department_code=None, **extra):
        return self.scope

    def operator_lists(self, department_id):
        self.calls.append(('lists', department_id))
        return {"department_id": department_id, "operators": [{"operator_id": 7, "operator_name": 'Оператор',
                                                               "in_hand": 3}], "in_hand": 3}

    def reset_operator_lists(self, department_id, user_ids=None, all_operators=False, changed_by=None):
        self.calls.append(('reset', department_id, user_ids, all_operators, changed_by))
        return {"department_id": department_id, "released_rows": 3, "kept_rows": 0, "operators": []}


def _client(svc, role='admin'):
    import flask
    requester = (5, 'Руководитель', 'x', role, None, None, None, 'boss')
    bp = dial_routes.build_dial_list_blueprint(
        db=None, require_api_key=lambda fn: fn, build_cors_preflight_response=lambda: ('', 204),
        resolve_requester=lambda: (5, requester, None), is_admin_role=lambda r: r == 'admin',
        headed_department_ids=lambda rid: [], service=svc)
    app = flask.Flask('dial_list_reset_lists_test')
    app.register_blueprint(bp)
    return app.test_client()


class ResetListsRouteTests(unittest.TestCase):
    def test_lists_and_reset_reach_the_service_with_the_requester(self):
        svc = _Svc()
        client = _client(svc)
        body = client.get(LISTS).get_json()
        self.assertEqual((body["status"], body["in_hand"]), ('success', 3))
        resp = client.post(RESET, json={"user_ids": [7, 8]})
        self.assertEqual((resp.status_code, resp.get_json()["released_rows"]), (200, 3))
        client.post(RESET, json={"all": True})
        self.assertEqual(svc.calls, [('lists', OWN), ('reset', OWN, [7, 8], False, 5), ('reset', OWN, None, True, 5)])

    def test_all_is_only_a_real_true_and_user_ids_only_a_list(self):
        svc = _Svc()
        client = _client(svc)
        client.post(RESET, json={"all": 'true', "user_ids": [7]})
        self.assertEqual(svc.calls[-1], ('reset', OWN, [7], False, 5))
        for bad in ('7', 7, {"id": 7}):
            resp = client.post(RESET, json={"user_ids": bad})
            self.assertEqual((resp.status_code, resp.get_json()), (400, {"error": "user_ids: список"}), bad)
        self.assertEqual(len(svc.calls), 1)

    def test_manager_of_another_department_gets_nothing(self):
        svc = _Svc(scope=[FOREIGN])
        client = _client(svc, role='operator')
        for resp in (client.get(LISTS), client.post(RESET, json={"all": True})):
            self.assertEqual((resp.status_code, resp.get_json()), (403, {"error": "Это не ваш отдел"}))
        self.assertEqual(svc.calls, [])

    def test_preflight_is_answered_without_the_service(self):
        svc = _Svc(scope=[])
        client = _client(svc, role='operator')
        self.assertEqual(client.open(RESET, method='OPTIONS').status_code, 204)
        self.assertEqual(svc.calls, [])


if __name__ == '__main__':
    unittest.main()
