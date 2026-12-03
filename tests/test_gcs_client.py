# -*- coding: utf-8 -*-
"""Клиент хранилища Google (common/gcs_client.py) на «дороге», как на проде 02–03.12.2026.

Настоящие google-cloud-storage, google-auth, requests и urllib3 (версии из requirements.txt),
подменены только адреса Google — tests/gcs_road.py. Дорога закрывает без ответа соединение,
простоявшее дольше 0,3 с, когда по нему приходит запрос.
"""
import io
import json
import os
import threading
import time

import pytest
import requests
from google.auth.transport import requests as google_requests

import gcs_road
from common import gcs_client

PAUSE = 0.6     # дольше, чем дорога держит соединение (0,3 с)
UPLOAD_PATH = '/upload/storage/v1/b/test-bucket/o'


@pytest.fixture()
def road(monkeypatch):
    server = gcs_road.Road(idle_limit=0.3)
    gcs_road.install(monkeypatch, server)
    try:
        yield server
    finally:
        server.close()


def test_control_plain_google_session_fails_on_this_road_like_prod(road):
    """Контроль дороги: сессия google-auth как есть (её берёт клиент google-cloud-storage 2.18.2,
    что стоит на проде) падает на ней так же, как прод 03.12 — токен после паузы просится по
    уснувшему соединению, и обрыв никто не повторяет."""
    from google.auth.exceptions import TransportError
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account

    road.token_ttl = 60     # меньше порога google-auth (3 мин 45 с): токен — перед каждым запросом
    info = json.loads(os.environ['GOOGLE_APPLICATION_CREDENTIALS_CONTENT'])
    plain = AuthorizedSession(service_account.Credentials.from_service_account_info(
        info, scopes=['https://www.googleapis.com/auth/devstorage.read_write']))
    url = road.base + UPLOAD_PATH + '?uploadType=multipart'
    assert plain.request('POST', url, data=b'{"name": "a.jpg"}').status_code == 200
    time.sleep(PAUSE)
    with pytest.raises(TransportError):
        plain.request('POST', url, data=b'{"name": "b.jpg"}')
    assert road.dropped == ['/token']


def test_token_is_asked_over_a_new_connection_every_time(road, monkeypatch):
    road.token_ttl = 60
    monkeypatch.setattr(gcs_client, 'IDLE_RECONNECT_SECONDS', 0.1)
    client = gcs_client.thread_client()
    gcs_road.upload(client, 'a.jpg')
    time.sleep(PAUSE)
    gcs_road.upload(client, 'b.jpg')
    assert road.dropped == [] and road.tokens == 2
    assert set(road.objects) == {('test-bucket', 'a.jpg'), ('test-bucket', 'b.jpg')}
    assert road.objects[('test-bucket', 'b.jpg')] == 'Bearer token-2'


def test_connection_left_idle_is_not_taken(road, monkeypatch):
    monkeypatch.setattr(gcs_client, 'IDLE_RECONNECT_SECONDS', 0.1)
    client = gcs_client.thread_client()
    gcs_road.upload(client, 'a.jpg')
    before = road.connections
    time.sleep(PAUSE)
    gcs_road.upload(client, 'b.jpg')
    assert road.dropped == []
    assert road.connections == before + 1       # новое соединение
    assert road.tokens == 1                     # а токен прежний


def test_connection_dead_sooner_than_the_limit_is_repeated_once(road, monkeypatch, caplog):
    monkeypatch.setattr(gcs_client, 'IDLE_RECONNECT_SECONDS', 60)     # заранее пул не закрывается
    client = gcs_client.thread_client()
    gcs_road.upload(client, 'a.jpg')
    time.sleep(PAUSE)
    with caplog.at_level('WARNING', logger='common.gcs_client'):
        gcs_road.upload(client, 'b.jpg')
    assert road.dropped == [UPLOAD_PATH]
    assert ('test-bucket', 'b.jpg') in road.objects
    assert 'повтор по новому соединению' in caplog.text


def test_busy_client_keeps_its_connection_and_its_token(road):
    client = gcs_client.thread_client()
    for i in range(4):
        gcs_road.upload(client, 'f%d.jpg' % i)
    assert road.tokens == 1
    assert road.connections == 2        # одно — токену (закрыто сразу), одно — загрузкам
    assert road.dropped == []


def test_threads_have_own_clients_but_one_key_and_one_token(road):
    seen = []

    def work(i):
        client = gcs_client.thread_client()
        seen.append((client, gcs_client.thread_client()))
        gcs_road.upload(client, 't%d.jpg' % i)

    for i in range(3):
        thread = threading.Thread(target=work, args=(i,))
        thread.start()
        thread.join()
    assert all(first is again for first, again in seen)
    assert len({id(first) for first, _ in seen}) == 3
    assert len({id(first._credentials) for first, _ in seen}) == 1
    assert road.tokens == 1 and len(road.objects) == 3


@pytest.mark.parametrize('error, data, calls', [
    # Оборвалось до ответа — ещё раз по новому соединению.
    (requests.exceptions.ConnectionError('Connection aborted.'), b'jpeg', 2),
    (requests.exceptions.SSLError('EOF occurred in violation of protocol'), None, 2),
    # Нет сети — повтор только удлинит ожидание.
    (requests.exceptions.ConnectTimeout('connect timeout'), b'jpeg', 1),
    # Сервер мог успеть выполнить запрос.
    (requests.exceptions.ReadTimeout('read timeout'), b'jpeg', 1),
    # Поток уже вычитан — повторить нечего.
    (requests.exceptions.ConnectionError('Connection aborted.'), io.BytesIO(b'jpeg'), 1),
], ids=['aborted', 'ssl-eof', 'connect-timeout', 'read-timeout', 'stream'])
def test_what_is_repeated(monkeypatch, error, data, calls):
    from google.auth.credentials import AnonymousCredentials

    made = []

    def fake_request(self, method, url, data=None, headers=None, **kwargs):
        made.append(method)
        raise error

    monkeypatch.setattr(google_requests.AuthorizedSession, 'request', fake_request)
    session = gcs_client.GcsSession(AnonymousCredentials())
    with pytest.raises(type(error)):
        session.request('POST', 'https://storage.googleapis.com/upload/storage/v1/b/x/o', data=data)
    assert len(made) == calls


def test_idle_limit_from_environment():
    assert gcs_client._env_seconds('GCS_TEST_MISSING', 30, 1) == 30
    os.environ['GCS_TEST_IDLE'] = '0.2'
    try:
        assert gcs_client._env_seconds('GCS_TEST_IDLE', 30, 1) == 1     # не меньше минимума
        os.environ['GCS_TEST_IDLE'] = 'полминуты'
        assert gcs_client._env_seconds('GCS_TEST_IDLE', 30, 1) == 30
    finally:
        del os.environ['GCS_TEST_IDLE']
