# -*- coding: utf-8 -*-
"""«Дорога до Google» для тестов клиента хранилища: свой HTTP-сервер на 127.0.0.1.

Отвечает за токен (`/token`) и за загрузку объекта в бакет (`/upload/storage/v1/b/…`) так, как
отвечает Google, и ведёт себя как дорога на проде 02–03.12.2026: соединение, простоявшее без
дела дольше `idle_limit`, он, получив по нему запрос, закрывает без ответа — клиент видит
«Remote end closed connection without response».

Настоящие google-cloud-storage, google-auth, requests и urllib3 ходят сюда сами: ключ
сервисного аккаунта с `token_uri` на этот сервер, адрес хранилища — API_ENDPOINT_OVERRIDE.
"""
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_KEY_PEM = []


def private_key_pem():
    """RSA-ключ для подписи запроса токена (настоящий, на время прогона)."""
    if not _KEY_PEM:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        _KEY_PEM.append(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()).decode('ascii'))
    return _KEY_PEM[0]


class _Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def setup(self):
        super().setup()
        self.idle_since = None
        with self.server.lock:
            self.server.connections += 1

    def log_message(self, *args):
        pass

    def handle_one_request(self):
        self.raw_requestline = self.rfile.readline(65537)
        if not self.raw_requestline:
            self.close_connection = True
            return
        if not self.parse_request():
            return
        body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        path = self.path.split('?')[0]
        if self.idle_since is not None and time.monotonic() - self.idle_since > self.server.idle_limit:
            # Дорога соединение уже «забыла»: запрос прочитан, ответа не будет.
            with self.server.lock:
                self.server.dropped.append(path)
            self.close_connection = True
            return
        self._answer(path, body)
        self.wfile.flush()
        self.idle_since = time.monotonic()

    def _answer(self, path, body):
        server = self.server
        if path == '/token':
            with server.lock:
                server.tokens += 1
                token = 'token-%d' % server.tokens
            payload = {'access_token': token, 'expires_in': server.token_ttl, 'token_type': 'Bearer'}
        elif path.startswith('/upload/storage/v1/b/'):
            bucket = path.split('/')[5]
            match = re.search(rb'"name":\s*"([^"]+)"', body)
            name = match.group(1).decode() if match else '?'
            with server.lock:
                server.objects[(bucket, name)] = self.headers.get('Authorization')
            payload = {'bucket': bucket, 'name': name, 'generation': '1', 'size': str(len(body))}
        else:
            payload = {'error': {'code': 404, 'message': 'not found'}}
        data = json.dumps(payload).encode()
        self.send_response(200 if 'error' not in payload else 404)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Road(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, idle_limit=0.3, token_ttl=3600):
        super().__init__(('127.0.0.1', 0), _Handler)
        self.idle_limit = idle_limit
        self.token_ttl = token_ttl
        self.lock = threading.Lock()
        self.connections = 0      # принятых TCP-соединений
        self.tokens = 0           # выданных токенов
        self.dropped = []         # пути запросов, оборванных без ответа
        self.objects = {}         # (бакет, имя) → заголовок Authorization загрузки
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base(self):
        return 'http://127.0.0.1:%d' % self.server_address[1]

    def credentials_json(self):
        return json.dumps({
            'type': 'service_account', 'project_id': 'otp-test', 'private_key_id': 'test-key',
            'private_key': private_key_pem(), 'client_email': 'otp-test@otp-test.iam.gserviceaccount.com',
            'client_id': '1', 'token_uri': self.base + '/token',
        })

    def close(self):
        self.shutdown()
        self.server_close()


def install(monkeypatch, road, storage_base=None):
    """Направить клиент портала на дорогу: ключ, адрес хранилища, пустые кэши клиента."""
    from common import gcs_client
    monkeypatch.setenv('GOOGLE_APPLICATION_CREDENTIALS_CONTENT', road.credentials_json())
    monkeypatch.setenv('API_ENDPOINT_OVERRIDE', storage_base or road.base)
    monkeypatch.setattr(gcs_client, '_THREAD', threading.local())
    monkeypatch.setattr(gcs_client, '_CREDENTIALS', {})


def quiet(client):
    """google-cloud-storage 3.x читает метаданные бакета своим потоком через ту же сессию
    (_bucket_metadata_cache); на проде стоит 2.18.2, где этого нет. Выключаем, чтобы запросы
    к дороге шли так же, как на проде, и счёт соединений и токенов был тем же."""
    if getattr(client, '_bucket_metadata_cache', None) is not None:
        client._bucket_metadata_cache = None
    return client


def upload(client, name, data=b'jpeg', **kwargs):
    quiet(client).bucket('test-bucket').blob(name).upload_from_string(
        data, content_type='image/jpeg', **kwargs)
