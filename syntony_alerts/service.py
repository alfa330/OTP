"""Отбивка «ИИ Syntony не зарегистрировал водителя»: от события вебхука до сообщения в группе.

    вебхук / сторож API ──▶ syntony_chats/store ──▶ capture()   та же транзакция: строка-случай
                                                      │
    kick() после фиксации ──▶ фоновый поток: decide_next() ──▶ deliver() ──▶ Telegram
                                             └ отказ — после второго мнения модели (judge.py)

Почему так:
* Случай заводится в транзакции самого сообщения — под упал сразу после, и его подберёт другой.
* Telegram и расшифровка голосового — только из фонового потока: вебхук обязан ответить за 10
  секунд, а Telegram с прода отвечает с перебоями.
* Поток есть и в подах api (туда приходит вебхук — уведомление уходит за секунды), и в worker
  (он досылает то, что не ушло, ищет молчание ИИ и отмечает ответы операторов). Строки делят
  арендой, дважды один случай не уйдёт.

Выключатель — SYNTONY_AI_ALERTS_ENABLED=false.
"""

import logging
import os
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone

from syntony_chats.rules import parse_time

from . import judge, phrases, rules, store, telegram, voice

logger = logging.getLogger(__name__)

ENV_ENABLED = 'SYNTONY_AI_ALERTS_ENABLED'

POLL_SECONDS = 15
SILENT_EVERY_SECONDS = 60
REPLIES_EVERY_SECONDS = 300
CLEANUP_EVERY_SECONDS = 24 * 3600
KEEP_DAYS = 365
KEEP_REST_DAYS = 14
# Случай старше в таблицу не берём: ночная перечитка возвращает сутки переписки, а не больше.
CAPTURE_FOR = timedelta(hours=48)
# Снимок диалога помнит ПОСЛЕДНЮЮ передачу: к ответу ИИ она относится, только если рядом по времени.
HANDOFF_NEAR = timedelta(minutes=10)
# Через сколько повторить неотправленное: 30 с, 1, 2, 5, 10 минут и дальше раз в 10.
RETRY_SECONDS = (30, 60, 120, 300, 600)
LOG_EVERY_SECONDS = 600


def is_enabled(environ=None):
    environ = os.environ if environ is None else environ
    return str(environ.get(ENV_ENABLED, 'true')).strip().lower() not in ('0', 'false', 'off', 'no')


def _utcnow():
    return datetime.now(timezone.utc)


# ── Запись случая вместе с перепиской ───────────────────────────────────────
def case_from_message(row, now):
    """Сообщение → случай или None: только ответ самого ИИ, который что-то не сделал."""
    if row.get('direction') != 'outbound' or row.get('sender_type') != 'ai' or not row.get('text') \
            or row.get('delete_scope') or not row.get('conversation_id') or not row.get('created_at') \
            or now - row['created_at'] > CAPTURE_FOR:
        return None
    found = rules.classify(row['text'])
    if found is None:
        return None
    kind, detail, certain = found
    return {'source_key': 'msg:%s' % row['id'], 'conversation_id': row['conversation_id'], 'message_id': row['id'],
            'kind': kind, 'detail': detail, 'certain': certain, 'event_at': row['created_at'], 'ai_text': row['text']}


def case_from_conversation(row, now):
    """Снимок диалога → случай «передал оператору» или None. now=None — возраст не важен (history)."""
    handoff = row.get('handoff')
    requested = parse_time(handoff.get('requestedAt')) if isinstance(handoff, dict) else None
    if requested is None or (now is not None and now - requested > CAPTURE_FOR):
        return None
    return {'source_key': 'handoff:%s:%s' % (row['id'], requested.astimezone(timezone.utc).isoformat()),
            'conversation_id': row['id'], 'kind': rules.KIND_HANDOFF, 'detail': phrases.HANDED_OFF,
            'event_at': requested, 'summary': rules.handoff_summary(handoff), 'reason': rules.handoff_reason(handoff)}


