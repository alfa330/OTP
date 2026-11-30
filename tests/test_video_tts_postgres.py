"""Озвучка роликов для MCP на настоящем Postgres: вход кодом, доступ от суперадмина, лимит в день, гонка, журнал.

Vertex — подделка, которая записывает вызовы; авторизация — подделка require_api_key по заголовкам
(настоящая проверена в tests/test_video_tts.py проводкой монолита). Своя схема со случайным именем, в конце
удаляется; люди выдуманы.

    VIDEO_TTS_TEST_PORT=5432 python -m pytest tests/test_video_tts_postgres.py
"""
import base64
import contextlib
import os
import threading
import time
import uuid
from functools import wraps

import pytest
from flask import Flask, g, jsonify, request

from video_tts import budget, schema
from video_tts.routes import NO_ACCESS, build_video_tts_blueprints
from video_tts.vertex import VertexError

PORT = os.environ.get('VIDEO_TTS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (VIDEO_TTS_TEST_PORT)')

ROOT, TRAINER, HR, FIRED, NEWBIE = 40, 41, 42, 43, 44
MODEL = 'gemini-3.1-flash-tts-preview'
LINE = 'Откройте раздел «Задачи» и нажмите кнопку «Создать задачу» в правом верхнем углу экрана.'


class _Db:
    def __init__(self, name):
        self.name = name

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('VIDEO_TTS_TEST_USER', 'postgres'),
                                dbname=os.environ.get('VIDEO_TTS_TEST_DB', 'postgres'))
        with conn.cursor() as cursor:
            cursor.execute(f'SET search_path TO {self.name}')
        conn.commit()
        return conn

    @contextlib.contextmanager
    def _get_cursor(self):
        conn = self.connect()
        cursor = conn.cursor()
        try:
            yield cursor
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()


class FakeVertex:
    model = MODEL

    def __init__(self):
        self.calls = []
        self.delay = 0.0
        self.error = None
        self.audio_tokens = 125            # 5 с речи
        self.pcm = b'\x01\x00' * 24000 * 5

    def ready(self):
        return True

    def synthesize(self, prompt_text, voice):
        self.calls.append((prompt_text, voice))
        if self.delay:
            time.sleep(self.delay)
        if self.error:
            raise self.error
        return {'pcm': self.pcm, 'rate': 24000, 'finish_reason': 'STOP', 'model_version': MODEL,
                'response_id': f'resp-{len(self.calls)}', 'elapsed_ms': 5,
                'usage': {'promptTokenCount': 80,
                          'candidatesTokensDetails': [{'modality': 'AUDIO', 'tokenCount': self.audio_tokens}]},
                'meta': {'modelVersion': MODEL}, 'status': 200}


@pytest.fixture()
def env_values():
    return {'GOOGLE_APPLICATION_CREDENTIALS_CONTENT': '{}'}


