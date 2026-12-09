"""«Передан» в «Чатах водителей» — внутренним комментарием в сам чат Syntony (с 09.12.2026).

ЗАЧЕМ. С 25.11.2026 раздел читает переписку СЗоВ из Syntony, а «Передан» оставался только отметкой
в журнале и ленте раздела: записать в чат Syntony было нечем. Чат-менеджер, которому оператор
передаёт чат, работает в Syntony и отметку не видел (владелец 08.12.2026: «в самом синтони не
видно, хоть в разделе пишут»). 09.12.2026 Syntony добавила метод и включила право notes:write на
ключе окна; владелец: «в разделе чаты водителей нужно будет исправить вписание внутренних
комментариев, чтобы в синтони тоже вписывались комментарии».

МЕТОД (письмо Syntony 09.12.2026):

    POST https://app.syntony.kz/v1/notes
    Authorization: Bearer <ключ окна sk_live_…>
    {"conversationId": "…", "partnerUserId": "9126", "text": "…", "idempotencyKey": "…"}

* адрес — phone (номер водителя) ИЛИ conversationId, не оба;
* partnerUserId — id учётки iCORE, как в POST /v1/iframe; учётка должна быть связана с сотрудником
  Syntony — комментарий встаёт в ленту от его имени, водителю не уходит;
* text — до 2000 символов; idempotencyKey — до 128, обязателен: повтор с тем же ключом вернёт тот
  же комментарий (isDuplicate: true), второго не будет;
* 200 — noteId, conversationId, channelId, phoneNumber, createdAt, isDuplicate;
* 409 operator_not_linked, 404 conversation_not_found, 400 invalid_request — повторять незачем;
  503 operator_lookup_unavailable — повторить через минуту с тем же ключом.

АДРЕС — conversationId, а не номер. Чат раздела — таксопарк (номер СЗоВ), а по номеру водителя
Syntony выбрала бы «открытую переписку, иначе последнюю» среди всех его чатов: водитель, писавший
в два парка, получил бы комментарий не в тот, который передавал оператор. Диалог берём из своей
базы, на номере этого парка — открытый, иначе последний (syntony.contact_conversation).

КАК ЗДЕСЬ. Отметка журнала (dch_events) пишется первой, как раньше, рядом — строка очереди
dch_syntony_notes со случайным ключом повтора; затем, уже без соединения с базой, — попытка
отправить: оператор сразу видит итог. Не вышло по связи (сеть, 429, 503, 5xx, ключ) — строку
доставит поток раз в 30 секунд тем же ключом; отказ по существу (не связан, нет переписки, плохой
запрос) — итог в строке и на экране, отметка остаётся в журнале и ленте раздела. Не доставленное за
сутки больше не пробуем. Ключ — ключ окна (syntony_window/client.py); в журнал сервера не пишутся
ни ключ, ни тело, ни текст — только коды.

ВЫКЛЮЧАТЕЛЬ — DRIVER_CHATS_SYNTONY_NOTES=false: «Передан» снова только отметка в журнале и ленте.
"""

import logging
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

import requests

from syntony_window import client as window_client

logger = logging.getLogger(__name__)

ENV_ENABLED = 'DRIVER_CHATS_SYNTONY_NOTES'

NOTES_PATH = '/v1/notes'
TEXT_MAX_LENGTH = 2000
KEY_PREFIX = 'icore-dch-'

STATE_PENDING = 'pending'
STATE_DELIVERED = 'delivered'
STATE_FAILED = 'failed'

CODE_NOT_LINKED = 'operator_not_linked'
CODE_NOT_FOUND = 'conversation_not_found'
CODE_INVALID = 'invalid_request'
CODE_EXPIRED = 'expired'

INTERVAL_SECONDS = 30
FIRST_RUN_DELAY_SECONDS = 25
RETRY_SECONDS = 60
# 401/403 — ключ без права или сменён: чинится у Syntony или в окружении, не за минуту.
KEY_RETRY_SECONDS = 15 * 60
GIVE_UP_AFTER = timedelta(hours=24)
CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 10
MAX_REPLY_BYTES = 64 * 1024
BATCH = 20

