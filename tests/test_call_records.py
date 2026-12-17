# -*- coding: utf-8 -*-
"""Запись звонка отдаёт портал, а не хранилище Google (common/call_records.py, common/gcs_reader.py).

15.12.2026, отдел продаж: «вот такая ошибка есть в офисной сети при попытке прослушать звонок» —
браузер из их сети получал от storage.googleapis.com начало файла, а дальше обрыв. Портал на проде
до Google тоже доходит не всегда: соединение замирает посреди файла без ошибки.

Вместо Google — свой сервер на 127.0.0.1, который ведёт себя как эта дорога: замирает, рвёт
соединение, молчит, отвечает 503, цедит по капле. Чтение, HTTP и сервер приложения настоящие.
"""
import ast
import base64
import http.client
import json
import socket
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import pytest
from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gcs_road  # noqa: E402
import source_cache  # noqa: E402

from common import call_records, gcs_reader  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BODY = bytes(range(256)) * 2400                     # 600 КБ: сдвиг хотя бы на байт виден сравнением
PATH = 'test-records/uploads/freepbx-1797055365.11924.wav'
SECRET = 'учебный-секрет'


class _Google(BaseHTTPRequestHandler):
    """Чтение объекта по подписанной ссылке: Range, 206, 404, 416 — как у storage.googleapis.com."""
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802
        server = self.server
        with server.lock:
            server.asked.append(self.headers.get('Range'))
            server.hosts.append(self.headers.get('Host'))
            turn = server.script.pop(0) if server.script else 'ok'
        kind, amount = turn if isinstance(turn, tuple) else (turn, None)
        if kind == 'silent':
            return self._hold()
        if kind == 'status':
            return self._short(amount)
        data = server.objects.get(unquote(urlsplit(self.path).path))
        if data is None:
            return self._short(404)
        first, _, last = self.headers['Range'].removeprefix('bytes=').partition('-')
        size = len(data)
        if first:
            first, last = int(first), min(int(last or size - 1), size - 1)
        else:
            first, last = max(size - int(last), 0), size - 1
        if first >= size:
            return self._short(416)
        part = data[first:last + 1]
        self.send_response(206)
        self.send_header('Content-Range', 'bytes %d-%d/%d' % (first, last, size))
        self.send_header('Content-Length', str(len(part)))
        self.end_headers()
        if kind == 'drip':
            step, pause = amount
            for at in range(0, len(part), step):
                self.wfile.write(part[at:at + step])
                if server.stopping.wait(pause):
                    return None
            return None
        self.wfile.write(part if amount is None else part[:amount])
        self.wfile.flush()
        if kind == 'freeze':
            self._hold()
        if kind == 'cut':
            self.close_connection = True
        return None

    def _short(self, status):
        self.send_response(status)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def _hold(self):
        """Соединение живо, а байтов больше нет — так оно и выглядит на проде."""
        self.server.stopping.wait(20)
        self.close_connection = True


