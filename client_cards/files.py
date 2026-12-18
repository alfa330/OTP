# -*- coding: utf-8 -*-
"""Файлы запросов: фото, видео и документы, которые оператор прикладывает к запросу.

Лежат у нас, в бакете, и в группу уходят оттуда. Одним Telegram обойтись нельзя: бот
отдаёт обратно файлы до 20 МБ, а видео с экрана водителя бывает больше — оператор не
смог бы открыть собственное вложение. Файл, который прислали В ОТВЕТЕ из группы, наоборот,
остаётся в Telegram (file_id): его прислали туда, а не нам, и карточка достаёт его по
запросу (routes.request_file).

Здесь нет ни Flask, ни базы: на вход — байты и имя, на выход — ссылка gs://бакет/путь.
Клиент и имя бакета приходят фабрикой (gcs={'bucket_name': fn, 'client': fn}) — тот же
контракт, что у «Обращений» и фотографий посылок.
"""

import io
import logging
import os
import re
import uuid
from datetime import timedelta

from . import rules

STORED_PREFIX = 'gs://'
PREFIX = 'client_cards/requests'
SIGNED_URL_MINUTES = 60

KIND_PHOTO = 'photo'
KIND_VIDEO = 'video'
KIND_DOCUMENT = 'document'

_PHOTO_EXT = ('.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.heic')
_VIDEO_EXT = ('.mp4', '.mov', '.m4v', '.webm', '.avi', '.mkv', '.3gp')


class StorageError(Exception):
    """Файл не сохранён. Текст — для человека."""


def is_stored(ref):
    """Лежит ли файл у нас (а не в Telegram): у file_id Telegram такого начала не бывает."""
    return str(ref or '').startswith(STORED_PREFIX)


def safe_name(filename, fallback='file'):
    """Имя для человека и для пути в бакете: без путей и управляющих символов, кириллица
    остаётся (secure_filename её выбрасывает — «Скрин.png» → «png»)."""
    base = str(filename or '').replace('\\', '/').split('/')[-1].strip()
    base = re.sub(r'[\x00-\x1f\x7f"<>|*?:]', '', base).strip('. ')
    return (base or fallback)[:200]


def file_kind(filename, content_type):
    """Фото, видео или документ — по типу, а без него по расширению."""
    mime = str(content_type or '').lower()
    ext = os.path.splitext(str(filename or ''))[1].lower()
    if mime.startswith('image/') or (not mime.startswith('video/') and ext in _PHOTO_EXT):
        return KIND_PHOTO
    if mime.startswith('video/') or ext in _VIDEO_EXT:
        return KIND_VIDEO
    return KIND_DOCUMENT


# Фото запроса хранятся в WebP (владелец, 18.12.2026: «чтобы фотки у нас хранились в вебпи»): снимок экрана
# PNG на 700 КБ становится ~100 КБ, и переписка показывает фото сразу, без лишнего нажатия. Длинная сторона —
# не больше 2560 px: больше экран не покажет, а скриншот текста остаётся читаемым при качестве 85.
WEBP_MIME = 'image/webp'
WEBP_MAX_SIDE = 2560
WEBP_QUALITY = 85
# Что переводим: растровые снимки и фото. GIF (бывает анимированным), HEIC (Pillow его не читает) и уже WebP
# без лишнего размера остаются как есть.
_TO_WEBP_FORMATS = ('PNG', 'JPEG', 'MPO', 'BMP', 'TIFF', 'WEBP')


def to_webp(data, filename, content_type=None):
    """Фото → WebP: {'data', 'name', 'mime', 'width', 'height'}. Поворот по EXIF — сразу в пикселях, прозрачность
    сохраняется. None — это не фото или его не перевести (тогда файл хранится как есть). Небольшой WebP
    не перекодируется — только читаются его размеры."""
    if file_kind(filename, content_type) != KIND_PHOTO or not data:
        return None
    try:
        from PIL import Image, ImageOps  # noqa: PLC0415 — Pillow нужен только загрузке фото

        with Image.open(io.BytesIO(data)) as image:
            fmt = (image.format or '').upper()
            if fmt not in _TO_WEBP_FORMATS or getattr(image, 'is_animated', False):
                return None
            if fmt == 'WEBP' and max(image.size) <= WEBP_MAX_SIDE:
                width, height = image.size
                return {'data': data, 'name': _webp_name(filename), 'mime': WEBP_MIME, 'width': width, 'height': height}
            picture = ImageOps.exif_transpose(image)
            alpha = picture.mode in ('RGBA', 'LA') or (picture.mode == 'P' and 'transparency' in picture.info)
            picture = picture.convert('RGBA' if alpha else 'RGB')
            if max(picture.size) > WEBP_MAX_SIDE:
                picture.thumbnail((WEBP_MAX_SIDE, WEBP_MAX_SIDE), Image.LANCZOS)
            out = io.BytesIO()
            picture.save(out, 'WEBP', quality=WEBP_QUALITY, method=4)
            width, height = picture.size
    except Exception:  # noqa: BLE001 — битый или неизвестный файл хранится как прислали
        logging.info('client_cards: фото %s не переведено в WebP', safe_name(filename), exc_info=True)
        return None
    return {'data': out.getvalue(), 'name': _webp_name(filename), 'mime': WEBP_MIME, 'width': width, 'height': height}


