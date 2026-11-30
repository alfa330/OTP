"""Ручки озвучки роликов. Устройство и решения — __init__.py.

/api/video-tts — MCP и окно «Разрешить»:
    POST /device/start                 MCP: код входа (без авторизации)
    POST /device/token                 MCP: опрос — ждёт, отказ или сессия (без авторизации)
    GET  /device/<код>                 портал: что за вход разрешает человек (обычный вход в портал)
    POST /device/<код>/approve|deny    портал: «Разрешить» / «Отклонить»
    GET  /config                       голоса, манеры, лимит и расход дня
    POST /videos                       новый ролик — группа реплик в журнале
    GET  /videos/<id>                  потрачено по ролику
    POST /synthesize                   одна реплика: резерв → Vertex → настоящая цена → PCM 16 бит моно

    GET  /mcp/icore-video-mcp.tar.gz   сам MCP (без авторизации): uvx ставит его отсюда — git и клон репозитория не нужны

/api/admin/video-tts — панель суперадмина («Сессии» → «Видеоролики»); сессии MCP сюда не пускает сам scope:
    GET    /access                     кому открыта озвучка и сколько потрачено
    GET    /candidates                 действующие учётки без доступа — для выдачи
    POST   /access                     выдать доступ {user_id}
    DELETE /access/<user_id>           забрать доступ — и сразу закрыть его входы MCP

Доступ (владелец 30.11.2026: «суперадминам выдавать доступы к данному эндпоинты»): озвучка открыта тем, кому её
выдал суперадмин, и самим суперадминам. Проверяется на каждой ручке, а не только при входе: забранный доступ
закрывает и уже выданные сессии MCP.
"""
import base64
import gzip
import hashlib
import io
import json
import logging
import os
import re
import tarfile
import threading
import time
from collections import deque

from flask import Blueprint, Response, g, jsonify, request

from . import budget, device, schema, voices
from .vertex import Vertex, VertexError

log = logging.getLogger(__name__)

LOCK_KEY = 0x76696474          # pg_advisory_xact_lock: резерв худшего случая — по одному за раз
CONCURRENT_SYNTH = 3           # одновременных запросов к Vertex на процесс (потоки waitress не держим)
RETRY_BUSY_SECONDS = 3
RETRY_VERTEX_SECONDS = 15
START_PER_IP = 20              # кодов входа с одного адреса за START_WINDOW
START_WINDOW = 600
LOOKUP_FAILS_PER_USER = 10     # неверных кодов на странице «Разрешить» за START_WINDOW
TITLE_MAX = 200
LINE_ID_MAX = 64
NO_ACCESS = 'Озвучка роликов вам не открыта — доступ выдаёт суперадмин в портале («Сессии» → «Видеоролики»)'
_SPENT_SQL = "COALESCE(SUM(CASE WHEN status = 'pending' THEN reserved_usd ELSE COALESCE(cost_usd, 0) END), 0)"
DISMISSED = ('fired', 'dismissal')


def _money(value):
    return round(float(value or 0), 6)


def _iso(value):
    return value.isoformat() if value else None


class _Window:
    """Счётчик событий за скользящее окно по ключу (в памяти процесса — для предела частоты)."""

    def __init__(self, limit, seconds):
        self.limit, self.seconds = limit, seconds
        self._hits = {}
        self._lock = threading.Lock()

    def hit(self, key):
        """True — событие уложилось в предел (и записано)."""
        now = time.monotonic()
        with self._lock:
            queue = self._hits.setdefault(key, deque())
            while queue and now - queue[0] > self.seconds:
                queue.popleft()
            if len(queue) >= self.limit:
                return False
            queue.append(now)
            if len(self._hits) > 5000:
                for stale in [k for k, q in self._hits.items() if not q or now - q[-1] > self.seconds][:2500]:
                    self._hits.pop(stale, None)
            return True

    def full(self, key):
        now = time.monotonic()
        with self._lock:
            queue = self._hits.get(key) or ()
            return sum(1 for t in queue if now - t <= self.seconds) >= self.limit


MCP_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), os.pardir, 'mcp', 'icore-video'))
_MCP_SKIP = re.compile(r'(^|/)(__pycache__|\.DS_Store|\.venv|.*\.py[co])($|/)')
_package_lock = threading.Lock()
_package = {}


