# -*- coding: utf-8 -*-
"""Журнал телефона в базе — только зашифрованным: AES-256-GCM, ключ вне базы.

Владелец 01.12.2026: «чтобы все данные передавались и хранились безопасно». В журнале номера клиентов и
логин кабинета Binotel, поэтому:
  * тело куска (gzip) шифруется AES-256-GCM до записи: копия базы, выгрузка таблицы и доступ к проду на
    чтение журнал не раскрывают (как ключи 2FA — twofa/crypto.py);
  * ключ — ICORE_PHONE_DIAG_KEY из окружения (32 байта в base64, либо фраза — из неё выводится ключ). Пока
    его не завели, ключ выводится из JWT_SECRET, без которого сервер не стартует, — как у номеров карт
    (payments/cards.py): раздел работает без новой настройки. Читают оба ключа, пишет главный, поэтому
    свой ключ можно завести когда угодно — прежние куски остаются читаемыми;
  * шифротекст привязан к своей строке (AAD: сотрудник, машина, файл, смещение): переписанный в чужую
    строку не расшифруется — журнал одного оператора не выдать за журнал другого;
  * сменить JWT_SECRET без своего ключа — потерять уже записанный журнал (он и так живёт неделю).

Формат: байт версии (1), байт ключа (1 — свой, 2 — производный от JWT_SECRET), 12 байт nonce, шифротекст с тегом.
"""
import base64
import binascii
import hashlib
import hmac
import os

ENV_KEY = 'ICORE_PHONE_DIAG_KEY'
VERSION = 1
KEY_OWN = 1
KEY_DERIVED = 2
_NONCE_BYTES = 12
_TAG_BYTES = 16
_AAD_PREFIX = b'icore-phone-diag:v1'


class KeyMissing(RuntimeError):
    """Шифровать нечем: нет ни ICORE_PHONE_DIAG_KEY, ни JWT_SECRET — журнал не принимается."""


def _own_key():
    raw = (os.getenv(ENV_KEY) or '').strip()
    if not raw:
        return None
    try:
        key = base64.b64decode(raw + '=' * (-len(raw) % 4), validate=True)
    except (binascii.Error, ValueError):
        key = b''
    if len(key) != 32:
        # Задана фраза, а не готовый ключ: ключ — её хэш (своё назначение — свой префикс).
        key = hashlib.sha256(b'icore-phone-diag:phrase:' + raw.encode('utf-8')).digest()
    return key


def _derived_key():
    secret = (os.getenv('JWT_SECRET') or '').strip()
    if not secret:
        return None
    return hmac.new(secret.encode('utf-8'), b'icore-phone-diag:key:v1', hashlib.sha256).digest()


def _keys():
    keys = {}
    own = _own_key()
    if own:
        keys[KEY_OWN] = own
    derived = _derived_key()
    if derived:
        keys[KEY_DERIVED] = derived
    return keys


def key_ready():
    return bool(_keys())


def has_own_key():
    return bool((os.getenv(ENV_KEY) or '').strip())


def aad(user_id, machine, file_id, file_offset):
    """Привязка шифротекста к строке: чей журнал, с какой машины, из какого файла и с какого места."""
    return b'|'.join([
        _AAD_PREFIX, str(int(user_id)).encode('ascii'), str(machine or '').encode('utf-8'),
        str(file_id or '').encode('utf-8'), str(int(file_offset)).encode('ascii'),
    ])


def seal(plain, bound):
    """Зашифровать тело куска главным ключом (свой, иначе производный)."""
    keys = _keys()
    if not keys:
        raise KeyMissing('Не задан ключ шифрования журнала (%s) и нет JWT_SECRET' % ENV_KEY)
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key_id = KEY_OWN if KEY_OWN in keys else KEY_DERIVED
    nonce = os.urandom(_NONCE_BYTES)
    sealed = AESGCM(keys[key_id]).encrypt(nonce, bytes(plain), bound)
    return bytes([VERSION, key_id]) + nonce + sealed


def unseal(blob, bound):
    """Расшифровать тело куска. ValueError — не тот формат, нет ключа, ключ сменили или кусок не из этой строки."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    data = bytes(blob or b'')
    if len(data) < 2 + _NONCE_BYTES + _TAG_BYTES or data[0] != VERSION:
        raise ValueError('Неизвестный формат куска журнала')
    key = _keys().get(data[1])
    if key is None:
        raise ValueError('Нет ключа, которым шифровался кусок журнала')
    try:
        return AESGCM(key).decrypt(data[2:2 + _NONCE_BYTES], data[2 + _NONCE_BYTES:], bound)
    except InvalidTag:
        raise ValueError('Кусок журнала не расшифровывается: сменили ключ или он не из этой строки') from None
