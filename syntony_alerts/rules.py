"""Правила отбивки «ИИ Syntony не зарегистрировал водителя»: вид случая, тема, слова водителя,
ссылка на чат и текст сообщения в группу. Чистые функции — ни базы, ни сети.

Сообщение переписки здесь — словарь {'id', 'direction', 'sender_type', 'content_type', 'text',
'created_at'} (колонки syntony_chat_messages), список — старые первыми.
"""

import html
import os
import re
from datetime import timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

from syntony_chats import szov
from syntony_inbox.rules import handoff_reason_label

from . import phrases

LOCAL_TZ = ZoneInfo('Asia/Almaty')

# Чат в самой Syntony: страница «/:locale/chats/:conversationId» её кабинета. Открывается, только
# когда там выбран парк этого чата: выбор Syntony держит в браузере, в адресе его нет, и поиск по
# номеру тоже идёт внутри парка (15.12.2026 владелец: «переход не работает, чат по номеру не находится»).
CHAT_URL = 'https://app.syntony.kz/ru/chats/%s'
# Поэтому главная ссылка — в портал: он открывает окно Syntony с перепиской этого водителя, в каком бы
# парке сети она ни шла (syntony_window/, src/components/syntony/SyntonyView.jsx).
PORTAL_CHAT_PATH = '/?view=syntony_chats&syntony_chat=%s'
PORTAL_URL = 'https://icorehub.kz'

# Случай старше — в таблицу попадёт, в группу не уйдёт: ночная перечитка и догоняющий после
# простоя вебхук не должны заваливать чат вчерашним.
FRESH_FOR = timedelta(hours=3)
# Тот же чат и тот же вид раньше этого срока — повтор: ИИ отвечает «звоните на номер» до четырёх
# раз в одном диалоге.
REPEAT_WINDOW = timedelta(hours=12)
# Сколько переписки до случая читать: тему и слова водителя ищем в ней.
CONTEXT_WINDOW = timedelta(hours=24)
# ИИ отвечает за 24–50 секунд; десять минут без ответа — уже не ответит.
SILENT_AFTER = timedelta(minutes=10)

KIND_REFUSAL = 'refusal'
KIND_FAILED = 'failed'
KIND_HANDOFF = 'handoff'
KIND_SILENT = 'silent'
KINDS = (KIND_REFUSAL, KIND_FAILED, KIND_HANDOFF, KIND_SILENT)

KIND_LABELS = {
    KIND_REFUSAL: 'Отказался регистрировать',
    KIND_FAILED: 'Не смог оформить',
    KIND_HANDOFF: 'Передал оператору',
    KIND_SILENT: 'Не ответил',
}
KIND_TITLES = {
    KIND_REFUSAL: 'ИИ отказался регистрировать',
    KIND_FAILED: 'ИИ не смог оформить',
    KIND_HANDOFF: 'ИИ передал чат оператору',
    KIND_SILENT: 'ИИ не ответил водителю',
}

