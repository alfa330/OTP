# -*- coding: utf-8 -*-
"""Отбивка о днях рождения (IC-2): настройки «Уведомлений в Telegram» «Учета сотрудников» и рассылка по расписанию.

db — объект с _get_cursor() (контекстный менеджер с коммитом на выходе), как Database портала. Правило «кто какие
группы видит» приходит функцией scope_of(user_id, role) -> (видит всех, id отдела) из bot_schedule2, вопрос Telegram
«состоит ли человек в группе» — функцией chat_member(chat_id, telegram_id) -> ответ getChatMember. Сеть никогда не
вызывается с открытым курсором: пул соединений общий с остальным порталом."""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import queries, rules

log = logging.getLogger(__name__)


class BirthdayNotifyError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def settings(db, user_id, role, scope_of):
    """Экран «Уведомлений»: группы, которые человек может выбрать, какие выбраны, присылать ли ему лично, выбранные
    группы Telegram, привязан ли Telegram и не отказал ли он в последний раз. Выбранные архивные и чужие группы в
    «выбраны» не попадают — их не видно."""
    sees_all, department_id = scope_of(user_id, role)
    with db._get_cursor() as cursor:
        groups = queries.groups_in_scope(cursor, department_id=department_id, all_departments=sees_all)
        visible_ids = {group['id'] for group in groups}
        chosen = [group_id for group_id in queries.chosen_group_ids(cursor, user_id) if group_id in visible_ids]
        personal = queries.personal_enabled(cursor, user_id)
        chats = queries.chosen_chats(cursor, user_id)
        linked, telegram_error = queries.telegram_state(cursor, user_id)
    return {
        'groups': groups,
        'chosen': chosen,
        'personal': personal,
        'chosen_chats': chats,
        'telegram_linked': linked,
        'telegram_error': telegram_error,
    }


def set_group(db, user_id, role, scope_of, payload):
    """Включить или выключить отбивку по одной группе — так присылал первый экран с тумблерами (и пришлёт его копия,
    оставшаяся в браузере после выкладки). → settings. Группа — активная и в периметре человека."""
    payload = payload if isinstance(payload, dict) else {}
    group_id = _int(payload.get('group_id'))
    enabled = payload.get('enabled')
    if not group_id or not isinstance(enabled, bool):
        raise BirthdayNotifyError('BIRTHDAY_NOTIFY_BAD_REQUEST', 'Нужны группа и «включить» или «выключить»')
    sees_all, department_id = scope_of(user_id, role)
    with db._get_cursor() as cursor:
        if enabled:
            allowed = {group['id'] for group in queries.groups_in_scope(
                cursor, department_id=department_id, all_departments=sees_all)}
            if group_id not in allowed:
                raise BirthdayNotifyError('BIRTHDAY_NOTIFY_GROUP_FORBIDDEN',
                                          'Эта группа вам недоступна', status=403)
        # Выключить можно всегда — даже группу, которая с тех пор ушла в архив или из периметра.
        queries.set_group(cursor, user_id, group_id, enabled)
    return settings(db, user_id, role, scope_of)


def update(db, user_id, role, scope_of, payload, chat_member=None):
    """Сохранить настройки «Уведомлений» → settings. Поля — что поменялось, остальное как было:

        group_ids  все выбранные группы портала (селектор присылает выбор целиком)
        personal   присылать ли лично
        chat_ids   все выбранные группы Telegram

    {"group_id", "enabled"} — тумблер одной группы, как раньше. Новую группу портала проверяет периметр, новую группу
    Telegram — Telegram: в ней должны быть бот и сам человек. Снять можно что угодно."""
    payload = payload if isinstance(payload, dict) else {}
    if 'group_id' in payload or 'enabled' in payload:
        return set_group(db, user_id, role, scope_of, payload)
    if not any(field in payload for field in ('group_ids', 'personal', 'chat_ids')):
        raise BirthdayNotifyError('BIRTHDAY_NOTIFY_BAD_REQUEST', 'Нечего сохранять')
    group_ids = _ids(payload['group_ids'], 'группы') if 'group_ids' in payload else None
    chat_ids = _ids(payload['chat_ids'], 'группы Telegram', negative=True) if 'chat_ids' in payload else None
    personal = payload.get('personal')
    if 'personal' in payload and not isinstance(personal, bool):
        raise BirthdayNotifyError('BIRTHDAY_NOTIFY_BAD_REQUEST', 'Нужно «присылать» или «не присылать»')

    chats = None
    if chat_ids is not None:
        with db._get_cursor() as cursor:
            current = {chat['chat_id']: chat['title'] for chat in queries.chosen_chats(cursor, user_id)}
            registry = {chat['chat_id']: chat['title'] for chat in queries.bot_group_chats(cursor)}
            telegram_id = queries.telegram_id(cursor, user_id)
        _check_new_chats([chat_id for chat_id in chat_ids if chat_id not in current], registry, telegram_id,
                         chat_member)
        chats = [{'chat_id': chat_id, 'title': registry.get(chat_id) or current.get(chat_id)} for chat_id in chat_ids]

    sees_all, department_id = scope_of(user_id, role)
    with db._get_cursor() as cursor:
        if group_ids is not None:
            visible = {group['id'] for group in queries.groups_in_scope(
                cursor, department_id=department_id, all_departments=sees_all)}
            hidden_chosen = set(queries.chosen_group_ids(cursor, user_id)) - visible
            if any(group_id not in visible and group_id not in hidden_chosen for group_id in group_ids):
                raise BirthdayNotifyError('BIRTHDAY_NOTIFY_GROUP_FORBIDDEN', 'Эта группа вам недоступна', status=403)
            queries.set_groups(cursor, user_id, group_ids, visible)
        if personal is not None:
            queries.set_personal(cursor, user_id, personal)
        if chats is not None:
            queries.set_chats(cursor, user_id, chats)
    return settings(db, user_id, role, scope_of)


