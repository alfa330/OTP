"""Портал iCORE: вход кодом (как у телевизоров, RFC 8628), сессия и вызовы озвучки.

Пароль сюда не попадает никогда: MCP получает код, открывает страницу портала «Разрешить», человек жмёт
кнопку в своём обычном входе, MCP забирает сессию. Сессия узкая — сервер пускает с ней только в озвучку
роликов, — лежит в ~/.icore-video/credentials.json с правами 0600 и отзывается командой «выйти» (logout)
или на сервере. Токены в ответы инструментов и в журнал не пишутся.

Куки не храним: клиент на каждый запрос новый. Ответ на обновление токена несёт и куки сайта, а запрос с
куками без Origin сервер портала считает подделкой (защита от CSRF) — MCP живёт только на токенах.
"""
import os
import platform
import threading
import time

import httpx

from . import __version__, store

API_DEFAULT = 'https://api.icorehub.kz'


class PortalError(Exception):
    def __init__(self, message, code=None, status=0, body=None, retry_after=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.body = body or {}
        self.retry_after = retry_after


SIGNED_OUT = 'SIGNED_OUT'


def _token_ok(value):
    """Токен портала — печатный ASCII (JWT): иначе его нельзя даже положить в заголовок."""
    return isinstance(value, str) and bool(value) and value.isascii() and value.isprintable() and ' ' not in value


def _os_part():
    system = platform.system()
    if system == 'Darwin':
        version = (platform.mac_ver()[0] or '').replace('.', '_')
        return f'Macintosh; Mac OS X {version}' if version else 'Macintosh; Mac OS X'
    if system == 'Windows':
        return 'Windows NT 10.0'
    return system or 'unknown'


def client_label():
    """Подпись для «Сессий» портала и страницы «Разрешить»: ОС разбирается тем же разбором, что у браузеров."""
    return f'icore-video-mcp/{__version__} ({_os_part()})'


class Portal:
    def __init__(self, api=None):
        self.api = (api or os.environ.get('ICORE_API_URL') or API_DEFAULT).rstrip('/')
        self._refresh_lock = threading.Lock()
        self._pending = None
        self.denied_reason = ''

    # ── сессия на диске ──────────────────────────────────────────────────────
    def _creds_path(self):
        return store.path('credentials.json')

    def creds(self):
        data = store.read_json(self._creds_path())
        if not isinstance(data, dict) or data.get('api') != self.api or not _token_ok(data.get('refresh_token')):
            return None
        if not _token_ok(data.get('access_token')):
            data['access_token'] = ''           # повреждён — сервер ответит 401, и токен обновится
        return data

    def _save(self, data):
        store.write_json(self._creds_path(), {**data, 'api': self.api, 'saved_at': int(time.time())}, private=True)

    def _forget(self):
        try:
            os.remove(self._creds_path())
        except FileNotFoundError:
            pass

    def user(self):
        creds = self.creds()
        return (creds or {}).get('user') or None

    # ── HTTP ─────────────────────────────────────────────────────────────────
    def _send(self, method, route, json=None, token=None, extra_headers=None, timeout=60.0):
        headers = {'Accept': 'application/json', 'User-Agent': client_label()}
        if token:
            headers['Authorization'] = f'Bearer {token}'
            headers['X-Auth-Transport'] = 'bearer'
        headers.update(extra_headers or {})
        try:
            with httpx.Client(timeout=timeout) as client:
                return client.request(method, self.api + route, json=json, headers=headers)
        except httpx.HTTPError as exc:
            raise PortalError(f'Портал {self.api} недоступен: {str(exc)[:160]}', 'NETWORK') from exc

    @staticmethod
    def _json(response):
        try:
            data = response.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    # ── вход ─────────────────────────────────────────────────────────────────
    def start_login(self):
        response = self._send('POST', '/api/video-tts/device/start', json={'client': client_label()})
        data = self._json(response)
        if response.status_code != 200:
            raise PortalError(data.get('error') or f'Портал ответил {response.status_code}', data.get('code'),
                              response.status_code, data)
        self._pending = {**data, 'started': time.time()}
        return self._pending

    def pending_login(self):
        pending = self._pending
        if pending and time.time() < pending['started'] + pending['expires_in']:
            return pending
        self._pending = None
        return None

    def poll_login(self, wait_seconds=50.0):
        """'ok' | 'pending' | 'denied' | 'expired'. Ждёт подтверждения не дольше wait_seconds."""
        pending = self.pending_login()
        if not pending:
            return 'expired'
        interval = float(pending.get('interval') or 3)
        deadline = time.time() + wait_seconds
        while True:
            response = self._send('POST', '/api/video-tts/device/token', json={'device_code': pending['device_code']})
            data = self._json(response)
            if response.status_code == 200 and data.get('access_token'):
                self._save({'access_token': data['access_token'], 'refresh_token': data['refresh_token'],
                            'user': data.get('user') or {}})
                self._pending = None
                return 'ok'
            error = data.get('error')
            if error == 'access_denied':
                self._pending = None
                self.denied_reason = data.get('reason') or ''
                return 'denied'
            if error in ('expired_token', 'invalid_grant'):
                self._pending = None
                return 'expired'
            if error == 'slow_down':
                interval += 2
            elif error != 'authorization_pending':
                raise PortalError(error or f'Портал ответил {response.status_code}', data.get('code'),
                                  response.status_code, data)
            if time.time() + interval > deadline:
                return 'pending'
            time.sleep(interval)

    def logout(self):
        creds = self.creds()
        if creds:
            try:
                # Сервер гасит сессию по токену даже с истёкшим сроком (проверяется подпись, не срок).
                self._send('POST', '/api/logout', token=creds.get('access_token'), timeout=20)
            except PortalError:
                pass
        self._forget()
        self._pending = None
        return bool(creds)

    # ── вызовы ───────────────────────────────────────────────────────────────
    def _refresh(self, stale_access):
        with self._refresh_lock:
            creds = self.creds()
            if not creds:
                raise PortalError('Вход в портал не выполнен — нужен вход (инструмент login)', SIGNED_OUT, 401)
            if creds.get('access_token') != stale_access:
                return creds                        # другой поток уже обновил
            response = self._send('POST', '/api/auth/refresh',
                                  json={'refresh_token': creds['refresh_token'], 'auth_transport': 'bearer'},
                                  extra_headers={'X-Auth-Transport': 'bearer', 'X-Refresh-Token': creds['refresh_token']})
            data = self._json(response)
            if response.status_code != 200 or not data.get('access_token'):
                if response.status_code in (401, 403):
                    self._forget()
                    raise PortalError('Вход в портал истёк или отозван — нужен новый вход (инструмент login)',
                                      SIGNED_OUT, 401)
                raise PortalError(data.get('error') or f'Портал ответил {response.status_code}', data.get('code'),
                                  response.status_code, data)
            creds.update(access_token=data['access_token'], refresh_token=data.get('refresh_token') or creds['refresh_token'])
            self._save(creds)
            return creds

    def call(self, method, route, json=None, timeout=180.0):
        creds = self.creds()
        if not creds:
            raise PortalError('Вход в портал не выполнен — нужен вход (инструмент login)', SIGNED_OUT, 401)
        response = self._send(method, route, json=json, token=creds['access_token'], timeout=timeout)
        if response.status_code == 401:
            creds = self._refresh(creds['access_token'])
            response = self._send(method, route, json=json, token=creds['access_token'], timeout=timeout)
            if response.status_code == 401:
                self._forget()
                raise PortalError('Вход в портал истёк или отозван — нужен новый вход (инструмент login)', SIGNED_OUT, 401)
        data = self._json(response)
        if response.status_code >= 400:
            retry = response.headers.get('Retry-After')
            raise PortalError(data.get('error') or f'Портал ответил {response.status_code}', data.get('code'),
                              response.status_code, data, retry_after=float(retry) if retry else None)
        return data

    # ── озвучка ──────────────────────────────────────────────────────────────
    def config(self):
        return self.call('GET', '/api/video-tts/config')

    def create_video(self, title):
        return self.call('POST', '/api/video-tts/videos', json={'title': title})

    def video(self, video_id):
        return self.call('GET', f'/api/video-tts/videos/{int(video_id)}')

    def synthesize(self, video_id, text, voice, style, line_id=None, on_wait=None):
        """Одна реплика. Занятость сервера (429 BUSY) и перегрузка Vertex (503) — пауза и повтор: Google такие
        ответы не тарифицирует. Потолок ролика, дневной предел, ошибки — PortalError с кодом."""
        payload = {'video_id': int(video_id), 'text': text, 'voice': voice, 'style': style, 'line_id': line_id}
        busy_tries, vertex_waits = 0, [15, 30, 45, 60]
        while True:
            try:
                return self.call('POST', '/api/video-tts/synthesize', json=payload, timeout=200)
            except PortalError as exc:
                if exc.code == 'BUSY' and busy_tries < 40:
                    busy_tries += 1
                    wait = exc.retry_after or 3
                elif exc.code == 'VERTEX_BUSY' and vertex_waits:
                    wait = max(exc.retry_after or 0, vertex_waits.pop(0))
                else:
                    raise
                if on_wait:
                    on_wait(exc.code, wait)
                time.sleep(wait)
