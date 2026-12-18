# -*- coding: utf-8 -*-
"""Отправка из экрана обработки «Чатов Тез» через API ChatApp: текст, файл, шаблон WABA.

Порядок тот же, что у Wazzup (wazzup/pilot.py: send): запись wazzup_pilot_outbox с UUID попытки
заводится ДО запроса, ответ раскладывается на три исхода, и неясный исход сам никогда не
повторяется — ChatApp дублей не проверяет вовсе:
    sent     ChatApp принял, есть id сообщения (тот же id придёт в истории, вебхуке и статусах);
    failed   ChatApp отказал или запрос не ушёл (нет токена, нет связи до отправки) — точно не ушло;
    unknown  ответа нет (тайм-аут, обрыв, 5xx) — могло уйти: оператор проверяет чат («Проверить»).

Метка tracking = 'icore:<UUID попытки>' — по ней эхо в вебхуке находит запись outbox, если ответ на
POST потерялся (sync._settle_tracked).

Шаблоны WABA: список — одобренные шаблоны линии ChatApp (кэш 10 минут на процесс), код в поле ввода —
'@template: ca:<id шаблона> {[[знач1]];[[знач2]]}' (та же форма, что у шаблонов Wazzup, —
chatTemplates.prepareTemplate подставляет значения), отправка — v1.messages.send.template.
"""

import copy
import logging
import re
import threading
import time

import requests

from . import bridge

logger = logging.getLogger(__name__)

TEMPLATES_TTL = 600
TEMPLATES_ERROR_TTL = 60
_CODE = re.compile(r'^@template:\s*ca:(\d{1,40})\s*\{(.*?)\}\s*$', re.S)
_VARIABLE = re.compile(r'\[\[([^\[\]]+)\]\]')
_PLACEHOLDER = re.compile(r'\{\{(\d+)\}\}')
WINDOW_HINT = ('Закрыто 24-часовое окно WhatsApp: водитель не писал больше суток. '
               'Отправьте одобренный шаблон WhatsApp: наберите «-» в поле ввода.')
_WINDOW_MARKERS = ('24', 'window', 'окн', '131047', '470')


class Outcome:
    __slots__ = ('state', 'code', 'explanation', 'message_id', 'detail')

    def __init__(self, state, code=None, explanation='', message_id=None, detail=''):
        self.state, self.code, self.explanation = state, code, explanation
        self.message_id, self.detail = message_id, detail


def _rejected(status, body):
    error = body.get('error') if isinstance(body.get('error'), dict) else {}
    code = str(error.get('code') or 'SEND_REJECTED')[:100]
    message = str(error.get('message') or body.get('message') or '').strip()
    lowered = (code + ' ' + message).lower()
    explanation = f'ChatApp отклонил отправку ({code}).'
    if any(marker in lowered for marker in _WINDOW_MARKERS) and ('hour' in lowered or 'час' in lowered
                                                                 or '131047' in lowered or 'window' in lowered):
        explanation = WINDOW_HINT
    elif message:
        explanation = f'ChatApp отклонил отправку: {message[:200]}'
    # Ссылки в описании — маской: описание может повторять запрос.
    detail = re.sub(r'https?://\S+', '<link>', message)[:200]
    return Outcome('failed', code, explanation, detail=detail)


def post(client, channel_id, chat_id, kind, body, *, timeout=None):
    """Одна отправка → Outcome. Ничего не повторяет."""
    parsed = bridge.parse_channel(channel_id)
    if not parsed:
        return Outcome('failed', 'CHANNEL_UNKNOWN', 'Неизвестная линия ChatApp.')
    license_id, messenger_type = parsed
    try:
        client.access_token()
    except Exception as error:  # noqa: BLE001 — до отправки дело не дошло
        logger.warning('Чаты Тез: нет токена ChatApp (%s)', type(error).__name__)
        return Outcome('failed', 'SEND_AUTH', 'Нет связи с ChatApp: не удалось войти. Попробуйте позже.')
    try:
        status, data = client.post_message(license_id, messenger_type, chat_id, kind, json_body=body,
                                           timeout=timeout)
    except requests.Timeout:
        return Outcome('unknown', 'SEND_TIMEOUT')
    except requests.RequestException:
        return Outcome('unknown', 'SEND_NETWORK_ERROR')
    except Exception as error:  # noqa: BLE001
        logger.warning('Чаты Тез: отправка ChatApp упала до ответа (%s)', type(error).__name__)
        return Outcome('unknown', 'SEND_UNKNOWN')
    if data.get('success'):
        message_id = str((data.get('data') or {}).get('id') or '').strip()
        if message_id:
            return Outcome('sent', message_id=message_id)
        return Outcome('unknown', 'SEND_NO_ID')
    if 400 <= int(status or 0) < 500 or data.get('success') is False:
        return _rejected(status, data)
    return Outcome('unknown', f'HTTP_{status}')


def text_body(text, request_id, reply_to=None):
    body = {'text': text, 'tracking': bridge.own_tracking(request_id)}
    if reply_to:
        body['quotedMessageId'] = reply_to
    return body


def file_body(link, file_name, request_id, reply_to=None):
    body = {'file': link, 'fileName': file_name, 'tracking': bridge.own_tracking(request_id)}
    if reply_to:
        body['quotedMessageId'] = reply_to
    return body


# ── шаблоны WABA ─────────────────────────────────────────────────────────────

_cache = {}
_cache_lock = threading.Lock()


