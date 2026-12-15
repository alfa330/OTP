# -*- coding: utf-8 -*-
"""Файл из Google Cloud Storage по частям — чтобы портал отдавал его человеку сам, без зависаний.

Зачем отдельно от common/gcs_client.py. На проде (Yandex Cloud) соединение с Google часто
застревает посреди файла: ошибки нет, байты просто перестают приходить. 15.12.2026 первая
загрузка одного и того же файла в 2,4 МБ заняла 4–6 с в одиннадцати случаях из восемнадцати и
10–74 с в остальных семи. Клиент хранилища ждёт такое соединение до минуты и начинает файл
сначала — фоновой работе это терпимо, человеку у плеера нет.

Здесь застрявшее соединение бросается через две секунды, и чтение продолжается с того же байта
по новому — на другой адрес Google. Дорога до каждого адреса своя: в тот же день из двух копий
портала на одном узле раз за разом зависала одна и та же, а вторая качала без задержек. Адрес,
на котором застряло, уходит в конец списка.

Запрос к Google — по подписанной ссылке: подпись считается на месте, за токеном никуда не ходим.
"""
import http.client
import logging
import random
import re
import socket
import ssl
import threading
import time
from datetime import timedelta
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

STORAGE = 'https://storage.googleapis.com'

CONNECT_SECONDS = 3.0       # соединение и TLS
ANSWER_SECONDS = 4.0        # от запроса до заголовков ответа
STALL_SECONDS = 2.0         # тишина посреди файла
# Байты идут, но еле-еле: за окно пришло меньше положенного — тоже застряло. Обычная скорость
# прода — около 500 КБ/с, разговору нужно 16 КБ/с (WAV 8 кГц).
SLOW_WINDOW_SECONDS = 3.0
SLOW_WINDOW_BYTES = 150 * 1024
SLOW_RETRIES = 3            # не помогло — медленно везде, дальше терпим
GIVE_UP_SECONDS = 15.0      # столько без единого нового байта — Google недоступен
PAUSE_SECONDS = 0.25        # между попытками: отказ бывает мгновенным, крутиться впустую незачем
CHUNK_BYTES = 64 * 1024
LINK_MINUTES = 60           # с запасом на самый долгий файл: ссылка живёт внутри портала

_CONTENT_RANGE = re.compile(r'^bytes (\d+)-(\d+)/(\d+)$')


class StorageError(Exception):
    """Файл не отдан."""


class Missing(StorageError):
    """Файла в хранилище нет."""


class Unreachable(StorageError):
    """Google не отвечает или отказал."""


class OutOfRange(StorageError):
    """Просят байты за концом файла."""


# ── Адреса ───────────────────────────────────────────────────────────────────

_TROUBLE = {}               # адрес Google → когда на нём застряло
_TROUBLE_LOCK = threading.Lock()


def _resolve(host, port):
    """IPv4-адреса хранилища. IPv6 у подов нет: такая попытка только тратила бы время."""
    found = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    return list(dict.fromkeys(item[4][0] for item in found))


def _next_address(host, port):
    """Адрес для новой попытки: сначала те, на которых не застревало, потом — давнее всего."""
    addresses = _resolve(host, port)
    random.shuffle(addresses)
    with _TROUBLE_LOCK:
        return min(addresses, key=lambda address: _TROUBLE.get(address, 0))


def _note_trouble(address):
    with _TROUBLE_LOCK:
        _TROUBLE[address] = time.monotonic()
        if len(_TROUBLE) > 64:      # адреса у Google меняются, копить их незачем
            del _TROUBLE[min(_TROUBLE, key=_TROUBLE.get)]


# ── Соединение ───────────────────────────────────────────────────────────────

_TLS = {}
_TLS_LOCK = threading.Lock()


def _tls_context():
    """Один на процесс: каждое создание читает весь набор корневых сертификатов."""
    with _TLS_LOCK:
        if 'context' not in _TLS:
            import certifi
            _TLS['context'] = ssl.create_default_context(cafile=certifi.where())
        return _TLS['context']


class _Connection(http.client.HTTPConnection):
    """Соединение с выбранным адресом Google под его именем — сертификат проверяется по имени."""

    def __init__(self, address, host, port, secure):
        super().__init__(host, port, timeout=CONNECT_SECONDS)
        self._address = address
        self._secure = secure
        if secure:
            self.default_port = 443     # иначе в Host попадёт «:443», и подпись не сойдётся

    def connect(self):
        sock = socket.create_connection((self._address, self.port), self.timeout)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if self._secure:
                sock = _tls_context().wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise
        self.sock = sock


def _signed_target(path):
    """'бакет/объект' → части подписанной ссылки на чтение. Без похода в сеть."""
    from common.gcs_client import thread_client
    bucket, _, name = str(path or '').partition('/')
    if not bucket or not name:
        raise Missing('путь без бакета')
    url = thread_client().bucket(bucket).blob(name).generate_signed_url(
        version='v4', expiration=timedelta(minutes=LINK_MINUTES), method='GET', api_access_endpoint=STORAGE)
    return urlsplit(url)


# ── Чтение ───────────────────────────────────────────────────────────────────

