"""Коды входа MCP по образцу RFC 8628 (вход «на другом устройстве», как у телевизоров).

device_code — секрет MCP: 32 случайных байта, в базе только sha256. user_code — то, что человек видит
и сверяет на странице «Разрешить»: 8 букв из 20 согласных (без гласных — не сложится слово, без 0/O
и 1/I — не перепутать), 20^8 ≈ 2,6·10^10 вариантов на 10 минут жизни кода.
"""
import hashlib
import re
import secrets

USER_CODE_ALPHABET = 'BCDFGHJKLMNPQRSTVWXZ'
USER_CODE_LEN = 8
CODE_TTL_SECONDS = 600
POLL_INTERVAL_SECONDS = 3
CLIENT_MAX = 120
_CLEAN = re.compile(r'[\s\-–—_]+')


def new_device_code():
    return secrets.token_urlsafe(32)


def hash_device_code(code):
    return hashlib.sha256(str(code or '').encode('utf-8')).hexdigest()


def new_user_code():
    raw = ''.join(secrets.choice(USER_CODE_ALPHABET) for _ in range(USER_CODE_LEN))
    return f'{raw[:4]}-{raw[4:]}'


def normalize_user_code(raw):
    """'kxqm 7prt', 'KXQM-7PRT' → 'KXQM-7PRT'; чужие символы или длина — None."""
    value = _CLEAN.sub('', str(raw or '')).upper()
    if len(value) != USER_CODE_LEN or any(ch not in USER_CODE_ALPHABET for ch in value):
        return None
    return f'{value[:4]}-{value[4:]}'


def client_label(raw):
    """Подпись клиента для страницы «Разрешить» и списка сессий: печатные символы, не длиннее CLIENT_MAX."""
    value = ''.join(ch for ch in str(raw or '') if ch.isprintable()).strip()
    return value[:CLIENT_MAX] or 'MCP «Видеоролики iCORE»'
