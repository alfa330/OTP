# -*- coding: utf-8 -*-
"""Телефон сотрудника должен войти заново: ему сменили АТС.

Учётку АТС iCORE Phone берёт только при входе в аккаунт. Сотрудник СЗоВ работает на двух станциях: на
своей линии (FreePBX, с 12.2026) и на обзвоне удалённого КЦ (Binotel), и станцию ему меняет супервайзер,
посадив на линию обзвона или сняв с неё. Телефон, который из аккаунта не вышел, остался бы на прежней
станции, а провайдера запомнил нового: статусы ушли бы не туда, и номер стоял бы в очереди без паузы.

Живому телефону уходит команда «выйти» — та же, что у руководителя в меню статуса: в разговоре телефон
откажется, и об этом скажем. Выключенному прерываются сессии: следующий запуск попросит войти.
"""

import logging
import time

from . import rules, store

log = logging.getLogger(__name__)

SENT, BUSY, NEXT_START, NOTHING = 'logout', 'busy', 'session', ''
# Телефон отвечает на команду за секунду-две; дольше держать запрос руководителя незачем.
WAIT_SECONDS = 4.0
WAIT_STEP_SECONDS = 0.4


def request(db, user_id, *, created_by=None, poll_sec=rules.POLL_DEFAULT_SEC,
            ttl_sec=rules.COMMAND_TTL_DEFAULT_SEC, wait_seconds=WAIT_SECONDS, sleep=time.sleep):
    """→ 'logout' (телефон выходит), 'busy' (в разговоре — не вышел), 'session' (выключен, войдёт при
    следующем запуске) или '' (телефона у человека нет)."""
    with db._get_cursor() as cursor:
        now = store.db_now(cursor)
        device = rules.pick_device(store.devices_for(cursor, [user_id]).get(int(user_id)), now, poll_sec)
        command = None
        if device and rules.is_active(device) and rules.is_online(device, now, poll_sec):
            command = store.create_command(cursor, user_id=user_id, device_id=device['device_id'],
                                           kind=rules.KIND_LOGOUT, status=None, created_by=created_by,
                                           ttl_sec=ttl_sec)
    if command is None:
        return NEXT_START if _revoke_phone_sessions(db, user_id) else NOTHING
    deadline = wait_seconds
    while deadline > 0:
        sleep(WAIT_STEP_SECONDS)
        deadline -= WAIT_STEP_SECONDS
        with db._get_cursor() as cursor:
            state = store.command(cursor, command['id']) or {}
        if state.get('done_at') is not None:
            return SENT if state.get('result') == rules.RESULT_OK else BUSY
    return SENT


def _revoke_phone_sessions(db, user_id):
    """Прервать сессии iCORE Phone (у них записан компьютер); вход на сайт не трогаем."""
    with db._get_cursor() as cursor:
        cursor.execute("""
            SELECT session_id::text FROM user_sessions
             WHERE user_id = %s AND icore_device_id IS NOT NULL AND revoked_at IS NULL
               AND expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
        """, (int(user_id),))
        ids = [row[0] for row in cursor.fetchall()]
    count = db.revoke_user_sessions_bulk(ids) if ids else 0
    if count:
        log.info('Связь телефона: сотруднику %s сменили АТС, прервано сессий выключенного телефона: %d', user_id, count)
    return count


__all__ = ['SENT', 'BUSY', 'NEXT_START', 'NOTHING', 'request']