# Что сказать оператору, если комментарий не встал в чат. Отметка в журнале при этом есть всегда.
PENDING_MESSAGE = ('Отметка сохранена. Syntony сейчас не отвечает — комментарий отправим в чат, '
                   'как она ответит')
_FAILED_MESSAGES = {
    CODE_NOT_LINKED: ('Отметка сохранена в журнале, но в Syntony не ушла: ваша учётка не связана '
                      'с сотрудником Syntony'),
    CODE_NOT_FOUND: ('Отметка сохранена в журнале, но в Syntony не ушла: у вашей учётки в Syntony '
                     'нет этой переписки'),
}
FAILED_MESSAGE = 'Отметка сохранена в журнале, но Syntony не приняла комментарий'


def is_enabled(environ=None):
    environ = os.environ if environ is None else environ
    return str(environ.get(ENV_ENABLED, 'true')).strip().lower() not in ('0', 'false', 'off', 'no')


def load_config(environ=None):
    """Ключ окна Syntony, если отправка комментариев включена; иначе None."""
    if not is_enabled(environ):
        return None
    return window_client.load_config(environ)


def notes_url(config):
    """Адрес метода — на том же хосте Syntony, что окно (POST /v1/iframe)."""
    parts = urlsplit(config.url)
    return urlunsplit((parts.scheme, parts.netloc, NOTES_PATH, '', ''))


def new_key():
    return KEY_PREFIX + uuid.uuid4().hex


def body(*, user_id, text, idempotency_key, conversation_id=None, phone=None):
    """Тело POST /v1/notes. Адрес — диалог, а без него — номер: Syntony принимает одно из двух."""
    payload = {
        'partnerUserId': str(int(user_id)),
        'text': str(text or '')[:TEXT_MAX_LENGTH],
        'idempotencyKey': str(idempotency_key),
    }
    if conversation_id:
        payload['conversationId'] = str(conversation_id)
    else:
        payload['phone'] = str(phone or '')
    return payload


# ── Разговор с Syntony ──────────────────────────────────────────────────────

class Outcome:
    """Итог одной отправки: note_id — комментарий в чате; final — код отказа, после которого не
    повторяем; иначе — повторить через retry_after секунд тем же ключом. code — для строки очереди."""

    def __init__(self, *, note_id=None, final=None, retry_after=None, code=''):
        self.note_id = note_id
        self.final = final
        self.retry_after = retry_after
        self.code = code

    @property
    def delivered(self):
        return bool(self.note_id)


def _error_code(reply):
    if not isinstance(reply, dict):
        return ''
    error = reply.get('error')
    code = error.get('code') if isinstance(error, dict) else error
    return str(code or '').strip()[:64]


def _retry_after(response):
    try:
        delay = int(float(response.headers.get('Retry-After') or RETRY_SECONDS))
    except (TypeError, ValueError, AttributeError):
        delay = RETRY_SECONDS
    return max(1, min(delay, 3600))


def push(config, payload, *, post=None):
    """POST /v1/notes. Не бросает исключений сети. → Outcome."""
    post = post or requests.post
    try:
        response = post(notes_url(config), json=payload,
                        headers={'Authorization': 'Bearer ' + config.key,
                                 'Content-Type': 'application/json'},
                        timeout=(CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS),
                        # Ключ не должен уйти по редиректу на другой адрес.
                        allow_redirects=False)
    except requests.RequestException as exc:
        logger.warning('Комментарий в Syntony: нет ответа (%s)', type(exc).__name__)
        return Outcome(retry_after=RETRY_SECONDS, code='network')
    status = int(getattr(response, 'status_code', 0) or 0)
    content = getattr(response, 'content', b'') or b''
    try:
        reply = response.json() if len(content) <= MAX_REPLY_BYTES else None
    except ValueError:
        reply = None
    if status == 200 and isinstance(reply, dict):
        note_id = str(reply.get('noteId') or '').strip()[:128]
        if note_id:
            return Outcome(note_id=note_id, code='duplicate' if reply.get('isDuplicate') else 'created')
    code = _error_code(reply)
    logger.warning('Комментарий в Syntony: HTTP %s %s', status, code or '-')
    if status == 200:
        return Outcome(retry_after=RETRY_SECONDS, code='bad_reply')
    if status == 429:
        return Outcome(retry_after=_retry_after(response), code='rate_limited')
    if status in (401, 403):
        return Outcome(retry_after=KEY_RETRY_SECONDS, code=code or 'http_%s' % status)
    if 400 <= status < 500:
        return Outcome(final=code or 'http_%s' % status, code=code or 'http_%s' % status)
    return Outcome(retry_after=RETRY_SECONDS, code=code or 'http_%s' % (status or 'none'))


