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

* **Отказы проверяет модель** (verify_next) — и прошлые, и те, на которых она вживую не ответила: по
  одному, в своём потоке. Не подтвердила — случай уходит из таблицы.

Правила отбора меняются — таблица идёт за ними: recheck перепроверяет случаи, заведённые прежними
(поднять RULES), и лишние из таблицы уходят.
"""

import logging
import threading
import time
from collections import Counter, defaultdict, namedtuple
from datetime import timedelta

from syntony_chats import store as chat_store

from . import judge, rules, service, store

logger = logging.getLogger(__name__)

MARK_SINCE = 'ai_alerts_since'
MARK_LIVE = 'ai_alerts_live'
# Номер правил отбора. 1 — 15.12.2026. 2 — по описанию «просит подключить тариф к аккаунту»
# передача техподдержки считалась регистрацией. 3 — отказом считались вопрос ИИ о номере, который
# назвал сам водитель, и «в Вольт не регистрируем, зарегистрирую вас в „Жана такси“». 4 — и «позвоните
# в поддержку, там зафиксируют случай»: непрямой отказ теперь решает переписка. 5 — и «ВНЖ не
# занимаемся, оформляем только регистрацию», чужие сервисы (Kaspi, Яндекс Посылка). 6 — прописка;
# номер поднимают и вместе с вопросом модели (judge.SYSTEM): 17.12 она подтверждала отказ в
# перерегистрации, о которой водитель не спрашивал.
RULES = 6
MARK_RULES = 'ai_alerts_rules_%d' % RULES
START_AFTER_SECONDS = 60        # приложение поднимается, бот и вебхуки — раньше истории
BATCH = 100                     # диалогов за один запрос переписки
PAUSE_SECONDS = 0.2             # между пачками: один поток не должен занимать базу сплошь
# Проверка прошлых отказов моделью: по одному и с паузой — у Vertex один предел на весь портал.
VERIFY_PAUSE_SECONDS = 5
VERIFY_EVERY_SECONDS = 600
VERIFY_DAYS = 30                # дольше переписки у нас нет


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


def _described(case, conversation, messages):
    """Случай с темой и словами водителя из переписки за сутки до него или None: не про регистрацию."""
    item, at = dict({'certain': False, 'ai_text': None, 'summary': None, 'reason': None}, **case), case['event_at']
    context = [message for message in messages if at - rules.CONTEXT_WINDOW <= message['created_at'] <= at]
    found = service.describe(item, conversation or {}, context[-store.CONTEXT_LIMIT:])
    return None if found is None else dict(item, **found)


def _fill_batch(db, cases, start, end):
    """Случаи нескольких диалогов → сколько заведено. Повтор в том же чате — к прежнему случаю.
    Чтение, разбор и запись — по отдельности: разбор не держит транзакцию открытой."""
    ids = sorted({case['conversation_id'] for case in cases})
    with db._get_cursor() as cursor:
        known = store.known_sources(cursor, [case['source_key'] for case in cases])
        conversations = store.get_conversations(cursor, ids)
        messages = store.load_messages_of(cursor, ids, start - rules.CONTEXT_WINDOW, end)
        alerts = store.alerts_of(cursor, ids, start - rules.REPEAT_WINDOW, end + rules.REPEAT_WINDOW)
    found = [_described(case, conversations.get(case['conversation_id']), messages[case['conversation_id']])
             for case in cases if case['source_key'] not in known]
    found = [case for case in found if case is not None]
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
        chat_store.set_mark(cursor, MARK_RULES, now)
        chat_store.set_mark(cursor, MARK_SINCE, since)
        counts = store.count_alerts(cursor, since, now)
    logger.info('Отказы ИИ Syntony: прошлые дни заполнены с %s — заведено случаев %s, всего в таблице: %s',
                rules.local(since).strftime('%d.%m.%Y'), added,
                ', '.join('%s %s' % (rules.KIND_LABELS[kind].lower(), counts.get(kind, 0)) for kind in rules.KINDS))
    return added


def _next_case(removed, conversation, messages):
    """Случай, который числился повтором снятого: первый того же вида в том же чате за 12 часов
    после него, → случай или None. Иначе вместе с вопросом о тарифе из таблицы ушёл бы и водитель,
    который через час попросил его зарегистрировать."""
    since = removed['event_at']
    for message in messages:
        if not since < message['created_at'] < since + rules.REPEAT_WINDOW:
            continue
        case = service.case_from_message(dict(message, conversation_id=removed['conversation_id']),
                                         now=message['created_at'])
        if case is not None and case['kind'] == removed['kind']:
            found = _described(case, conversation, messages)
            if found is not None:
                return found
    return None


def recheck(db, *, now=None, sleep=time.sleep):
    """Случаи, заведённые прежними правилами, — по нынешним → сколько снято или None: уже
    перепроверены. Снятое остаётся строкой «не случай» и уходит с уборкой. Отказы после этого заново
    читает модель (verify_next)."""
    now = now or service._utcnow()
    with db._get_cursor() as cursor:
        if MARK_RULES in chat_store.get_marks(cursor):
            return None
        since, items = store.oldest_message(cursor) or now, store.alerts_to_recheck(cursor)
    seen, removed, instead = Counter(), Counter(), 0
    for index in range(0, len(items), BATCH):
        batch = items[index:index + BATCH]
        ids = sorted({item['conversation_id'] for item in batch})
        with db._get_cursor() as cursor:
            conversations = store.get_conversations(cursor, ids)
            messages = store.load_messages_of(cursor, ids, batch[0]['event_at'] - rules.CONTEXT_WINDOW,
                                              batch[-1]['event_at'] + rules.REPEAT_WINDOW)
        gone, renamed, added = [], [], []
        for item in batch:
            cid, said = item['conversation_id'], item['client_text'] or ''
            conversation = conversations.get(cid)
            support = rules.is_support((conversation or {}).get('channel_id'))
            seen[item['kind']] += 1
            # Ответ ИИ записан в самом случае; у передачи из снимка диалога его нет.
            answer = rules.classify(item['ai_text']) if item['ai_text'] else (item['kind'], item['detail'], False)
            same = answer is not None and answer[0] == item['kind']
            found = _described(dict(item, certain=answer[2]), conversation, messages[cid]) if same else None
            # Начало разговора убрали вместе со старой перепиской, или просьба была голосом: того,
            # что решило дело, в переписке нет — остаются слова, записанные в самом случае.
            partial = (conversation is None or item['event_at'] - rules.CONTEXT_WINDOW < since
                       or rules.VOICE_PREFIX in said)
            if same and partial and (found or not support or rules.asked_in(said, support)):
                continue
            if found is None:
                removed[item['kind']] += 1
                gone.append(item['id'])
                added.append(_next_case(item, conversation, messages[cid]))
            elif found['topic'] != item['topic']:
                renamed.append((item['id'], found['topic']))
        with db._get_cursor() as cursor:
            for alert_id in gone:
                store.set_state(cursor, alert_id, 'skipped')
            for alert_id, topic in renamed:
                store.set_topic(cursor, alert_id, topic)
            for case in filter(None, added):
                store.confirm(cursor, store.add_past(cursor, case, 'alert'), **case)
                instead += 1
        sleep(PAUSE_SECONDS)
    with db._get_cursor() as cursor:
        store.fill_human_replies(cursor, since)
        store.forget_checks(cursor, now - timedelta(days=VERIFY_DAYS))
        chat_store.set_mark(cursor, MARK_RULES, now)
    logger.info('Отказы ИИ Syntony: случаи перепроверены по новым правилам — осталось: %s; вместо снятых взято '
                'следующих в чате %s', ', '.join('%s %s из %s' % (
                    rules.KIND_LABELS[kind].lower(), seen[kind] - removed[kind], seen[kind])
                    for kind in rules.KINDS if kind != rules.KIND_SILENT), instead)
    return sum(removed.values())


def verify_next(db, *, now=None, check=None):
    """Второе мнение об одном отказе из таблицы → judge.Verdict, None — модель не ответила, False —
    проверять нечего."""
    if check is None:
        if not judge.is_enabled() or not judge.is_configured():
            return False
        check = judge.check
    with db._get_cursor() as cursor:
        item = store.next_unchecked(cursor, (now or service._utcnow()) - timedelta(days=VERIFY_DAYS))
        if item is None:
            return False
        cid, at = item['conversation_id'], item['event_at']
        conversation = store.get_conversation(cursor, cid)
        messages = store.load_messages_of(cursor, [cid], at - rules.CONTEXT_WINDOW, at + rules.REPEAT_WINDOW)[cid]
    before = [message for message in messages if message['created_at'] <= at][-store.CONTEXT_LIMIT:]
    verdict = check(item['ai_text'], before, phone=item['phone'], client_text=item['client_text'] or '')
    with db._get_cursor() as cursor:
        store.save_check(cursor, item['id'], verdict)
        if verdict is not None and not verdict.refused:
            store.set_state(cursor, item['id'], 'skipped')
            following = _next_case(item, conversation, messages)
            if following is not None:
                store.confirm(cursor, store.add_past(cursor, following, 'alert'), **following)
    return verdict


def _verify_forever(db):
    seen = Counter()
    while True:
        try:
            verdict = verify_next(db)
        except Exception as exc:  # noqa: BLE001 — в следе SQL с параметрами, то есть переписка
            logger.error('Отказы ИИ Syntony: проверка отказа упала (%s %s)', type(exc).__name__,
                         getattr(exc, 'pgcode', ''))
            verdict = False
        if verdict is False:
            if seen:
                logger.info('Отказы ИИ Syntony: модель перепроверила отказы в таблице — подтвердила %s, сняла %s, '
                            'не ответила %s', seen[True], seen[False], seen[None])
                seen.clear()
        else:
            seen[verdict.refused if verdict is not None else None] += 1
        time.sleep(VERIFY_EVERY_SECONDS if verdict is False else VERIFY_PAUSE_SECONDS)


def _work(db):
    _run(db)
    _verify_forever(db)


def _run(db):
    time.sleep(START_AFTER_SECONDS)
    for pause in (300, 1800, None):
        try:
            fill(db)
            recheck(db)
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
    thread = threading.Thread(target=_work, args=(db,), name='syntony-ai-alerts-history', daemon=True)
    thread.start()
    return thread
