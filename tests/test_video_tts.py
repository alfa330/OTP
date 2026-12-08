"""Озвучка роликов для MCP (video_tts/): правила денег, кодов входа, голосов и узкой сессии — без базы.

Весь процесс на настоящем Postgres — tests/test_video_tts_postgres.py. Проводка в монолите — здесь же,
настоящими функциями bot_schedule2.py без импорта приложения (как test_wazzup_embed_wiring.py).
"""
import json
import types
from datetime import datetime, timedelta, timezone

import pytest

from view_as import scope as view_as_scope
from flask import Flask, g, jsonify

from tests.test_wazzup_chat_access import BOT_SOURCE, _load
from video_tts import budget, device, scope, voices
from video_tts.routes import clean_text
from wazzup import embed_auth

MODEL = 'gemini-3.1-flash-tts-preview'


# ── деньги ───────────────────────────────────────────────────────────────────

def test_tts_is_priced_like_the_vertex_guard_counts_it():
    # Один тариф на сторожа дня и на потолок ролика: 1 $ текст, 20 $ звук за 1 млн токенов.
    cost, audio, text = budget.actual_cost({'promptTokenCount': 1000,
                                            'candidatesTokensDetails': [{'modality': 'AUDIO', 'tokenCount': 10000}]},
                                           MODEL)
    assert (audio, text) == (10000, 1000)
    assert cost == pytest.approx(10000 * 20 / 1e6 + 1000 * 1 / 1e6)


def test_cost_without_usage_metadata_is_counted_by_audio_length():
    cost, audio, _text = budget.actual_cost({}, MODEL, audio_seconds=4.0)
    assert audio == 100 and cost == pytest.approx(100 * 20 / 1e6)


def test_worst_case_is_four_times_the_expected_and_grows_with_text():
    short = 'Откройте портал.'
    tokens, usd = budget.worst_case(voices.prompt(voices.STYLES['lesson'], short), short, MODEL)
    assert tokens == int(budget.expected_seconds(short) * budget.TOK_PER_S * 4)
    longer = short * 10
    assert budget.worst_case(voices.prompt('x', longer), longer, MODEL)[1] > usd
    # Обычная реплика в 1–2 предложения — центы, а не доллары: потолка 1 $ хватает на десятки реплик.
    line = 'Откройте раздел «Задачи» и нажмите кнопку «Создать задачу» в правом верхнем углу.'
    assert budget.worst_case(voices.prompt(voices.STYLES['lesson'], line), line, MODEL)[1] < 0.03


def test_digits_and_latin_do_not_make_the_worst_case_free():
    digits = '1234567890 1234567890 1234567890'
    assert budget.syllables(digits) == 60
    assert budget.expected_seconds('ПРТЛ ЗДЧ ГРФК') >= len('ПРТЛ ЗДЧ ГРФК') / 14.0
    assert budget.syllables('при́мер') == budget.syllables('пример'), 'знак ударения — не гласная'


def test_day_of_the_limit_is_the_almaty_calendar_day():
    almaty = timezone(timedelta(hours=5))
    start, end = budget.day_bounds(datetime(2026, 11, 30, 0, 30, tzinfo=almaty))
    assert start == datetime(2026, 11, 30, 0, 0, tzinfo=almaty) and end - start == timedelta(days=1)
    # 23:30 UTC 29.11 — уже 30.11 по Алматы.
    start, _end = budget.day_bounds(datetime(2026, 11, 29, 23, 30, tzinfo=timezone.utc))
    assert start == datetime(2026, 11, 30, 0, 0, tzinfo=almaty)


def test_limits_come_from_the_environment_only_when_positive():
    env = {'A': '0,5', 'B': '-1', 'C': 'нет'}.get
    assert budget.limit_from_env(env, 'A', 1.0) == 0.5
    assert budget.limit_from_env(env, 'B', 1.0) == 1.0
    assert budget.limit_from_env(env, 'C', 1.0) == 1.0
    assert budget.limit_from_env(env, 'D', 2.0) == 2.0
    assert budget.DEFAULT_USER_DAILY_USD == 1.0, 'владелец 30.11.2026: «лимит 1 доллар это в день»'


# ── коды входа ───────────────────────────────────────────────────────────────

def test_user_code_is_eight_consonants_in_two_groups():
    for _ in range(50):
        code = device.new_user_code()
        assert len(code) == 9 and code[4] == '-'
        assert all(ch in device.USER_CODE_ALPHABET for ch in code.replace('-', ''))


@pytest.mark.parametrize('raw, expected', [
    ('KXQM-7PRT', None),            # 7 — не из алфавита
    ('kxqm-zprt', 'KXQM-ZPRT'),
    (' KXQM ZPRT ', 'KXQM-ZPRT'),
    ('KXQMZPRT', 'KXQM-ZPRT'),
    ('KXQM—ZPRT', 'KXQM-ZPRT'),
    ('KXQM-ZPR', None),
    ('KAQM-ZPRT', None),            # гласная
    ('', None),
    (None, None),
])
def test_user_code_is_read_however_a_person_types_it(raw, expected):
    assert device.normalize_user_code(raw) == expected


