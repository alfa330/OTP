# -*- coding: utf-8 -*-
"""Переоценку по одобренному запросу выполняет любой СВ отдела оператора, не только подавший запрос.

03.12.2026 оценщик чатов получал «Only admins or the approved supervisor can perform
re-evaluations». «Переоценить» после одобрения журнал показывает каждому СВ, который видит
оценку (с 15.06.2026 СВ видит весь свой отдел), а сервер пускал только СВ, подавшего запрос,
или СВ, закреплённого за оператором. Теперь хватает одобренного запроса и доступа к оператору.
Без одобренного запроса СВ по-прежнему не переоценивает, СВ чужого отдела — тоже.

Ручка настоящая (call_evaluation.routes через Flask test client), база — заглушка: модуль
`database` подменён, как в test_reevaluation_request_once_postgres.py. Люди выдуманы.
"""
import contextlib
import inspect
import sys
import types
from unittest import mock

import pytest

CALL = 101
OPERATOR, SV_OWN, SV_EVALUATOR, SV_OTHER_DEPT, ADMIN, HEAD = 501, 502, 503, 504, 505, 506
DEPARTMENT, OTHER_DEPARTMENT = 7, 8
# id → (ФИО, роль, отдел). Оператор закреплён за SV_OWN; SV_EVALUATOR — СВ того же отдела,
# который оценивает чаты чужих операторов; HEAD — СВ по роли, но глава отдела.
USERS = {
    OPERATOR: ('Оператор Тестовый', 'operator', DEPARTMENT),
    SV_OWN: ('СВ Закреплённый', 'sv', DEPARTMENT),
    SV_EVALUATOR: ('СВ Оценщик', 'sv', DEPARTMENT),
    SV_OTHER_DEPT: ('СВ Другого Отдела', 'sv', OTHER_DEPARTMENT),
    ADMIN: ('Админ Тестовый', 'admin', None),
    HEAD: ('Глава Отдела', 'sv', DEPARTMENT),
}

APPROVED, PENDING, REJECTED, NO_REQUEST = (True, True), (True, False), (True, False), (False, False)


def _user_row(user_id):
    name, role, _department = USERS[user_id]
    supervisor_id = SV_OWN if role == 'operator' else None
    return (user_id, 9000 + user_id, name, role, None, None, supervisor_id)


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self.row = None

    def execute(self, sql, params=None):
        if 'sv_request' in sql:
            self.db.request_checks += 1
            self.row = self.db.request_row
        elif 'audio_path' in sql:
            self.row = (None,)
        else:
            raise AssertionError('неожиданный запрос: ' + sql)

    def fetchone(self):
        return self.row


class FakeDb:
    """Только то, что трогает ручка сохранения оценки."""

    def __init__(self, request_row):
        self.request_row = request_row  # (sv_request, sv_request_approved) прошлой версии
        self.request_checks = 0
        self.saved = []

    def get_user(self, id=None, name=None, telegram_id=None):
        for user_id, (user_name, _role, _department) in USERS.items():
            if id == user_id or name == user_name:
                return _user_row(user_id)
        return None

    def get_call_by_id(self, call_id):
        if call_id != CALL:
            return None
        return {'id': CALL, 'operator_id': OPERATOR, 'phone_number': '77000000000', 'audio_path': None}

    @contextlib.contextmanager
    def _get_cursor(self):
        yield FakeCursor(self)

    def add_call_evaluation(self, **kwargs):
        self.saved.append(kwargs)
        return 900 + len(self.saved)


def _access(call_operator_id, requester, requester_id):
    """Граница _ensure_call_access_for_requester: админ — все, остальные — свой отдел."""
    if requester[3] == 'admin':
        return True
    return USERS[requester_id][2] == USERS[call_operator_id][2]


def _load_routes():
    fake_database = types.ModuleType('database')
    fake_database.db = mock.MagicMock()
    with mock.patch.dict(sys.modules, {'database': fake_database}):
        sys.modules.pop('call_evaluation.routes', None)
        import call_evaluation.routes as routes
    sys.modules.pop('call_evaluation.routes', None)
    return routes


def _client(db, requester_id):
    from flask import Flask
    routes = _load_routes()
    routes.db = db
    params = inspect.signature(routes.build_call_evaluation_blueprint).parameters
    deps = {name: mock.MagicMock(name=name) for name in params}
    requester = _user_row(requester_id)
    deps.update(
        API_TOKEN='test-token',
        require_api_key=lambda fn: fn,
        _get_authenticated_requester=lambda: (requester_id, requester, None),
        _normalize_user_role=lambda role: str(role or '').strip().lower(),
        _is_admin_role=lambda role: role in ('admin', 'super_admin'),
        _is_supervisor_role=lambda role: role == 'sv',
        _headed_department_id=lambda user_id: DEPARTMENT if user_id == HEAD else None,
        _ensure_call_access_for_requester=_access,
    )
    app = Flask(__name__)
    app.register_blueprint(routes.build_call_evaluation_blueprint(**deps))
    return app.test_client()


def _reevaluate(db, requester_id, previous_version_id=CALL):
    form = {
        'evaluator': USERS[requester_id][0], 'operator': USERS[OPERATOR][0],
        'phone_number': '77000000000', 'appeal_date': '2026-12-02T10:00:00', 'score': '90',
        'comment': 'переоценка', 'month': '2026-12', 'is_draft': 'false',
        'scores': '["Correct"]', 'criterion_comments': '[""]', 'direction': '3',
        'is_correction': 'true',
    }
    if previous_version_id is not None:
        form['previous_version_id'] = str(previous_version_id)
    response = _client(db, requester_id).post('/api/call_evaluation', data=form)
    return response.status_code, response.get_json() or {}


@pytest.mark.parametrize('requester_id', [SV_EVALUATOR, SV_OWN])
def test_any_sv_of_operator_department_reevaluates_after_approval(requester_id):
    db = FakeDb(APPROVED)

    status, body = _reevaluate(db, requester_id)

    assert status == 200, body
    assert len(db.saved) == 1
    saved = db.saved[0]
    assert saved['is_correction'] is True
    assert str(saved['previous_version_id']) == str(CALL)
    assert saved['evaluator_id'] == requester_id and saved['operator_id'] == OPERATOR


@pytest.mark.parametrize('request_row', [NO_REQUEST, PENDING, REJECTED], ids=['none', 'pending', 'rejected'])
def test_sv_without_approved_request_is_refused_in_russian(request_row):
    db = FakeDb(request_row)

    status, body = _reevaluate(db, SV_EVALUATOR)

    assert status == 403
    assert 'одобренному запросу' in body['error']
    assert db.request_checks == 1
    assert db.saved == []


def test_sv_of_other_department_cannot_use_approved_request():
    db = FakeDb(APPROVED)

    status, _body = _reevaluate(db, SV_OTHER_DEPT)

    assert status == 403
    assert db.saved == []


def test_sv_correction_without_previous_version_is_refused():
    db = FakeDb(APPROVED)

    status, _body = _reevaluate(db, SV_EVALUATOR, previous_version_id=None)

    assert status == 403
    assert db.saved == []


@pytest.mark.parametrize('requester_id', [ADMIN, HEAD], ids=['admin', 'department_head'])
def test_admin_and_department_head_reevaluate_without_request(requester_id):
    db = FakeDb(NO_REQUEST)

    status, body = _reevaluate(db, requester_id)

    assert status == 200, body
    assert db.request_checks == 0
    assert len(db.saved) == 1 and db.saved[0]['is_correction'] is True
