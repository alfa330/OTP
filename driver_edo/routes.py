# -*- coding: utf-8 -*-
"""Внешний вход ручки «ЭДО водителя»: ключ, ИИН, пределы, журнал.

    POST /api/edo/external/driver   {"iin": "900101300106", "refresh": true}

Сотрудником партнёрский сервис не является: вместо сессии — ключ партнёра в заголовке X-Api-Key (partner_keys) с
областью «ЭДО водителя». Включает и выключает её супер-админ во вкладке «Ключи» раздела «Сессии».

* **До ключа не делается ничего**, даже разбор тела. Неверный, отозванный ключ и его отсутствие — один ответ 401;
  ключ настоящий, но без области — 403; ключи не развёрнуты — 503, а не «пускаем всех».
* **Ответ про водителя — всегда 200** и одной формы: ok, not_found, invalid (это не ИИН) или error (ответа нет,
  повторить позже). Ошибки всего запроса — {error, code}, как у остальных ручек партнёров.
* **Пределы** — вызовов в минуту на ключ (EDO_API_PER_MINUTE) и одновременных на всех (EDO_API_LANES): вопрос держит
  нить портала до десятка секунд, если Sapar или кабинет Fleet медлят. Сверх — 429 с Retry-After, без ожидания.
* **Журнал — строкой на вызов**, ИИН в нём и в логе — последними четырьмя цифрами: найти разговор хватит, а
  полный ИИН журналу партнёра не нужен.
"""

import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request

from partner_keys import auth as partner_auth
from partner_keys import journal as partner_journal
from partner_keys import scopes as partner_scopes
from partner_keys.limits import RateLimiter
from sign_links import iin as iin_rules

from . import rules, samples, service

DEFAULT_PER_MINUTE = 60
MAX_PER_MINUTE = 600
DEFAULT_LANES = 6
MAX_LANES = 16
MAX_BODY_BYTES = 4 * 1024
RETRY_AFTER_BUSY_SEC = 2

# Исход вопроса → исход строки журнала ключа.
_JOURNAL_OUTCOME = {'ok': 'ok', 'not_found': 'no_data', 'invalid': 'bad_request', 'error': 'error'}
_STATUS_WORDS = {
    rules.SIGNED: 'подписан', rules.WAITING_YANDEX: 'ждёт Яндекса', rules.WAITING_DRIVER: 'ждёт водителя',
    'not_created': 'не сформирован', 'expired': 'срок истёк', 'rejected': 'отклонён',
    rules.NOT_SIGNED: 'не подписан', rules.NO_RECORD: 'нет в ЭДО',
}


def _setting(environ, name, default, ceiling):
    raw = str(environ.get(name) or '').strip()
    return max(1, min(int(raw), ceiling)) if raw.isdecimal() else default


def _masked(iin):
    return '…' + iin[-4:]


def _summary(shown, answer):
    """Строка журнала: о ком спросили и что ответили — словами, которые читает человек."""
    if answer['status'] == 'invalid':
        return 'ЭДО водителя: не ИИН — %s' % answer['message']
    if answer['status'] != 'ok':
        return 'ЭДО водителя %s: %s' % (shown, 'водителя нет' if answer['status'] == 'not_found' else 'Sapar не ответил')
    months = ', '.join('%s %s' % (act['month'], _STATUS_WORDS.get(act['status'])
                                  or ('у прежнего провайдера' if act['provider'] == rules.PREVIOUS else 'неизвестно'))
                       for act in answer['acts'])
    silent = '. Sapar ответил не полностью — остальное прежнее' if answer['refresh'] == service.FAILED else ''
    return 'ЭДО водителя %s: %s%s' % (shown, months, silent)


