"""Файлы архива Chat2Desk в GCS: бакет, тип файла и подписанная ссылка.

Объект в бакете — `<ГГГГ-ММ-ДД>/<id сообщения>[_N].<расширение>`, тот же путь, что
в папке архива на диске (там он лежит под `<ГГГГ-ММ>/files/`).

Бакет закрыт (единый доступ, публичный запрещён) — человек получает подписанную
ссылку на час. Встроенно (в <img>, <audio>, <video>, просмотр PDF) отдаются только
медиа и PDF; остальное — вложением на скачивание и как application/octet-stream:
среди вложений водителей встречаются .html и .p12, и открывать их в браузере
прямо из ссылки незачем.
"""
import logging
import os
import threading
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

DEFAULT_BUCKET = 'otp-chat2desk-archive'
SIGNED_MINUTES = 60

INLINE_TYPES = {
    'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp',
    'gif': 'image/gif', 'bmp': 'image/bmp',
    'mp4': 'video/mp4', 'mov': 'video/quicktime', 'webm': 'video/webm', '3gp': 'video/3gpp',
    'mp3': 'audio/mpeg', 'ogg': 'audio/ogg', 'oga': 'audio/ogg', 'opus': 'audio/ogg',
    'm4a': 'audio/mp4', 'aac': 'audio/aac', 'wav': 'audio/wav', 'amr': 'audio/amr',
    'pdf': 'application/pdf',
}
KINDS = {'image': 'photo', 'video': 'video', 'audio': 'audio', 'application/pdf': 'pdf'}


def bucket_name():
    return (os.getenv('C2D_ARCHIVE_BUCKET') or DEFAULT_BUCKET).strip()


def extension(name):
    base = str(name or '').rsplit('/', 1)[-1]
    return base.rsplit('.', 1)[-1].lower() if '.' in base else ''


def content_type(name):
    return INLINE_TYPES.get(extension(name), 'application/octet-stream')


def kind(name):
    """photo | video | audio | pdf | file — как показывать файл в переписке."""
    mime = content_type(name)
    return KINDS.get(mime) or KINDS.get(mime.split('/', 1)[0]) or 'file'


class Signer:
    """Подписанные ссылки с кэшем: тот же адрес байт в байт, пока подпись свежая.

    Ради кэша браузера — подпись v4 кладёт в адрес момент подписания, и без кэша
    каждое открытие чата качало бы фото заново (тот же приём, что у «Посылок»).
    Клиент GCS строится лениво и один раз: разбор ключа сервисной учётки дорогой.
    """

    MAX = 20000
    RESIGN_BEFORE = timedelta(minutes=10)

    def __init__(self, get_client, bucket=bucket_name, minutes=SIGNED_MINUTES):
        self._get_client = get_client
        self._bucket = bucket
        self._minutes = minutes
        self._client = None
        self._cache = {}
        self._lock = threading.Lock()

    def _client_once(self):
        if self._client is None:
            self._client = self._get_client()
        return self._client

    def url(self, path):
        if not path:
            return None
        now = datetime.now(timezone.utc)
        with self._lock:
            cached = self._cache.get(path)
            if cached and cached[1] - now > self.RESIGN_BEFORE:
                return cached[0]
        try:
            name = path.rsplit('/', 1)[-1]
            inline = content_type(path) != 'application/octet-stream'
            blob = self._client_once().bucket(self._bucket()).blob(path)
            url = blob.generate_signed_url(
                version='v4', method='GET', expiration=timedelta(minutes=self._minutes),
                response_type=content_type(path),
                response_disposition=f'{"inline" if inline else "attachment"}; filename="{name}"',
            )
        except Exception:  # noqa: BLE001
            log.warning('Архив Chat2Desk: ссылка на %s не подписалась', path, exc_info=True)
            return None
        with self._lock:
            if len(self._cache) >= self.MAX:
                self._cache = {k: v for k, v in self._cache.items() if v[1] > now}
                if len(self._cache) >= self.MAX:
                    self._cache.clear()
            self._cache[path] = (url, now + timedelta(minutes=self._minutes))
        return url