def mcp_package(root=MCP_DIR):
    """(tar.gz пакета MCP, версия, etag) из выложенного кода. Архив побайтно одинаков на всех подах (порядок файлов,
    даты и владельцы фиксированы) — иначе uv перекачивал бы его при каждом попадании на другой под."""
    with _package_lock:
        if root in _package:
            return _package[root]
        with open(os.path.join(root, 'pyproject.toml'), encoding='utf-8') as fh:
            version = re.search(r'^version\s*=\s*"([^"]+)"', fh.read(), re.M).group(1)
        top = f'icore-video-mcp-{version}'
        files = []
        for folder, dirs, names in os.walk(root):
            dirs[:] = sorted(d for d in dirs if not _MCP_SKIP.search(d + '/'))
            for name in sorted(names):
                rel = os.path.relpath(os.path.join(folder, name), root).replace(os.sep, '/')
                if not _MCP_SKIP.search(rel):
                    files.append(rel)
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode='w', format=tarfile.PAX_FORMAT) as tar:
            for rel in sorted(files):
                with open(os.path.join(root, rel), 'rb') as fh:
                    data = fh.read()
                info = tarfile.TarInfo(f'{top}/{rel}')
                info.size, info.mtime, info.mode = len(data), 0, 0o644
                info.uid = info.gid = 0
                info.uname = info.gname = ''
                tar.addfile(info, io.BytesIO(data))
        packed = io.BytesIO()
        with gzip.GzipFile(fileobj=packed, mode='wb', mtime=0) as gz:
            gz.write(raw.getvalue())
        body = packed.getvalue()
        _package[root] = (body, version, hashlib.sha256(body).hexdigest()[:32])
        return _package[root]


def clean_text(raw):
    """Текст реплики: без управляющих символов (кроме перевода строки), по краям без пробелов."""
    value = ''.join(ch for ch in str(raw or '') if ch == '\n' or ch.isprintable())
    return value.strip()


