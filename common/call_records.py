# -*- coding: utf-8 -*-
"""Запись звонка для плеера — с адреса портала, а не из хранилища Google.

Плееру нужна прямая ссылка: <audio> токен входа не присылает. До 15.12.2026 ею была подписанная
ссылка на storage.googleapis.com, и отдел продаж прислал снимок: «вот такая ошибка есть в
офисной сети при попытке прослушать звонок». Из их сети браузер получает от хранилища начало
файла, а дальше соединение рвётся; из соседней сети офиса тот же файл скачивается целиком. Сам
портал у них работает: файл в 2,4 МБ с него доходит за 0,1–0,4 с. Поэтому запись отдаёт портал —
по адресу, с которым браузер и так уже говорит. Участок «Google → портал» тоже ненадёжен, его
застревания закрывает common/gcs_reader.py.

Ссылка — <адрес API>/api/call_records/<пропуск>/record.wav. Пропуск — путь файла и срок,
зашифрованные ключом сервера. Не просто подписанные: в именах файлов АТС стоят номера клиентов, а
адреса запросов остаются в журналах. Сам по себе он и есть право послушать запись, поэтому права
человека проверяет тот, кто ссылку выдаёт.

Telegram, которому запись прикладывается к оценке, по-прежнему берёт её прямо из хранилища.
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import posixpath
import time
from urllib.parse import urlsplit

from common import gcs_reader

log = logging.getLogger(__name__)

PREFIX = '/api/call_records'
PUBLIC_API = 'https://api.icorehub.kz'      # ссылку собирают вне запроса браузера

# Журнал и «Касания» берут новую ссылку сами, когда срок на исходе. Карточка ИИ-оценки, комната
# калибровки и история версий этого не умеют, а открытыми их держат подолгу.
LINK_SECONDS = 15 * 60
PAGE_LINK_SECONDS = 4 * 60 * 60

# Браузер просит «с такого-то байта и до конца». Отдаём не больше этого за раз, остальное он
# попросит сам: открытая и не прослушанная запись на 20 МБ не занимает поток минуту.
PART_BYTES = 2 * 1024 * 1024

_KEY_SALT = b'otp:call-records:v1'

_TYPES = {'.wav': 'audio/wav', '.gsm': 'audio/gsm', '.ogg': 'audio/ogg', '.oga': 'audio/ogg'}


def audio_type(name):
    """Content-Type записи — по расширению файла.

    Записи Oktell и Binotel лежат mp3, записи отдела продаж (мост АТС) — WAV как есть, без
    перекодирования: WAV под видом audio/mpeg часть браузеров играть отказывается."""
    return _TYPES.get(posixpath.splitext(str(name or ''))[1].lower(), 'audio/mpeg')


# ── Ссылка ───────────────────────────────────────────────────────────────────

def _cipher():
    """Шифр пропусков: ключ свой, производный от общего секрета сервера (JWT_SECRET)."""
    secret = (os.getenv('JWT_SECRET') or '').strip()
    if not secret:
        return None
    from cryptography.fernet import Fernet
    key = hmac.new(secret.encode('utf-8'), _KEY_SALT, hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _own_machine(host):
    """Стенд на своей машине: localhost или голый IP, без доменного имени."""
    name = urlsplit('//' + host).hostname or ''
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return '.' not in name
    return True


def _origin():
    """Адрес, по которому браузер уже говорит с порталом: запись пойдёт той же дорогой.

    По доменному имени — всегда https. Из запроса схему не узнать: TLS снимает шлюз, а заголовок
    X-Forwarded-Proto выбрасывает waitress (посредник не назван доверенным), и приложение видит
    http. 16.12.2026 прод из-за этого выдавал ссылки http://, а Chrome чинил их сам."""
    from flask import has_request_context, request
    if not has_request_context():
        return PUBLIC_API
    return '%s://%s' % (request.scheme if _own_machine(request.host) else 'https', request.host)


