# -*- coding: utf-8 -*-
"""«Дресс-код»: фото, которое не легло в хранилище.

03.12.2026 сотрудники видели «Внутренняя ошибка раздела «Дресс-код»»: токен хранилища
просился по уснувшему соединению (common/gcs_client.py). Здесь — что видит сотрудник, когда
связи с хранилищем правда нет, и что фото после паузы теперь проходит. Без базы:
dress_code.photos.upload с подставным бакетом и с настоящим клиентом портала на «дороге»
из tests/gcs_road.py.
"""
import socket
import time

import pytest
import requests
from google.api_core import exceptions as api
from google.auth.exceptions import TransportError

import gcs_road
from common import gcs_client
from dress_code import photos

PHOTO = {'data': b'jpeg'}
DOWN = requests.exceptions.ConnectionError('Remote end closed connection without response')


class _Blob:
    def __init__(self, error=None):
        self.error = error
        self.calls = []
        self.cache_control = None

    def upload_from_string(self, data, content_type=None, timeout=None, retry=None):
        self.calls.append({'content_type': content_type, 'timeout': timeout, 'retry': retry})
        if self.error is not None:
            raise self.error


def _gcs(blob):
    class _Bucket:
        def blob(self, path):
            return blob

    class _Client:
        def bucket(self, name):
            return _Bucket()

    return {'bucket_name': lambda: 'test-bucket', 'client': lambda: _Client()}


def test_upload_waits_and_repeats_within_bounds():
    blob = _Blob()
    assert photos.upload(_gcs(blob), PHOTO, 'dress_code/x.jpg') == 'test-bucket'
    call = blob.calls[0]
    assert call['content_type'] == 'image/jpeg' and call['timeout'] == photos.UPLOAD_TIMEOUT == (10, 30)
    retry = call['retry']
    assert (getattr(retry, '_timeout', None) or retry._deadline) == photos.UPLOAD_RETRY_SECONDS == 20
    assert retry(lambda: 'ok')() == 'ok'
    assert blob.cache_control == 'private, max-age=3600'


@pytest.mark.parametrize('error', [
    TransportError(DOWN),                         # токен не получен — прод 03.12
    DOWN,                                         # соединение оборвано — «Касания» 03.12
    requests.exceptions.ReadTimeout('read timeout=60'),    # прод 02.12
    requests.exceptions.SSLError('EOF occurred in violation of protocol'),
    api.ServiceUnavailable('503'), api.TooManyRequests('429'), api.InternalServerError('500'),
    api.RetryError('Deadline of 20.0s exceeded', cause=DOWN),
    ConnectionResetError(104, 'Connection reset by peer'),
], ids=lambda e: type(e).__name__)
def test_no_connection_to_storage_tells_what_to_do(error):
    with pytest.raises(photos.PhotoError) as caught:
        photos.upload(_gcs(_Blob(error)), PHOTO, 'dress_code/x.jpg')
    assert (caught.value.status, caught.value.code, caught.value.message) == (
        503, 'DRESS_CODE_STORAGE_UNAVAILABLE', photos.STORAGE_UNAVAILABLE)
    assert 'Отправить' in photos.STORAGE_UNAVAILABLE


@pytest.mark.parametrize('error', [api.Forbidden('403'), api.NotFound('no bucket'), ValueError('bad data')],
                         ids=lambda e: type(e).__name__)
def test_storage_misconfiguration_is_not_passed_off_as_no_connection(error):
    with pytest.raises(type(error)):
        photos.upload(_gcs(_Blob(error)), PHOTO, 'dress_code/x.jpg')


@pytest.fixture()
def road(monkeypatch):
    server = gcs_road.Road(idle_limit=0.3, token_ttl=60)   # токен — перед каждым запросом
    gcs_road.install(monkeypatch, server)
    try:
        yield server
    finally:
        server.close()


def _portal_gcs():
    return {'bucket_name': lambda: 'test-bucket', 'client': lambda: gcs_road.quiet(gcs_client.thread_client())}


def test_photo_after_a_pause_goes_through_with_default_settings(road):
    """Как утром 03.12: первое фото, пауза, следующее — уже не «Внутренняя ошибка»."""
    gcs = _portal_gcs()
    assert photos.upload(gcs, PHOTO, 'dress_code/first.jpg') == 'test-bucket'
    time.sleep(0.6)
    assert photos.upload(gcs, PHOTO, 'dress_code/second.jpg') == 'test-bucket'
    assert {name for _, name in road.objects} == {'dress_code/first.jpg', 'dress_code/second.jpg'}
    assert '/token' not in road.dropped


def test_dead_storage_gives_the_hint_within_the_retry_window(road, monkeypatch):
    probe = socket.socket()
    probe.bind(('127.0.0.1', 0))
    port = probe.getsockname()[1]
    probe.close()                       # на этом порту никто не слушает
    gcs_road.install(monkeypatch, road, storage_base='http://127.0.0.1:%d' % port)
    monkeypatch.setattr(photos, 'UPLOAD_RETRY_SECONDS', 1)
    started = time.monotonic()
    with pytest.raises(photos.PhotoError) as caught:
        photos.upload(_portal_gcs(), PHOTO, 'dress_code/x.jpg')
    assert caught.value.status == 503 and caught.value.message == photos.STORAGE_UNAVAILABLE
    assert time.monotonic() - started < 20