def _check_new_chats(added, registry, telegram_id, chat_member):
    """Новую группу Telegram можно выбрать, только если в ней есть бот портала и сам человек — иначе отбивка ушла бы
    в чужой чат. Человека Telegram узнаёт по привязанному аккаунту."""
    if not added:
        return
    if any(chat_id not in registry for chat_id in added):
        raise BirthdayNotifyError('BIRTHDAY_NOTIFY_CHAT_FORBIDDEN', 'Бота портала нет в этой группе Telegram',
                                  status=403)
    if telegram_id is None:
        raise BirthdayNotifyError('BIRTHDAY_NOTIFY_TELEGRAM_NOT_LINKED',
                                  'Сначала привяжите Telegram — по нему бот проверяет, что вы состоите в группе',
                                  status=409)
    states = member_states(chat_member, added, telegram_id)
    if any(states.get(chat_id) is False for chat_id in added):
        raise BirthdayNotifyError('BIRTHDAY_NOTIFY_CHAT_FORBIDDEN',
                                  'Вас нет в этой группе Telegram — выбрать можно группу, где вы состоите',
                                  status=403)
    if any(states.get(chat_id) is not True for chat_id in added):
        raise BirthdayNotifyError('BIRTHDAY_NOTIFY_TELEGRAM_UNAVAILABLE',
                                  'Telegram не ответил — группа не выбрана, попробуйте ещё раз', status=503)


def available_chats(db, user_id, chat_member):
    """Группы Telegram на выбор: где есть бот портала и сам человек. Без привязанного Telegram спросить не о ком —
    список пуст. incomplete — про часть групп Telegram не ответил: список неполный, откроете ещё раз — дополнится."""
    with db._get_cursor() as cursor:
        telegram_id = queries.telegram_id(cursor, user_id)
        registry = queries.bot_group_chats(cursor)
    if telegram_id is None:
        return {'chats': [], 'telegram_linked': False, 'incomplete': False}
    states = member_states(chat_member, [chat['chat_id'] for chat in registry], telegram_id)
    return {
        'chats': [chat for chat in registry if states.get(chat['chat_id']) is True],
        'telegram_linked': True,
        'incomplete': any(states.get(chat['chat_id']) is None for chat in registry),
    }


# Ответ «состоит / не состоит» помним две минуты: панель открывают и закрывают, а выбор группы сразу после списка
# спрашивал бы Telegram второй раз. «Не узнали» не помним — спросим снова.
MEMBER_CACHE_SECONDS = 120
MEMBER_CHECK_THREADS = 4
_member_cache = {}
_member_cache_lock = threading.Lock()


def member_states(chat_member, chat_ids, telegram_id, now=time.monotonic):
    """{chat_id: True | False | None} — состоит ли человек в каждой группе. Вопросы к Telegram — параллельно, не
    больше MEMBER_CHECK_THREADS разом: групп у бота десятки, а по одному список открывался бы секундами."""
    result = {}
    asked = []
    moment = now()
    with _member_cache_lock:
        for chat_id in chat_ids:
            cached = _member_cache.get((telegram_id, chat_id))
            if cached and cached[0] > moment:
                result[chat_id] = cached[1]
            else:
                asked.append(chat_id)
    if not asked:
        return result
    if chat_member is None:
        result.update((chat_id, None) for chat_id in asked)
        return result

    def ask(chat_id):
        try:
            return chat_id, rules.member_state(chat_member(chat_id, telegram_id))
        except Exception:  # noqa: BLE001 — сеть: не узнали
            log.warning('Дни рождения: Telegram не ответил, состоит ли человек в группе %s', chat_id, exc_info=True)
            return chat_id, None

    with ThreadPoolExecutor(max_workers=min(MEMBER_CHECK_THREADS, len(asked)),
                            thread_name_prefix='birthday-member') as pool:
        answers = list(pool.map(ask, asked))
    expires = now() + MEMBER_CACHE_SECONDS
    with _member_cache_lock:
        for chat_id, state in answers:
            result[chat_id] = state
            if state is not None:
                _member_cache[(telegram_id, chat_id)] = (expires, state)
        if len(_member_cache) > 5000:
            _member_cache.clear()
    return result


