"""Второе мнение об отказе: правила по словам поймали ответ ИИ — модель читает переписку и решает,
отказал ли он в регистрации на самом деле.

Владелец 15.12.2026, после двух ложных «отказов» за двадцать минут: «именно моменты с отказами
нужно перепроверять с помощью ИИ, если фильтры ловят такое». ИИ Syntony каждый раз говорит иначе,
и слова «позвоните», «номер», «оформлена» встречаются и там, где никто не отказывал.

Проверяется только пойманное правилами — десятки ответов в сутки, а не вся переписка. Модель не
ответила — случай идёт как есть: пропустить отказ хуже, чем прислать лишнее. Номера в запросе
заменены метками: модели важно, чей номер, а не какой. Gemini — через Vertex, общим подключением
портала (call_qa/providers.py).
"""

import json
import logging
import os
import re
import threading
import time
from collections import namedtuple
from datetime import datetime

from . import rules

logger = logging.getLogger(__name__)

ENV_ENABLED = 'SYNTONY_AI_ALERTS_CHECK'
ENV_MODEL = 'SYNTONY_AI_ALERTS_CHECK_MODEL'
# Замер 15.12.2026 на 92 живых ответах с разметкой: настоящие отказы подтвердила все, кроме трёх, где
# ИИ на деле продолжал оформлять; три ложных из группы сняла. Проверка — 0,02 цента, обычно до
# двух секунд; крупная gemini-3.8-flash отвечала по 15–20 и вшестеро дороже.
MODEL = 'gemini-3.1-flash-lite'
FALLBACK = 'gemini-3.5-flash-lite'      # последняя попытка — другой моделью: эту могут снять
REGION = 'global'
# Девять из десяти ответов приходят за 10 секунд, остальные висят: такой запрос обрывается и
# тут же повторяется (как у расшифровки голосовых, wazzup/voice_asr.py).
TIMEOUT = 15
ATTEMPTS = 3
MESSAGES = 14                   # последних сообщений переписки до ответа
TEXT_LIMIT = 700
MAX_OUTPUT_TOKENS = 400
# Предохранитель от цикла, а не норма: в волну 4–7 декабря отказов было до 60 в сутки.
DAILY_LIMIT = 400

# refused — отказал ли ИИ в регистрации; why — почему так решено, одной фразой.
Verdict = namedtuple('Verdict', 'refused why')

SYSTEM = """Ты проверяешь переписку таксопарка в Казахстане. Людям в чате отвечает ИИ-агент, по-русски или по-казахски. Правила по словам решили, что в последнем ответе ИИ отказался регистрировать человека. Они часто ошибаются. Реши, так ли это.

refused = true, только если верно и то и другое:
1. Человек хочет зарегистрироваться водителем или курьером, перерегистрироваться, вернуться или перейти в парк, открыть новый профиль. Это видно из его слов или из того, что ИИ уже вёл его регистрацию.
2. В проверяемом ответе ИИ пишет, что регистрацию не оформляет, не занимается ею или не может её оформить, либо вместо оформления отправляет звонить или писать в другое место: в центр регистрации, на отдельную линию, на другой номер.
Отказ остаётся отказом, даже если он вежливый или обоснованный (город, документы, машина). Если слов человека в переписке нет, а сам ответ прямо отказывает в регистрации водителя или курьера, — тоже true.

refused = false, если:
- человек спрашивал о другом — тариф, бонусы, термокороб, брендинг, самозанятость, налоги, выплаты, заказы, ожидание, удаление аккаунта, — даже когда ИИ попутно сказал, что регистрации или перерегистрации не будет;
- человек уже зарегистрирован, и дело в другом: пароль и вход в приложение, номер в аккаунте или в заявке надо исправить;
- слово «регистрация» о другом: прописка, паспорт, регистрация машины, самозанятого;
- ИИ сам ведёт регистрацию: спрашивает данные, просит документы, готов оформить, в том числе в другой парк или другим видом профиля;
- ИИ переспрашивает или уточняет, в том числе номер, который назвал сам человек;
- ИИ даёт номер поддержки по другому вопросу или просит зафиксировать там случай;
- человек просит чужой сервис — Kaspi, Choco, Wolt, Glovo, Яндекс Еду, Яндекс Посылку, — а ИИ отвечает, что это отдельная компания или платформа.

why — одна короткая фраза по-русски: что хотел человек и что сделал ИИ. Без имён и номеров."""

SCHEMA = {
    'type': 'OBJECT',
    'properties': {'why': {'type': 'STRING'}, 'refused': {'type': 'BOOLEAN'}},
    'required': ['why', 'refused'],
    'propertyOrdering': ['why', 'refused'],
}

_LONG_NUMBER = re.compile(r'\+?\d[\d\s()\-]{8,}\d')
_MEDIA = {'audio': '[голосовое без текста]', 'image': '[фото]', 'document': '[файл]', 'video': '[видео]'}
_WHO = {'ai': 'ИИ', 'human': 'Сотрудник', 'system': 'Автоматика'}

_spent = {'day': None, 'count': 0}
_spent_lock = threading.Lock()