def capture(cursor, *, message=None, conversation=None, now=None):
    """Слушатель syntony_chats/store: вызывается в транзакции, которая записала сообщение или
    снимок диалога. Свой SAVEPOINT: переписка важнее отбивки, и ошибка здесь её не отменяет."""
    if not is_enabled():
        return False
    now = now or _utcnow()
    try:
        case = case_from_message(message, now) if message is not None else case_from_conversation(conversation, now)
    except Exception:  # noqa: BLE001
        logger.exception('Отказы ИИ Syntony: сообщение не разобрано')
        return False
    if case is None:
        return False
    cursor.execute('SAVEPOINT syntony_ai_alert')
    try:
        added = store.add_candidate(cursor, **case)
    except Exception as exc:  # noqa: BLE001 — текст ошибки драйвера несёт переписку
        cursor.execute('ROLLBACK TO SAVEPOINT syntony_ai_alert')
        logger.error('Отказы ИИ Syntony: случай не записан (%s %s)', type(exc).__name__, getattr(exc, 'pgcode', ''))
        return False
    cursor.execute('RELEASE SAVEPOINT syntony_ai_alert')
    return added


# ── Разбор ──────────────────────────────────────────────────────────────────
def describe(item, conversation, messages):
    """Случай словами — поля store.confirm, или None: не про регистрацию либо ответ уже пришёл."""
    if item['kind'] == rules.KIND_SILENT and not rules.silent_needs_reply(messages):
        return None
    summary, reason = item['summary'] or '', item['reason'] or ''
    if item['kind'] == rules.KIND_HANDOFF and not (summary or reason):
        # Случай заведён по ответу ИИ: причину и содержание несёт снимок диалога.
        handoff = conversation.get('handoff')
        requested = parse_time(handoff.get('requestedAt')) if isinstance(handoff, dict) else None
        if requested is not None and abs(requested - item['event_at']) <= HANDOFF_NEAR:
            summary, reason = rules.handoff_summary(handoff), rules.handoff_reason(handoff)
    topic = rules.topic(messages, certain=item['certain'], ai_text=item['ai_text'] or '', summary=summary,
                        support=rules.is_support(conversation.get('channel_id')))
    if topic is None:
        if item['detail'] != phrases.NO_MANAGER:
            return None
        # ИИ хотел позвать менеджера и не дозвался: чат не стоит ни у кого, о чём бы он ни был.
        topic = rules.TOPIC_OTHER
    return {
        'topic': topic,
        'park': conversation.get('park_name'),
        'channel_phone': conversation.get('channel_phone'),
        'phone': conversation.get('contact_phone') or conversation.get('contact_external_id'),
        'contact_name': conversation.get('contact_name'),
        'client_text': rules.client_words(messages),
        'summary': summary,
        'reason': reason,
    }


def _second_opinion(db, item, case, messages, check):
    """Отказ, пойманный правилами, — на проверку модели → judge.Verdict или None: проверять незачем
    (другой вид, повтор уже известного) либо модель не ответила."""
    if case is None or item['kind'] != rules.KIND_REFUSAL:
        return None
    with db._get_cursor() as cursor:
        if store.recent_alert(cursor, conversation_id=item['conversation_id'], kind=item['kind'],
                              event_at=item['event_at'], exclude_id=item['id']) is not None:
            return None
    return check(item['ai_text'], messages, phone=case['phone'], client_text=case['client_text'])


