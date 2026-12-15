# -*- coding: utf-8 -*-
"""HTTP-эндпоинты отбивки о днях рождения (Flask Blueprint /api/birthday_notify, задача IC-2).

    GET /api/birthday_notify        группы на выбор и выбранные, лично ли, выбранные группы Telegram, Telegram
                                    привязан ли и не отказал ли, имя бота
    PUT /api/birthday_notify        {"group_ids": [5, 37]} | {"personal": false} | {"chat_ids": [-100…]} — что
                                    поменялось; {"group_id": 5, "enabled": true} — тумблер одной группы → как GET
    GET /api/birthday_notify/chats  группы Telegram на выбор: где есть бот портала и сам человек

Каждый настраивает только себя. Какие группы можно выбрать — граница «Учета сотрудников» (scope_of из
bot_schedule2): глобальный админ, отдел кадров и поимённый допуск — любые, остальные — группы своего отдела. Группу
Telegram — только ту, где человек состоит (chat_member из bot_schedule2 спрашивает Telegram).
"""

import logging
from functools import wraps

from flask import Blueprint, jsonify, request

from . import service

log = logging.getLogger(__name__)


def build_birthday_notify_blueprint(*, db, require_api_key, build_cors_preflight_response, resolve_requester,
                                    scope_of, bot_username=lambda: None, chat_member=None):
    """resolve_requester() -> (user_id, строка users, ошибка); scope_of(user_id, role) -> (видит всех, id отдела);
    bot_username() -> имя бота портала для «Открыть бота» или None; chat_member(chat_id, telegram_id) -> ответ
    getChatMember (без него группы Telegram не выбрать: проверить, что человек в группе, нечем)."""
    bp = Blueprint('birthday_notify', __name__, url_prefix='/api/birthday_notify')

    def route(methods, path=''):
        def decorator(handler):
            @bp.route(path, methods=list(methods) + ['OPTIONS'], endpoint=handler.__name__)
            @require_api_key
            @wraps(handler)
            def wrapper():
                if request.method == 'OPTIONS':
                    return build_cors_preflight_response()
                try:
                    user_id, requester, error = resolve_requester()
                    if error:
                        message, status = error
                        return jsonify({'error': message}), status
                    role = requester[3] if requester else None
                    payload = handler(int(user_id), role)
                    try:
                        payload['bot_username'] = bot_username()
                    except Exception:  # noqa: BLE001 — без имени экран покажет подсказку без ссылки
                        payload['bot_username'] = None
                    return jsonify(payload)
                except service.BirthdayNotifyError as exc:
                    return jsonify({'error': exc.message, 'code': exc.code}), exc.status
                except Exception:  # noqa: BLE001
                    log.exception('Дни рождения: %s %s не обработан', request.method, request.path)
                    return jsonify({'error': 'Внутренняя ошибка сервера'}), 500
            return wrapper
        return decorator

    @route(('GET',))
    def birthday_notify_settings(user_id, role):
        return service.settings(db, user_id, role, scope_of)

    @route(('PUT',))
    def birthday_notify_set(user_id, role):
        return service.update(db, user_id, role, scope_of, request.get_json(silent=True), chat_member=chat_member)

    @route(('GET',), '/chats')
    def birthday_notify_chats(user_id, role):
        return service.available_chats(db, user_id, chat_member)

    return bp