@pytest.fixture()
def stand(env_values):
    name = 'video_tts_test_' + uuid.uuid4().hex[:10]
    db = _Db(name)
    import psycopg2
    admin = psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('VIDEO_TTS_TEST_USER', 'postgres'),
                             dbname=os.environ.get('VIDEO_TTS_TEST_DB', 'postgres'))
    admin.autocommit = True
    with admin.cursor() as cursor:
        cursor.execute(f'CREATE SCHEMA {name}')
    with db._get_cursor() as cursor:
        cursor.execute('CREATE TABLE departments (id integer PRIMARY KEY, name text)')
        cursor.execute("INSERT INTO departments VALUES (1, 'Обучение'), (2, 'Кадры')")
        cursor.execute('CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text, status text, '
                       'department_id integer)')
        cursor.execute("INSERT INTO users VALUES (%s, 'Суперов Админ', 'super_admin', 'working', NULL), "
                       "(%s, 'Тренерова Асель', 'trainer', 'working', 1), (%s, 'Кадрова Дана', 'hr', 'working', 2), "
                       "(%s, 'Уволенный Глеб', 'trainer', 'fired', 1), (%s, 'Новенький Ерлан', 'operator', 'working', 1)",
                       (ROOT, TRAINER, HR, FIRED, NEWBIE))
    schema._reset_for_tests()
    vertex = FakeVertex()
    issued, revoked = [], []

    def issue_session(user_id, client):
        if user_id == FIRED:
            raise PermissionError('fired')
        session_id = str(uuid.uuid4())
        issued.append((user_id, client, session_id))
        return {'session_id': session_id, 'access_token': f'access-{len(issued)}',
                'refresh_token': f'refresh-{len(issued)}', 'user': {'id': user_id}}

    def require_api_key(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if request.method == 'OPTIONS':
                return '', 204
            user = request.headers.get('X-Test-User')
            if not user:
                return jsonify({'error': 'Unauthorized'}), 401
            g.user_id = int(user)
            g.auth_scope = request.headers.get('X-Test-Scope') or None
            g.auth_session_id = 'sid-' + user
            return fn(*args, **kwargs)
        return wrapper

    app = Flask(__name__)
    for bp in build_video_tts_blueprints(
            db=db, require_api_key=require_api_key, preflight=lambda: ('', 204), env=env_values.get,
            client_ip=lambda: '10.0.0.5', issue_session=issue_session,
            revoke_session=lambda session_id, user_id: revoked.append((session_id, user_id)),
            is_super_admin_role=lambda role: str(role or '').strip().lower() == 'super_admin',
            portal_base_url='https://portal.example', vertex=vertex):
        app.register_blueprint(bp)
    try:
        client = app.test_client()
        # Обычный порядок: суперадмин выдал доступ тренеру и кадровику.
        for user_id in (TRAINER, HR):
            assert client.post('/api/admin/video-tts/access', json={'user_id': user_id},
                               headers=as_user(ROOT)).status_code == 200
        yield {'app': app, 'db': db, 'vertex': vertex, 'issued': issued, 'revoked': revoked, 'env': env_values}
    finally:
        schema._reset_for_tests()
        with admin.cursor() as cursor:
            cursor.execute(f'DROP SCHEMA {name} CASCADE')
        admin.close()


def as_user(user_id, session_scope=None):
    headers = {'X-Test-User': str(user_id)}
    if session_scope:
        headers['X-Test-Scope'] = session_scope
    return headers


def rows(db, sql, params=()):
    with db._get_cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall() if cursor.description else []


def sign_in(client, db, user_id):
    started = client.post('/api/video-tts/device/start', json={'client': 'icore-video-mcp/0.1 (macOS)'}).get_json()
    approved = client.post(f'/api/video-tts/device/{started["user_code"]}/approve', headers=as_user(user_id))
    rows(db, "UPDATE video_tts_device_codes SET last_poll_at = NULL")
    return started, approved, client.post('/api/video-tts/device/token', json={'device_code': started['device_code']})


# ── вход MCP ─────────────────────────────────────────────────────────────────

def test_sign_in_waits_for_the_person_and_gives_exactly_one_session(stand):
    client = stand['app'].test_client()
    started = client.post('/api/video-tts/device/start', json={'client': 'icore-video-mcp/0.1 (macOS)'}).get_json()
    assert started['verification_uri_complete'] == f'https://portal.example/?mcp_login={started["user_code"]}'
    assert started['interval'] == 3 and started['expires_in'] == 600
    [(stored_hash, client_name, ip)] = rows(stand['db'], 'SELECT device_hash, client, client_ip FROM video_tts_device_codes')
    assert started['device_code'] not in stored_hash and client_name.startswith('icore-video-mcp') and ip == '10.0.0.5'

    poll = client.post('/api/video-tts/device/token', json={'device_code': started['device_code']})
    assert poll.status_code == 400 and poll.get_json()['error'] == 'authorization_pending'
    fast = client.post('/api/video-tts/device/token', json={'device_code': started['device_code']})
    assert fast.get_json()['error'] == 'slow_down', 'опрос чаще интервала'

    info = client.get(f'/api/video-tts/device/{started["user_code"].lower()}', headers=as_user(TRAINER))
    assert info.status_code == 200 and info.get_json()['client'].startswith('icore-video-mcp')
    assert info.get_json()['daily_limit_usd'] == 1.0
    assert client.post(f'/api/video-tts/device/{started["user_code"]}/approve', headers=as_user(TRAINER)).status_code == 200

    rows(stand['db'], "UPDATE video_tts_device_codes SET last_poll_at = NOW() - INTERVAL '10 seconds'")
    token = client.post('/api/video-tts/device/token', json={'device_code': started['device_code']})
    assert token.status_code == 200
    body = token.get_json()
    assert body['scope'] == 'video_tts' and body['access_token'] and body['refresh_token']
    assert [(u, c) for u, c, _s in stand['issued']] == [(TRAINER, 'icore-video-mcp/0.1 (macOS)')]
    again = client.post('/api/video-tts/device/token', json={'device_code': started['device_code']})
    assert again.get_json()['error'] == 'expired_token', 'код одноразовый'
    assert len(stand['issued']) == 1


def test_only_the_portal_itself_can_approve_not_an_mcp_session(stand):
    client = stand['app'].test_client()
    code = client.post('/api/video-tts/device/start', json={}).get_json()['user_code']
    for session_scope in ('video_tts', 'crm_embed'):
        assert client.post(f'/api/video-tts/device/{code}/approve', headers=as_user(TRAINER, session_scope)).status_code == 403
    assert client.post(f'/api/video-tts/device/{code}/approve').status_code == 401
    [(status,)] = rows(stand['db'], 'SELECT status FROM video_tts_device_codes')
    assert status == 'pending'


def test_without_access_the_code_is_refused_at_once_with_the_reason(stand):
    client = stand['app'].test_client()
    started = client.post('/api/video-tts/device/start', json={}).get_json()
    info = client.get(f'/api/video-tts/device/{started["user_code"]}', headers=as_user(NEWBIE))
    assert info.status_code == 403 and info.get_json()['code'] == 'NO_ACCESS'
    token = client.post('/api/video-tts/device/token', json={'device_code': started['device_code']}).get_json()
    assert token['error'] == 'access_denied' and token['reason'] == NO_ACCESS, 'MCP не ждёт 10 минут впустую'
    assert stand['issued'] == []


def test_super_admin_needs_no_grant(stand):
    _started, approved, token = sign_in(stand['app'].test_client(), stand['db'], ROOT)
    assert approved.status_code == 200 and token.status_code == 200


def test_access_taken_between_approve_and_poll_gives_no_session(stand):
    client = stand['app'].test_client()
    started = client.post('/api/video-tts/device/start', json={}).get_json()
    client.post(f'/api/video-tts/device/{started["user_code"]}/approve', headers=as_user(TRAINER))
    assert client.delete(f'/api/admin/video-tts/access/{TRAINER}', headers=as_user(ROOT)).status_code == 200
    token = client.post('/api/video-tts/device/token', json={'device_code': started['device_code']}).get_json()
    assert token['error'] == 'access_denied' and token['reason'] == NO_ACCESS
    assert stand['issued'] == []


def test_denied_and_expired_codes_give_no_session(stand):
    client = stand['app'].test_client()
    denied = client.post('/api/video-tts/device/start', json={}).get_json()
    assert client.post(f'/api/video-tts/device/{denied["user_code"]}/deny', headers=as_user(NEWBIE)).status_code == 200
    answer = client.post('/api/video-tts/device/token', json={'device_code': denied['device_code']}).get_json()
    assert answer['error'] == 'access_denied' and 'reason' not in answer
    late = client.post('/api/video-tts/device/start', json={}).get_json()
    rows(stand['db'], "UPDATE video_tts_device_codes SET expires_at = NOW() - INTERVAL '1 second' WHERE user_code = %s",
         (late['user_code'],))
    assert client.post(f'/api/video-tts/device/{late["user_code"]}/approve', headers=as_user(TRAINER)).status_code == 404
    assert client.post('/api/video-tts/device/token',
                       json={'device_code': late['device_code']}).get_json()['error'] == 'expired_token'
    assert client.post('/api/video-tts/device/token', json={'device_code': 'чужой'}).get_json()['error'] == 'invalid_grant'
    assert stand['issued'] == []


def test_dismissed_account_approval_ends_in_access_denied(stand):
    client = stand['app'].test_client()
    rows(stand['db'], 'INSERT INTO video_tts_access (user_id, granted_by) VALUES (%s, %s)', (FIRED, ROOT))
    _started, _approved, token = sign_in(client, stand['db'], FIRED)
    assert token.get_json()['error'] == 'access_denied' and stand['issued'] == []


def test_guessing_codes_on_the_approve_page_is_limited(stand):
    client = stand['app'].test_client()
    real = client.post('/api/video-tts/device/start', json={}).get_json()['user_code']
    for _ in range(10):
        assert client.get('/api/video-tts/device/BBBB-BBBB', headers=as_user(HR)).status_code == 404
    assert client.get(f'/api/video-tts/device/{real}', headers=as_user(HR)).status_code == 429
    assert client.get(f'/api/video-tts/device/{real}', headers=as_user(TRAINER)).status_code == 200


# ── панель суперадмина ───────────────────────────────────────────────────────

def test_only_a_super_admin_in_the_portal_manages_access(stand):
    client = stand['app'].test_client()
    for user_id, session_scope in ((TRAINER, None), (HR, None), (ROOT, 'video_tts'), (ROOT, 'crm_embed')):
        headers = as_user(user_id, session_scope)
        assert client.get('/api/admin/video-tts/access', headers=headers).status_code == 403
        assert client.post('/api/admin/video-tts/access', json={'user_id': NEWBIE}, headers=headers).status_code == 403
        assert client.delete(f'/api/admin/video-tts/access/{TRAINER}', headers=headers).status_code == 403
    [(count,)] = rows(stand['db'], 'SELECT COUNT(*) FROM video_tts_access WHERE revoked_at IS NULL')
    assert count == 2


def test_panel_lists_people_with_access_and_their_spending(stand):
    client = stand['app'].test_client()
    video_id = new_video(client)
    say(client, video_id)
    listed = client.get('/api/admin/video-tts/access', headers=as_user(ROOT)).get_json()
    assert listed['daily_limit_usd'] == 1.0
    people = {item['user_id']: item for item in listed['items']}
    assert set(people) == {TRAINER, HR}
    trainer = people[TRAINER]
    assert trainer['name'] == 'Тренерова Асель' and trainer['department'] == 'Обучение'
    assert trainer['granted_by'] == 'Суперов Админ' and trainer['videos_30d'] == 1
    assert trainer['spent_today_usd'] == pytest.approx(125 * 20 / 1e6 + 80 / 1e6)
    assert people[HR]['spent_today_usd'] == 0
    candidates = {item['user_id'] for item in client.get('/api/admin/video-tts/candidates', headers=as_user(ROOT)).get_json()['items']}
    assert candidates == {NEWBIE}, 'без уже выданных, уволенных и суперадминов'


def test_grant_rules_and_regrant_after_revoke(stand):
    client = stand['app'].test_client()
    assert client.post('/api/admin/video-tts/access', json={'user_id': FIRED}, headers=as_user(ROOT)).status_code == 400
    assert client.post('/api/admin/video-tts/access', json={'user_id': 999}, headers=as_user(ROOT)).status_code == 404
    assert client.delete(f'/api/admin/video-tts/access/{NEWBIE}', headers=as_user(ROOT)).status_code == 404
    assert client.delete(f'/api/admin/video-tts/access/{HR}', headers=as_user(ROOT)).status_code == 200
    assert client.post('/api/admin/video-tts/access', json={'user_id': HR}, headers=as_user(ROOT)).status_code == 200
    [(granted_by, revoked_at)] = rows(stand['db'], 'SELECT granted_by, revoked_at FROM video_tts_access WHERE user_id = %s', (HR,))
    assert granted_by == ROOT and revoked_at is None


def test_taking_access_closes_mcp_logins_and_every_call_at_once(stand):
    client = stand['app'].test_client()
    _started, _approved, token = sign_in(client, stand['db'], TRAINER)
    assert token.status_code == 200
    video_id = new_video(client)
    revoke = client.delete(f'/api/admin/video-tts/access/{TRAINER}', headers=as_user(ROOT))
    assert revoke.get_json()['sessions_closed'] == 1
    assert stand['revoked'] == [(stand['issued'][0][2], TRAINER)]
    for response in (say(client, video_id),
                     client.get('/api/video-tts/config', headers=as_user(TRAINER, 'video_tts')),
                     client.post('/api/video-tts/videos', json={'title': 'Ещё'}, headers=as_user(TRAINER, 'video_tts'))):
        assert response.status_code == 403 and response.get_json()['code'] == 'NO_ACCESS'
    assert stand['vertex'].calls == []


# ── озвучка и деньги ─────────────────────────────────────────────────────────

def new_video(client, user_id=TRAINER, title='Как войти в портал'):
    response = client.post('/api/video-tts/videos', json={'title': title}, headers=as_user(user_id, 'video_tts'))
    assert response.status_code == 200, response.get_json()
    return response.get_json()['id']


def say(client, video_id, text='Откройте портал и введите логин.', user_id=TRAINER, **extra):
    return client.post('/api/video-tts/synthesize', headers=as_user(user_id, 'video_tts'),
                       json={'video_id': video_id, 'text': text, 'line_id': 'a1', **extra})


def test_a_line_is_voiced_and_its_real_price_is_journaled(stand):
    client = stand['app'].test_client()
    video_id = new_video(client)
    response = say(client, video_id, voice='kore', style='promo')
    assert response.status_code == 200
    body = response.get_json()
    assert base64.b64decode(body['audio']) == stand['vertex'].pcm
    assert body['rate'] == 24000 and body['format'] == 's16le' and body['voice'] == 'Kore'
    expected = 125 * 20 / 1e6 + 80 * 1 / 1e6
    assert body['cost_usd'] == pytest.approx(expected)
    assert body['video']['spent_usd'] == pytest.approx(expected)
    assert body['today'] == {'spent_usd': pytest.approx(expected), 'limit_usd': 1.0,
                             'remaining_usd': pytest.approx(1.0 - expected)}
    prompt_text, voice = stand['vertex'].calls[0]
    assert voice == 'Kore' and prompt_text.endswith('Откройте портал и введите логин.')
    [(status, cost, reserved, usage, response_id, line_id, style, session_id)] = rows(
        stand['db'], 'SELECT status, cost_usd, reserved_usd, usage, response_id, line_id, style, session_id '
                     'FROM video_tts_requests')
    assert status == 'ok' and float(cost) == pytest.approx(expected) and float(reserved) >= float(cost)
    assert usage['promptTokenCount'] == 80, 'всё, что Google отдал, — в журнале'
    assert (response_id, line_id, style, session_id) == ('resp-1', 'a1', 'promo', f'sid-{TRAINER}')
    config = client.get('/api/video-tts/config', headers=as_user(TRAINER, 'video_tts')).get_json()
    assert config['spent_today_usd'] == pytest.approx(expected) and config['user']['name'] == 'Тренерова Асель'
    assert config['daily_limit_usd'] == 1.0 and config['default_voice'] == 'Charon'


def test_daily_limit_is_per_person_and_stops_before_vertex(stand):
    stand['env']['VIDEO_TTS_USER_DAILY_USD'] = '0.03'
    client = stand['app'].test_client()
    first, second = new_video(client), new_video(client, title='Второй')
    codes = []
    for n in range(20):
        response = say(client, first if n % 2 else second, LINE)
        codes.append(response.status_code)
        if response.status_code != 200:
            break
    assert response.status_code == 429 and response.get_json()['code'] == 'DAILY_LIMIT'
    assert 'полночь по Алматы' in response.get_json()['error']
    calls = len(stand['vertex'].calls)
    assert say(client, first, LINE).status_code == 429 and len(stand['vertex'].calls) == calls, 'отказ — до Vertex'
    today = response.get_json()['today']
    assert today['spent_usd'] + response.get_json()['worst_usd'] > 0.03 >= today['spent_usd']
    # У другого человека свой лимит.
    assert say(client, new_video(client, user_id=HR), LINE, user_id=HR).status_code == 200
    # Наступил новый день по Алматы — снова можно.
    rows(stand['db'], "UPDATE video_tts_requests SET created_at = created_at - INTERVAL '1 day' WHERE user_id = %s", (TRAINER,))
    assert say(client, first, LINE).status_code == 200


def test_two_parallel_lines_cannot_both_pass_the_daily_limit(stand):
    _tokens, worst = budget.worst_case('x' * 400, LINE, MODEL)
    stand['env']['VIDEO_TTS_USER_DAILY_USD'] = str(round(worst * 1.5, 6))   # хватает на один худший случай
    stand['vertex'].delay = 0.4
    video_id = new_video(stand['app'].test_client())
    results = []

    def run():
        results.append(say(stand['app'].test_client(), video_id, LINE).status_code)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [200, 429]
    assert len(stand['vertex'].calls) == 1


def test_someone_elses_video_is_not_found(stand):
    client = stand['app'].test_client()
    video_id = new_video(client)
    assert say(client, video_id, user_id=HR).status_code == 404
    assert client.get(f'/api/video-tts/videos/{video_id}', headers=as_user(HR, 'video_tts')).status_code == 404
    assert stand['vertex'].calls == []


@pytest.mark.parametrize('extra, code', [
    ({'text': 'а' * 601}, 'TOO_LONG'),
    ({'text': '   '}, 'BAD_REQUEST'),
    ({'voice': 'Puck'}, 'BAD_VOICE'),
    ({'style': 'x' * 301}, 'BAD_STYLE'),
    ({'video_id': 'abc'}, 'BAD_REQUEST'),
])
def test_bad_requests_cost_nothing(stand, extra, code):
    client = stand['app'].test_client()
    video_id = new_video(client)
    payload = {'video_id': video_id, 'text': 'Привет.', **extra}
    response = client.post('/api/video-tts/synthesize', json=payload, headers=as_user(TRAINER, 'video_tts'))
    assert response.status_code == 400 and response.get_json()['code'] == code
    assert stand['vertex'].calls == []


def test_vertex_refusals_are_journaled_by_whether_google_bills_them(stand):
    client = stand['app'].test_client()
    video_id = new_video(client)
    stand['vertex'].error = VertexError('Vertex 429: Resource exhausted', 429)
    busy = say(client, video_id)
    assert busy.status_code == 503 and busy.get_json()['code'] == 'VERTEX_BUSY'
    assert busy.headers['Retry-After'] == '15'
    stand['vertex'].error = VertexError('Vertex 400: bad voice', 400)
    assert say(client, video_id).get_json()['code'] == 'VERTEX_ERROR'
    stand['vertex'].error = VertexError('Vertex не ответил за 120 с', 0, billed=True)
    assert say(client, video_id).status_code == 502
    journal = rows(stand['db'], 'SELECT status, cost_usd, reserved_usd, http_status FROM video_tts_requests ORDER BY id')
    assert [(r[0], float(r[1])) for r in journal[:2]] == [('error', 0.0), ('error', 0.0)]
    assert journal[0][3] == 429 and journal[1][3] == 400
    status, cost, reserved, _http = journal[2]
    assert status == 'error' and float(cost) == float(reserved) > 0, 'таймаут: Google мог озвучить — считаем худший случай'
    state = client.get(f'/api/video-tts/videos/{video_id}', headers=as_user(TRAINER, 'video_tts')).get_json()
    assert state['spent_usd'] == pytest.approx(float(reserved))


def test_answer_without_audio_is_charged_and_reported(stand):
    stand['vertex'].pcm = b''
    client = stand['app'].test_client()
    response = say(client, new_video(client))
    assert response.status_code == 502 and response.get_json()['code'] == 'NO_AUDIO'
    assert response.get_json()['cost_usd'] > 0
    [(status,)] = rows(stand['db'], 'SELECT status FROM video_tts_requests')
    assert status == 'empty'


def test_busy_server_asks_to_retry_without_reserving(stand):
    stand['vertex'].delay = 0.5
    video_id = new_video(stand['app'].test_client())
    results = []

    def run():
        results.append(say(stand['app'].test_client(), video_id).status_code)

    threads = [threading.Thread(target=run) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count(200) == 3 and results.count(429) == 2
    [(count,)] = rows(stand['db'], 'SELECT COUNT(*) FROM video_tts_requests')
    assert count == 3
