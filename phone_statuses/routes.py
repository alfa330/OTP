# -*- coding: utf-8 -*-
"""«Статусы ОП в iCORE Phone» для партнёров: вход по ключу с этой областью.

    GET    /api/phone-statuses/ping                 ключ принят? события, статусы, пределы
    GET    /api/phone-statuses                      текущий статус каждого сотрудника ОП
    GET    /api/phone-statuses/webhook              подписка на события
    PUT    /api/phone-statuses/webhook              {"url", "secret"?, "events"?}
    DELETE /api/phone-statuses/webhook              снять подписку
    GET    /api/phone-statuses/webhook/deliveries   последние доставки
    POST   /api/phone-statuses/webhook/test         прислать событие ping

Вход, предел вызовов в минуту (PHONE_STATUSES_API_PER_MINUTE, 60) и строка журнала на вызов —
как у остальных входов партнёров (partner_keys.auth / journal); подписка — как у «Звонков
Binotel» (calls_api/routes.py). Инструкция партнёру — docs/SYNTONY_OP_PHONE_STATUSES.md.
"""

import logging
import os
import time

from flask import Blueprint, jsonify, request

from partner_keys import auth as partner_auth
from partner_keys import journal as partner_journal
from partner_keys import webhooks as partner_webhooks
from partner_keys.limits import RateLimiter

from . import rules
from .service import SCOPE

log = logging.getLogger(__name__)

DEFAULT_PER_MINUTE = 60
MAX_PER_MINUTE = 600
MAX_BODY_BYTES = 16 * 1024


def _setting(environ, name, default, ceiling):
    raw = str((environ or os.environ).get(name) or '').strip()
    if not raw.isdigit():
        return default
    return max(1, min(int(raw), ceiling))


