"""«Посмотреть как» (view_as/): правила сеанса, ручки на подставной базе и проводка в монолите.

Монолит не импортируется: его функции грузятся из исходника (как в test_wazzup_embed_wiring.py),
а проводка сверяется по тексту. Запрет записи в настоящем Postgres — test_view_as_postgres.py.
"""
import json
import re
import types
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from flask import Flask, g, jsonify

from tests.test_wazzup_chat_access import APP_SOURCE, BOT_SOURCE, _load
from view_as import routes, schema, scope

SUPER = (1, None, 'Суперадминов Сергей', 'super_admin') + (None,) * 7 + ('working',)
OTHER_SUPER = (2, None, 'Вторых Суперадмин', 'super_admin') + (None,) * 7 + ('working',)
SV = (202, None, 'Супервайзерова Айгерим', 'sv') + (None,) * 7 + ('working',)
ADMIN = (313, None, 'Админова Алия', 'admin') + (None,) * 7 + ('working',)
FIRED = (500, None, 'Уволенный', 'operator') + (None,) * 7 + ('fired',)
USERS = {u[0]: u for u in (SUPER, OTHER_SUPER, SV, ADMIN, FIRED)}


# ── правила сеанса ────────────────────────────────────────────────────────────

def test_view_as_session_reads_but_never_writes():
    assert scope.refusal(scope.SCOPE, 'GET', '/api/tasks') is None
    assert scope.refusal(scope.SCOPE, 'HEAD', '/api/tasks') is None
    assert scope.refusal(scope.SCOPE, 'OPTIONS', '/api/tasks') is None
    for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        assert scope.refusal(scope.SCOPE, method, '/api/tasks') == (scope.READ_ONLY_CODE, scope.READ_ONLY_REFUSAL)
    # «Выйти везде» — тоже запись: просмотр не выкидывает сотрудника отовсюду.
    assert scope.refusal(scope.SCOPE, 'POST', '/api/auth/logout_all')[0] == scope.READ_ONLY_CODE
    # И новую ссылку из просмотра не взять.
    assert scope.refusal(scope.SCOPE, 'POST', '/api/admin/view_as')[0] == scope.READ_ONLY_CODE


def test_view_as_session_can_close_itself():
    for path in ('/api/logout', scope.END_PATH, scope.EXCHANGE_PATH):
        assert scope.refusal(scope.SCOPE, 'POST', path) is None


def test_private_data_is_closed_even_for_reading():
    for path in ('/api/tasks/notes', '/api/tasks/notes/5', '/api/wiki/ai/chats', '/api/wiki/ai/chats/7'):
        assert scope.refusal(scope.SCOPE, 'GET', path) == (scope.PRIVATE_CODE, scope.PRIVATE_REFUSAL)
    # Похожие, но рабочие пути не задеты.
    assert scope.refusal(scope.SCOPE, 'GET', '/api/tasks/notesheet') is None
    assert scope.refusal(scope.SCOPE, 'GET', '/api/wiki/articles/3') is None


def test_other_sessions_are_not_touched():
    for other in (None, '', 'crm_embed', 'video_tts'):
        assert scope.refusal(other, 'POST', '/api/tasks') is None
        assert scope.refusal(other, 'GET', '/api/tasks/notes') is None
        assert scope.database_read_only(other, '/api/tasks') is False


def test_database_is_read_only_except_closing_paths():
    assert scope.database_read_only(scope.SCOPE, '/api/tasks') is True
    assert scope.database_read_only(scope.SCOPE, '/api/wiki/articles/1') is True
    for path in scope.WRITE_PATHS:
        assert scope.database_read_only(scope.SCOPE, path) is False


def test_view_as_token_wins_over_cookie_of_the_super_admin():
    scopes = {'cookie-admin': None, 'header-view': scope.SCOPE, 'broken': None}
    assert scope.only_view_as_tokens(['cookie-admin', 'header-view'], scopes.get) == ['header-view']
    assert scope.only_view_as_tokens(['cookie-admin'], scopes.get) == ['cookie-admin']
    assert scope.only_view_as_tokens([], scopes.get) == []