def build_video_tts_blueprints(*, db, require_api_key, preflight, env, client_ip, issue_session, revoke_session,
                               is_super_admin_role, portal_base_url, vertex=None):
    """→ [Blueprint озвучки, Blueprint панели суперадмина].

    issue_session(user_id, client) → {'session_id', 'access_token', 'refresh_token', 'user'}: сессия портала со scope
    video_tts (токены и таблица сессий живут в монолите); уволен — PermissionError.
    revoke_session(session_id, user_id) — закрыть сессию (забранный доступ гасит входы MCP сразу).
    is_super_admin_role(role) → bool — та же трактовка роли, что во всём портале."""
    bp = Blueprint('video_tts', __name__, url_prefix='/api/video-tts')
    admin = Blueprint('video_tts_admin', __name__, url_prefix='/api/admin/video-tts')
    vertex = vertex or Vertex(env)
    slots = threading.BoundedSemaphore(CONCURRENT_SYNTH)
    starts = _Window(START_PER_IP, START_WINDOW)
    lookups = _Window(LOOKUP_FAILS_PER_USER, START_WINDOW)
    portal = str(portal_base_url or 'https://icorehub.kz').rstrip('/')

    def daily_limit():
        return budget.limit_from_env(env, 'VIDEO_TTS_USER_DAILY_USD', budget.DEFAULT_USER_DAILY_USD)

    def fail(message, status, code=None, **extra):
        payload = {'error': message}
        if code:
            payload['code'] = code
        payload.update(extra)
        response = jsonify(payload)
        if extra.get('retry_after'):
            response.headers['Retry-After'] = str(int(extra['retry_after']))
        return response, status

    def body():
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    def caller():
        return int(g.user_id), getattr(g, 'auth_scope', None), getattr(g, 'auth_session_id', None)

    def guarded(handler):
        """Схема, ошибки — общий каркас ручки."""
        def wrapper(*args, **kwargs):
            if request.method == 'OPTIONS':
                return preflight()
            if not schema.ensure_schema(db):
                return fail('Озвучка роликов временно недоступна', 503, 'SCHEMA')
            try:
                return handler(*args, **kwargs)
            except Exception:  # noqa: BLE001
                log.exception('Озвучка роликов: ошибка в %s', request.path)
                return fail('Внутренняя ошибка озвучки роликов', 500, 'INTERNAL')
        wrapper.__name__ = handler.__name__
        return wrapper

    def portal_only():
        """Разрешать вход MCP и выдавать доступ можно только обычным входом в портал, не сессией MCP и не окном CRM."""
        if getattr(g, 'auth_scope', None):
            return fail('Это делается только в самом портале', 403, 'SCOPE')
        return None

    def super_admin(cursor, user_id):
        cursor.execute('SELECT role FROM users WHERE id = %s', (user_id,))
        row = cursor.fetchone()
        return bool(row and is_super_admin_role(row[0]))

    def has_access(cursor, user_id):
        if super_admin(cursor, user_id):
            return True
        cursor.execute('SELECT 1 FROM video_tts_access WHERE user_id = %s AND revoked_at IS NULL', (user_id,))
        return cursor.fetchone() is not None

    def no_access():
        return fail(NO_ACCESS, 403, 'NO_ACCESS')

    def spent_today(cursor, user_id):
        start, _end = budget.day_bounds()
        cursor.execute(f'SELECT {_SPENT_SQL} FROM video_tts_requests WHERE user_id = %s AND created_at >= %s',
                       (user_id, start))
        return _money(cursor.fetchone()[0])

    def today_state(cursor, user_id):
        spent, limit = spent_today(cursor, user_id), daily_limit()
        return {'spent_usd': spent, 'limit_usd': limit, 'remaining_usd': _money(max(0.0, limit - spent))}

    # ── сам MCP ──────────────────────────────────────────────────────────────

    @bp.route('/mcp/icore-video-mcp.tar.gz', methods=['GET'])
    def mcp_download():
        """Пакет MCP для `uvx --from "icore-video-mcp @ <адрес>"`. Без авторизации: код и так в публичном репозитории.
        ETag и no-cache — uv переспрашивает при запуске и перекачивает только после новой выкладки."""
        try:
            body, version, etag = mcp_package()
        except Exception:  # noqa: BLE001
            log.exception('Озвучка роликов: пакет MCP не собран')
            return fail('Пакет MCP недоступен', 503, 'NO_PACKAGE')
        g.allow_public_cache = True
        if request.if_none_match.contains(etag):
            response = Response(status=304)
        else:
            response = Response(body, mimetype='application/gzip')
            response.headers['Content-Disposition'] = f'attachment; filename=icore-video-mcp-{version}.tar.gz'
        response.set_etag(etag)
        response.headers['Cache-Control'] = 'public, no-cache'
        return response

    # ── вход MCP ─────────────────────────────────────────────────────────────

    @bp.route('/device/start', methods=['POST', 'OPTIONS'])
    @guarded
    def device_start():
        if not starts.hit(client_ip() or '-'):
            return fail('Слишком много попыток входа, попробуйте через 10 минут', 429, 'RATE_LIMITED',
                        retry_after=60)
        client = device.client_label(body().get('client'))
        code = device.new_device_code()
        with db._get_cursor() as cursor:
            # Брошенные коды старше месяца чистим заодно; использованные остаются: по ним находятся сессии MCP
            # человека, когда у него забирают доступ.
            cursor.execute("DELETE FROM video_tts_device_codes WHERE status <> 'used' "
                           "AND created_at < NOW() - INTERVAL '30 days'")
            for _attempt in range(5):
                user_code = device.new_user_code()
                cursor.execute('SAVEPOINT video_tts_code')
                try:
                    cursor.execute(
                        "INSERT INTO video_tts_device_codes (device_hash, user_code, client, client_ip, expires_at) "
                        "VALUES (%s, %s, %s, %s, NOW() + make_interval(secs => %s))",
                        (device.hash_device_code(code), user_code, client, client_ip(), device.CODE_TTL_SECONDS))
                except Exception as exc:  # noqa: BLE001 — совпал живой user_code: новый код
                    cursor.execute('ROLLBACK TO SAVEPOINT video_tts_code')
                    if getattr(exc, 'pgcode', None) != '23505':
                        raise
                    continue
                cursor.execute('RELEASE SAVEPOINT video_tts_code')
                break
            else:
                return fail('Не удалось выдать код входа, попробуйте ещё раз', 503, 'CODE_COLLISION')
        return jsonify({
            'device_code': code, 'user_code': user_code,
            'verification_uri': f'{portal}/?mcp_login=',
            'verification_uri_complete': f'{portal}/?mcp_login={user_code}',
            'expires_in': device.CODE_TTL_SECONDS, 'interval': device.POLL_INTERVAL_SECONDS,
        })

    @bp.route('/device/token', methods=['POST', 'OPTIONS'])
    @guarded
    def device_token():
        code = str(body().get('device_code') or '')
        if not code:
            return fail('invalid_request', 400, 'invalid_request')
        with db._get_cursor() as cursor:
            cursor.execute(
                'SELECT id, status, user_id, client, expires_at < NOW(), '
                "COALESCE(NOW() - last_poll_at < make_interval(secs => %s), FALSE), reason "
                'FROM video_tts_device_codes WHERE device_hash = %s FOR UPDATE',
                (device.POLL_INTERVAL_SECONDS - 1, device.hash_device_code(code)))
            row = cursor.fetchone()
            if not row:
                return fail('invalid_grant', 400, 'invalid_grant')
            code_id, status, user_id, client, expired, too_fast, reason = row
            if status in ('pending', 'approved') and expired:
                cursor.execute("UPDATE video_tts_device_codes SET status = 'expired' WHERE id = %s", (code_id,))
                return fail('expired_token', 400, 'expired_token')
            if status == 'pending':
                cursor.execute('UPDATE video_tts_device_codes SET last_poll_at = NOW() WHERE id = %s', (code_id,))
                return fail('slow_down' if too_fast else 'authorization_pending', 400,
                            'slow_down' if too_fast else 'authorization_pending')
            if status == 'denied':
                return fail('access_denied', 400, 'access_denied',
                            **({'reason': NO_ACCESS} if reason == 'no_access' else {}))
            if status != 'approved':
                return fail('expired_token', 400, 'expired_token')
            # Между «Разрешить» и опросом доступ могли забрать.
            if not has_access(cursor, int(user_id)):
                cursor.execute("UPDATE video_tts_device_codes SET status = 'denied', reason = 'no_access' "
                               'WHERE id = %s', (code_id,))
                return fail('access_denied', 400, 'access_denied', reason=NO_ACCESS)
            # Код одноразовый: гасим ДО выдачи сессии, чтобы второй опрос не получил вторую.
            cursor.execute("UPDATE video_tts_device_codes SET status = 'used', used_at = NOW() WHERE id = %s",
                           (code_id,))
        try:
            issued = issue_session(int(user_id), client)
        except PermissionError:
            return fail('access_denied', 400, 'access_denied')
        with db._get_cursor() as cursor:
            cursor.execute('UPDATE video_tts_device_codes SET session_id = %s WHERE id = %s',
                           (issued.get('session_id'), code_id))
        return jsonify({'access_token': issued['access_token'], 'refresh_token': issued['refresh_token'],
                        'token_type': 'Bearer', 'scope': 'video_tts', 'user': issued.get('user') or {}})

    def live_code(cursor, raw):
        user_code = device.normalize_user_code(raw)
        if not user_code:
            return None
        cursor.execute(
            'SELECT id, user_code, client, client_ip, created_at, expires_at, status FROM video_tts_device_codes '
            "WHERE user_code = %s AND status = 'pending' AND expires_at > NOW()", (user_code,))
        return cursor.fetchone()

    def code_lookup(need_access):
        """Неверные коды на странице «Разрешить» — не больше LOOKUP_FAILS_PER_USER за 10 минут."""
        def decorator(handler):
            def wrapper(user_code):
                refusal = portal_only()
                if refusal:
                    return refusal
                user_id = int(g.user_id)
                if lookups.full(user_id):
                    return fail('Слишком много неверных кодов, попробуйте через 10 минут', 429, 'RATE_LIMITED')
                with db._get_cursor() as cursor:
                    row = live_code(cursor, user_code)
                    if not row:
                        lookups.hit(user_id)
                        return fail('Код не найден или устарел — запустите вход в Claude заново', 404, 'NOT_FOUND')
                    if need_access and not has_access(cursor, user_id):
                        # Ждать нечего: MCP сразу узнает причину, а не простоит 10 минут.
                        cursor.execute("UPDATE video_tts_device_codes SET status = 'denied', reason = 'no_access', "
                                       'user_id = %s, decided_at = NOW() WHERE id = %s', (user_id, row[0]))
                        return no_access()
                    return handler(cursor, row, user_id)
            wrapper.__name__ = handler.__name__
            return wrapper
        return decorator

    @bp.route('/device/<user_code>', methods=['GET', 'OPTIONS'])
    @require_api_key
    @guarded
    @code_lookup(need_access=True)
    def device_info(cursor, row, _user_id):
        _id, user_code, client, ip, created_at, expires_at, _status = row
        return jsonify({'user_code': user_code, 'client': client, 'client_ip': ip, 'created_at': _iso(created_at),
                        'expires_at': _iso(expires_at), 'daily_limit_usd': daily_limit()})

    @bp.route('/device/<user_code>/approve', methods=['POST', 'OPTIONS'])
    @require_api_key
    @guarded
    @code_lookup(need_access=True)
    def device_approve(cursor, row, user_id):
        cursor.execute("UPDATE video_tts_device_codes SET status = 'approved', user_id = %s, decided_at = NOW() "
                       "WHERE id = %s AND status = 'pending'", (user_id, row[0]))
        return jsonify({'status': 'approved', 'user_code': row[1]})

    @bp.route('/device/<user_code>/deny', methods=['POST', 'OPTIONS'])
    @require_api_key
    @guarded
    @code_lookup(need_access=False)
    def device_deny(cursor, row, user_id):
        cursor.execute("UPDATE video_tts_device_codes SET status = 'denied', user_id = %s, decided_at = NOW() "
                       "WHERE id = %s AND status = 'pending'", (user_id, row[0]))
        return jsonify({'status': 'denied', 'user_code': row[1]})

    # ── озвучка ──────────────────────────────────────────────────────────────

    @bp.route('/config', methods=['GET', 'OPTIONS'])
    @require_api_key
    @guarded
    def config():
        user_id, _scope, _sid = caller()
        with db._get_cursor() as cursor:
            if not has_access(cursor, user_id):
                return no_access()
            cursor.execute('SELECT name FROM users WHERE id = %s', (user_id,))
            row = cursor.fetchone()
            today = today_state(cursor, user_id)
        return jsonify({
            'user': {'id': user_id, 'name': row[0] if row else None},
            'voices': voices.catalog(), 'default_voice': voices.DEFAULT_VOICE,
            'styles': sorted(voices.STYLES), 'default_style': voices.DEFAULT_STYLE, 'style_max': voices.STYLE_MAX,
            'daily_limit_usd': today['limit_usd'], 'spent_today_usd': today['spent_usd'],
            'remaining_today_usd': today['remaining_usd'],
            'model': vertex.model, 'max_chars': budget.MAX_CHARS, 'ready': vertex.ready(),
        })

    @bp.route('/videos', methods=['POST', 'OPTIONS'])
    @require_api_key
    @guarded
    def create_video():
        user_id, _scope, _sid = caller()
        title = clean_text(body().get('title')).replace('\n', ' ')[:TITLE_MAX]
        if not title:
            return fail('Нужно название ролика', 400, 'BAD_REQUEST')
        with db._get_cursor() as cursor:
            if not has_access(cursor, user_id):
                return no_access()
            cursor.execute('INSERT INTO video_tts_videos (user_id, title) VALUES (%s, %s) RETURNING id, created_at',
                           (user_id, title))
            video_id, created_at = cursor.fetchone()
        return jsonify({'id': video_id, 'title': title, 'spent_usd': 0.0, 'requests': 0, 'created_at': _iso(created_at)})

    def own_video(cursor, video_id, user_id):
        cursor.execute('SELECT id, title, created_at FROM video_tts_videos WHERE id = %s AND user_id = %s',
                       (video_id, user_id))
        return cursor.fetchone()

    def video_state(cursor, video_id):
        cursor.execute(f"SELECT {_SPENT_SQL}, COUNT(*) FILTER (WHERE status = 'ok') "
                       'FROM video_tts_requests WHERE video_id = %s', (video_id,))
        spent, done = cursor.fetchone()
        return {'id': video_id, 'spent_usd': _money(spent), 'requests': int(done or 0)}

    @bp.route('/videos/<int:video_id>', methods=['GET', 'OPTIONS'])
    @require_api_key
    @guarded
    def get_video(video_id):
        user_id, _scope, _sid = caller()
        with db._get_cursor() as cursor:
            if not has_access(cursor, user_id):
                return no_access()
            row = own_video(cursor, video_id, user_id)
            if not row:
                return fail('Ролик не найден', 404, 'NOT_FOUND')
            state = video_state(cursor, video_id)
        return jsonify({**state, 'title': row[1], 'created_at': _iso(row[2])})

    @bp.route('/synthesize', methods=['POST', 'OPTIONS'])
    @require_api_key
    @guarded
    def synthesize():
        user_id, _scope, session_id = caller()
        data = body()
        text = clean_text(data.get('text'))
        if not text:
            return fail('Пустая реплика', 400, 'BAD_REQUEST')
        if len(text) > budget.MAX_CHARS:
            return fail(f'Реплика длиннее {budget.MAX_CHARS} знаков — разбейте её', 400, 'TOO_LONG')
        voice = voices.voice_name(data.get('voice') or voices.DEFAULT_VOICE)
        if not voice:
            return fail('Такого голоса нет в списке', 400, 'BAD_VOICE',
                        voices=[item['name'] for item in voices.catalog()])
        style, style_key = voices.style_text(data.get('style'))
        if not style:
            return fail(f'Манера — lesson, promo или своя строка до {voices.STYLE_MAX} знаков', 400, 'BAD_STYLE')
        try:
            video_id = int(data.get('video_id'))
        except (TypeError, ValueError):
            return fail('Нужен video_id', 400, 'BAD_REQUEST')
        if not vertex.ready():
            return fail('Озвучка не настроена на сервере', 503, 'NOT_CONFIGURED')
        line_id = clean_text(data.get('line_id'))[:LINE_ID_MAX] or None
        model = vertex.model
        prompt_text = voices.prompt(style, text)
        worst_tokens, worst_usd = budget.worst_case(prompt_text, text, model)

        if not slots.acquire(blocking=False):
            return fail('Сервер озвучивает другие реплики, повторите через несколько секунд', 429, 'BUSY',
                        retry_after=RETRY_BUSY_SECONDS)
        try:
            with db._get_cursor() as cursor:
                cursor.execute('SELECT pg_advisory_xact_lock(%s)', (LOCK_KEY,))
                if not has_access(cursor, user_id):
                    return no_access()
                if not own_video(cursor, video_id, user_id):
                    return fail('Ролик не найден', 404, 'NOT_FOUND')
                today = today_state(cursor, user_id)
                if today['spent_usd'] + worst_usd > today['limit_usd']:
                    return fail(f'Дневной лимит озвучки ${today["limit_usd"]:.2f}: сегодня потрачено '
                                f'${today["spent_usd"]:.4f}, а эта реплика в худшем случае стоит ${worst_usd:.4f}. '
                                'Лимит обновится в полночь по Алматы.', 429, 'DAILY_LIMIT',
                                today=today, worst_usd=worst_usd)
                cursor.execute(
                    'INSERT INTO video_tts_requests (video_id, user_id, session_id, line_id, voice, style, model, text, '
                    'chars, reserved_usd) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id',
                    (video_id, user_id, session_id, line_id, voice, style_key, model, text, len(text), worst_usd))
                request_id = cursor.fetchone()[0]

            try:
                result = vertex.synthesize(prompt_text, voice)
            except VertexError as exc:
                cost = worst_usd if exc.billed else 0.0
                with db._get_cursor() as cursor:
                    cursor.execute("UPDATE video_tts_requests SET status = 'error', cost_usd = %s, http_status = %s, "
                                   'error = %s, finished_at = NOW() WHERE id = %s',
                                   (cost, exc.status or None, str(exc)[:500], request_id))
                if exc.status in (0, 429, 500, 502, 503, 504) and not exc.billed:
                    return fail('Vertex перегружен, повторите позже', 503, 'VERTEX_BUSY',
                                retry_after=RETRY_VERTEX_SECONDS)
                return fail(str(exc), 502, 'VERTEX_ERROR')

            pcm, rate = result['pcm'], result['rate']
            audio_seconds = len(pcm) / 2 / rate if rate else 0.0
            cost, audio_tokens, text_tokens = budget.actual_cost(result['usage'], model, audio_seconds)
            status = 'ok' if pcm else 'empty'
            with db._get_cursor() as cursor:
                cursor.execute(
                    'UPDATE video_tts_requests SET status = %s, cost_usd = %s, audio_tokens = %s, text_tokens = %s, '
                    'audio_ms = %s, elapsed_ms = %s, http_status = %s, finish_reason = %s, model_version = %s, '
                    'response_id = %s, usage = %s::jsonb, meta = %s::jsonb, finished_at = NOW() WHERE id = %s',
                    (status, cost, audio_tokens, text_tokens, int(audio_seconds * 1000), result['elapsed_ms'],
                     result['status'], result['finish_reason'], result['model_version'], result['response_id'],
                     json.dumps(result['usage'], ensure_ascii=False), json.dumps(result['meta'], ensure_ascii=False),
                     request_id))
                state = video_state(cursor, video_id)
                today = today_state(cursor, user_id)
            info = {'request_id': request_id, 'cost_usd': cost, 'worst_usd': worst_usd, 'worst_audio_tokens':
                    worst_tokens, 'audio_tokens': audio_tokens, 'text_tokens': text_tokens, 'model': model,
                    'model_version': result['model_version'], 'response_id': result['response_id'],
                    'finish_reason': result['finish_reason'], 'usage': result['usage'], 'voice': voice,
                    'style': style_key, 'elapsed_ms': result['elapsed_ms'], 'video': state, 'today': today}
            if not pcm:
                return fail(f'Vertex не дал звука (finishReason {result["finish_reason"]})', 502, 'NO_AUDIO', **info)
            return jsonify({**info, 'audio': base64.b64encode(pcm).decode('ascii'), 'rate': rate,
                            'format': 's16le', 'channels': 1, 'audio_seconds': round(audio_seconds, 3)})
        finally:
            slots.release()

    # ── панель суперадмина ───────────────────────────────────────────────────

    def super_admin_only(handler):
        def wrapper(*args, **kwargs):
            refusal = portal_only()
            if refusal:
                return refusal
            with db._get_cursor() as cursor:
                allowed = super_admin(cursor, int(g.user_id))
            if not allowed:
                return fail('Выдавать доступ к озвучке роликов может только суперадмин', 403, 'FORBIDDEN')
            return handler(*args, **kwargs)
        wrapper.__name__ = handler.__name__
        return wrapper

    @admin.route('/access', methods=['GET', 'OPTIONS'])
    @require_api_key
    @guarded
    @super_admin_only
    def access_list():
        start, _end = budget.day_bounds()
        with db._get_cursor() as cursor:
            cursor.execute(
                f"""SELECT a.user_id, u.name, u.role, d.name, a.granted_at, gb.name,
                           COALESCE(t.spent, 0), COALESCE(m.spent, 0), COALESCE(m.videos, 0), m.last_used,
                           COALESCE(s.sessions, 0)
                    FROM video_tts_access a
                    JOIN users u ON u.id = a.user_id
                    LEFT JOIN departments d ON d.id = u.department_id
                    LEFT JOIN users gb ON gb.id = a.granted_by
                    LEFT JOIN LATERAL (SELECT {_SPENT_SQL} AS spent FROM video_tts_requests r
                                       WHERE r.user_id = a.user_id AND r.created_at >= %s) t ON TRUE
                    LEFT JOIN LATERAL (SELECT {_SPENT_SQL} AS spent, COUNT(DISTINCT video_id) AS videos,
                                              MAX(created_at) AS last_used
                                       FROM video_tts_requests r
                                       WHERE r.user_id = a.user_id AND r.created_at >= NOW() - INTERVAL '30 days') m ON TRUE
                    LEFT JOIN LATERAL (SELECT COUNT(DISTINCT session_id) AS sessions FROM video_tts_device_codes c
                                       WHERE c.user_id = a.user_id AND c.status = 'used'
                                         AND c.session_id IS NOT NULL) s ON TRUE
                    WHERE a.revoked_at IS NULL""", (start,))
            rows = cursor.fetchall()
        items = [{'user_id': r[0], 'name': r[1], 'role': r[2], 'department': r[3], 'granted_at': _iso(r[4]),
                  'granted_by': r[5], 'spent_today_usd': _money(r[6]), 'spent_30d_usd': _money(r[7]),
                  'videos_30d': int(r[8] or 0), 'last_used_at': _iso(r[9]), 'mcp_logins': int(r[10] or 0)}
                 for r in rows]
        return jsonify({'daily_limit_usd': daily_limit(), 'items': items})

    @admin.route('/candidates', methods=['GET', 'OPTIONS'])
    @require_api_key
    @guarded
    @super_admin_only
    def access_candidates():
        """Действующие учётки без доступа. Целиком, а поиск — в окне: кириллица в LOWER/ILIKE зависит от локали
        базы, а людей в портале — сотни, не миллионы."""
        with db._get_cursor() as cursor:
            cursor.execute(
                """SELECT u.id, u.name, u.role, d.name FROM users u
                   LEFT JOIN departments d ON d.id = u.department_id
                   WHERE COALESCE(LOWER(u.status), '') NOT IN ('fired', 'dismissal')
                     AND NOT EXISTS (SELECT 1 FROM video_tts_access a
                                     WHERE a.user_id = u.id AND a.revoked_at IS NULL)""")
            rows = cursor.fetchall()
        # Суперадминам выдавать нечего: озвучка открыта им и так.
        return jsonify({'items': [{'user_id': r[0], 'name': r[1], 'role': r[2], 'department': r[3]}
                                  for r in rows if not is_super_admin_role(r[2])]})

    @admin.route('/access', methods=['POST'])
    @require_api_key
    @guarded
    @super_admin_only
    def access_grant():
        try:
            target = int(body().get('user_id'))
        except (TypeError, ValueError):
            return fail('Нужен user_id', 400, 'BAD_REQUEST')
        admin_id = int(g.user_id)
        with db._get_cursor() as cursor:
            cursor.execute('SELECT name, status FROM users WHERE id = %s', (target,))
            row = cursor.fetchone()
            if not row:
                return fail('Сотрудник не найден', 404, 'NOT_FOUND')
            if str(row[1] or '').strip().lower() in DISMISSED:
                return fail('Сотрудник уволен', 400, 'DISMISSED')
            cursor.execute(
                """INSERT INTO video_tts_access (user_id, granted_by) VALUES (%s, %s)
                   ON CONFLICT (user_id) DO UPDATE SET granted_by = EXCLUDED.granted_by, granted_at = NOW(),
                                                     revoked_by = NULL, revoked_at = NULL
                   WHERE video_tts_access.revoked_at IS NOT NULL""", (target, admin_id))
        log.info('Озвучка роликов: доступ выдан %s (выдал %s)', target, admin_id)
        return jsonify({'status': 'granted', 'user_id': target, 'name': row[0]})

    @admin.route('/access/<int:target>', methods=['DELETE', 'OPTIONS'])
    @require_api_key
    @guarded
    @super_admin_only
    def access_revoke(target):
        admin_id = int(g.user_id)
        with db._get_cursor() as cursor:
            cursor.execute('UPDATE video_tts_access SET revoked_by = %s, revoked_at = NOW() '
                           'WHERE user_id = %s AND revoked_at IS NULL', (admin_id, target))
            if cursor.rowcount == 0:
                return fail('У сотрудника нет доступа', 404, 'NOT_FOUND')
            cursor.execute("SELECT DISTINCT session_id FROM video_tts_device_codes "
                           "WHERE user_id = %s AND status = 'used' AND session_id IS NOT NULL", (target,))
            sessions = [str(r[0]) for r in cursor.fetchall()]
        closed = 0
        for session_id in sessions:
            try:
                revoke_session(session_id, target)
                closed += 1
            except Exception:  # noqa: BLE001 — доступ забран всё равно: каждая ручка его проверяет
                log.exception('Озвучка роликов: сессия MCP %s не закрыта', session_id)
        log.info('Озвучка роликов: доступ забран у %s (забрал %s), закрыто сессий MCP %s', target, admin_id, closed)
        return jsonify({'status': 'revoked', 'user_id': target, 'sessions_closed': closed})

    return [bp, admin]