def test_device_code_is_stored_only_as_a_hash():
    code = device.new_device_code()
    assert len(code) >= 40
    assert device.hash_device_code(code) == device.hash_device_code(code)
    assert code not in device.hash_device_code(code)


def test_client_label_is_printable_and_bounded():
    assert device.client_label('icore-video-mcp/0.1 (macOS)\x00\x1b[31m') == 'icore-video-mcp/0.1 (macOS)[31m'
    assert len(device.client_label('x' * 500)) == device.CLIENT_MAX
    assert device.client_label('   ') == 'MCP «Видеоролики iCORE»'


# ── голоса и манеры ──────────────────────────────────────────────────────────

def test_voice_is_picked_only_from_the_list_and_charon_is_the_default():
    assert voices.voice_name('charon') == 'Charon' and voices.voice_name(' KORE ') == 'Kore'
    assert voices.voice_name('Puck') is None and voices.voice_name('') is None
    catalog = voices.catalog()
    assert [v['name'] for v in catalog if v['default']] == ['Charon']
    assert {v['gender'] for v in catalog} == {'male', 'female'}
    assert len(catalog) >= 6, 'владелец: «настройки выбора нескольких голосов»'


def test_style_is_a_preset_or_a_short_own_line():
    assert voices.style_text(None) == (voices.STYLES['lesson'], 'lesson')
    assert voices.style_text('promo') == (voices.STYLES['promo'], 'promo')
    assert voices.style_text('Говори бодро.') == ('Говори бодро.', 'custom')
    assert voices.style_text('x' * (voices.STYLE_MAX + 1)) == (None, None)


def test_say_exactly_is_the_last_instruction_before_the_text():
    text = 'Нажмите «Войти».'
    prompt = voices.prompt(voices.STYLES['lesson'], text)
    assert prompt.startswith(voices.STYLES['lesson'])
    assert prompt.endswith(voices.SAY_EXACTLY + text)


def test_line_text_loses_control_characters_but_keeps_line_breaks():
    assert clean_text('  Привет\x00, мир\x07!\nВторая  ') == 'Привет, мир!\nВторая'
    assert clean_text(None) == ''


# ── узкая сессия ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize('path, refused', [
    ('/api/video-tts/synthesize', False),
    ('/api/video-tts/config', False),
    ('/api/auth/refresh', False),
    ('/api/logout', False),
    ('/api/auth/me', True),
    ('/api/admin/users', True),
    ('/api/tasks', True),
    ('/api/video-tts', True),        # без косой черты — не раздел
    ('/api/video-ttsx/a', True),
])
def test_mcp_session_reaches_only_the_voicing(path, refused):
    assert (scope.scope_refusal(scope.SCOPE, path) == scope.REFUSAL) is refused
    assert scope.scope_refusal(None, path) is None, 'обычной сессии ограничения нет'


def section(start, end):
    first = BOT_SOURCE.index(start)
    return BOT_SOURCE[first:BOT_SOURCE.index(end, first + len(start))]


def test_monolith_refuses_the_mcp_session_outside_the_voicing_in_both_places():
    ns = _load(('enforce_embed_session_scope',), {
        'wazzup_embed_auth': embed_auth, 'video_tts_scope': scope, 'view_as_scope': view_as_scope, 'g': g, 'jsonify': jsonify,
        'request': None, 'app': types.SimpleNamespace(before_request=lambda fn: fn),
        # Проверка стажёра (IC-355) — своя, здесь сессии не стажёрские.
        '_trainee_scope_response': lambda: None})
    app = Flask(__name__)
    cases = (('/api/admin/users', scope.SCOPE, 403), ('/api/video-tts/config', scope.SCOPE, None),
             ('/api/admin/users', None, None), ('/api/video-tts/config', embed_auth.SCOPE, 403))
    for path, session_scope, expected in cases:
        with app.test_request_context(path, method='GET'):
            from flask import request
            ns['request'] = request
            g.auth_scope = session_scope
            result = ns['enforce_embed_session_scope']()
            assert (result[1] if result else None) == expected, (path, session_scope)
    with app.test_request_context('/api/admin/users', method='GET'):
        from flask import request
        ns['request'] = request
        g.auth_scope = scope.SCOPE
        assert ns['enforce_embed_session_scope']()[0].get_json()['code'] == 'VIDEO_TTS_SCOPE'
    # Вторая линия — проверка личности в require_auth (личность могла подтвердиться уже в декораторе).
    assert "video_tts_scope.scope_refusal(getattr(g, 'auth_scope', None), request.path)" in section(
        'def _validate_authenticated_identity_header(', '\ndef ')


class _Db:
    def __init__(self, users):
        self.users = users
        self.sessions = []

    def get_user(self, id):
        return self.users.get(id)

    def create_user_session(self, **kwargs):
        self.sessions.append(kwargs)