class Google(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(('127.0.0.1', 0), _Google)
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.script = []        # как вести себя на очередном запросе; кончился — отдавать как есть
        self.asked = []         # заголовки Range по порядку
        self.hosts = []
        self.objects = {'/' + PATH: BODY}

    def handle_error(self, request, client_address):
        pass                    # портал бросает застрявшие соединения — это и проверяется

    def start(self):
        threading.Thread(target=self.serve_forever, args=(0.02,), daemon=True).start()
        return self

    def close(self):
        self.stopping.set()
        self.shutdown()
        self.server_close()

    def target(self, path):
        return urlsplit('http://127.0.0.1:%d/%s?X-Goog-Signature=test' % (self.server_address[1], quote(path)))


@pytest.fixture
def google(monkeypatch):
    """Поддельный Google; терпение портала уменьшено в десять раз, чтобы тесты не ждали секунды."""
    server = Google().start()
    monkeypatch.setattr(gcs_reader, '_signed_target', server.target)
    monkeypatch.setattr(gcs_reader, '_TROUBLE', {})
    for name, value in (('CONNECT_SECONDS', 0.5), ('ANSWER_SECONDS', 0.4), ('STALL_SECONDS', 0.3),
                        ('PAUSE_SECONDS', 0.01), ('GIVE_UP_SECONDS', 1.2)):
        monkeypatch.setattr(gcs_reader, name, value)
    yield server
    server.close()


def read(first=0, last=None):
    remote = gcs_reader.open_range(PATH, first, last)
    try:
        return b''.join(remote), remote
    finally:
        remote.close()


# ── Чтение из Google ─────────────────────────────────────────────────────────

def test_whole_file_and_its_size(google):
    data, remote = read()
    assert data == BODY
    assert (remote.first, remote.last, remote.size) == (0, len(BODY) - 1, len(BODY))
    assert remote.reconnects == 0 and google.asked == ['bytes=0-']


@pytest.mark.parametrize('turn', [('freeze', 200_000), ('cut', 200_000), ('freeze', 0), ('cut', 0)])
def test_stuck_or_broken_file_goes_on_from_the_same_byte(google, turn):
    google.script = [turn]
    started = time.monotonic()
    data, remote = read()
    assert data == BODY, 'байты склеились со сдвигом или потерялись'
    assert google.asked == ['bytes=0-', 'bytes=%d-%d' % (turn[1], len(BODY) - 1)], 'скачанное не качаем второй раз'
    assert remote.reconnects == 1
    assert time.monotonic() - started < 2, 'застрявшее соединение бросаем сразу, а не через минуту'


def test_several_stops_in_a_row(google):
    google.script = [('freeze', 100_000), ('status', 503), 'silent', ('cut', 50_000), ('freeze', 1)]
    data, remote = read()
    assert data == BODY
    assert remote.reconnects == 5


def test_part_of_the_file_also_survives_a_stop(google):
    google.script = [('freeze', 1000)]
    data, _ = read(70_000, 300_000)
    assert data == BODY[70_000:300_001]
    assert google.asked == ['bytes=70000-300000', 'bytes=71000-300000']


def test_first_answer_is_not_waited_for_long(google):
    google.script = ['silent', ('status', 503)]
    data, remote = read()
    assert data == BODY
    assert remote.reconnects == 2 and 0.4 <= remote.answered_after < 1.2


def test_missing_file_and_bytes_past_the_end_are_not_retried(google):
    with pytest.raises(gcs_reader.Missing):
        gcs_reader.open_range('test-records/uploads/нет.wav')
    with pytest.raises(gcs_reader.OutOfRange):
        gcs_reader.open_range(PATH, len(BODY))
    assert len(google.asked) == 2


def test_refusal_is_not_retried(google, monkeypatch):
    google.script = [('status', 403)]
    closed = []
    real = gcs_reader._Connection.close
    monkeypatch.setattr(gcs_reader._Connection, 'close', lambda self: (closed.append(self), real(self)))
    with pytest.raises(gcs_reader.Unreachable, match='403'):
        gcs_reader.open_range(PATH)
    assert len(google.asked) == 1 and len(closed) == 1, 'отказали — соединение не бросаем открытым'


@pytest.mark.parametrize('turn', ['silent', ('freeze', 0), ('cut', 0), ('status', 503)])
def test_dead_google_is_given_up_on(google, turn):
    """В том числе когда соединение открывается, а ни одного байта файла не приходит."""
    google.script = [turn] * 10_000
    started = time.monotonic()
    with pytest.raises(gcs_reader.Unreachable):
        read()
    assert 1.0 < time.monotonic() - started < 3


def test_dead_google_in_the_middle_of_the_file(google):
    google.script = [('freeze', 100_000)] + ['silent'] * 100
    remote = gcs_reader.open_range(PATH)
    got = []
    with pytest.raises(gcs_reader.Unreachable):
        for chunk in remote:
            got.append(chunk)
    remote.close()
    assert b''.join(got) == BODY[:100_000], 'что пришло, слушателю отдано'


def test_slow_listener_is_not_taken_for_a_silent_google(google):
    """Браузер забирал байты дольше, чем портал готов ждать Google, а потом застрял сам Google."""
    google.script = [('freeze', 100_000), 'silent', ('status', 503)]
    remote = gcs_reader.open_range(PATH)
    got = []
    for chunk in remote:
        if not got:
            time.sleep(gcs_reader.GIVE_UP_SECONDS + 0.2)
        got.append(chunk)
    remote.close()
    assert b''.join(got) == BODY


def test_dripping_connection_is_replaced_but_not_for_ever(google, monkeypatch):
    monkeypatch.setattr(gcs_reader, 'SLOW_WINDOW_SECONDS', 0.2)
    google.script = [('drip', (1000, 0.02))]        # 50 КБ/с при положенных 750
    data, remote = read()
    assert data == BODY and remote.reconnects == 1

    google.asked.clear()
    google.script = [('drip', (20_000, 0.05))] * 100
    data, remote = read()
    assert data == BODY, 'медленно везде — дослушать всё равно можно'
    assert remote.reconnects == gcs_reader.SLOW_RETRIES


def test_changed_file_is_not_glued_to_the_old_one(google):
    google.script = [('freeze', 100_000)]
    remote = gcs_reader.open_range(PATH)
    google.objects['/' + PATH] = BODY + b'!'
    with pytest.raises(gcs_reader.Unreachable, match='сменился'):
        b''.join(remote)
    remote.close()


def test_connection_is_closed_when_the_listener_leaves(google, monkeypatch):
    closed = []
    real = gcs_reader._Connection.close
    monkeypatch.setattr(gcs_reader._Connection, 'close', lambda self: (closed.append(self), real(self)))
    remote = gcs_reader.open_range(PATH)
    next(iter(remote))
    remote.close()
    remote.close()
    assert len(closed) == 1


def test_address_that_got_stuck_goes_last(monkeypatch):
    monkeypatch.setattr(gcs_reader, '_resolve', lambda host, port: ['10.0.0.1', '10.0.0.2', '10.0.0.3'])
    monkeypatch.setattr(gcs_reader, '_TROUBLE', {})
    clock = iter(range(1, 100))
    monkeypatch.setattr(gcs_reader.time, 'monotonic', lambda: next(clock))
    gcs_reader._note_trouble('10.0.0.2')
    assert {gcs_reader._next_address('h', 443) for _ in range(60)} == {'10.0.0.1', '10.0.0.3'}
    gcs_reader._note_trouble('10.0.0.1')
    gcs_reader._note_trouble('10.0.0.3')
    assert {gcs_reader._next_address('h', 443) for _ in range(20)} == {'10.0.0.2'}, 'застрявший раньше всех'
    for number in range(200):
        gcs_reader._note_trouble('10.1.0.%d' % number)
        next(clock, None)
        clock = iter(range(1000 + number * 10, 1000 + number * 10 + 10))
    assert len(gcs_reader._TROUBLE) <= 65


def test_next_attempt_goes_to_another_address(google, monkeypatch):
    """Дорога до одного адреса плохая — повтор не должен попасть на неё же."""
    used = []
    real = socket.create_connection
    monkeypatch.setattr(gcs_reader, '_resolve', lambda host, port: ['10.0.0.1', '10.0.0.2'])

    def connect(address, timeout=None):
        used.append(address[0])
        return real(('127.0.0.1', address[1]), timeout)
    monkeypatch.setattr(gcs_reader.socket, 'create_connection', connect)
    google.script = [('freeze', 10)]
    data, _ = read()
    assert data == BODY
    assert len(used) == 2 and used[0] != used[1]


def _certificate(tmp_path, name):
    """Самоподписанный сертификат на имя name и ключ к нему — файлом."""
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.x509.oid import NameOID
    key = serialization.load_pem_private_key(gcs_road.private_key_pem().encode(), None)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1))
                   .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
                   .sign(key, hashes.SHA256()))
    file = tmp_path / (name + '.pem')
    file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM) + gcs_road.private_key_pem().encode())
    return str(file)


