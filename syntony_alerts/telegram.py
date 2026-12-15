"""Отправка в группу Telegram: один вызов Bot API и разбор отказа — повторить, подождать,
переехать за группой или больше не пробовать.

Токен бота — только из окружения (BOT_TOKEN). Текст исключения requests несёт адрес с токеном,
поэтому в ошибку идёт только его класс.
"""

import os
import re
from collections import namedtuple

import requests

TIMEOUT = (5, 20)

# ok — принято, message_id — номер сообщения в группе; error — причина отказа словами;
# retry_after — Telegram просит подождать столько секунд; migrate_to — группа стала супергруппой,
# новый id; permanent — повтор не поможет (бота убрали из группы, писать нельзя).
Result = namedtuple('Result', 'ok message_id error retry_after migrate_to permanent')


def _refused(error, *, retry_after=None, migrate_to=None, permanent=False):
    return Result(False, None, error, retry_after, migrate_to, permanent)


_NO_WAY_IN = re.compile(r'chat not found|bot was kicked|bot is not a member|not enough rights|have no rights|'
                        r'chat_write_forbidden|deactivated|bot was blocked|topic_closed|need administrator', re.I)


def _call(payload, post):
    token = (os.getenv('BOT_TOKEN') or '').strip()
    if not token:
        return _refused('BOT_TOKEN не задан')
    try:
        response = (post or requests.post)('https://api.telegram.org/bot%s/sendMessage' % token, json=payload,
                                           timeout=TIMEOUT)
        data = response.json()
    except Exception as exc:  # noqa: BLE001 — сеть, таймаут, не JSON
        return _refused('Telegram не ответил (%s)' % type(exc).__name__)
    if isinstance(data, dict) and data.get('ok'):
        return Result(True, (data.get('result') or {}).get('message_id'), None, None, None, False)
    data = data if isinstance(data, dict) else {}
    about = data.get('parameters') if isinstance(data.get('parameters'), dict) else {}
    error = str(data.get('description') or 'HTTP %s' % getattr(response, 'status_code', '?'))[:300]
    return _refused(error, retry_after=about.get('retry_after'), migrate_to=about.get('migrate_to_chat_id'),
                    permanent=bool(_NO_WAY_IN.search(error)))


def send(chat_id, text, *, post=None):
    """Сообщение HTML в группу → Result. Разметку не приняли — то же самое простым текстом:
    случай важнее оформления."""
    payload = {'chat_id': int(chat_id), 'text': text, 'parse_mode': 'HTML', 'disable_web_page_preview': True}
    result = _call(payload, post)
    if result.error and "can't parse entities" in result.error.lower():
        links = re.sub(r'<a href="([^"]+)">([^<]*)</a>', r'\2: \1', text)
        plain = re.sub(r'<[^>]+>', '', links).replace('&lt;', '<').replace('&gt;', '>').replace('&amp;', '&')
        payload = {key: value for key, value in payload.items() if key != 'parse_mode'}
        result = _call(dict(payload, text=plain), post)
    return result