def decide_next(db, *, now=None, recognize=voice.transcribe, check=judge.check):
    """Разобрать один случай из очереди. False — очередь пуста."""
    with db._get_cursor() as cursor:
        item = store.claim_candidate(cursor)
        if item is None:
            return False
        now = now or _utcnow()
        conversation = store.get_conversation(cursor, item['conversation_id']) or {}
        # Молчание проверяем по «сейчас»: пока случай ждал, ИИ мог ответить.
        until = now if item['kind'] == rules.KIND_SILENT else item['event_at']
        messages = store.load_messages(cursor, item['conversation_id'], until)
    fresh = now - item['event_at'] <= rules.FRESH_FOR
    if fresh:
        messages = voice.fill(messages, recognize)          # сеть — при закрытой транзакции
    case = describe(item, conversation, messages)
    verdict = _second_opinion(db, item, case, messages, check)      # сеть — тоже без транзакции
    with db._get_cursor() as cursor:
        if verdict is not None:
            store.save_check(cursor, item['id'], verdict)
        if case is None or (verdict is not None and not verdict.refused):
            store.set_state(cursor, item['id'], 'skipped')
            return True
        store.lock_conversation(cursor, item['conversation_id'])
        earlier = store.recent_alert(cursor, conversation_id=item['conversation_id'], kind=item['kind'],
                                     event_at=item['event_at'], exclude_id=item['id'])
        if earlier is not None:
            store.note_repeat(cursor, earlier['id'], summary=case['summary'], reason=case['reason'])
            store.set_state(cursor, item['id'], 'repeat')
            return True
        store.confirm(cursor, item['id'], **case)
        if fresh:
            store.queue_deliveries(cursor, item['id'], item['kind'])
    return True


# ── Отправка ────────────────────────────────────────────────────────────────
_logged = {}


def _log_due(key):
    """Одна строка журнала на группу раз в 10 минут: отказ повторяется на каждом случае."""
    now = time.monotonic()
    if now - _logged.get(key, -LOG_EVERY_SECONDS) < LOG_EVERY_SECONDS:
        return False
    _logged[key] = now
    return True


def _send_one(db, alert_id, chat_id, attempts, *, now, post):
    """Отправить случай в группу → секунды, которые Telegram просит подождать, или None."""
    with db._get_cursor() as cursor:
        alert = store.get_alert(cursor, alert_id)
        text = rules.render(alert, store.number_today(cursor, alert)) if alert else None
    if text is None:
        return None
    result = telegram.send(chat_id, text, post=post)
    if result.migrate_to:
        # Группа стала супергруппой: переносим все подписки портала на новый id и шлём туда же.
        db.migrate_telegram_chat_id(chat_id, result.migrate_to)
        logger.warning('Отказы ИИ Syntony: группа %s стала супергруппой %s — подписка перенесена',
                       chat_id, result.migrate_to)
        chat_id = int(result.migrate_to)
        result = telegram.send(chat_id, text, post=post)
    with db._get_cursor() as cursor:
        if result.ok:
            store.mark_sent(cursor, alert_id, chat_id, result.message_id)
            return None
        if result.retry_after:
            store.mark_failed(cursor, alert_id, chat_id, result.error, int(result.retry_after) + 1)
            store.hold_chat(cursor, chat_id, int(result.retry_after) + 1)
            return int(result.retry_after) + 1
        late = now - alert['event_at'] > rules.FRESH_FOR
        retry = None if result.permanent or late else RETRY_SECONDS[min(attempts, len(RETRY_SECONDS)) - 1]
        store.mark_failed(cursor, alert_id, chat_id, result.error, retry)
        if result.permanent:
            store.note_chat_error(cursor, chat_id, result.error)
    if _log_due(chat_id):
        logger.warning('Отказы ИИ Syntony: в группу %s не ушло — %s%s', chat_id, result.error,
                       '' if retry is None else ', повторим')
    return None


def deliver(db, *, now=None, post=None):
    """Отправить всё, чему пора → сколько ушло попыток."""
    tried = 0
    while True:
        with db._get_cursor() as cursor:
            due = store.claim_deliveries(cursor)
        if not due:
            return tried
        waiting = {}
        for alert_id, chat_id, attempts in due:
            if chat_id in waiting:
                with db._get_cursor() as cursor:
                    store.mark_failed(cursor, alert_id, chat_id, 'Telegram просит подождать', waiting[chat_id])
                continue
            tried += 1
            hold = _send_one(db, alert_id, chat_id, attempts, now=now or _utcnow(), post=post)
            if hold:
                waiting[chat_id] = hold


