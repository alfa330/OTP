# -*- coding: utf-8 -*-
"""Пароли из полей «Процессов»: в базе — только шифротекст.

Исполнитель IT вписывает в задачу процесса логин и пароль новой учётки. Открытым
текстом в базе пароль виден любому, у кого есть копия базы или read-only доступ, —
поэтому поле «Пароль» шифруется до записи (Fernet: AES-128-CBC + HMAC), как номер
карты в «Оплате счетов» (payments/cards.py), и тем же порядком ключей:

* свой ключ — `TASK_FLOW_SECRET_KEY` (готовый ключ Fernet или фраза);
* пока его не завели — ключ выводится из `JWT_SECRET`: он обязателен для старта
  сервера, так что пароли сохраняются без новой настройки прода.
Читается любым из двух, пишется первым. Сменить `JWT_SECRET`, не заведя свой ключ,
значит потерять сохранённые пароли — их тогда впишут заново.

Шифротекст привязан к своему месту: внутри — id шага запуска и ключ поля. Строка,
переписанная в базе в чужой шаг или поле, не расшифруется (decrypt вернёт None).
"""

import base64
import hashlib
import json
import os

ENV_KEY = 'TASK_FLOW_SECRET_KEY'
_PREFIX = 'f1:'


class KeyMissing(RuntimeError):
    """Нет ни своего ключа, ни JWT_SECRET — шифровать нечем."""


def _from_phrase(text):
    from cryptography.fernet import Fernet

    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(text.encode('utf-8')).digest()))


def _own_key():
    from cryptography.fernet import Fernet

    raw = (os.getenv(ENV_KEY) or '').strip()
    if not raw:
        return None
    try:
        return Fernet(raw.encode('ascii'))
    except Exception:  # noqa: BLE001 — задана фраза, а не готовый ключ Fernet
        return _from_phrase(raw)


def _derived_key():
    secret = (os.getenv('JWT_SECRET') or '').strip()
    return _from_phrase('task-flow-secret:' + secret) if secret else None


def _fernet():
    from cryptography.fernet import MultiFernet

    keys = [key for key in (_own_key(), _derived_key()) if key]
    if not keys:
        raise KeyMissing('Не задан ключ шифрования паролей процессов (%s)' % ENV_KEY)
    return MultiFernet(keys)


def key_ready():
    try:
        _fernet()
        return True
    except Exception:  # noqa: BLE001
        return False


def encrypt(value, step_id, field_key):
    payload = json.dumps({'s': int(step_id), 'f': str(field_key), 'v': str(value)}, ensure_ascii=False)
    return _PREFIX + _fernet().encrypt(payload.encode('utf-8')).decode('ascii')


def decrypt(token, step_id, field_key):
    """Пароль; None — не наш шифротекст, чужое место или ключ сменился."""
    from cryptography.fernet import InvalidToken

    text = str(token or '')
    if not text.startswith(_PREFIX):
        return None
    try:
        payload = json.loads(_fernet().decrypt(text[len(_PREFIX):].encode('ascii')).decode('utf-8'))
    except (InvalidToken, ValueError, KeyMissing, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get('s') != int(step_id) or payload.get('f') != str(field_key):
        return None
    value = payload.get('v')
    return value if isinstance(value, str) else None