# ── Очередь ─────────────────────────────────────────────────────────────────

_COLUMNS = 'event_id, idempotency_key, state, result, note_id, attempts'


def _row(row):
    if not row:
        return None
    return dict(zip(('event_id', 'idempotency_key', 'state', 'result', 'note_id', 'attempts'), row))


def create(cursor, event_id, now):
    """Строка очереди для отметки журнала. Первую попытку делает ручка сразу, поэтому поток
    возьмёт строку не раньше чем через минуту — две отправки разом не уйдут (а ушли бы — ключ
    повтора у них один, комментарий тоже)."""
    cursor.execute(
        'INSERT INTO dch_syntony_notes (event_id, idempotency_key, next_attempt_at) '
        'VALUES (%s, %s, %s) RETURNING ' + _COLUMNS,
        (int(event_id), new_key(), now + timedelta(seconds=RETRY_SECONDS)))
    return _row(cursor.fetchone())


def settle(cursor, event_id, outcome, now):
    """Записать итог попытки. Принятый комментарий другая попытка уже не испортит."""
    if outcome.delivered:
        cursor.execute(
            "UPDATE dch_syntony_notes SET state = 'delivered', result = %s, note_id = %s, "
            'attempts = attempts + 1, settled_at = %s, next_attempt_at = NULL WHERE event_id = %s',
            (outcome.code, outcome.note_id, now, int(event_id)))
    elif outcome.final:
        cursor.execute(
            "UPDATE dch_syntony_notes SET state = 'failed', result = %s, attempts = attempts + 1, "
            "settled_at = %s, next_attempt_at = NULL WHERE event_id = %s AND state <> 'delivered'",
            (outcome.final, now, int(event_id)))
    else:
        cursor.execute(
            'UPDATE dch_syntony_notes SET result = %s, attempts = attempts + 1, next_attempt_at = %s '
            "WHERE event_id = %s AND state = 'pending'",
            (outcome.code or 'retry', now + timedelta(seconds=outcome.retry_after or RETRY_SECONDS),
             int(event_id)))


def expire(cursor, now):
    """Не доставленное за сутки больше не пробуем: комментарий о передаче чата к тому времени
    только запутал бы ленту."""
    cursor.execute(
        "UPDATE dch_syntony_notes SET state = 'failed', result = %s, settled_at = %s "
        "WHERE state = 'pending' AND created_at < %s",
        (CODE_EXPIRED, now, now - GIVE_UP_AFTER))


# Строку берёт один процесс. Поток доставки живёт в каждом процессе с фоновыми задачами (api и
# worker, ROLE_RUNS_BACKGROUND), и без аренды оба отправили бы одно и то же: Syntony вернула бы тот
# же комментарий дублем, но запрос был бы лишним. Аренда — сдвиг next_attempt_at на минуту вперёд
# той же записью, что и выбор (SKIP LOCKED: занятые другим процессом строки пропускаются); итог
# попытки next_attempt_at перепишет. Текст, автор и адрес — из строки журнала: в очереди их нет.
_CLAIM_SQL = """
    WITH picked AS (
        SELECT event_id FROM dch_syntony_notes
         WHERE state = 'pending'
           AND (next_attempt_at IS NULL OR next_attempt_at <= %(now)s)
         ORDER BY next_attempt_at NULLS FIRST, event_id
         LIMIT %(limit)s
         FOR UPDATE SKIP LOCKED
    )
    UPDATE dch_syntony_notes n SET next_attempt_at = %(lease)s
      FROM picked, dch_events e
     WHERE n.event_id = picked.event_id AND e.id = n.event_id
    RETURNING n.event_id, n.idempotency_key, e.user_id, e.comment_text,
              e.syntony_conversation_id, e.phone
"""


