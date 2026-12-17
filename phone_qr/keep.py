# -*- coding: utf-8 -*-
"""QR iCORE Phone у Тез КЦ держится 72 часа на компьютере (владелец 17.12.2026).

Постановка: «в айкорфоне для тез кц сделать так, чтобы даже после выхода с телефона кюар
сохранялся, после скана действия кюара 72 часа; только для тез кц».

Как было. Телефон автообзвона Тез закрыт до QR (dial_list.routes._operator_data, 403 qr_locked):
руководитель сканирует код сессии телефона в «QR доступ», и флаг ложится на ЭТУ сессию
(user_sessions.sensitive_data_unlocked). Выход из аккаунта и перезапуск телефона — новый
POST /api/login, новая сессия без флага, и телефон снова показывает QR.

Как стало — только у сессии iCORE Phone, у которой известен компьютер (заголовок X-ICore-Device,
телефон 3.22.76+), и только у того, кто работает в Тез КЦ (профиль обзвона 'tez' — по нему же
телефон и закрывает замок):
  * выдача — скан QR или «Открыть доступ» в «Сессиях» — пишет срок: момент выдачи + 72 часа
    (sensitive_data_unlocked_until). Замок его читает (SENSITIVE_ACCESS_SQL): через 72 часа телефон
    снова показывает QR, даже если из него не выходили. Новый скан — новые 72 часа;
  * вход телефона с того же компьютера в эти 72 часа сразу получает подтверждение прошлой сессии
    этого компьютера — кто выдал, когда, до какого момента — и строку журнала с actor_role 'qr_keep'
    (db.find_phone_qr_to_keep → db.keep_phone_qr). Цепочку обрывают прерванная сессия и закрытый QR.

Другой компьютер — своя цепочка: QR подтверждает, что человек сидит у этого компьютера рядом с
руководителем. Браузер, удалённый КЦ, обзвоны СЗоВ и остальные отделы — как раньше: QR до конца
сессии.

Ни одна функция здесь не роняет вход и выдачу: сбой — строка в логе и прежнее поведение.
"""
import logging

from phone_control.rules import clean_device_id

log = logging.getLogger(__name__)

KEEP_HOURS = 72
# actor_role строки журнала session_access_events у переноса: «QR с прошлого входа на этом компьютере».
ACTOR_ROLE = 'qr_keep'
# Профиль обзвона отдела, в котором человек работает с телефона (dial_list.service.operator_profile).
PROFILE_TEZ = 'tez'


def works_in_tez(profile_of, user_id):
    """Работает ли человек с телефона в Тез КЦ. Сбой — нет: QR до конца сессии, как раньше."""
    if profile_of is None:
        return False
    try:
        return profile_of(int(user_id)) == PROFILE_TEZ
    except Exception:
        log.exception('QR телефона: отдел сотрудника %s не определён — QR до конца сессии', user_id)
        return False


def grant_keep_hours(*, user_id, session, profile_of):
    """Срок выдачи для set_session_sensitive_access(keep_hours=…): KEEP_HOURS — сессия телефона
    (компьютер известен) того, кто работает в Тез КЦ; None — до конца сессии, как раньше (браузер,
    другие отделы, телефон без X-ICore-Device)."""
    if not session or not clean_device_id(session.get('icore_device_id')):
        return None
    return KEEP_HOURS if works_in_tez(profile_of, user_id) else None


def remember_device(db, *, user_id, session_id, device_id):
    """Компьютер сессии, если его ещё нет. Нужен сессиям, вошедшим до выкладки: телефон под замком
    приносит заголовок с каждым запросом кода QR, и первый же скан после выкладки уже даёт 72 часа."""
    device_id = clean_device_id(device_id)
    if not device_id or not session_id or not user_id:
        return False
    try:
        return bool(db.set_session_icore_device(session_id, user_id, device_id))
    except Exception:
        log.exception('QR телефона: компьютер сессии %s не записан', session_id)
        return False


def keep_on_login(db, *, user_id, session_id, device_id, profile_of, ip_address=None, user_agent=None):
    """Вход iCORE Phone: компьютер — новой сессии; QR, подтверждённый на этом компьютере меньше
    KEEP_HOURS назад, — ей же, если человек работает в Тез КЦ. Возвращает {'unlocked_by', 'until'}
    или None. Никогда не бросает: вход важнее."""
    device_id = clean_device_id(device_id)
    if not device_id or not session_id or not user_id:
        return None
    try:
        source = db.find_phone_qr_to_keep(session_id, user_id, device_id)
        # Отдел спрашиваем, только когда переносить есть что: у большинства входов цепочки нет.
        if not source or not works_in_tez(profile_of, user_id):
            return None
        kept = db.keep_phone_qr(session_id, user_id, source, ACTOR_ROLE,
                                ip_address=ip_address, user_agent=user_agent)
        if kept:
            log.info('QR телефона: сотрудник %s снова вошёл на том же компьютере — QR сессии %s перенесён '
                     'в %s, действует до %s', user_id, source, session_id, kept.get('until'))
        return kept
    except Exception:
        log.exception('QR телефона: перенос QR при входе сотрудника %s не удался — телефон попросит QR',
                      user_id)
        return None
