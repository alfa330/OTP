"""Что водитель сказал голосом. Syntony отдаёт голосовое без текста, и без расшифровки случай «ИИ
не ответил на голосовое» не разобрать, а в группе вместо слов водителя стоит «голосовое».

Расшифровывается не всё подряд (~750 голосовых в сутки на сеть), а только последние голосовые
водителя в уже пойманном случае, когда его просьбы нет текстом. Распознавание — то же, что у
«Чатов ОП» (wazzup/voice_asr.py): Gemini через Vertex, короткая запись слушается дважды.
Не вышло — случай уходит без расшифровки.
"""

import logging
import os
import threading
from datetime import datetime

import requests

from syntony_chats import client

from . import phrases, rules

logger = logging.getLogger(__name__)

ENV_ENABLED = 'SYNTONY_AI_ALERTS_VOICE'
MAX_PER_CASE = 2
# Предохранитель от цикла, а не норма: по замеру 07.12 случаев с голосовым — десятки в сутки.
DAILY_LIMIT = 200
MAX_BYTES = 5 * 1024 * 1024
TIMEOUT = (5, 20)
ATTEMPTS = 2

_spent = {'day': None, 'count': 0}
_spent_lock = threading.Lock()


def is_enabled(environ=None):
    environ = os.environ if environ is None else environ
    return str(environ.get(ENV_ENABLED, 'true')).strip().lower() not in ('0', 'false', 'off', 'no')


def _take_slot():
    """Место в суточном пределе процесса."""
    today = datetime.now(rules.LOCAL_TZ).date()
    with _spent_lock:
        if _spent['day'] != today:
            _spent.update(day=today, count=0)
        if _spent['count'] >= DAILY_LIMIT:
            return False
        _spent['count'] += 1
        return True


def _download(message_id):
    """Файл голосового по короткой ссылке Syntony → (байты, тип). Ссылка живёт 5 минут."""
    config = client.load_config()
    if config is None:
        raise client.SyntonyHistoryError('not_configured')
    link = client.file_link(config, message_id)
    with requests.get(link['url'], timeout=TIMEOUT, stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            raise client.SyntonyHistoryError('file', response.status_code)
        raw = response.raw.read(MAX_BYTES + 1, decode_content=True)
    if len(raw) > MAX_BYTES:
        raise client.SyntonyHistoryError('too_large')
    return raw, str(link.get('mimeType') or '')


def transcribe(message_id):
    """Текст голосового или None: записи нет, слов не слышно, распознавание не ответило."""
    if not is_enabled() or not _take_slot():
        return None
    for attempt in range(1, ATTEMPTS + 1):
        try:
            from wazzup import voice_asr

            raw, mime = _download(message_id)
            return (voice_asr.transcribe(raw, mime) or {}).get('text') or None
        except Exception as exc:  # noqa: BLE001 — без расшифровки случай всё равно уйдёт
            # Обрыв связи повторяем: просьба голосом часто единственная. Файла нет или он слишком
            # длинный (VoiceError.kind) — повтор не поможет.
            if attempt < ATTEMPTS and getattr(exc, 'kind', 'retry') == 'retry':
                continue
            # Текст ошибки может нести ссылку на файл: в журнал — только класс.
            logger.warning('Отказы ИИ Syntony: голосовое не расшифровано (%s)', type(exc).__name__)
            return None


def fill(messages, recognize=transcribe):
    """Подставить текст последним голосовым водителя, если его просьбы нет текстом. Возвращает
    новый список; исходный не меняется."""
    recent = rules.after_done(list(messages))
    if any(message.get('direction') == 'inbound' and phrases.wants_registration(message.get('text'))
           for message in recent):
        return messages
    wanted = [message['id'] for message in recent if rules.is_voice(message)][-MAX_PER_CASE:]
    heard = {message_id: text for message_id, text in ((item, recognize(item)) for item in wanted) if text}
    if not heard:
        return messages
    return [dict(message, text=heard[message['id']], voice=True) if message['id'] in heard else message
            for message in messages]