def build_driver_edo_blueprint(*, db, client_ip=None, look=None, environ=None, per_minute=None, lanes=None, now=None):
    """Фабрика: зависимости аргументами, bot_schedule2 не импортируется. look(iin, refresh=) — служба
    (service.DriverEdo.look), в тестах — двойник; now() — «сейчас» для тестовых водителей."""
    bp = Blueprint('driver_edo_external', __name__, url_prefix='/api/edo/external')
    environ = os.environ if environ is None else environ
    look = look or service.DriverEdo(db).look
    now = now or (lambda: datetime.now(timezone.utc))
    limiter = RateLimiter(per_minute or _setting(environ, 'EDO_API_PER_MINUTE', DEFAULT_PER_MINUTE, MAX_PER_MINUTE))
    slots = threading.BoundedSemaphore(lanes or _setting(environ, 'EDO_API_LANES', DEFAULT_LANES, MAX_LANES))

    def _ip():
        try:
            return client_ip() if client_ip else None
        except Exception:                                # noqa: BLE001
            return None

    def _refuse(status, code, message, **extra):
        response = jsonify(dict({'error': message, 'code': code}, **extra))
        response.status_code = status
        if 'retry_after' in extra:
            response.headers['Retry-After'] = str(extra['retry_after'])
        return response

    @bp.after_request
    def _never_cache(response):
        # Статусы документов человека: ни прокси, ни клиенту хранить ответ незачем.
        response.headers['Cache-Control'] = 'no-store'
        return response

    def _authenticate():
        status, key = partner_auth.lookup(db, partner_auth.presented_from(request.headers),
                                          scope=partner_scopes.DRIVER_EDO)
        if status == partner_auth.OK:
            return key, None
        if status == partner_auth.NOT_READY:
            logging.error('driver_edo: таблиц ключей нет — вход закрыт; схема не встала')
            return None, _refuse(503, 'EDO_API_NOT_CONFIGURED', 'Доступ по ключу на сервере не настроен')
        if status == partner_auth.NO_SCOPE:
            return None, _refuse(403, 'EDO_API_FORBIDDEN', 'Ключу не открыта ручка «ЭДО водителя»')
        logging.warning('driver_edo: ключ не принят (%s, ip %s)', status, _ip() or '-')
        return None, _refuse(401, 'EDO_API_UNAUTHORIZED', 'Ключ не принят')

    def _body():
        """(iin как прислали, refresh, что не так)."""
        raw = request.stream.read(MAX_BODY_BYTES + 1)
        if len(raw) > MAX_BODY_BYTES:
            return None, None, 'Запрос слишком большой'
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            return None, None, 'Тело запроса — не JSON'
        if not isinstance(body, dict) or 'iin' not in body:
            return None, None, 'Нужен JSON вида {"iin": "900101300106", "refresh": true}'
        refresh = body.get('refresh')
        if refresh is not None and not isinstance(refresh, bool):
            return None, None, 'refresh должен быть true или false'
        iin = body['iin']
        # Число ведущих нулей не хранит, а ИИН родившихся в 2000-х с них начинается — дополняем, как в «Ссылках».
        if isinstance(iin, int) and not isinstance(iin, bool) and iin >= 0:
            iin = str(iin).zfill(iin_rules.IIN_LENGTH)
        return iin if isinstance(iin, str) else '', bool(refresh), None

    @bp.route('/driver', methods=['POST'])
    def driver_edo_route():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        request_id, started = str(uuid.uuid4()), time.monotonic()

        def note(outcome, status, summary, details=None):
            partner_journal.record(
                db, key, scope=partner_scopes.DRIVER_EDO, endpoint=request.path, outcome=outcome, http_status=status,
                latency_ms=int((time.monotonic() - started) * 1000), summary=summary, details=details, ip=_ip(),
                user_agent=request.headers.get('User-Agent'), request_id=request_id)

        presented, refresh, problem = _body()
        if problem:
            note('bad_request', 400, problem)
            return _refuse(400, 'EDO_API_BAD_REQUEST', problem, request_id=request_id)
        allowed, retry_after = limiter.allow(key['id'])
        if not allowed:
            note('limit', 429, 'ЭДО водителя: предел вызовов в минуту')
            return _refuse(429, 'EDO_API_LIMIT', 'Слишком много вызовов за минуту — подождите',
                           request_id=request_id, retry_after=retry_after)

        iin, defect = iin_rules.validate(presented)
        if defect:
            message = 'Пустое значение вместо ИИН' if defect == 'empty' else iin_rules.error_message(defect)
            answer, shown = service.empty('invalid', reason=defect, message=message), ''
        else:
            shown = _masked(iin)
            answer = samples.answer(iin, refresh=refresh, now=now())
        if answer is None:
            if not slots.acquire(blocking=False):
                note('limit', 429, 'ЭДО водителя: слишком много одновременных запросов')
                return _refuse(429, 'EDO_API_BUSY', 'Слишком много одновременных запросов — повторите через пару секунд',
                               request_id=request_id, retry_after=RETRY_AFTER_BUSY_SEC)
            try:
                answer = look(iin, refresh=refresh)
            except Exception:                            # noqa: BLE001
                logging.exception('driver_edo: ответ не собран (ключ %s)', key.get('mark'))
                note('error', 500, 'ЭДО водителя %s: сбой' % shown)
                return _refuse(500, 'EDO_API_FAILED', 'Внутренняя ошибка — повторите запрос позже', request_id=request_id)
            finally:
                slots.release()

        driver = answer['driver'] or {}
        note(_JOURNAL_OUTCOME[answer['status']], 200, _summary(shown, answer),
             {'status': answer['status'], 'refresh': answer['refresh'], 'on_sapar': driver.get('on_sapar'),
              'sapar_since': driver.get('sapar_since'), 'test': answer.get('test')})
        return jsonify(dict(answer, request_id=request_id))

    return bp