def link(audio_path, seconds=LINK_SECONDS):
    """Ссылка для плеера на запись 'бакет/объект'; None — путь не такой.

    Есть ли файл, не проверяем: это отдельный поход в Google на каждое открытие звонка. Пропавший
    файл плеер получит как 404 и скажет об этом сам."""
    path = str(audio_path or '')
    bucket, _, name = path.partition('/')
    if not bucket or not name:
        return None
    cipher = _cipher()
    if cipher is None:
        log.error('Запись звонка: JWT_SECRET не задан — ссылку не выдать')
        return None
    payload = json.dumps([path, int(time.time() + seconds)]).encode('utf-8')
    token = cipher.encrypt(payload).decode('ascii').rstrip('=')
    # Расширение в адресе — по нему журнал оценок называет плееру тип файла.
    extension = posixpath.splitext(name)[1].lower()
    return '%s%s/%s/record%s' % (_origin(), PREFIX, token, extension if extension in _TYPES else '.mp3')


def read_token(token):
    """Пропуск → (путь записи, срок ещё не вышел); None — пропуск не наш."""
    cipher = _cipher()
    if cipher is None:
        return None
    from cryptography.fernet import InvalidToken
    try:
        raw = cipher.decrypt((token + '=' * (-len(token) % 4)).encode('ascii'))
    except (InvalidToken, UnicodeEncodeError):
        return None
    path, expires = json.loads(raw)
    return path, time.time() < expires


# ── Отдача ───────────────────────────────────────────────────────────────────

class _Body:
    """Тело ответа: байты записи по мере прихода из Google."""

    def __init__(self, remote):
        self._remote = remote
        self._started = time.monotonic()

    def __iter__(self):
        try:
            yield from self._remote
        except gcs_reader.StorageError as error:
            # Обещанной длины не будет: сервер закроет соединение, и плеер попросит остаток сам.
            log.warning('Запись звонка оборвалась на %d КБ: %s', self._remote.sent // 1024, error)

    def close(self):
        remote = self._remote
        remote.close()
        log.info('Запись звонка: отдано %d КБ из %d, Google ответил через %.1f с, всего %.1f с, переподключений %d',
                 remote.sent // 1024, remote.size // 1024, remote.answered_after,
                 remote.answered_after + time.monotonic() - self._started, remote.reconnects)


def _wanted(request):
    """Чего просит плеер: (первый байт, последний, просил ли часть). Непонятное — весь файл."""
    asked = request.range
    if asked is None or asked.units != 'bytes' or len(asked.ranges) != 1:
        return 0, None, False
    first, stop = asked.ranges[0]
    if first < 0:
        return first, None, True
    # Конец назван (Safari) — отдаём ровно столько, сколько просили.
    return first, (first + PART_BYTES if stop is None else stop) - 1, True


def build_blueprint():
    from flask import Blueprint, Response, jsonify, request

    bp = Blueprint('call_records', __name__, url_prefix=PREFIX)

    def refuse(message, status):
        return jsonify({'error': message}), status

    @bp.route('/<token>/<name>', methods=['GET'])
    def play(token, name):  # pylint: disable=unused-argument
        """Без входа: право послушать — сам пропуск (см. начало файла)."""
        record = read_token(token)
        if record is None:
            return refuse('Запись не найдена', 404)
        path, alive = record
        if not alive:
            return refuse('Ссылка на запись устарела — откройте звонок ещё раз', 410)
        first, last, partial = (0, 0, False) if request.method == 'HEAD' else _wanted(request)
        try:
            remote = gcs_reader.open_range(path, first, last)
        except gcs_reader.Missing:
            return refuse('Записи в хранилище нет', 404)
        except gcs_reader.OutOfRange:
            return refuse('Запись короче', 416)
        except gcs_reader.Unreachable as error:
            log.warning('Запись звонка не отдана: %s', error)
            return refuse('Хранилище записей не отвечает — попробуйте ещё раз', 503)
        length = remote.size if request.method == 'HEAD' else remote.last - remote.first + 1
        headers = {
            'Accept-Ranges': 'bytes',
            'Content-Length': str(length),
            'Content-Type': audio_type(path),
        }
        if partial:
            headers['Content-Range'] = 'bytes %d-%d/%d' % (remote.first, remote.last, remote.size)
        response = Response(_Body(remote), 206 if partial else 200, headers, direct_passthrough=True)
        # Имя для «Скачать» в меню плеера — прежнее, как лежит в хранилище.
        response.headers.set('Content-Disposition', 'inline', filename=posixpath.basename(path))
        return response

    return bp