def claim(cursor, now, limit=BATCH):
    """Взять в работу строки, которым пора, — на минуту: другой процесс их в это время не тронет."""
    cursor.execute(_CLAIM_SQL, {'now': now, 'limit': int(limit),
                                'lease': now + timedelta(seconds=RETRY_SECONDS)})
    rows = sorted(cursor.fetchall(), key=lambda row: row[0])
    return [{'event_id': row[0], 'idempotency_key': row[1], 'user_id': row[2], 'text': row[3],
             'conversation_id': row[4], 'phone': row[5]} for row in rows]


def send(db, item, config, *, now=None, post=None):
    """Отправить строку очереди и записать итог. Запрос к Syntony — при закрытом соединении с
    базой. item — словарь как у claim(); now — по умолчанию момент ответа Syntony. → Outcome."""
    outcome = push(config, body(user_id=item['user_id'], text=item['text'],
                                idempotency_key=item['idempotency_key'],
                                conversation_id=item.get('conversation_id'), phone=item.get('phone')),
                   post=post)
    with db._get_cursor() as cursor:
        settle(cursor, item['event_id'], outcome, now or datetime.now(timezone.utc))
    return outcome


def deliver(db, *, config=None, now=None, post=None):
    """Шаг потока: всё, что пора отправить. Возвращает число принятых Syntony комментариев."""
    config = config or load_config()
    if config is None:
        return 0
    moment = now or datetime.now(timezone.utc)
    with db._get_cursor() as cursor:
        expire(cursor, moment)
        items = claim(cursor, moment)
    delivered = 0
    for item in items:
        outcome = send(db, item, config, now=now, post=post)
        if outcome.delivered:
            delivered += 1
        elif not outcome.final:
            # Сеть, 429, 503, ключ — остальным в этот прогон ответили бы то же самое.
            break
    return delivered


# ── Для экрана ──────────────────────────────────────────────────────────────

def message_for(state, result):
    """Что сказать оператору об отправке; '' — комментарий в чате."""
    if state == STATE_DELIVERED:
        return ''
    if state == STATE_PENDING:
        return PENDING_MESSAGE
    return _FAILED_MESSAGES.get(result) or FAILED_MESSAGE


def view(outcome):
    """Итог отправки для ответа ручки «Передан»: state, result, message."""
    if outcome.delivered:
        state, result = STATE_DELIVERED, outcome.code
    elif outcome.final:
        state, result = STATE_FAILED, outcome.final
    else:
        state, result = STATE_PENDING, outcome.code
    return {'state': state, 'result': result, 'message': message_for(state, result)}


# ── Поток доставки ──────────────────────────────────────────────────────────

_worker = None
_worker_pid = None
_worker_lock = threading.Lock()


def _loop(db, interval, first_delay):
    time.sleep(first_delay)
    while True:
        try:
            deliver(db)
        except Exception:  # noqa: BLE001
            logger.exception('Комментарии в Syntony: прогон доставки упал')
        time.sleep(interval)


def start_worker(db, *, interval=INTERVAL_SECONDS, first_delay=FIRST_RUN_DELAY_SECONDS):
    """Один поток на процесс; без ключа окна или с выключателем — не запускается."""
    global _worker, _worker_pid
    if load_config() is None:
        return None
    pid = os.getpid()
    with _worker_lock:
        if _worker is not None and _worker_pid == pid and _worker.is_alive():
            return _worker
        _worker = threading.Thread(target=_loop, args=(db, interval, first_delay),
                                   name='driver-chats-syntony-notes', daemon=True)
        _worker_pid = pid
        _worker.start()
        return _worker