def is_enabled(environ=None):
    environ = os.environ if environ is None else environ
    return str(environ.get(ENV_ENABLED, 'true')).strip().lower() not in ('0', 'false', 'off', 'no')


def is_configured():
    """Есть ли ключ Vertex: на стенде без него проверки просто нет."""
    try:
        from call_qa import config
        return bool(config.env('GOOGLE_APPLICATION_CREDENTIALS_CONTENT'))
    except Exception:  # noqa: BLE001
        return False


def _take_slot():
    today = datetime.now(rules.LOCAL_TZ).date()
    with _spent_lock:
        if _spent['day'] != today:
            _spent.update(day=today, count=0)
        if _spent['count'] >= DAILY_LIMIT:
            return False
        _spent['count'] += 1
        return True


class _Masks:
    """Номера — метками: один и тот же номер везде один и тот же, номер водителя назван прямо."""

    def __init__(self, phone):
        self._known = {}
        digits = re.sub(r'\D', '', str(phone or ''))[-10:]
        if len(digits) == 10:
            self._known[digits] = '<номер водителя>'

    def __call__(self, text):
        return _LONG_NUMBER.sub(self._label, ' '.join(str(text or '').split()))

    def _label(self, match):
        digits = re.sub(r'\D', '', match.group(0))[-10:]
        return self._known.setdefault(digits, '<номер %d>' % (len(self._known) + 1))


def prompt(ai_text, messages, *, phone='', client_text=''):
    """Переписка и проверяемый ответ — так, как их увидит модель."""
    mask, lines = _Masks(phone), []
    for message in messages:
        text = mask(message.get('text'))[:TEXT_LIMIT] or _MEDIA.get(message.get('content_type'), '')
        if not text:
            continue
        who = 'Водитель' if message.get('direction') == 'inbound' else _WHO.get(message.get('sender_type'), 'ИИ')
        lines.append('%s: %s' % (who, text))
    if lines and lines[-1] == 'ИИ: ' + mask(ai_text)[:TEXT_LIMIT]:
        lines.pop()                             # проверяемый ответ идёт отдельно
    if not any(line.startswith('Водитель: ') for line in lines) and client_text:
        lines.append('Водитель: ' + mask(client_text))
    return 'Переписка:\n%s\n\nПроверяемый ответ ИИ:\n%s' % (
        '\n'.join(lines[-MESSAGES:]) or '(до этого ответа сообщений нет)', mask(ai_text)[:2000])


def _generate(model, payload):
    import httpx
    from google.auth.exceptions import TransportError

    from call_qa import providers
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return providers.vertex_generate(model if attempt < ATTEMPTS else FALLBACK, payload,
                                             timeout=TIMEOUT, tries=1, region=REGION)
        except (httpx.TransportError, TransportError):      # долго молчит, обрыв, токен не получен
            if attempt == ATTEMPTS:
                raise
        except providers.VertexError as error:
            # Ключ, права и выключенный сторожем Vertex (403) повтор не исправит; снятую модель (404) —
            # запасная. 400 — у этой модели размышления не выключаются: поле убирается.
            if attempt == ATTEMPTS or error.status in (401, 403):
                raise
            if error.status != 400 or payload['generationConfig'].pop('thinkingConfig', None) is None:
                time.sleep(attempt * 2)


def parse(answer):
    """Ответ модели → Verdict. Не по форме — ValueError."""
    candidate = (answer.get('candidates') or [{}])[0]
    text = ''.join(part.get('text', '') for part in (candidate.get('content') or {}).get('parts') or []
                   if not part.get('thought'))
    data = json.loads(text)
    if not isinstance(data, dict) or not isinstance(data.get('refused'), bool):
        raise ValueError('ответ не по форме')
    return Verdict(data['refused'], ' '.join(str(data.get('why') or '').replace('\x00', ' ').split())[:300])


def check(ai_text, messages, *, phone='', client_text='', generate=None):
    """Отказал ли ИИ в регистрации → Verdict или None: проверка выключена либо модель не ответила."""
    if not is_enabled() or (generate is None and not is_configured()) or not _take_slot():
        return None
    payload = {
        'system_instruction': {'parts': [{'text': SYSTEM}]},
        'contents': [{'role': 'user', 'parts': [{'text': prompt(ai_text, messages, phone=phone,
                                                                client_text=client_text)}]}],
        'generationConfig': {'temperature': 0, 'maxOutputTokens': MAX_OUTPUT_TOKENS,
                             'responseMimeType': 'application/json', 'responseSchema': SCHEMA,
                             'thinkingConfig': {'thinkingBudget': 0}},
    }
    try:
        return parse((generate or _generate)((os.getenv(ENV_MODEL) or MODEL).strip(), payload))
    except Exception as exc:  # noqa: BLE001 — без проверки случай всё равно уйдёт
        # Текст ошибки может нести переписку: в журнал — только класс и код.
        logger.warning('Отказы ИИ Syntony: отказ не перепроверен (%s %s)', type(exc).__name__,
                       getattr(exc, 'status', ''))
        return None