def test_session_label_names_who_is_looking():
    label = scope.session_label('Суперадминов  Сергей', 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/131')
    assert label.startswith('icore-view-as (Суперадминов Сергей) Mozilla/5.0')
    assert scope.session_label('', None) == 'icore-view-as (суперадмин)'


def test_target_and_admin_rules():
    is_super = lambda role: role == 'super_admin'  # noqa: E731
    assert routes.admin_refusal(SUPER, is_super) is None
    assert routes.admin_refusal(SV, is_super)
    assert routes.admin_refusal(None, is_super)
    assert routes.target_refusal(SUPER, SV, is_super) is None
    assert routes.target_refusal(SUPER, ADMIN, is_super) is None
    assert routes.target_refusal(SUPER, None, is_super)[1] == 404
    assert routes.target_refusal(SUPER, FIRED, is_super)[1] == 400
    assert routes.target_refusal(SUPER, SUPER, is_super)[1] == 400
    assert routes.target_refusal(SUPER, OTHER_SUPER, is_super)[1] == 400


# ── ручки на подставной базе ──────────────────────────────────────────────────

class FakeCursor:
    def __init__(self, store):
        self.store = store
        self._result = None

    def execute(self, sql, params=()):
        sql = ' '.join(sql.split())
        now = self.store['now']
        if sql.startswith('INSERT INTO view_as_sessions'):
            code_hash_value, admin_id, target_id, ip, seconds = params
            self.store['rows'].append({'id': len(self.store['rows']) + 1, 'code_hash': code_hash_value,
                                       'admin_id': admin_id, 'target_id': target_id, 'ip': ip,
                                       'launch_expires_at': now + timedelta(seconds=seconds),
                                       'launched_at': None, 'session_id': None, 'ended_at': None})
        elif sql.startswith('UPDATE view_as_sessions SET launched_at'):
            (wanted,) = params
            for row in self.store['rows']:
                if row['code_hash'] == wanted and row['launched_at'] is None and row['launch_expires_at'] > now:
                    row['launched_at'] = now
                    self._result = (row['id'], row['admin_id'], row['target_id'])
                    return
            self._result = None
        elif sql.startswith('UPDATE view_as_sessions SET session_id'):
            session_id, record_id = params
            next(r for r in self.store['rows'] if r['id'] == record_id)['session_id'] = session_id
        elif sql.startswith('UPDATE view_as_sessions SET ended_at'):
            (session_id,) = params
            for row in self.store['rows']:
                if row['session_id'] == session_id:
                    row['ended_at'] = now
        elif sql.startswith(('CREATE', 'SET LOCAL')):
            pass
        else:
            raise AssertionError(sql)

    def fetchone(self):
        return self._result


class FakeDb:
    def __init__(self):
        self.store = {'rows': [], 'now': datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)}
        self.revoked = []

    def _get_cursor(self):
        store = self.store

        class _Ctx:
            def __enter__(self_inner):
                return FakeCursor(store)

            def __exit__(self_inner, *exc):
                return False
        return _Ctx()

    def revoke_user_session(self, session_id, user_id=None):
        self.revoked.append((session_id, user_id))


@pytest.fixture
def client():
    schema._reset_for_tests()
    db = FakeDb()
    state = {'user_id': SUPER[0], 'scope': None, 'session': 'admin-session', 'issued': []}

    def require_api_key(handler):
        def wrapper(*args, **kwargs):
            g.user_id = state['user_id']
            g.auth_scope = state['scope']
            g.auth_session_id = state['session']
            return handler(*args, **kwargs)
        wrapper.__name__ = handler.__name__
        return wrapper

    def issue_session(admin, target):
        state['issued'].append((admin[0], target[0]))
        return 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee', jsonify({'access_token': 'a', 'refresh_token': 'r',
                                                               'view_as': {'user_name': target[2]}})

    app = Flask(__name__)
    app.register_blueprint(routes.build_view_as_blueprint(
        db=db, require_api_key=require_api_key, preflight=lambda: ('', 204),
        load_user=USERS.get, is_super_admin_role=lambda role: role == 'super_admin',
        issue_session=issue_session, client_ip=lambda: '10.0.0.1'))
    yield app.test_client(), db, state
    schema._reset_for_tests()


def test_super_admin_gets_one_time_link_and_it_opens_once(client):
    http, db, state = client
    started = http.post('/api/admin/view_as', json={'user_id': SV[0]})
    assert started.status_code == 200, started.get_json()
    code = started.get_json()['code']
    assert re.match(r'^[A-Za-z0-9_-]{32,100}$', code)
    assert db.store['rows'][0]['code_hash'] == routes.code_hash(code) != code

    # Обмен — без авторизации: вкладка ещё ничья.
    state['user_id'] = None
    opened = http.post('/api/auth/view_as/exchange', json={'code': code})
    assert opened.status_code == 200
    assert opened.get_json()['view_as']['user_name'] == 'Супервайзерова Айгерим'
    assert state['issued'] == [(SUPER[0], SV[0])]
    assert db.store['rows'][0]['session_id'] == 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'

    again = http.post('/api/auth/view_as/exchange', json={'code': code})
    assert again.status_code == 410
    assert state['issued'] == [(SUPER[0], SV[0])]


def test_link_expires(client):
    http, db, _state = client
    code = http.post('/api/admin/view_as', json={'user_id': SV[0]}).get_json()['code']
    db.store['now'] += timedelta(seconds=scope.LAUNCH_SECONDS + 1)
    assert http.post('/api/auth/view_as/exchange', json={'code': code}).status_code == 410
    assert http.post('/api/auth/view_as/exchange', json={'code': 'short'}).status_code == 410