# ── Молчание ИИ ─────────────────────────────────────────────────────────────
_silent_seen = OrderedDict()
_SILENT_SEEN_MAX = 5000


def scan_silent(db, *, now=None):
    """Чаты у ИИ, где водитель ждёт ответа про регистрацию дольше десяти минут → сколько завели.

    Разобранное помним в памяти процесса: «спасибо» без ответа иначе читалось бы каждую минуту
    три часа подряд."""
    now = now or _utcnow()
    added = 0
    with db._get_cursor() as cursor:
        if not store.snapshots_are_fresh(cursor):
            return 0
        for conversation_id, inbound_at, channel_id in store.silent_conversations(cursor, now):
            key = 'silent:%s:%d' % (conversation_id, int(inbound_at.timestamp()))
            if key in _silent_seen:
                continue
            messages = store.load_messages(cursor, conversation_id, now)
            if rules.silent_needs_reply(messages) and (
                    rules.topic(messages, support=rules.is_support(channel_id))
                    or any(rules.is_voice(item) for item in rules.unanswered(messages))):
                added += store.add_candidate(
                    cursor, source_key=key, conversation_id=conversation_id, kind=rules.KIND_SILENT,
                    detail=rules.DETAIL_SILENT, event_at=inbound_at)
            _silent_seen[key] = True
            while len(_silent_seen) > _SILENT_SEEN_MAX:
                _silent_seen.popitem(last=False)
    return added


# ── Поток ───────────────────────────────────────────────────────────────────
_wake = threading.Event()


def kick():
    """Разбудить поток: вебхук записал сообщение, случай — если он есть — уже виден."""
    _wake.set()


class _Chores:
    """Редкие дела worker'а: у каждого свой срок."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._next = {}

    def due(self, name, every):
        now = self._clock()
        if now < self._next.get(name, now):
            return False
        self._next[name] = now + every
        return True


def run_once(db, *, chores=None, post=None, recognize=voice.transcribe, check=judge.check):
    """Один проход: молчание ИИ (worker), разбор очереди, отправка."""
    if chores is not None and chores.due('silent', SILENT_EVERY_SECONDS):
        scan_silent(db)
    while decide_next(db, recognize=recognize, check=check):
        pass
    deliver(db, post=post)
    if chores is not None and chores.due('replies', REPLIES_EVERY_SECONDS):
        with db._get_cursor() as cursor:
            store.fill_human_replies(cursor, _utcnow() - store.REPLY_WITHIN)
    if chores is not None and chores.due('cleanup', CLEANUP_EVERY_SECONDS):
        with db._get_cursor() as cursor:
            store.cleanup(cursor, _utcnow(), keep_days=KEEP_DAYS, keep_rest_days=KEEP_REST_DAYS)


def _loop(db, chores):
    while True:
        _wake.wait(POLL_SECONDS)
        _wake.clear()
        try:
            run_once(db, chores=chores)
        except Exception as exc:  # noqa: BLE001 — в следе SQL с параметрами, то есть переписка
            if _log_due('loop:' + type(exc).__name__):
                logger.error('Отказы ИИ Syntony: проход упал (%s %s)', type(exc).__name__, getattr(exc, 'pgcode', ''))


_worker = None
_worker_pid = None
_worker_lock = threading.Lock()


def start_worker(db, *, watch):
    """Один поток на процесс. watch — ещё и молчание ИИ, ответы операторов и уборка: хватает
    одного процесса на стенд (там, где бот)."""
    global _worker, _worker_pid
    if not is_enabled():
        return None
    pid = os.getpid()
    with _worker_lock:
        if _worker is not None and _worker_pid == pid and _worker.is_alive():
            return _worker
        _worker = threading.Thread(target=_loop, args=(db, _Chores() if watch else None),
                                   name='syntony-ai-alerts', daemon=True)
        _worker_pid = pid
        _worker.start()
        return _worker
