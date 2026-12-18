# -*- coding: utf-8 -*-
"""Сообщение и статус ChatApp → форма элемента вебхука Wazzup (чистые функции).

Экран и база «Архивных чатов» понимают одну форму сообщения — элемент `messages[]` вебхука Wazzup
(db.store_wazzup_messages). Забор «Потока» уже пишет в неё историю из окна Wazzup; ChatApp пишет
сюда же — и всё, что построено над таблицами wazzup_* (список, «ждут ответа», поиск, поток SSE,
ИИ-перевод, заметки), принимает переписку Тез без своих веток.

Ключи:
    канал   'ca-<licenseId>-<messengerType>' — линия ChatApp; у Wazzup канал — UUID, не пересекутся;
    чат     у WhatsApp — номер цифрами без «+» (в вебхуке grWhatsApp бывает «…@c.us» — суффикс снимаем):
            тот же chatId понимает отправка ChatApp;
    id      id сообщения ChatApp как есть (wamid.… у WhatsApp Cloud API) — его же ChatApp возвращает на
            отправку и шлёт в статусах, поэтому статус находит сообщение без перевода ключей.

Автор исходящего (то, что видно над пузырём и что засчитывается в «ответили»):
    ответ из окна ChatApp (fromApp.id='webchat', sender 'employee') — сотрудник ChatApp:
        authorId 'ca:<id сотрудника>', имя — из справочника сотрудников (наш users, если привязан);
    отправка нашим приложением (fromApp.id = CHATAPP_APP_ID) — в ChatApp её автор владелец кабинета,
        настоящий автор у нас: ответ из iCORE — в wazzup_pilot_outbox (его ставит триггер
        wazzup_pilot_stamp_author), шаблон автообзвона — в dial_list_wa_messages (own_author);
    интеграции и роботы (bitrix, msbot, sender 'system') — автоответ: без автора и без sentFromApp,
        «ждут ответа» он не закрывает (wazzup_is_operator_reply);
    без fromApp вовсе (родной клиент мессенджера) — ответ человека: sentFromApp=True.
Служебные события ChatApp (type 'system': «Назначен ответственный», «Добавлен комментарий») в ленту не
идут — это не переписка с клиентом.
"""

import re
from datetime import datetime, timezone
from urllib.parse import quote

from . import ACCOUNT

CHANNEL_PREFIX = 'ca-'
_CHANNEL_RE = re.compile(r'^ca-(\d{1,12})-([A-Za-z][A-Za-z0-9]{0,31})$')
# Мессенджеры семейства WhatsApp: chatId — номер, чат личный WhatsApp (как у Wazzup).
WHATSAPP_MESSENGERS = frozenset({'caWhatsApp', 'WhatsApp', 'grWhatsApp'})
# Статусы доставки ChatApp → статусы архива (wazzup_merge_delivery понимает только эти).
STATUS_MAP = {
    'sent': 'sent', 'delivered': 'delivered', 'viewed': 'read', 'read': 'read',
    'failed': 'error', 'error': 'error',
}
# Тип ChatApp → тип архива. Чего здесь нет — 'unsupported' (экран рисует «Вложение»).
TYPE_MAP = {
    'text': 'text', 'template': 'text', 'form': 'text', 'buttons': 'text',
    'image': 'image', 'sticker': 'image',
    'video': 'video', 'videoNote': 'video',
    'audio': 'audio', 'voice': 'audio',
    'file': 'document', 'files': 'document', 'document': 'document',
    'location': 'geo', 'call_log': 'missing_call', 'contact': 'vcard', 'vcard': 'vcard',
}
SKIPPED_TYPES = frozenset({'system'})
# Отправитель «система» у ChatApp — служебные сообщения и роботы.
_SYSTEM_SENDERS = frozenset({'system'})
_HUMAN_APPS = frozenset({'webchat'})
MAX_TEXT = 20000


def channel_id(license_id, messenger_type):
    return f'{CHANNEL_PREFIX}{int(license_id)}-{messenger_type}'


def parse_channel(value):
    """'ca-72861-caWhatsApp' → (72861, 'caWhatsApp'); чужое или битое — None."""
    match = _CHANNEL_RE.match(str(value or ''))
    return (int(match.group(1)), match.group(2)) if match else None


def is_channel(value):
    return parse_channel(value) is not None


def chat_key(chat_id, messenger_type):
    """chatId в архиве: у WhatsApp — номер цифрами (суффикс «@c.us» снимаем)."""
    text = str(chat_id or '').strip()
    if messenger_type in WHATSAPP_MESSENGERS:
        text = text.split('@', 1)[0]
        digits = ''.join(ch for ch in text if ch.isdigit())
        return digits or None
    return text[:200] or None