@pytest.mark.parametrize('name, trusted', [('storage.googleapis.com', True), ('чужой.example'.encode('idna').decode(), False)])
def test_google_is_recognised_by_name_not_by_address(google, monkeypatch, tmp_path, name, trusted):
    """Соединяемся с выбранным адресом, но сертификат обязан быть на storage.googleapis.com."""
    pem = _certificate(tmp_path, name)
    server_side = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_side.load_cert_chain(pem)
    google.socket = server_side.wrap_socket(google.socket, server_side=True, do_handshake_on_connect=False)
    port = google.server_address[1]
    monkeypatch.setattr(gcs_reader, '_TLS', {'context': ssl.create_default_context(cafile=pem)})
    monkeypatch.setattr(gcs_reader, '_resolve', lambda host, _port: ['127.0.0.1'])
    monkeypatch.setattr(gcs_reader, '_signed_target', lambda path: urlsplit(
        'https://storage.googleapis.com:%d/%s?X-Goog-Signature=test' % (port, path)))
    if not trusted:
        with pytest.raises(gcs_reader.Unreachable):
            gcs_reader.open_range(PATH)
        assert google.asked == []
        return
    data, _ = read()
    assert data == BODY
    assert google.hosts == ['storage.googleapis.com:%d' % port]


def test_host_header_has_no_default_port():
    """Подпись ссылки считается с именем без порта: «Host: …:443» Google отверг бы."""
    connection = gcs_reader._Connection('10.0.0.1', 'storage.googleapis.com', 443, secure=True)
    sent = []
    connection.sock = type('Sock', (), {'sendall': lambda self, data: sent.append(data)})()
    connection.request('GET', '/b/o?x=1')
    assert b'\r\nHost: storage.googleapis.com\r\n' in sent[0]