class RemoteRange:
    """Открытый кусок файла: байты first…last включительно, size — размер всего файла.

    Отдаёт байты по мере прихода. Застряло или оборвалось — продолжает с того же места по новому
    соединению. Не вышло за GIVE_UP_SECONDS — бросает Unreachable."""

    def __init__(self, target):
        self._target = target
        self._secure = target.scheme == 'https'
        self._port = target.port or (443 if self._secure else 80)
        self._connection = None
        self._response = None
        self._address = None
        self._started = self._silent_since = time.monotonic()
        self._slow_left = SLOW_RETRIES
        self.first = self.last = self.size = None
        self.answered_after = None      # сколько ждали первый ответ, с
        self.sent = 0                   # сколько байт отдано
        self.reconnects = 0

    def open(self, first, last):
        """Первый ответ: он же говорит размер файла. first < 0 — столько байт с конца."""
        if first < 0:
            wanted = 'bytes=%d' % first
        else:
            wanted = 'bytes=%d-%s' % (first, '' if last is None else last)
        self._request(wanted, fresh=True)
        self.answered_after = time.monotonic() - self._started
        return self

    def __iter__(self):
        position = self.first
        waited = got = 0
        while position <= self.last:
            asked = time.monotonic()
            # Молчание Google считаем с начала ожидания: пока байты забирал браузер — не в счёт.
            self._silent_since = self._silent_since or asked
            try:
                chunk = self._response.read1(min(CHUNK_BYTES, self.last - position + 1))
                reason = 'соединение закрыто раньше конца файла'
            except (OSError, http.client.HTTPException) as error:
                chunk, reason = b'', error
            if chunk:
                waited += time.monotonic() - asked
                got += len(chunk)
                position += len(chunk)
                self.sent += len(chunk)
                self._silent_since = None
                yield chunk
                if waited < SLOW_WINDOW_SECONDS or position > self.last:
                    continue
                slow, waited, got = got < SLOW_WINDOW_BYTES, 0, 0
                if not slow or not self._slow_left:
                    continue
                self._slow_left -= 1
                reason = 'слишком медленно'
            waited = got = 0
            self._trouble(reason)
            self._request('bytes=%d-%d' % (position, self.last))

    def close(self):
        connection, self._connection, self._response = self._connection, None, None
        if connection is not None:
            connection.close()

    def _request(self, wanted, fresh=False):
        """Запрос, пока не ответят: каждая попытка — новое соединение, по возможности другой адрес."""
        while True:
            try:
                self._ask(wanted, fresh)
                return
            except (OSError, http.client.HTTPException, _Busy) as error:
                self._trouble(error)
            time.sleep(PAUSE_SECONDS)

    def _ask(self, wanted, fresh):
        self._address = None
        self._address = _next_address(self._target.hostname, self._port)
        self._connection = connection = _Connection(self._address, self._target.hostname, self._port, self._secure)
        connection.connect()
        connection.sock.settimeout(ANSWER_SECONDS)
        # identity — чтобы байты и длина были те же, что у файла.
        connection.request('GET', '%s?%s' % (self._target.path, self._target.query),
                           headers={'Range': wanted, 'Accept-Encoding': 'identity'})
        response = connection.getresponse()
        status = response.status
        if status == 429 or status >= 500:
            raise _Busy('HTTP %d' % status)
        if status == 404:
            raise Missing('файла в хранилище нет')
        if status == 416:
            raise OutOfRange('файл короче')     # насколько — Google не говорит
        match = _CONTENT_RANGE.match(response.headers.get('Content-Range') or '')
        if status != 206 or not match:
            raise Unreachable('Google ответил HTTP %d' % status)
        first, last, size = (int(value) for value in match.groups())
        if fresh:
            self.first, self.last, self.size = first, last, size
        elif (first, size) != (self.first + self.sent, self.size):
            raise Unreachable('файл в хранилище сменился посреди чтения')
        connection.sock.settimeout(STALL_SECONDS)
        self._response = response

    def _trouble(self, reason):
        """Соединение бросаем и запоминаем его адрес; молчание затянулось — Unreachable."""
        address = self._address
        self.close()
        self.reconnects += 1
        if address:
            _note_trouble(address)
        now = time.monotonic()
        self._silent_since = self._silent_since or now
        if now - self._silent_since > GIVE_UP_SECONDS:
            raise Unreachable('Google молчит дольше %d с: %s' % (GIVE_UP_SECONDS, _short(reason)))
        log.info('Хранилище Google: %s, отдано %d КБ — продолжаю по новому соединению (был %s)',
                 _short(reason), self.sent // 1024, address or 'адрес не получен')


class _Busy(Exception):
    """Google просит повторить позже (429, 5xx)."""


def _short(reason):
    if isinstance(reason, _Busy) or not isinstance(reason, BaseException):
        return str(reason)
    return type(reason).__name__


def open_range(path, first=0, last=None):
    """Открыть байты first…last файла 'бакет/объект' (last=None — до конца, first < 0 — с конца).

    Ответ Google уже получен: размер известен. Нет файла — Missing, просят за его концом —
    OutOfRange, Google недоступен — Unreachable. Закрыть — за вызвавшим."""
    remote = RemoteRange(_signed_target(path))
    try:
        return remote.open(first, last)
    except BaseException:
        remote.close()
        raise