def chat_type(messenger_type):
    return 'whatsapp' if messenger_type in WHATSAPP_MESSENGERS else str(messenger_type or '').lower()[:32]


def unix_iso(value):
    """Unix-секунды ChatApp → ISO с поясом UTC; не число — None."""
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return None
    if seconds <= 0:
        return None
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def _as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _clean(text, limit=MAX_TEXT):
    text = str(text or '')
    return text[:limit] if text.strip() else ''


def file_uri(file_info):
    """Ссылка на файл ChatApp с его именем во фрагменте адреса (#filename=…).

    Имя файла в архиве отдельной колонкой не хранится, а экран берёт имя из адреса
    (chatAttachments.attachmentName). Фрагмент не уходит на сервер — ни браузер, ни прокси
    вложений не меняют запрос к CDN ChatApp."""
    if not isinstance(file_info, dict):
        return None
    link = str(file_info.get('link') or '').strip()
    if not link.startswith(('https://', 'http://')):
        return None
    name = str(file_info.get('name') or '').strip()
    if name and '#' not in link:
        return f"{link}#filename={quote(name[:180], safe='')}"
    return link


def _location(message):
    loc = message.get('location') if isinstance(message.get('location'), dict) else None
    if not loc:
        return None, ''
    lat = loc.get('latitude', loc.get('lat'))
    lng = loc.get('longitude', loc.get('lng', loc.get('lon')))
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return None, ''
    label = ' · '.join(str(loc.get(key) or '').strip() for key in ('name', 'address') if str(loc.get(key) or '').strip())
    return f'https://maps.google.com/?q={lat:.6f},{lng:.6f}', label


def author_of(message, own_app_id, employee_name=None, own_author=None):
    """(authorId, authorName, sentFromApp) исходящего; входящему — (None, None, None).

    own_author(message_id) -> (authorId, authorName) | None — автор отправки нашим приложением,
    если она не из журнала отправок iCORE (шаблон автообзвона)."""
    if str(message.get('side') or '') != 'out':
        return None, None, None
    app = message.get('fromApp') if isinstance(message.get('fromApp'), dict) else None
    created = message.get('created') if isinstance(message.get('created'), dict) else {}
    if app is None:
        # Ни интеграции, ни окна ChatApp: отправлено из родного клиента мессенджера.
        return None, None, True
    app_id = str(app.get('id') or '')
    sender = str(app.get('sender') or '')
    if own_app_id and app_id == own_app_id:
        found = own_author(str(message.get('id') or '')) if own_author else None
        if found and found[0]:
            return str(found[0]), (found[1] or None), None
        # Ответ из iCORE: автора поставит триггер по wazzup_pilot_outbox; иначе — без автора.
        return None, None, None
    if sender in _SYSTEM_SENDERS or app_id not in _HUMAN_APPS:
        return None, None, False
    employee = _as_int(created.get('id'))
    if employee is None:
        return None, None, True
    name = employee_name(employee) if employee_name else None
    return f'ca:{employee}', (name or None), True


def quoted_of(message):
    quoted = message.get('quotedMessage') if isinstance(message.get('quotedMessage'), dict) else None
    if not quoted:
        return None
    quoted_id = quoted.get('id') or quoted.get('internalId')
    if not quoted_id:
        return None
    inner = quoted.get('message') if isinstance(quoted.get('message'), dict) else {}
    side = quoted.get('side')
    return {
        'messageId': str(quoted_id),
        'type': TYPE_MAP.get(str(quoted.get('type') or ''), 'unsupported'),
        'text': _clean(inner.get('text') or inner.get('caption'), 2000) or None,
        **({'isEcho': side == 'out'} if side in ('in', 'out') else {}),
    }