def build_phone_statuses_blueprint(*, db, service, client_ip=None, environ=None, per_minute=None):
    """Фабрика: зависимости аргументами, bot_schedule2 не импортируется. service —
    phone_statuses.service.PhoneStatusesService или двойник с теми же методами."""
    bp = Blueprint('phone_statuses', __name__, url_prefix='/api/phone-statuses')
    environ = environ if environ is not None else os.environ
    per_minute = per_minute or _setting(environ, 'PHONE_STATUSES_API_PER_MINUTE', DEFAULT_PER_MINUTE,
                                        MAX_PER_MINUTE)
    limiter = RateLimiter(per_minute)

    def _ip():
        try:
            return client_ip() if client_ip else None
        except Exception:                                # noqa: BLE001
            return None

    def _refuse(status, code, message, **extra):
        payload = {'error': message, 'code': code}
        payload.update(extra)
        response = jsonify(payload)
        response.status_code = status
        return response

    @bp.after_request
    def _never_cache(response):
        response.headers['Cache-Control'] = 'no-store'
        return response

    def _journal(key, *, outcome, status, summary, details=None, started=None):
        partner_journal.record(
            db, key, scope=SCOPE, endpoint=request.path, outcome=outcome, http_status=status,
            latency_ms=int((time.monotonic() - started) * 1000) if started else None,
            summary=summary, details=details, ip=_ip(), user_agent=request.headers.get('User-Agent'))

    def _authenticate():
        status, key = partner_auth.lookup(
            db, partner_auth.presented_from(request.headers), scope=SCOPE)
        if status == partner_auth.NOT_READY:
            logging.error('phone_statuses: таблиц ключей нет — вход закрыт; схема не встала')
            return None, _refuse(503, 'PHONE_STATUSES_NOT_CONFIGURED', 'Доступ по ключу на сервере не настроен')
        if status == partner_auth.NO_SCOPE:
            logging.warning('phone_statuses: ключу «%s» (%s) не открыты статусы ОП, ip %s',
                            key['name'], key['mark'], _ip() or '-')
            return None, _refuse(403, 'PHONE_STATUSES_FORBIDDEN', 'Ключу не открыты статусы ОП')
        if status != partner_auth.OK:
            logging.warning('phone_statuses: ключ не принят (%s, ip %s)', status, _ip() or '-')
            return None, _refuse(401, 'PHONE_STATUSES_UNAUTHORIZED', 'Ключ не принят')
        allowed, retry_after = limiter.allow(key['id'])
        if not allowed:
            _journal(key, outcome='limit', status=429, summary='предел вызовов в минуту')
            response = _refuse(429, 'PHONE_STATUSES_LIMIT', 'Слишком много вызовов за минуту — подождите',
                               retry_after=retry_after)
            response.headers['Retry-After'] = str(retry_after)
            return None, response
        return key, None

    def _int_arg(name, default, low, high):
        raw = (request.args.get(name) or '').strip()
        if not raw:
            return default
        try:
            return max(low, min(int(raw), high))
        except ValueError:
            return default

    def _failure(key, started, summary):
        log.exception('phone_statuses: %s', summary)
        _journal(key, outcome='error', status=500, summary=summary, started=started)
        return _refuse(500, 'PHONE_STATUSES_FAILED', 'Внутренняя ошибка — повторите запрос позже')

    # ── Справка ──────────────────────────────────────────────────────────────
    @bp.route('/ping', methods=['GET'])
    def phone_statuses_ping():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        return jsonify({'status': 'ok', 'key': key['name'], 'events': list(rules.EVENTS),
                        'statuses': rules.catalog(), 'limits': {'per_minute': per_minute}})

    # ── Текущие статусы ──────────────────────────────────────────────────────
    @bp.route('', methods=['GET'])
    def phone_statuses_current():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        started = time.monotonic()
        try:
            payload = service.current()
        except Exception:                                # noqa: BLE001
            return _failure(key, started, 'текущие статусы')
        _journal(key, outcome='ok', status=200, started=started,
                 summary='текущие статусы: %d' % len(payload['operators']))
        return jsonify(payload)

    # ── Подписка на события ──────────────────────────────────────────────────
    def _subscription_public(item, stats=None):
        if not item:
            return None
        public = {field: item.get(field) for field in (
            'url', 'events', 'enabled', 'created_at', 'updated_at', 'last_delivered_at',
            'last_error', 'last_error_at', 'failures_in_row')}
        public['events'] = item.get('events') or list(rules.EVENTS)
        if stats is not None:
            public['deliveries'] = stats
        return public

    def _signature_help():
        return {'header': partner_webhooks.SIGNATURE_HEADER,
                'timestamp_header': partner_webhooks.TIMESTAMP_HEADER,
                'scheme': 'sha256=hex(hmac_sha256(secret, timestamp + "." + body))',
                'event_header': partner_webhooks.EVENT_HEADER,
                'delivery_header': partner_webhooks.DELIVERY_HEADER}

    def _body():
        if request.content_length and request.content_length > MAX_BODY_BYTES:
            return None
        body = request.get_json(silent=True)
        return body if isinstance(body, dict) else None

    def _subscription(key_id):
        with db._get_cursor() as cursor:
            item = partner_webhooks.get_subscription(cursor, key_id, SCOPE)
            stats = partner_webhooks.delivery_stats(cursor, item['id']) if item else None
        return item, stats

    @bp.route('/webhook', methods=['GET'])
    def phone_statuses_webhook_get():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        item, stats = _subscription(key['id'])
        return jsonify({'subscription': _subscription_public(item, stats),
                        'events': list(rules.EVENTS), 'signature': _signature_help()})

    @bp.route('/webhook', methods=['PUT'])
    def phone_statuses_webhook_put():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        started = time.monotonic()
        body = _body()
        if body is None:
            return _refuse(400, 'PHONE_STATUSES_BAD_REQUEST', 'Тело запроса должно быть JSON-объектом')
        url, problem = partner_webhooks.validate_url(body.get('url'))
        if problem:
            return _refuse(400, 'PHONE_STATUSES_BAD_REQUEST', problem)
        secret, problem = partner_webhooks.normalize_secret(body.get('secret'))
        if problem:
            return _refuse(400, 'PHONE_STATUSES_BAD_REQUEST', problem)
        events, problem = partner_webhooks.normalize_events(body.get('events'), rules.EVENTS)
        if problem:
            return _refuse(400, 'PHONE_STATUSES_BAD_REQUEST', problem)
        generated = secret is None
        if generated:
            secret = partner_webhooks.generate_secret()
        try:
            with db._get_cursor() as cursor:
                item = partner_webhooks.upsert_subscription(cursor, key['id'], SCOPE, url=url,
                                                            secret=secret, events=events)
        except Exception:                                # noqa: BLE001
            return _failure(key, started, 'подписка')
        service.forget_subscribers()
        _journal(key, outcome='ok', status=200, started=started,
                 summary='подписка на события: %s' % url,
                 details={'url': url, 'events': events or list(rules.EVENTS)})
        payload = {'status': 'saved', 'subscription': _subscription_public(item),
                   'signature': _signature_help()}
        if generated:
            # Секрет выпустили мы — показывается один раз, дальше его нигде не прочитать.
            payload['secret'] = secret
        return jsonify(payload)

    @bp.route('/webhook', methods=['DELETE'])
    def phone_statuses_webhook_delete():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        started = time.monotonic()
        with db._get_cursor() as cursor:
            deleted = partner_webhooks.delete_subscription(cursor, key['id'], SCOPE)
        service.forget_subscribers()
        _journal(key, outcome='ok' if deleted else 'bad_request', status=200 if deleted else 404,
                 summary='подписка снята' if deleted else 'подписки не было', started=started)
        if not deleted:
            return _refuse(404, 'PHONE_STATUSES_NO_SUBSCRIPTION', 'Подписки нет')
        return jsonify({'status': 'deleted'})

    @bp.route('/webhook/deliveries', methods=['GET'])
    def phone_statuses_webhook_deliveries():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        with db._get_cursor() as cursor:
            item = partner_webhooks.get_subscription(cursor, key['id'], SCOPE)
            items = partner_webhooks.recent_deliveries(cursor, item['id'], _int_arg('limit', 50, 1, 200)) \
                if item else None
        if items is None:
            return _refuse(404, 'PHONE_STATUSES_NO_SUBSCRIPTION', 'Подписки нет')
        return jsonify({'deliveries': items})

    @bp.route('/webhook/test', methods=['POST'])
    def phone_statuses_webhook_test():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        started = time.monotonic()
        item, _stats = _subscription(key['id'])
        if not item:
            return _refuse(404, 'PHONE_STATUSES_NO_SUBSCRIPTION',
                           'Подписки нет — сначала PUT /api/phone-statuses/webhook')
        queued = service.ping(key['id'])
        _journal(key, outcome='ok' if queued else 'error', status=200 if queued else 409,
                 summary='проверка приёмника: %s' % ('поставлена в очередь' if queued else 'не поставлена'),
                 started=started)
        if not queued:
            return _refuse(409, 'PHONE_STATUSES_SUBSCRIPTION_DISABLED',
                           'Подписка выключена или ключу закрыта область — событие не отправлено')
        return jsonify({'status': 'queued', 'event': rules.EVENT_PING})

    return bp