def test_path_without_a_bucket_is_a_missing_file():
    with pytest.raises(gcs_reader.Missing):
        gcs_reader.open_range('без-бакета')


def test_link_to_google_is_signed_on_the_spot(monkeypatch):
    """Подпись настоящим клиентом, в сеть никто не ходит: за токеном — тоже поход, и он застревает."""
    from common import gcs_client
    road = gcs_road.Road()
    try:
        gcs_road.install(monkeypatch, road)
        target = gcs_reader._signed_target('test-records/2026/12/05/out-1*+7.wav')
        assert (target.scheme, target.hostname) == ('https', 'storage.googleapis.com')
        assert target.path == '/test-records/2026/12/05/out-1%2A%2B7.wav'
        assert 'X-Goog-Signature=' in target.query and 'X-Goog-SignedHeaders=host' in target.query
        assert 'X-Goog-Expires=3600' in target.query
        assert road.connections == 0
    finally:
        road.close()
        gcs_client._THREAD = threading.local()


# ── Ссылка ───────────────────────────────────────────────────────────────────

@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv('JWT_SECRET', SECRET)
    flask_app = Flask(__name__)
    flask_app.register_blueprint(call_records.build_blueprint())
    return flask_app


def local(url):
    """Ссылка → путь на этом же сервере."""
    return urlsplit(url).path


