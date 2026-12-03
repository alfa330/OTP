# -*- coding: utf-8 -*-
"""Клиент Google Cloud Storage для всего портала — без запросов по уснувшим соединениям.

Клиент свой у каждого потока (сессия requests на потоки не делится), а ключ сервисного
аккаунта и выданный по нему токен — один на процесс: ссылка на запись звонка с тем же
клиентом стоит 0,4 с, с новым — 3 с (замер 01.12.2026, b4d0a3f6).

Но клиент, живущий в потоке часами, держит соединения с Google открытыми, а на проде
(Yandex Cloud) соединение, простоявшее без дела минуты, по дороге тихо умирает: следующий
запрос по нему получает «Remote end closed connection without response», SSL EOF или ждёт
ответа 60 с. requests такой POST сам не повторяет, токен google-auth тоже. 02–03.12.2026 так
не сохранилось 14 фото «Дресс-кода» из 54 («Внутренняя ошибка раздела»; до общего клиента —
0 из 94) и каждая десятая запись звонка от моста «Касаний» после паузы; так же раз в час-два
падает обновление токена у долгоживущих клиентов Vertex. Свежие соединения при этом
работают: ИИ того же «Дресс-кода» берёт токен по новому соединению и не падал ни разу.

Поэтому здесь:
- соединение, простоявшее дольше IDLE_RECONNECT_SECONDS, не берётся: пул закрывается перед
  запросом, и запрос идёт по новому соединению (рукопожатие TLS, токен заново не просится);
- токен (раз в час) просится каждый раз по новому соединению — прошлого уже нет в живых;
- запрос, чьё соединение оборвалось до ответа, один раз повторяется по новому соединению.
  Тайм-аут подключения не повторяется: это не уснувшее соединение, а нет сети.
"""
import json
import logging
import os
import threading
import time

import requests
from google.auth.transport import requests as google_requests
from requests.adapters import HTTPAdapter

log = logging.getLogger(__name__)


def _env_seconds(name, default, minimum):
    try:
        value = float(str(os.getenv(name, default)).strip())
    except (TypeError, ValueError):
        value = float(default)
    return max(float(minimum), value)


# Сколько соединение может простоять и ещё быть взятым. Сколько держит дорога на проде,
# неизвестно (обрывы видны после пауз в минуты); 30 с — с запасом, а цена переподключения —
# одно рукопожатие TLS.
IDLE_RECONNECT_SECONDS = _env_seconds('GCS_IDLE_RECONNECT_SECONDS', 30, 1)
# Обновление токена, если вызывающий не задал своего срока (у google-auth — 120 с).
TOKEN_TIMEOUT_SECONDS = 30
# Как у клиента google-cloud по умолчанию (google.cloud.client._CREDENTIALS_REFRESH_TIMEOUT).
REFRESH_TIMEOUT_SECONDS = 300

_REPLAYABLE = (bytes, bytearray, str, dict, list, tuple)


class FreshTokenRequest(google_requests.Request):
    """Транспорт google-auth для токена: на каждый вызов своя сессия и своё соединение."""

    def __init__(self):  # pylint: disable=super-init-not-called
        # Сессию родителя не заводим: держать её от токена до токена и было ошибкой.
        self.session = None

    def __call__(self, url, method='GET', body=None, headers=None, timeout=None, **kwargs):
        session = requests.Session()
        # Как у google-auth: обрыв при подключении повторяется, POST после отправки — нет.
        session.mount('https://', HTTPAdapter(max_retries=3))
        try:
            return google_requests.Request(session)(
                url, method=method, body=body, headers=headers,
                timeout=TOKEN_TIMEOUT_SECONDS if timeout is None else timeout, **kwargs)
        finally:
            session.close()


class GcsSession(google_requests.AuthorizedSession):
    """Сессия клиента хранилища: запрос не уходит по соединению, которое долго простояло."""

    def __init__(self, credentials):
        super().__init__(credentials, refresh_timeout=REFRESH_TIMEOUT_SECONDS,
                         auth_request=FreshTokenRequest())
        self._idle_since = None

    def request(self, method, url, data=None, headers=None, **kwargs):
        idle_since = self._idle_since
        if idle_since is not None and time.monotonic() - idle_since > IDLE_RECONNECT_SECONDS:
            self.close()
        try:
            try:
                return super().request(method, url, data=data, headers=headers, **kwargs)
            except requests.exceptions.ConnectionError as error:
                if isinstance(error, requests.exceptions.ConnectTimeout) or not (
                        data is None or isinstance(data, _REPLAYABLE)):
                    raise
                log.warning('Хранилище Google: %s оборвался до ответа (%s), повтор по новому соединению',
                            method, _cause(error))
                self.close()
                return super().request(method, url, data=data, headers=headers, **kwargs)
        finally:
            self._idle_since = time.monotonic()


def _cause(error):
    """Самая глубокая причина обрыва (RemoteDisconnected, SSLEOFError…) — для журнала."""
    for _ in range(8):
        inner = getattr(error, 'reason', None)
        if not isinstance(inner, BaseException):
            inner = next((a for a in getattr(error, 'args', ()) if isinstance(a, BaseException)), None)
        if inner is None:
            break
        error = inner
    return type(error).__name__


_CREDENTIALS = {}
_CREDENTIALS_LOCK = threading.Lock()
_THREAD = threading.local()


def _credentials(content):
    """Ключ сервисного аккаунта с областями хранилища — один объект и один токен на процесс.

    Области ставятся здесь: ключ без них storage.Client копирует с областями сам
    (with_scopes_if_required), и токен был бы у каждого потока свой."""
    from google.cloud import storage
    from google.oauth2 import service_account

    with _CREDENTIALS_LOCK:
        credentials = _CREDENTIALS.get(content)
        if credentials is None:
            credentials = service_account.Credentials.from_service_account_info(
                json.loads(content), scopes=storage.Client.SCOPE)
            _CREDENTIALS.clear()
            _CREDENTIALS[content] = credentials
        return credentials


def thread_client():
    """Клиент GCS этого потока: ключ из GOOGLE_APPLICATION_CREDENTIALS_CONTENT, иначе окружение."""
    from google.cloud import storage

    content = os.getenv('GOOGLE_APPLICATION_CREDENTIALS_CONTENT') or ''
    cached = getattr(_THREAD, 'client', None)
    if cached is not None and getattr(_THREAD, 'key', None) == content:
        return cached
    if cached is not None:
        try:
            cached._http.close()
        except Exception:
            pass
    if content:
        credentials = _credentials(content)
        client = storage.Client(credentials=credentials, _http=GcsSession(credentials))
    else:
        client = storage.Client()
    _THREAD.client = client
    _THREAD.key = content
    return client