def _webp_name(filename):
    """«Скрин.png» → «Скрин.webp»."""
    base = os.path.splitext(safe_name(filename, 'photo'))[0] or 'photo'
    return base + '.webp'


def telegram_photo(data, filename, content_type=None):
    """WebP для Telegram — в JPEG: sendPhoto надёжно принимает JPEG и PNG, а WebP документом клиенты Telegram
    рисуют как стикер. (data, имя, mime); не WebP или не перевести — как было."""
    if str(content_type or '').lower() != WEBP_MIME and not str(filename or '').lower().endswith('.webp'):
        return data, filename, content_type
    try:
        from PIL import Image  # noqa: PLC0415

        with Image.open(io.BytesIO(data)) as image:
            picture = image.convert('RGBA')
            flat = Image.new('RGB', picture.size, (255, 255, 255))
            flat.paste(picture, mask=picture.getchannel('A'))
            out = io.BytesIO()
            flat.save(out, 'JPEG', quality=90)
    except Exception:  # noqa: BLE001
        logging.info('client_cards: WebP %s не переведён в JPEG для Telegram', safe_name(filename), exc_info=True)
        return data, filename, content_type
    return out.getvalue(), os.path.splitext(safe_name(filename, 'photo'))[0] + '.jpg', 'image/jpeg'


def storage_ready(gcs):
    try:
        return bool(gcs and gcs.get('bucket_name') and gcs['bucket_name']())
    except Exception:  # noqa: BLE001
        return False


def _split(ref):
    if not is_stored(ref):
        return None, None
    bucket, _, blob_path = str(ref)[len(STORED_PREFIX):].partition('/')
    return (bucket, blob_path) if bucket and blob_path else (None, None)


def store(gcs, *, data, filename, content_type=None):
    """Кладёт файл в бакет и возвращает ссылку gs://… StorageError — не лёг: запрос с таким
    файлом отправлять нельзя, иначе он пропал бы молча."""
    if not storage_ready(gcs):
        raise StorageError('Хранилище файлов не настроено')
    bucket = gcs['bucket_name']()
    blob_path = '%s/%s/%s_%s' % (PREFIX, rules.now_almaty().strftime('%Y/%m/%d'),
                                 uuid.uuid4().hex, safe_name(filename))
    try:
        blob = gcs['client']().bucket(bucket).blob(blob_path)
        blob.upload_from_string(data, content_type=content_type or 'application/octet-stream')
    except Exception as error:  # noqa: BLE001
        logging.warning('client_cards: файл запроса не лёг в хранилище: %s', error)
        raise StorageError('Хранилище не приняло файл') from error
    return '%s%s/%s' % (STORED_PREFIX, bucket, blob_path)


def load(gcs, ref):
    """Содержимое файла. None — файла нет или хранилище не ответило."""
    bucket, blob_path = _split(ref)
    if not bucket or not gcs or not gcs.get('client'):
        return None
    try:
        blob = gcs['client']().bucket(bucket).blob(blob_path)
        if not blob.exists():
            return None
        return blob.download_as_bytes()
    except Exception as error:  # noqa: BLE001
        logging.warning('client_cards: файл запроса %s не прочитан: %s', ref, error)
        return None


def signed_url(gcs, ref, *, content_type=None, filename=None, minutes=SIGNED_URL_MINUTES, download=False):
    """Временная ссылка на файл — браузер качает его прямо из хранилища (видео с перемоткой).
    download — отдать файлом («Скачать» в просмотре фото), а не показать. None — подписать не вышло."""
    bucket, blob_path = _split(ref)
    if not bucket or not gcs or not gcs.get('client'):
        return None
    try:
        disposition = 'attachment' if download else 'inline'
        if filename:
            # Имя без кавычек и переводов строк; кириллицу подпись хранилища не любит.
            ascii_name = re.sub(r'[^A-Za-z0-9._-]+', '_', safe_name(filename)) or 'file'
            disposition = '%s; filename="%s"' % (disposition, ascii_name)
        return gcs['client']().bucket(bucket).blob(blob_path).generate_signed_url(
            version='v4', expiration=timedelta(minutes=max(1, int(minutes))), method='GET',
            response_disposition=disposition,
            response_type=content_type or 'application/octet-stream')
    except Exception:  # noqa: BLE001
        logging.warning('client_cards: подпись не собралась для %s', ref, exc_info=True)
        return None


def drop(gcs, refs):
    """Стирает файлы; ошибки только в лог — строк о них в базе уже нет."""
    refs = [ref for ref in (refs or []) if is_stored(ref)]
    if not refs or not gcs or not gcs.get('client'):
        return
    try:
        client = gcs['client']()
    except Exception:  # noqa: BLE001
        logging.warning('client_cards: хранилище недоступно, файлы запроса не стёрты', exc_info=True)
        return
    for ref in refs:
        bucket, blob_path = _split(ref)
        if not bucket:
            continue
        try:
            client.bucket(bucket).blob(blob_path).delete()
        except Exception:  # noqa: BLE001
            logging.warning('client_cards: не удалось стереть %s', ref, exc_info=True)