def _issuer(users):
    fake_db = _Db(users)
    namespace = {
        'db': fake_db, 'uuid': __import__('uuid'), 'datetime': datetime, 'timedelta': timedelta,
        'video_tts_scope': scope, 'view_as_scope': view_as_scope, 'JWT_REFRESH_TOKEN_DAYS': 30, '_client_ip': lambda: '10.1.2.3',
        '_hash_token': lambda token: 'hash:' + token,
        '_build_access_token': lambda user, sid, scope=None: json.dumps({'sub': user[0], 'sid': sid, 'scp': scope}),
        '_build_refresh_token': lambda uid, sid, scope=None: json.dumps({'sub': uid, 'sid': sid, 'scp': scope,
                                                                         'type': 'refresh'}),
    }
    return _load(('_issue_video_tts_session',), namespace)['_issue_video_tts_session'], fake_db


def _user(user_id, name, status):
    row = [None] * 12
    row[0], row[2], row[3], row[11] = user_id, name, 'trainer', status
    return tuple(row)


def test_mcp_session_is_an_ordinary_portal_session_with_the_scope_and_without_cookies():
    issue, fake_db = _issuer({7: _user(7, 'Тренерова Асель', 'working')})
    issued = issue(7, 'icore-video-mcp/0.1.0 (macOS)')
    assert json.loads(issued['access_token'])['scp'] == scope.SCOPE
    assert json.loads(issued['refresh_token'])['scp'] == scope.SCOPE
    assert issued['user'] == {'id': 7, 'name': 'Тренерова Асель'}
    [session] = fake_db.sessions
    assert session['session_id'] == issued['session_id']
    assert session['user_agent'] == 'icore-video-mcp/0.1.0 (macOS)', 'в «Сессиях» видно, что это MCP'
    assert session['refresh_token_hash'] == 'hash:' + issued['refresh_token']
    code = section('def _issue_video_tts_session(', '\n# Озвучка роликов')
    assert '_set_auth_cookies' not in code


@pytest.mark.parametrize('status', ['fired', 'dismissal', ' Fired '])
def test_dismissed_account_gets_no_mcp_session(status):
    issue, fake_db = _issuer({8: _user(8, 'Уволенный Глеб', status)})
    with pytest.raises(PermissionError):
        issue(8, 'mcp')
    assert fake_db.sessions == []


def test_blueprint_is_wired_with_its_own_schema_transaction_and_fails_softly():
    block = section('# Озвучка роликов для MCP «Видеоролики iCORE»', '# Карточка водителя в чатах Верификаторов')
    assert '_video_tts_schema.ensure_schema(db)' in block
    assert 'issue_session=_issue_video_tts_session' in block
    # Та же трактовка суперадмина, что во всём портале; забранный доступ гасит сессии MCP настоящим методом.
    assert 'is_super_admin_role=_is_super_admin_role' in block
    assert 'db.revoke_user_session(session_id=session_id, user_id=user_id)' in block
    assert 'for _video_tts_bp in build_video_tts_blueprints(' in block and 'app.register_blueprint(_video_tts_bp)' in block
    assert 'except Exception:' in block and 'logging.exception' in block


def test_admin_panel_lives_outside_the_mcp_scope():
    # Ручки панели — под /api/admin: узкая сессия MCP туда не пройдёт даже у суперадмина.
    assert scope.scope_refusal(scope.SCOPE, '/api/admin/video-tts/access') == scope.REFUSAL


# ── раздача самого MCP ───────────────────────────────────────────────────────

def test_mcp_package_is_served_without_login_and_revalidated_by_etag():
    import io
    import tarfile

    from video_tts import routes

    app = Flask(__name__)
    for bp in routes.build_video_tts_blueprints(
            db=None, require_api_key=lambda fn: fn, preflight=lambda: ('', 204), env={}.get, client_ip=lambda: '-',
            issue_session=None, revoke_session=None, is_super_admin_role=lambda role: False,
            portal_base_url='https://portal.example', vertex=object()):
        app.register_blueprint(bp)
    client = app.test_client()
    first = client.get('/api/video-tts/mcp/icore-video-mcp.tar.gz')
    assert first.status_code == 200 and first.mimetype == 'application/gzip'
    assert first.headers['Cache-Control'] == 'public, no-cache', 'uv переспрашивает и берёт новое после выкладки'
    etag = first.headers['ETag']
    again = client.get('/api/video-tts/mcp/icore-video-mcp.tar.gz', headers={'If-None-Match': etag})
    assert again.status_code == 304 and not again.data
    names = tarfile.open(fileobj=io.BytesIO(first.data)).getnames()
    top = names[0].split('/')[0]
    assert top.startswith('icore-video-mcp-')
    for need in ('pyproject.toml', 'icore_video_mcp/server.py', 'skills/training-video/SKILL.md',
                 '.claude-plugin/plugin.json'):
        assert f'{top}/{need}' in names, need
    assert not [n for n in names if '__pycache__' in n or n.endswith('.pyc')]
    # Побайтно одинаков при каждой сборке: на всех подах один ETag.
    routes._package.clear()
    assert routes.mcp_package()[0] == first.data