def message_to_wazzup(message, *, license_id, messenger_type, chat=None, chat_id=None,
                      own_app_id=None, employee_name=None, own_author=None):
    """Сообщение ChatApp (элемент истории или data[] вебхука «message») → элемент вебхука Wazzup.

    chat — объект чата (у вебхука он в самом сообщении), chat_id — id чата, когда сообщение пришло
    из истории по известному чату. None — сообщение в ленту не идёт (служебное, без id или времени)."""
    if not isinstance(message, dict):
        return None
    kind = str(message.get('type') or '')
    if kind in SKIPPED_TYPES:
        return None
    message_id = str(message.get('id') or message.get('internalId') or '').strip()
    moment = unix_iso(message.get('time'))
    chat = chat if isinstance(chat, dict) else (message.get('chat') if isinstance(message.get('chat'), dict) else {})
    key = chat_key(chat_id if chat_id is not None else chat.get('id'), messenger_type)
    if not message_id or not moment or not key or len(message_id) > 200:
        return None
    body = message.get('message') if isinstance(message.get('message'), dict) else {}
    side = str(message.get('side') or '')
    is_echo = side == 'out'
    mapped = TYPE_MAP.get(kind, 'unsupported')
    text = _clean(body.get('text')) or _clean(body.get('caption'))
    content_uri = None
    file_info = body.get('file')
    if not isinstance(file_info, dict) and isinstance(body.get('files'), list) and body['files']:
        file_info = body['files'][0]
    if mapped == 'geo':
        content_uri, label = _location(body)
        text = text or label
    elif isinstance(file_info, dict):
        content_uri = file_uri(file_info)
        content_type = str(file_info.get('contentType') or '').split(';')[0].strip().lower()
        if mapped in ('document', 'unsupported') and content_uri:
            # Фото и видео, пришедшие «файлом», экран показывает как фото и видео.
            if content_type.startswith('image/'):
                mapped = 'image'
            elif content_type.startswith('video/'):
                mapped = 'video'
            elif content_type.startswith('audio/'):
                mapped = 'audio'
            else:
                mapped = 'document'
    elif mapped in ('image', 'video', 'audio', 'document'):
        # Вложение без ссылки (не скачалось у ChatApp) — подпись вместо пустого пузыря.
        mapped = 'unsupported'
    author_id, author_name, sent_from_app = author_of(message, own_app_id, employee_name, own_author)
    status = None
    if is_echo:
        status = STATUS_MAP.get(str(message.get('status') or ''), None)
    else:
        status = 'inbound'
    contact = {}
    if chat.get('name') or chat.get('phone'):
        contact = {'name': str(chat.get('name') or '')[:255] or None,
                   'phone': ''.join(ch for ch in str(chat.get('phone') or '') if ch.isdigit()) or None}
    elif not is_echo:
        from_user = message.get('fromUser') if isinstance(message.get('fromUser'), dict) else {}
        phone = ''.join(ch for ch in str(from_user.get('phone') or '') if ch.isdigit())
        name = str(from_user.get('name') or '').strip()
        if phone or name:
            contact = {'name': (name if name and name != phone else None), 'phone': phone or None}
    item = {
        'messageId': message_id,
        'channelId': channel_id(license_id, messenger_type),
        'chatId': key,
        'chatType': chat_type(messenger_type),
        'dateTime': moment,
        'isEcho': is_echo,
        'type': mapped,
        'text': text or None,
        'contentUri': content_uri,
        'status': status,
        'isEdited': bool(message.get('edited')),
        'isDeleted': bool(message.get('destroyed')),
    }
    if contact:
        item['contact'] = contact
    if author_id or author_name:
        item['authorId'] = author_id
        item['authorName'] = author_name
    if sent_from_app is not None:
        item['sentFromApp'] = sent_from_app
    quoted = quoted_of(message)
    if quoted:
        item['quotedMessage'] = quoted
    return item


def status_to_wazzup(item):
    """Элемент data[] вебхука «messageStatus» (или исходящее из истории) → статус архива; None — не статус доставки."""
    if not isinstance(item, dict):
        return None
    message_id = str(item.get('id') or '').strip()
    status = STATUS_MAP.get(str(item.get('type') or item.get('status') or ''))
    if not message_id or not status or len(message_id) > 200:
        return None
    return {'messageId': message_id, 'status': status, 'timestamp': unix_iso(item.get('time'))}


def error_text(item):
    """Текст ошибки доставки ChatApp по-русски, если он есть (для подсказки на пузыре)."""
    error = item.get('error') if isinstance(item, dict) and isinstance(item.get('error'), dict) else None
    if not error:
        return None
    langs = error.get('messageLang') if isinstance(error.get('messageLang'), dict) else {}
    return str(langs.get('ru') or error.get('message') or '').strip()[:300] or None


def own_tracking(request_id):
    """Метка отправки iCORE в ChatApp (поле tracking, ≤200 знаков): по ней вебхук эха узнаёт запись outbox."""
    return f'icore:{request_id}'


def request_id_of_tracking(value):
    text = str(value or '')
    if not text.startswith('icore:'):
        return None
    candidate = text[len('icore:'):].strip()
    return candidate if re.fullmatch(r'[0-9a-fA-F-]{36}', candidate) else None


__all__ = ['ACCOUNT', 'channel_id', 'parse_channel', 'is_channel', 'chat_key', 'chat_type',
           'message_to_wazzup', 'status_to_wazzup', 'error_text', 'own_tracking',
           'request_id_of_tracking', 'file_uri', 'unix_iso', 'STATUS_MAP', 'TYPE_MAP']