def test_link_leads_to_the_portal_the_browser_already_talks_to(app):
    with app.test_request_context('/api/audio/1', base_url='http://api.icorehub.kz'):
        url = call_records.link(PATH)
    assert url.startswith('https://api.icorehub.kz/api/call_records/') and url.endswith('/record.wav')
    for stand in ('127.0.0.1:5055', 'localhost:5055', '192.168.12.77:5055', '[::1]:5055'):
        with app.test_request_context('/', base_url='http://' + stand):
            assert call_records.link(PATH).startswith('http://%s/api/call_records/' % stand)
    # Оценка посчитана в фоне, запроса браузера нет.
    assert call_records.link(PATH).startswith('https://api.icorehub.kz/api/call_records/')


def test_link_is_https_behind_the_gateway(app):
    """Как на проде: шлюз снял TLS и передал заголовок, а waitress этот заголовок выбросил.

    16.12.2026 ссылки уходили с http:// — прежний тест давал заголовок приложению в обход waitress."""
    from waitress.server import create_server
    app.add_url_rule('/link', view_func=lambda: call_records.link(PATH))
    server = create_server(app, host='127.0.0.1', port=0, threads=1)
    threading.Thread(target=server.run, daemon=True).start()
    try:
        conn = http.client.HTTPConnection('127.0.0.1', server.effective_port, timeout=10)
        conn.request('GET', '/link', headers={'Host': 'api.icorehub.kz', 'X-Forwarded-Proto': 'https'})
        url = conn.getresponse().read().decode()
        conn.close()
    finally:
        server.close()
    assert url.startswith('https://api.icorehub.kz/api/call_records/')


def test_link_hides_the_file_name(app):
    """В именах файлов АТС — номера клиентов, а адреса запросов пишутся в журналы."""
    url = call_records.link('otp-archive/2026/12/05/out-77005550001-6740-20261205.wav')
    token = local(url).split('/')[3]
    raw = base64.urlsafe_b64decode(token + '=' * (-len(token) % 4))
    assert '7700555' not in url and b'7700555' not in raw and b'otp-archive' not in raw


@pytest.mark.parametrize('path, extension, content_type', [
    ('b/uploads/a.wav', '.wav', 'audio/wav'), ('b/uploads/a.WAV', '.wav', 'audio/wav'),
    ('b/uploads/a.mp3', '.mp3', 'audio/mpeg'), ('b/a.gsm', '.gsm', 'audio/gsm'), ('b/a.ogg', '.ogg', 'audio/ogg'),
    ('b/a.oga', '.oga', 'audio/ogg'), ('b/без-расширения', '.mp3', 'audio/mpeg')])
def test_address_and_type_follow_the_file(app, path, extension, content_type):
    assert call_records.link(path).endswith('/record' + extension)
    assert call_records.audio_type(path) == content_type


@pytest.mark.parametrize('path', [None, '', 'без-бакета', '/uploads/a.wav', 'бакет/'])
def test_no_link_without_a_file(app, path):
    assert call_records.link(path) is None


def test_no_link_without_the_server_secret(monkeypatch):
    monkeypatch.delenv('JWT_SECRET', raising=False)
    assert call_records.link(PATH) is None
    assert call_records.read_token('что угодно') is None


def test_foreign_tokens_are_refused(app, google, monkeypatch):
    client = app.test_client()
    good = local(call_records.link(PATH))
    assert client.get(good).status_code == 200
    token = good.split('/')[3]
    broken = ('A' if token[40] != 'A' else 'B').join((token[:40], token[41:]))
    google.asked.clear()
    for bad in (broken, token[:-4], 'x', 'ключ', PATH.replace('/', '%2F')):
        assert client.get('/api/call_records/%s/record.wav' % bad).status_code == 404, bad
    monkeypatch.setenv('JWT_SECRET', 'другой секрет')
    assert client.get(good).status_code == 404
    assert google.asked == []


