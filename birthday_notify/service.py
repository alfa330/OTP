# -*- coding: utf-8 -*-
"""Отбивка о днях рождения (IC-2): настройки «Уведомлений в Telegram» «Учета сотрудников» и рассылка по расписанию.

db — объект с _get_cursor() (контекстный менеджер с коммитом на выходе), как Database портала. Правило «кто какие
группы видит» приходит функцией scope_of(user_id, role) -> (видит всех, id отдела) из bot_schedule2."""

import logging
import threading

from . import queries, rules

log = logging.getLogger(__name__)


class BirthdayNotifyError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def settings(db, user_id, role, scope_of):
    """Экран «Уведомлений»: группы, которые человек может выбрать, какие выбраны, привязан ли Telegram и не
    отказал ли он в последний раз. Выбранные архивные и чужие группы в «выбраны» не попадают — их не видно."""
    sees_all, department_id = scope_of(user_id, role)
    with db._get_cursor() as cursor:
        groups = queries.groups_in_scope(cursor, department_id=department_id, all_departments=sees_all)
        visible_ids = {group['id'] for group in groups}
        chosen = [group_id for group_id in queries.chosen_group_ids(cursor, user_id) if group_id in visible_ids]
        linked, telegram_error = queries.telegram_state(cursor, user_id)
    return {
        'groups': groups,
        'chosen': chosen,
        'telegram_linked': linked,
        'telegram_error': telegram_error,
    }


def set_group(db, user_id, role, scope_of, payload):
    """Включить или выключить отбивку по одной группе. → settings. Группа — активная и в периметре человека."""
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


_cleanup_lock = threading.Lock()
_cleaned_on = {'day': None}


def send_due(db, today, scope_of, send):
    """Один заход расписания: написать о сегодняшних днях рождения тем, кому ещё не писали.

    send(chat_id, html) -> ответ Telegram (status_code, json()). Письмо — одно на человека. Отказ навсегда
    (400/403) пишется в журнал и больше сегодня не повторяется; сбой сети, 429 и ошибки Telegram останавливают
    заход — остальное уйдёт следующим, через 10 минут. Возвращает счётчики {sent, dropped, retry}."""
    stats = {'sent': 0, 'dropped': 0, 'retry': 0}
    with db._get_cursor() as cursor:
        _cleanup_once_a_day(cursor, today)
        if not queries.has_subscriptions(cursor):
            return stats
        rows = queries.pending(cursor, today, rules.birthday_dates(today))
    if not rows:
        return stats
    for letter in rules.letters(rules.visible(rows, scope_of)):
        try:
            response = send(letter['chat_id'], letter['text'])
        except Exception:  # noqa: BLE001 — сеть: повторит следующий заход
            log.warning('Дни рождения: Telegram не принял письмо для %s', letter['user_id'], exc_info=True)
            stats['retry'] += 1
            break
        state = rules.outcome(getattr(response, 'status_code', None))
        if state == rules.RETRY:
            log.warning('Дни рождения: Telegram ответил %s для %s — повторим следующим заходом',
                        getattr(response, 'status_code', None), letter['user_id'])
            stats['retry'] += 1
            break
        error = rules.telegram_error(response) if state == rules.DROPPED else None
        if error:
            log.warning('Дни рождения: Telegram отказал %s: %s', letter['user_id'], error)
        with db._get_cursor() as cursor:
            queries.mark(cursor, letter['user_id'], letter['employee_ids'], today, letter['chat_id'], state, error)
        stats[state] += 1
    return stats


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


def _int(value):
    if value is None or value == '' or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