_cleanup_lock = threading.Lock()
_cleaned_on = {'day': None}


def send_due(db, today, scope_of, send):
    """Один заход расписания: написать о сегодняшних днях рождения тем, кому ещё не писали, — людям лично и в
    выбранные группы Telegram.

    send(chat_id, html) -> ответ Telegram (status_code, json()). Письмо — одно на человека и одно на группу Telegram.
    Отказ навсегда (400/403) пишется в журнал и больше сегодня не повторяется; сбой сети, 429 и ошибки Telegram
    останавливают заход — остальное уйдёт следующим, через 10 минут. Группа стала супергруппой — выбор переезжает на
    её новый id, письмо уйдёт туда следующим заходом. Возвращает счётчики {sent, dropped, retry}."""
    stats = {'sent': 0, 'dropped': 0, 'retry': 0}
    with db._get_cursor() as cursor:
        _cleanup_once_a_day(cursor, today)
        if not queries.has_subscriptions(cursor):
            return stats
        dates = rules.birthday_dates(today)
        rows = queries.pending(cursor, today, dates)
        chat_rows = queries.pending_chats(cursor, today, dates)
    if not rows and not chat_rows:
        return stats
    scope = _remembered(scope_of)
    for letter in rules.letters(rules.visible(rows, scope)):
        state, error = _deliver(send, letter, 'человеку %s' % letter['user_id'])
        if state == rules.RETRY:
            stats['retry'] += 1
            return stats
        with db._get_cursor() as cursor:
            queries.mark(cursor, letter['user_id'], letter['employee_ids'], today, letter['chat_id'], state, error)
        stats[state] += 1
    for letter in rules.chat_letters(rules.visible(chat_rows, scope)):
        state, error = _deliver(send, letter, 'в группу %s' % letter['chat_id'])
        if state == rules.RETRY:
            stats['retry'] += 1
            return stats
        if state == rules.MIGRATED:
            log.warning('Дни рождения: группа %s стала супергруппой %s — выбор переехал', letter['chat_id'], error)
            with db._get_cursor() as cursor:
                queries.move_chat(cursor, letter['chat_id'], error)
            stats['retry'] += 1
            continue
        with db._get_cursor() as cursor:
            queries.mark_chat(cursor, letter['chat_id'], letter['employee_ids'], today, state, error)
        stats[state] += 1
    return stats


def _deliver(send, letter, whom):
    """Отправить письмо → (итог, текст отказа или новый id супергруппы)."""
    try:
        response = send(letter['chat_id'], letter['text'])
    except Exception:  # noqa: BLE001 — сеть: повторит следующий заход
        log.warning('Дни рождения: Telegram не принял письмо %s', whom, exc_info=True)
        return rules.RETRY, None
    new_chat_id = rules.migrated_chat_id(response)
    if new_chat_id:
        return rules.MIGRATED, new_chat_id
    state = rules.outcome(getattr(response, 'status_code', None))
    if state == rules.RETRY:
        log.warning('Дни рождения: Telegram ответил %s на письмо %s — повторим следующим заходом',
                    getattr(response, 'status_code', None), whom)
        return state, None
    error = rules.telegram_error(response) if state == rules.DROPPED else None
    if error:
        log.warning('Дни рождения: Telegram отказал в письме %s: %s', whom, error)
    return state, error


def _remembered(scope_of):
    """scope_of, который спрашивает базу один раз на человека за заход: он нужен и личным письмам, и группам."""
    known = {}

    def scope(user_id, role):
        if user_id not in known:
            known[user_id] = scope_of(user_id, role)
        return known[user_id]
    return scope


def _cleanup_once_a_day(cursor, today):
    with _cleanup_lock:
        if _cleaned_on['day'] == today:
            return
        _cleaned_on['day'] = today
    try:
        cursor.execute('SAVEPOINT birthday_notify_cleanup')
        queries.cleanup(cursor, today)
        cursor.execute('RELEASE SAVEPOINT birthday_notify_cleanup')
    except Exception:  # noqa: BLE001 — чистка журнала не должна мешать отбивке
        cursor.execute('ROLLBACK TO SAVEPOINT birthday_notify_cleanup')
        log.warning('Дни рождения: журнал отправок не почистился', exc_info=True)


def _ids(value, what, negative=False):
    """Список id из запроса: числа без повторов, в порядке прихода. Не список или не числа — 400."""
    if not isinstance(value, list) or len(value) > 500:
        raise BirthdayNotifyError('BIRTHDAY_NOTIFY_BAD_REQUEST', 'Нужен список: %s' % what)
    result = []
    for item in value:
        number = _int(item)
        if number is None or number == 0 or (number < 0 and not negative):
            raise BirthdayNotifyError('BIRTHDAY_NOTIFY_BAD_REQUEST', 'Нужен список: %s' % what)
        if number not in result:
            result.append(number)
    return result


def _int(value):
    if value is None or value == '' or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