def _template_item(raw):
    if str(raw.get('category') or '').upper() == 'AUTHENTICATION':
        # Коды подтверждения (tez_otp_ru) шлёт приложение Тез, не оператор.
        return None
    template_id = str(raw.get('id') or '').strip()
    text = str(raw.get('data') or raw.get('text') or '')
    numbers = sorted({int(n) for n in _PLACEHOLDER.findall(text)})
    variables = [f'bodyVar{n}' for n in numbers]
    kind = str(raw.get('templateType') or 'TEXT').upper()
    approved = str(raw.get('status') or '').upper() == 'APPROVED'
    supported = approved and kind == 'TEXT' and bool(template_id) and template_id.isdigit()
    reason = None
    if not approved:
        reason = 'Шаблон ещё не одобрен WhatsApp.'
    elif kind != 'TEXT':
        reason = 'Шаблон с файлом отправляется из настроек WhatsApp автообзвона.'
    code_values = ';'.join(f'[[{key}]]' for key in variables)
    return {
        'id': template_id, 'source': 'chatapp', 'kind': 'waba',
        'title': str(raw.get('elementName') or raw.get('name') or template_id)[:100],
        'text': text, 'templateCode': f'@template: ca:{template_id} {{{code_values}}}' if supported else None,
        'variables': variables, 'supported': supported, 'unsupportedReason': reason, 'buttons': [],
        'language': raw.get('languageCode'), 'channels': [],
    }


def list_templates(client, channel_id, *, clock=time.monotonic):
    """Шаблоны линии: {'items': [...], 'stale': bool, 'sourceWarnings': [...]}; кэш на процесс."""
    parsed = bridge.parse_channel(channel_id)
    if not parsed:
        return {'items': [], 'stale': False, 'sourceWarnings': []}
    license_id, messenger_type = parsed
    key = (license_id, messenger_type)
    now = clock()
    with _cache_lock:
        entry = _cache.get(key)
        if entry and now < entry['expires']:
            return copy.deepcopy(entry['value'])
    try:
        raw = client.list_templates(license_id, messenger_type)
        items = [_template_item(item) for item in raw if isinstance(item, dict)]
        items = [item for item in items if item and item['id']]
        for item in items:
            item['channels'] = [channel_id]
        items.sort(key=lambda item: (not item['supported'], item['title'].casefold()))
        value = {'items': items, 'stale': False, 'sourceWarnings': []}
        ttl = TEMPLATES_TTL
    except Exception as error:  # noqa: BLE001
        logger.warning('Чаты Тез: шаблоны ChatApp не получены (%s)', type(error).__name__)
        stale = entry['value'] if entry else None
        value = copy.deepcopy(stale) if stale else {'items': [], 'stale': False, 'sourceWarnings': []}
        value['stale'] = bool(stale)
        value['sourceWarnings'] = ['Не удалось обновить шаблоны ChatApp.'
                                   + (' Показана сохранённая копия.' if stale else ' Попробуйте позднее.')]
        ttl = TEMPLATES_ERROR_TTL
    with _cache_lock:
        _cache[key] = {'value': copy.deepcopy(value), 'expires': now + ttl}
    return value


def parse_template_code(text):
    """'@template: ca:<id> {[[a]];[[b]]}' → (id, [значения]); не код шаблона ChatApp — None."""
    match = _CODE.fullmatch(str(text or '').strip())
    if not match:
        return None
    return match.group(1), [value.strip() for value in _VARIABLE.findall(match.group(2))]


def is_template_code(text):
    return isinstance(text, str) and text.lstrip().lower().startswith('@template:')


def validate_template(client, channel_id, text):
    """Ошибка для оператора или None. Проверка до записи outbox: без шаблона из списка и без всех
    значений отправка не начинается."""
    if not is_template_code(text):
        return None
    parsed = parse_template_code(text)
    if not parsed:
        return 'Некорректный код шаблона WhatsApp. Выберите шаблон заново: «-» в поле ввода.'
    template_id, values = parsed
    listing = list_templates(client, channel_id)
    item = next((row for row in listing['items'] if row['id'] == template_id), None)
    if not item:
        return 'Этот шаблон недоступен для линии. Обновите список шаблонов.'
    if not item['supported']:
        return item['unsupportedReason'] or 'Этот шаблон не отправляется из чатов.'
    match = _CODE.fullmatch(text.strip())
    remainder = _VARIABLE.sub('', match.group(2))
    if (len(values) != len(item['variables'])
            or re.sub(r'\s', '', remainder) != ';' * max(0, len(values) - 1)
            or any(not value or value in item['variables'] for value in values)):
        return 'Заполните все переменные шаблона.'
    return None


def template_preview(client, channel_id, text):
    """Текст шаблона с подставленными значениями — для пузыря до прихода эха."""
    parsed = parse_template_code(text)
    if not parsed:
        return text
    template_id, values = parsed
    listing = list_templates(client, channel_id)
    item = next((row for row in listing['items'] if row['id'] == template_id), None)
    if not item:
        return 'Шаблон WhatsApp'
    preview = item['text']
    for key, value in zip(item['variables'], values):
        number = re.fullmatch(r'bodyVar(\d+)', key)
        if number:
            preview = preview.replace('{{' + number.group(1) + '}}', value)
    return preview or item['title']


def template_body(text, request_id):
    template_id, values = parse_template_code(text)
    return {'template': {'id': template_id, 'params': values}, 'tracking': bridge.own_tracking(request_id)}
