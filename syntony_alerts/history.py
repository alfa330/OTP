"""Прошлые дни в таблице /otkazy: случаи, которые были до включения отбивки.

Владелец 15.12.2026: «нужно сделать так, чтобы прошлый период она тоже выдала». Отбивка пишет
случаи с момента выкладки, а переписка Syntony лежит у нас за 30 дней — по ней и восстанавливаем,
теми же правилами (service.describe), день за днём от старых к новым. Один раз на стенд: потом
таблица пополняется сама.

* **В группу не шлём.** Строки заводятся сразу случаями, мимо очереди отправки.
* **Прерывать можно.** Что уже заведено, узнаётся по source_key, и перезапуск посреди работы
  ничего не задвоит. Отметки ставятся в конце; по ним бот отличает «таких чатов нет» от «данных за
  эти дни нет».
* **Молчание ИИ за прошлое не восстановить:** снимок диалога помнит, кто ведёт его сейчас, а не
  кто вёл в ту минуту. «Не ответил» считается со дня включения отбивки (MARK_LIVE), раньше — не
  ноль, а пусто.
* **Голосовые не расшифровываются:** за месяц их тысячи, а просьба водителя почти всегда видна и
  из ответа ИИ.
"""

import logging
import threading
import time
from collections import defaultdict, namedtuple
from datetime import timedelta

from syntony_chats import store as chat_store

from . import rules, service, store

logger = logging.getLogger(__name__)

MARK_SINCE = 'ai_alerts_since'
MARK_LIVE = 'ai_alerts_live'
START_AFTER_SECONDS = 60        # приложение поднимается, бот и вебхуки — раньше истории
BATCH = 100                     # диалогов за один запрос переписки
PAUSE_SECONDS = 0.2             # между пачками: один поток не должен занимать базу сплошь


# since — с какого момента таблица полная, None — прошлые дни ещё загружаются; live — с какого
# отбивка видит случаи сама, то есть и молчание ИИ.
Coverage = namedtuple('Coverage', 'since live')


def coverage(cursor):
    marks = chat_store.get_marks(cursor)
    return Coverage(marks.get(MARK_SINCE), marks.get(MARK_LIVE))


def _cases(db, start, end, snapshots):
    """Случаи за [start, end), по времени: ответы ИИ и передачи из снимков диалогов. При равном
    времени снимок первым — у него причина и краткое содержание, как и вживую."""
    with db._get_cursor() as cursor:
        answers = store.ai_answers(cursor, start, end)
    cases = [case for case in snapshots if start <= case['event_at'] < end]
    for row in answers:
        case = service.case_from_message(row, now=row['created_at'])
        if case is not None:
            cases.append(case)
    return sorted(cases, key=lambda case: (case['event_at'], case['source_key'].startswith('msg:'), case['source_key']))


def _fill_batch(db, cases, start, end):
    """Случаи нескольких диалогов → сколько заведено. Повтор в том же чате — к прежнему случаю.
    Чтение, разбор и запись — по отдельности: разбор не держит транзакцию открытой."""
    ids = sorted({case['conversation_id'] for case in cases})
    with db._get_cursor() as cursor:
        known = store.known_sources(cursor, [case['source_key'] for case in cases])
        conversations = store.get_conversations(cursor, ids)
        messages = store.load_messages_of(cursor, ids, start - rules.CONTEXT_WINDOW, end)
        alerts = store.alerts_of(cursor, ids, start - rules.REPEAT_WINDOW, end + rules.REPEAT_WINDOW)
    found = []
    for case in cases:
        if case['source_key'] in known:
            continue
        cid, at = case['conversation_id'], case['event_at']
        context = [item for item in messages[cid] if at - rules.CONTEXT_WINDOW <= item['created_at'] <= at]
        item = dict({'certain': False, 'ai_text': None, 'summary': None, 'reason': None}, **case)
        described = service.describe(item, conversations.get(cid) or {}, context[-store.CONTEXT_LIMIT:])
        if described is not None:
            found.append(dict(item, **described))
    if not found:
        return 0
    added = 0
    with db._get_cursor() as cursor:
        for case in found:
            earlier = next((alert for alert in alerts[case['conversation_id']] if alert['kind'] == case['kind']
                            and abs(alert['event_at'] - case['event_at']) < rules.REPEAT_WINDOW), None)
            if earlier is not None:
                store.note_repeat(cursor, earlier['id'], summary=case['summary'], reason=case['reason'])
                store.add_past(cursor, case, 'repeat')
                continue
            alert_id = store.add_past(cursor, case, 'alert')
            alerts[case['conversation_id']].append(
                {'id': alert_id, 'kind': case['kind'], 'event_at': case['event_at']})
            added += 1
    return added


def fill(db, *, now=None, sleep=time.sleep):
    """Заполнить таблицу прошлыми днями → сколько случаев заведено или None: уже заполнена либо
    переписки нет."""
    now = now or service._utcnow()
    with db._get_cursor() as cursor:
        if coverage(cursor).since is not None:
            return None
        since = store.oldest_message(cursor)
        if since is None:
            return None
        # Первая строка таблицы — момент, когда отбивка начала видеть случаи сама.
        live = store.first_case_at(cursor) or now
        snapshots = [case for case in (service.case_from_conversation(row, now=None)
                                       for row in store.handoff_snapshots(cursor, since)) if case is not None]
    added, day = 0, rules.day_start(since)
    while day < now:
        following = rules.day_start(day + timedelta(hours=36))
        by_chat = defaultdict(list)
        for case in _cases(db, day, following, snapshots):
            by_chat[case['conversation_id']].append(case)
        chats = sorted(by_chat)
        for index in range(0, len(chats), BATCH):
            batch = [case for cid in chats[index:index + BATCH] for case in by_chat[cid]]
            added += _fill_batch(db, batch, day, following)
            sleep(PAUSE_SECONDS)
        day = following
    with db._get_cursor() as cursor:
        store.fill_human_replies(cursor, since)
        chat_store.set_mark(cursor, MARK_LIVE, live)
        chat_store.set_mark(cursor, MARK_SINCE, since)
        counts = store.count_alerts(cursor, since, now)
    logger.info('Отказы ИИ Syntony: прошлые дни заполнены с %s — заведено случаев %s, всего в таблице: %s',
                rules.local(since).strftime('%d.%m.%Y'), added,
                ', '.join('%s %s' % (rules.KIND_LABELS[kind].lower(), counts.get(kind, 0)) for kind in rules.KINDS))
    return added


def _run(db):
    time.sleep(START_AFTER_SECONDS)
    for pause in (300, 1800, None):
        try:
            fill(db)
            return
        except Exception as exc:  # noqa: BLE001 — в следе SQL с параметрами, то есть переписка
            logger.error('Отказы ИИ Syntony: прошлые дни не заполнены (%s %s)%s', type(exc).__name__,
                         getattr(exc, 'pgcode', ''), '' if pause is None else ', повторим')
            if pause is None:
                return
            time.sleep(pause)


def start(db):
    """Своим потоком: отбивка и бот истории не ждут. Запускать в одном процессе (там, где бот)."""
    if not service.is_enabled():
        return None
    thread = threading.Thread(target=_run, args=(db,), name='syntony-ai-alerts-history', daemon=True)
    thread.start()
    return thread