DETAIL_SILENT = 'no_reply'
DETAIL_KIND = {
    phrases.REDIRECTED: KIND_REFUSAL,
    phrases.REFUSED: KIND_REFUSAL,
    phrases.NOT_ACCEPTED: KIND_FAILED,
    phrases.NO_MANAGER: KIND_FAILED,
    phrases.HANDED_OFF: KIND_HANDOFF,
    DETAIL_SILENT: KIND_SILENT,
}
# Передачу объясняет причина из Syntony (reason), своей подписи у неё нет.
DETAIL_LABELS = {
    phrases.REDIRECTED: 'отправил звонить по номеру',
    phrases.REFUSED: 'написал, что не оформляет',
    phrases.NOT_ACCEPTED: 'заявка не прошла',
    phrases.NO_MANAGER: 'не дозвался менеджера, чат никому не передан',
    phrases.HANDED_OFF: '',
    DETAIL_SILENT: 'ждёт ответа больше %d минут' % (SILENT_AFTER.seconds // 60),
}

TOPIC_REGISTRATION = 'registration'
TOPIC_REREGISTRATION = 'reregistration'
TOPIC_OTHER = 'other'
TOPIC_LABELS = {
    TOPIC_REGISTRATION: 'Регистрация',
    TOPIC_REREGISTRATION: 'Перерегистрация',
    TOPIC_OTHER: 'Другой вопрос',
}

# Кто начал передачу (handoff.source) — подписи самой Syntony, её раздел «Уведомления».
# ai_initiated — обычная передача самим ИИ, её объясняет причина.
HANDOFF_SOURCES = {
    'client_phrase': 'водитель попросил человека',
    'verifier_double_reject': 'ответ ИИ дважды не прошёл проверку',
    'media_consecutive': 'ИИ не распознал вложения',
    'followup_chain': 'водитель не ответил на напоминания',
}


def is_support(channel_id):
    """Номер техподдержки (СЗоВ) — тот же список, что у табло и «Чатов Syntony». Пишут туда
    действующие водители: «хочу работать» и «тіркеп беріңіз» там чаще про тариф."""
    return str(channel_id or '') in szov.channel_ids()


def classify(text):
    """Ответ ИИ → (вид, что именно, ясна ли регистрация из самого ответа) или None."""
    verdict = phrases.classify(text)
    if verdict.what is None:
        return None
    return DETAIL_KIND[verdict.what], verdict.what, verdict.certain


# ── Переписка ───────────────────────────────────────────────────────────────
def _is_inbound(message):
    return message.get('direction') == 'inbound'


def _is_reply(message):
    """Ответ водителю — ИИ или сотрудника. Опросы и напоминания автоматики ответом не считаются."""
    return message.get('direction') == 'outbound' and message.get('sender_type') in ('ai', 'human')


def is_voice(message):
    return _is_inbound(message) and message.get('content_type') == 'audio' \
        and not str(message.get('text') or '').strip()


def after_done(messages):
    """Сообщения после последнего «вы успешно зарегистрированы» — новый разговор."""
    start = 0
    for index, message in enumerate(messages):
        if message.get('direction') == 'outbound' and phrases.is_done(message.get('text')):
            start = index + 1
    return messages[start:]


def unanswered(messages):
    """Сообщения водителя после последнего ответа ИИ или сотрудника."""
    start = 0
    for index, message in enumerate(messages):
        if _is_reply(message):
            start = index + 1
    return [message for message in messages[start:] if _is_inbound(message)]


def topic(messages, *, certain=False, ai_text='', summary='', support=False):
    """О чём случай: 'registration', 'reregistration' или None — не про регистрацию.

    certain — регистрация названа в самом ответе ИИ. Иначе её ищем в кратком содержании передачи,
    в словах водителя и в том, что ИИ сам вёл регистрацию, — но только после последней
    состоявшейся. support — чат на номере техподдержки: от водителя нужна прямая просьба."""
    recent = after_done(list(messages))
    words = [message.get('text') or '' for message in recent if _is_inbound(message)]
    asked = [text for text in words if phrases.wants_registration(text, support)]
    led = any(phrases.is_flow(message.get('text')) for message in recent
              if message.get('direction') == 'outbound' and message.get('sender_type') != 'human')
    if not (certain or asked or led or phrases.summary_about_registration(summary)):
        return None
    again = phrases.is_again(ai_text, summary, *asked) or phrases.is_again(*words[-6:])
    return TOPIC_REREGISTRATION if again else TOPIC_REGISTRATION


def silent_needs_reply(messages):
    """Ждёт ли водитель ответа про регистрацию: просит сам, прислал документы или отвечает на
    вопрос ИИ. «Спасибо», оценка цифрой и стикер ответа не ждут. Голосовое — ждёт: о чём оно,
    покажет расшифровка."""
    recent = after_done(list(messages))
    waiting = unanswered(recent)
    if not waiting:
        return False
    if any(phrases.wants_registration(message.get('text')) for message in waiting):
        return True
    if any(is_voice(message) for message in waiting):
        return True
    led = any(phrases.is_flow(message.get('text')) for message in recent
              if message.get('direction') == 'outbound' and message.get('sender_type') == 'ai')
    if not led:
        return False
    return any(message.get('content_type') in ('image', 'document')
               or (message.get('content_type') == 'text' and not phrases.is_ack(message.get('text')))
               for message in waiting)


VOICE_PREFIX = 'голосовое: '     # так в словах водителя подписана расшифровка
WORDS_BETWEEN = ' / '
_MEDIA_WORDS = {'audio': 'голосовое', 'image': 'фото', 'document': 'файл', 'video': 'видео',
                'location': 'геопозиция', 'sticker': 'стикер'}


def client_words(messages, limit=400):
    """Что водитель хотел — его словами: последняя просьба о регистрации и два последних сообщения.

    Вложения без подписи называются одним словом, одинаковые подряд — один раз. Расшифрованное
    голосовое (voice) подписано: это слова на слух, а не текст водителя."""
    words, asked = [], []
    for message in after_done(list(messages)):
        if not _is_inbound(message):
            continue
        text = ' '.join(str(message.get('text') or '').split())
        shown = (VOICE_PREFIX + text if message.get('voice') else text) if text \
            else _MEDIA_WORDS.get(message.get('content_type'), '')
        if not shown or (words and words[-1] == shown):
            continue
        if phrases.wants_registration(text):
            asked.append(len(words))
        words.append(shown)
    picked = sorted(set(asked[-1:]) | set(range(len(words))[-2:]))
    return short(WORDS_BETWEEN.join(words[index] for index in picked), limit)


# ── Подписи ─────────────────────────────────────────────────────────────────
def chat_url(conversation_id):
    return CHAT_URL % quote(str(conversation_id or '').strip(), safe='')


def portal_chat_url(alert):
    """Переписка водителя окном Syntony в портале или '' — чат без номера (OLX) так не открыть."""
    if not 10 <= len(re.sub(r'\D', '', str(alert.get('phone') or ''))) <= 15:
        return ''
    base = (os.getenv('TASK_WEB_APP_BASE_URL') or PORTAL_URL).strip().rstrip('/')
    return base + PORTAL_CHAT_PATH % quote(str(alert['conversation_id'] or '').strip(), safe='')


def phone_text(phone):
    """Номер цифрами → «+7 701 123 45 67», иностранный — с плюсом; другой вид — как есть."""
    digits = re.sub(r'\D', '', str(phone or ''))
    if len(digits) == 11 and digits[0] in '78':
        return '+7 %s %s %s %s' % (digits[1:4], digits[4:7], digits[7:9], digits[9:])
    return ('+' + digits) if len(digits) >= 11 else str(phone or '').strip()


def local(moment):
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(LOCAL_TZ)


def day_start(now):
    return local(now).replace(hour=0, minute=0, second=0, microsecond=0)


def asked_in(client_text, support=False):
    """Есть ли просьба о регистрации в словах водителя, записанных в самом случае (client_words):
    они остаются, когда переписку уже убрали, и в них же расшифровка голосового."""
    return any(phrases.wants_registration(part.strip().removeprefix(VOICE_PREFIX), support)
               for part in str(client_text or '').split(WORDS_BETWEEN))


def short(text, limit):
    body = ' '.join(str(text or '').split())
    return body if len(body) <= limit else body[:limit - 1].rstrip(' ,.;:/—-') + '…'


def handoff_reason(handoff):
    """Почему ИИ передал чат — словами: кто начал передачу, иначе причина из Syntony."""
    handoff = handoff if isinstance(handoff, dict) else {}
    source = HANDOFF_SOURCES.get(str(handoff.get('source') or '').strip().lower())
    return source or handoff_reason_label(handoff.get('reason'))


def handoff_summary(handoff):
    """О чём передача — краткое содержание, которое написал сам ИИ."""
    return ' '.join(str((handoff if isinstance(handoff, dict) else {}).get('summary') or '').split())


def happened(alert):
    """Подробность к виду случая: «отправил звонить по номеру», «ИИ не уверен в ответе»."""
    return DETAIL_LABELS.get(alert.get('detail'), '') or str(alert.get('reason') or '').strip()


def _links(alert):
    """Как открыть чат: через портал — всегда, в самой Syntony — при выбранном там парке."""
    anchor, portal = '<a href="%s">%s</a>', portal_chat_url(alert)
    park = html.escape(str(alert.get('park') or ''), quote=False)
    direct = anchor % (html.escape(chat_url(alert['conversation_id'])), 'В самой Syntony' if portal else 'Открыть чат в Syntony')
    if park:
        direct += ' — выберите там парк «%s»' % park
    return [anchor % (html.escape(portal), 'Открыть чат'), direct] if portal else [direct]


def _line(label, value):
    return '%s: %s' % (label, html.escape(value, quote=False))


def render(alert, number_today=1):
    """Сообщение в группу (HTML Telegram). alert — строка store.get_alert; number_today —
    который это такой случай за сегодня: по нему сразу видно, что ИИ отвечает так всем подряд."""
    head = [TOPIC_LABELS.get(alert.get('topic'), ''), alert.get('park') or '']
    who = [phone_text(alert.get('phone')), short(alert.get('contact_name'), 60)]
    detail = html.escape(happened(alert), quote=False)
    lines = [
        '<b>%s</b>%s' % (KIND_TITLES[alert['kind']], ' — ' + detail if detail else ''),
        html.escape(' · '.join(part for part in head if part), quote=False),
        '',
        _line('Водитель', ', '.join(part for part in who if part) or 'номер не виден'),
    ]
    if alert.get('client_text'):
        lines.append(_line('Писал', '«%s»' % short(alert['client_text'], 400)))
    if alert.get('ai_text') and alert['kind'] in (KIND_REFUSAL, KIND_FAILED):
        lines.append(_line('Ответ ИИ', '«%s»' % short(alert['ai_text'], 400)))
    if alert.get('summary'):
        lines.append(_line('Кратко от ИИ', short(alert['summary'], 400)))
    stamp = local(alert['event_at']).strftime('%d.%m.%Y, %H:%M')
    if number_today > 1:
        stamp += ' · %d-й такой чат за сегодня' % number_today
    return '\n'.join(lines + ['', stamp] + _links(alert))