@pytest.mark.parametrize('user_id,target,status', [
    (SV[0], ADMIN[0], 403),          # не суперадмин
    (SUPER[0], OTHER_SUPER[0], 400),  # суперадмина смотреть незачем
    (SUPER[0], SUPER[0], 400),        # себя
    (SUPER[0], FIRED[0], 400),        # уволенного
    (SUPER[0], 999, 404),
    (SUPER[0], 'x', 400),
])
def test_who_can_look_at_whom(client, user_id, target, status):
    http, db, state = client
    state['user_id'] = user_id
    assert http.post('/api/admin/view_as', json={'user_id': target}).status_code == status
    assert db.store['rows'] == []


def test_link_only_from_the_portal_itself(client):
    http, db, state = client
    for other in ('crm_embed', 'video_tts', scope.SCOPE):
        state['scope'] = other
        assert http.post('/api/admin/view_as', json={'user_id': SV[0]}).status_code == 403
    assert db.store['rows'] == []


def test_end_closes_only_a_view_as_session(client):
    http, db, state = client
    assert http.post('/api/auth/view_as/end').status_code == 400
    state.update(scope=scope.SCOPE, user_id=SV[0], session='aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee')
    assert http.post('/api/auth/view_as/end').status_code == 200
    assert db.revoked == [('aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee', SV[0])]


# ── проводка в монолите ───────────────────────────────────────────────────────

def section(start, end='\ndef '):
    first = BOT_SOURCE.index(start)
    return BOT_SOURCE[first:BOT_SOURCE.index(end, first + len(start))]


def test_view_as_tokens_live_one_hour():
    namespace = {'datetime': datetime, 'timezone': timezone, 'timedelta': timedelta,
                 'jwt': types.SimpleNamespace(encode=lambda payload, key, algorithm: json.dumps(payload)),
                 'JWT_SECRET': 's', 'JWT_ALGORITHM': 'HS256', 'JWT_ACCESS_TOKEN_MINUTES': 30,
                 'JWT_REFRESH_TOKEN_DAYS': 30}
    _load(('_build_access_token', '_build_refresh_token'), namespace)
    user = (202, None, 'Супервайзерова Айгерим', 'sv')
    access = json.loads(namespace['_build_access_token'](user, 'sid', scope=scope.SCOPE, minutes=60))
    refresh = json.loads(namespace['_build_refresh_token'](202, 'sid', scope=scope.SCOPE, minutes=60))
    assert access['exp'] - access['iat'] == 3600
    assert refresh['exp'] - refresh['iat'] == 3600
    ordinary = json.loads(namespace['_build_refresh_token'](202, 'sid'))
    assert ordinary['exp'] - ordinary['iat'] == 30 * 86400


def test_token_scope_checks_signature_but_not_expiry():
    namespace = {'jwt': jwt, 'JWT_SECRET': 'secret', 'JWT_ALGORITHM': 'HS256'}
    _load(('_token_scope',), namespace)
    expired = jwt.encode({'scp': scope.SCOPE, 'exp': 1}, 'secret', algorithm='HS256')
    forged = jwt.encode({'scp': scope.SCOPE}, 'other', algorithm='HS256')
    assert namespace['_token_scope'](expired) == scope.SCOPE
    assert namespace['_token_scope'](forged) is None
    assert namespace['_token_scope']('garbage') is None


def test_monolith_wiring():
    access = section('def _authenticate_access_cookie(')
    assert 'view_as_scope.only_view_as_tokens(_get_access_token_values(), _token_scope)' in access
    assert 'payload.get("scp") != view_as_scope.SCOPE and _reserve_user_session_touch' in access
    refresh = section('def _authenticate_refresh_cookie(')
    assert 'view_as_scope.only_view_as_tokens(_get_refresh_token_values(), _token_scope)' in refresh
    assert 'raise AuthError("VIEW_AS_NO_REFRESH"' in refresh
    hook = section('def enforce_embed_session_scope(')
    assert 'view_as_scope.refusal(getattr(g, \'auth_scope\', None), request.method, request.path)' in hook
    identity = section('def _validate_authenticated_identity_header(')
    assert 'view_as_scope.refusal(getattr(g, \'auth_scope\', None), request.method, request.path)' in identity
    current = section('def _current_session_id_from_access_token(')
    assert '_token_scope(bearer_token) == view_as_scope.SCOPE' in current
    logout = section("@app.route('/api/logout'", '\n@app.route')
    assert "if _token_scope(_get_bearer_access_token() or '') != view_as_scope.SCOPE:" in logout
    assert '_set_db_read_only_check(_view_as_read_only_request)' in BOT_SOURCE
    issue = section('def _issue_view_as_session(')
    assert 'minutes=minutes' in issue and 'view_as_scope.session_label(' in issue
    assert "response.headers[JWT_AUTH_TRANSPORT_HEADER_NAME] = 'bearer'" in issue
    assert 'issue_session=_issue_view_as_session' in BOT_SOURCE


def test_portal_wiring():
    assert "import { buildViewAsUrl } from './viewAs/viewAsTab';" in APP_SOURCE
    assert 'canViewAs={isSuperAdmin}' in APP_SOURCE
    assert 'onViewAs={canViewAs ? openViewAs : null}' in APP_SOURCE
    assert "const tab = window.open('', '_blank');" in APP_SOURCE