def test_link_expires(app, google, monkeypatch):
    client = app.test_client()
    short, page = local(call_records.link(PATH)), local(call_records.link(PATH, call_records.PAGE_LINK_SECONDS))
    now = time.time()
    monkeypatch.setattr(call_records.time, 'time', lambda: now + call_records.LINK_SECONDS - 5)
    assert client.get(short).status_code == 200
    monkeypatch.setattr(call_records.time, 'time', lambda: now + call_records.LINK_SECONDS + 5)
    response = client.get(short)
    assert response.status_code == 410 and 'устарела' in response.get_json()['error']
    assert client.get(page).status_code == 200, 'карточка открыта давно, а ссылка ещё годна'
    monkeypatch.setattr(call_records.time, 'time', lambda: now + call_records.PAGE_LINK_SECONDS + 5)
    assert client.get(page).status_code == 410


# ── Отдача плееру ────────────────────────────────────────────────────────────

@pytest.fixture
def play(app, google):
    client = app.test_client()

    def ask(path=PATH, method='GET', **headers):
        return client.open(local(call_records.link(path)), method=method, headers=headers)
    return ask


def test_player_gets_the_file_with_everything_seeking_needs(play):
    response = play(Range='bytes=0-')
    assert response.status_code == 206 and response.data == BODY
    assert response.headers['Content-Range'] == 'bytes 0-%d/%d' % (len(BODY) - 1, len(BODY))
    assert response.headers['Content-Length'] == str(len(BODY))
    assert response.headers['Accept-Ranges'] == 'bytes'
    assert response.headers['Content-Type'] == 'audio/wav'
    # «Скачать» в меню плеера сохраняет файл под прежним именем.
    assert response.headers['Content-Disposition'] == 'inline; filename=freepbx-1797055365.11924.wav'


def test_open_end_is_served_in_parts_and_a_named_end_exactly(play, google, monkeypatch):
    monkeypatch.setattr(call_records, 'PART_BYTES', 100_000)
    response = play(Range='bytes=50000-')
    assert response.status_code == 206 and response.data == BODY[50_000:150_000]
    assert response.headers['Content-Range'] == 'bytes 50000-149999/%d' % len(BODY), 'остальное плеер попросит сам'
    # Safari называет конец и ждёт ровно его.
    response = play(Range='bytes=0-1')
    assert (response.status_code, response.data) == (206, BODY[:2])
    response = play(Range='bytes=10-%d' % (len(BODY) - 1))
    assert response.data == BODY[10:]
    response = play(Range='bytes=-500')
    assert response.status_code == 206 and response.data == BODY[-500:]
    assert response.headers['Content-Range'] == 'bytes %d-%d/%d' % (len(BODY) - 500, len(BODY) - 1, len(BODY))
    assert google.asked == ['bytes=50000-149999', 'bytes=0-1', 'bytes=10-%d' % (len(BODY) - 1), 'bytes=-500']


@pytest.mark.parametrize('asked', [None, 'bytes=5-1', 'bytes=0-1,5-9', 'строки=1-2', 'bytes'])
def test_without_a_clear_range_the_whole_file(play, monkeypatch, asked):
    """Так идёт «Скачать»: обрезанный файл здесь был бы испорченным."""
    monkeypatch.setattr(call_records, 'PART_BYTES', 100_000)
    response = play(**({} if asked is None else {'Range': asked.encode('utf-8').decode('latin-1')}))
    assert response.status_code == 200 and response.data == BODY
    assert 'Content-Range' not in response.headers


def test_head_tells_the_size_without_downloading(play, google):
    response = play(method='HEAD')
    assert response.status_code == 200 and response.data == b''
    assert response.headers['Content-Length'] == str(len(BODY))
    assert google.asked == ['bytes=0-0']


def test_refusals_are_told_apart(play, google):
    assert play(path='test-records/uploads/нет.wav').status_code == 404
    assert play(Range='bytes=%d-' % len(BODY)).status_code == 416
    google.script = [('status', 503)] * 10_000
    response = play(Range='bytes=0-')
    assert response.status_code == 503 and 'не отвечает' in response.get_json()['error']


def test_listener_does_not_notice_a_stuck_google(play, google):
    google.script = [('freeze', 200_000), ('cut', 100_000)]
    response = play(Range='bytes=0-')
    assert response.status_code == 206 and response.data == BODY


def test_journal_line_has_numbers_and_no_file_name(play, google, caplog):
    google.objects['/otp-archive/out-77005550001.wav'] = BODY
    google.script = [('cut', 1000)]
    with caplog.at_level('INFO'):
        response = play(path='otp-archive/out-77005550001.wav', Range='bytes=0-')
        assert response.data == BODY
        response.close()
    assert 'отдано 600 КБ из 600' in caplog.text and 'переподключений 1' in caplog.text
    assert '7700555' not in caplog.text


def test_real_server_closes_a_file_it_could_not_finish(app, google):
    """Google замолчал насовсем: обещанной длины нет, и плеер должен узнать об этом обрывом,
    а не ждать. Следом он просит остаток — и получает его."""
    from waitress.server import create_server
    server = create_server(app, host='127.0.0.1', port=0, threads=4)
    port = server.effective_port

    def run():
        try:
            server.run()
        except OSError:
            pass        # закрыли под конец теста
    threading.Thread(target=run, daemon=True).start()
    try:
        google.script = [('freeze', 200_000)] + [('status', 503)] * 400
        path = local(call_records.link(PATH))
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        connection.request('GET', path, headers={'Range': 'bytes=0-'})
        response = connection.getresponse()
        assert response.status == 206 and response.getheader('Content-Length') == str(len(BODY))
        with pytest.raises(http.client.IncompleteRead) as caught:
            response.read()
        got = caught.value.partial
        assert got == BODY[:200_000]
        connection.close()

        google.script = []
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        connection.request('GET', path, headers={'Range': 'bytes=%d-' % len(got)})
        assert got + connection.getresponse().read() == BODY
        connection.close()
    finally:
        server.close()


# ── Кто пользуется ───────────────────────────────────────────────────────────

def _monolith(name):
    """Функция монолита исходником: импортировать его в тестах нельзя."""
    return ast.unparse(source_cache.function_node(source_cache.monolith_flat_path(), name))


def test_every_player_of_our_recordings_gets_the_portal_address(app):
    """Журнал, «Касания», карточка ИИ, «Маркетинг»: прямая ссылка на Google в офисе ОП не играет."""
    from call_qa import api
    from call_qa.nontarget import media
    space = {'call_records': call_records}
    exec(_monolith('_signed_audio_url'), space)  # noqa: S102 — свой исходник
    now = time.time()
    for make, seconds in ((space['_signed_audio_url'], call_records.LINK_SECONDS),
                          (api._signed_url, call_records.PAGE_LINK_SECONDS),
                          (media.signed_url, call_records.PAGE_LINK_SECONDS)):
        url = make(PATH)
        assert url.startswith('https://api.icorehub.kz/api/call_records/')
        token = local(url).split('/')[3]
        assert call_records.read_token(token) == (PATH, True)
        raw = call_records._cipher().decrypt((token + '=' * (-len(token) % 4)).encode())
        assert abs(json.loads(raw)[1] - now - seconds) < 5
        assert make(None) is None


def test_calibration_and_versions_too():
    calibration = (ROOT / 'call_calibration' / 'routes.py').read_text(encoding='utf-8')
    assert 'generate_signed_url' not in calibration
    assert 'return call_records.link(audio_path, call_records.PAGE_LINK_SECONDS)' in calibration
    versions = _monolith('get_call_versions')
    assert 'generate_signed_url' not in versions
    assert "version['audio_url'] = call_records.link(version['audio_path'], call_records.PAGE_LINK_SECONDS)" in versions


def test_portal_serves_the_links_it_hands_out():
    monolith = (ROOT / 'bot_schedule2.py').read_text(encoding='utf-8')
    assert 'app.register_blueprint(call_records.build_blueprint())' in monolith
