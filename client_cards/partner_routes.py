# -*- coding: utf-8 -*-
"""«Запросы КЦ» для чата Тез: ручки по ключу партнёра с областью cc_requests (18.12.2026).

    GET    /api/cc-requests/ping                                ключ принят? отдел, события, пределы
    GET    /api/cc-requests/catalog                             справочник (ETag = версия, If-None-Match → 304)

    POST   /api/cc-requests/links                               {external_user_id, email, name?} → код на почту
    POST   /api/cc-requests/links/<id>/confirm                  {code} → связь действует
    GET    /api/cc-requests/links                               действующие и ждущие кода связи
    GET    /api/cc-requests/links/<external_user_id>            связь аккаунта Тез
    DELETE /api/cc-requests/links/<external_user_id>            снять связь

    POST   /api/cc-requests/requests                            создать запрос (JSON или multipart)
    GET    /api/cc-requests/requests                            запросы ключа, недавно изменённые первыми
    GET    /api/cc-requests/requests/<id>                       запрос с перепиской
    GET    /api/cc-requests/requests/external/<external_id>     запрос по номеру у партнёра
    POST   /api/cc-requests/requests/<id>/messages              сообщение в переписку
    POST   /api/cc-requests/requests/<id>/reopen                вернуть закрытый в работу
    GET    /api/cc-requests/requests/<id>/files/<message_id>    вложение переписки
    GET    /api/cc-requests/accounts/<kind>/<tez_id>/requests   открытые запросы по аккаунту Тез

    GET|PUT|DELETE /api/cc-requests/webhook                     подписка на события
    GET    /api/cc-requests/webhook/deliveries                  последние доставки
    POST   /api/cc-requests/webhook/test                        прислать событие ping

Вход, предел вызовов в минуту (CC_REQUESTS_API_PER_MINUTE, 120) и строка журнала ключа на вызов —
как у остальных входов партнёров. Ошибка — {"error", "code"} и при разборе полей — "fields".
Договор с партнёром — docs/TEZ_CC_REQUESTS_API.md.
"""

import json
import logging
import os
import time
from io import BytesIO

from flask import Blueprint, jsonify, redirect, request, send_file

from partner_keys import auth as partner_auth
from partner_keys import journal as partner_journal
from partner_keys import webhooks as partner_webhooks
from partner_keys.limits import RateLimiter

from . import files as card_files
from .partner import API_VERSION, EVENTS, SCOPE, PartnerError

log = logging.getLogger(__name__)

DEFAULT_PER_MINUTE = 120
MAX_PER_MINUTE = 1200
MAX_JSON_BYTES = 64 * 1024
# Тело с файлами: base64 раздувает их на треть, плюс поля формы.
MAX_UPLOAD_BYTES = 45 * 1024 * 1024


def _setting(environ, name, default, ceiling):
    raw = str((environ or os.environ).get(name) or '').strip()
    if not raw.isdigit():
        return default
    return max(1, min(int(raw), ceiling))


def build_cc_partner_blueprint(*, db, partner, client_ip=None, environ=None, per_minute=None):
    """Фабрика: зависимости аргументами. partner — client_cards.partner.PartnerRequests или
    двойник с теми же методами."""
    bp = Blueprint('cc_partner', __name__, url_prefix='/api/cc-requests')
    environ = environ if environ is not None else os.environ
    per_minute = per_minute or _setting(environ, 'CC_REQUESTS_API_PER_MINUTE', DEFAULT_PER_MINUTE, MAX_PER_MINUTE)
    limiter = RateLimiter(per_minute)

    def _ip():
        try:
            return client_ip() if client_ip else None
        except Exception:                                # noqa: BLE001
            return None

    def _refuse(status, code, message, **extra):
        payload = {'error': message, 'code': code}
        payload.update({key: value for key, value in extra.items() if value is not None})
        response = jsonify(payload)
        response.status_code = status
        return response

    @bp.after_request
    def _never_cache(response):
        if response.status_code != 304 and 'ETag' not in response.headers:
            response.headers['Cache-Control'] = 'no-store'
        return response

    def _journal(key, *, outcome, status, summary, details=None, started=None):
        partner_journal.record(
            db, key, scope=SCOPE, endpoint=request.path[:120], outcome=outcome, http_status=status,
            latency_ms=int((time.monotonic() - started) * 1000) if started else None,
            summary=summary, details=details, ip=_ip(), user_agent=request.headers.get('User-Agent'))

    def _authenticate():
        status, key = partner_auth.lookup(db, partner_auth.presented_from(request.headers), scope=SCOPE)
        if status == partner_auth.NOT_READY:
            log.error('cc_partner: таблиц ключей нет — вход закрыт; схема не встала')
            return None, _refuse(503, 'CC_NOT_CONFIGURED', 'Доступ по ключу на сервере не настроен')
        if status == partner_auth.ERROR:
            return None, _refuse(503, 'CC_UNAVAILABLE', 'Сервер сейчас не может проверить ключ — повторите позже')
        if status == partner_auth.NO_SCOPE:
            log.warning('cc_partner: ключу «%s» (%s) не открыты «Запросы КЦ», ip %s',
                        key['name'], key['mark'], _ip() or '-')
            return None, _refuse(403, 'CC_FORBIDDEN', 'Ключу не открыты «Запросы КЦ» — напишите нам')
        if status != partner_auth.OK:
            log.warning('cc_partner: ключ не принят (%s, ip %s)', status, _ip() or '-')
            return None, _refuse(401, 'CC_UNAUTHORIZED', 'Ключ не принят')
        allowed, retry_after = limiter.allow(key['id'])
        if not allowed:
            _journal(key, outcome='limit', status=429, summary='предел вызовов в минуту')
            response = _refuse(429, 'CC_LIMIT', 'Слишком много вызовов за минуту — подождите', retry_after=retry_after)
            response.headers['Retry-After'] = str(retry_after)
            return None, response
        return key, None

    def guarded(handler):
        """Вход по ключу + строка журнала + перевод PartnerError в ответ. handler(key, …) →
        (ответ, строка журнала, подробности)."""
        def wrapper(*args, **kwargs):
            key, refusal = _authenticate()
            if refusal is not None:
                return refusal
            started = time.monotonic()
            try:
                response, summary, details = handler(key, *args, **kwargs)
            except PartnerError as error:
                _journal(key, outcome='bad_request' if error.status < 500 else 'error', status=error.status,
                         summary=('%s: %s' % (error.code, error.message))[:200], started=started)
                reply = _refuse(error.status, error.code, error.message, fields=error.fields, **error.extra)
                if error.status == 429 and error.extra.get('retry_after'):
                    reply.headers['Retry-After'] = str(error.extra['retry_after'])
                return reply
            except Exception:                            # noqa: BLE001
                log.exception('cc_partner: ручка %s упала', request.path)
                _journal(key, outcome='error', status=500, summary='внутренняя ошибка', started=started)
                return _refuse(500, 'CC_FAILED', 'Внутренняя ошибка — повторите запрос позже')
            status = getattr(response, 'status_code', 200)
            _journal(key, outcome='ok', status=status, summary=(summary or '')[:200], details=details,
                     started=started)
            return response
        wrapper.__name__ = handler.__name__
        return wrapper

    def _json_body(limit=MAX_JSON_BYTES):
        if request.content_length and request.content_length > limit:
            raise PartnerError('Тело запроса слишком большое', 'CC_BAD_REQUEST', 413)
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise PartnerError('Тело запроса должно быть JSON-объектом', 'CC_BAD_REQUEST')
        return body

    def _payload_and_uploads():
        """JSON (файлы — base64 в поле files) или multipart: поле payload — JSON, файлы — files.
        → (payload, uploads | None — файлы в JSON)."""
        if request.content_length and request.content_length > MAX_UPLOAD_BYTES:
            raise PartnerError('Тело запроса больше %d МБ — отправьте файлы частями' % (MAX_UPLOAD_BYTES // 2 ** 20),
                               'CC_FILE_TOO_LARGE', 413)
        if request.mimetype == 'multipart/form-data':
            try:
                payload = json.loads(request.form.get('payload') or '{}')
            except ValueError:
                raise PartnerError('Поле payload — JSON-объект', 'CC_BAD_REQUEST')
            if not isinstance(payload, dict):
                raise PartnerError('Поле payload — JSON-объект', 'CC_BAD_REQUEST')
            uploads = []
            for item in request.files.getlist('files'):
                if item is None or not str(item.filename or '').strip():
                    continue
                data = item.read()
                if data:
                    uploads.append({'name': item.filename, 'data': data, 'mime': item.mimetype})
            return payload, uploads
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise PartnerError('Тело запроса должно быть JSON-объектом', 'CC_BAD_REQUEST')
        return body, None

    def _int_arg(name, default, low, high):
        raw = (request.args.get(name) or '').strip()
        if not raw:
            return default
        try:
            return max(low, min(int(raw), high))
        except ValueError:
            return default

    # ── Справка и справочник ────────────────────────────────────────────────
    @bp.route('/ping', methods=['GET'])
    @guarded
    def cc_ping(key):
        payload = {'status': 'ok', 'key': key['name'], 'api_version': API_VERSION, 'events': list(EVENTS),
                   'limits': {'per_minute': per_minute}, 'email_codes': partner.email_configured()}
        return jsonify(payload), 'проверка ключа', None

    @bp.route('/catalog', methods=['GET'])
    @guarded
    def cc_catalog(key):
        document = partner.catalog()
        etag = '"%s"' % document['version']
        presented = str(request.headers.get('If-None-Match') or '')
        # Слой сжатия дописывает к ETag «-gzip» — сверяем по началу.
        if presented and document['version'] in presented:
            response = jsonify({})
            response.status_code = 304
            response.set_data(b'')
            response.headers['ETag'] = etag
            return response, 'справочник: не изменился', None
        response = jsonify(document)
        response.headers['ETag'] = etag
        response.headers['Cache-Control'] = 'private, no-cache'
        return response, 'справочник %s' % document['version'], None

    # ── Связи аккаунтов ─────────────────────────────────────────────────────
    @bp.route('/links', methods=['POST'])
    @guarded
    def cc_link_start(key):
        result = partner.start_link(key, _json_body())
        link = result['link']
        summary = ('связь уже действует: %s' if result.get('already_linked') else 'код связи для %s') \
            % link['external_user_id']
        response = jsonify(result)
        response.status_code = 200 if result.get('already_linked') else 201
        return response, summary, {'link_id': link['id'], 'email_sent': result['delivery'].get('email')}

    @bp.route('/links/<int:link_id>/confirm', methods=['POST'])
    @guarded
    def cc_link_confirm(key, link_id):
        body = _json_body()
        link = partner.confirm_link(key, link_id, body.get('code'))
        return jsonify({'link': link}), 'связь подтверждена: %s' % link['external_user_id'], {'link_id': link_id}

    @bp.route('/links', methods=['GET'])
    @guarded
    def cc_links(key):
        result = partner.links(key)
        return jsonify(result), 'связи: %d' % len(result['items']), None

    @bp.route('/links/<path:external_user_id>', methods=['GET'])
    @guarded
    def cc_link(key, external_user_id):
        result = partner.links(key, external_user_id)
        return jsonify(result), 'связь %s' % external_user_id, None

    @bp.route('/links/<path:external_user_id>', methods=['DELETE'])
    @guarded
    def cc_unlink(key, external_user_id):
        result = partner.unlink(key, external_user_id)
        return jsonify(result), 'связь снята: %s' % external_user_id, None

    # ── Запросы ─────────────────────────────────────────────────────────────
    @bp.route('/requests', methods=['POST'])
    @guarded
    def cc_request_create(key):
        payload, uploads = _payload_and_uploads()
        document, duplicate, delivery_error = partner.create_request(key, payload, uploads)
        body = {'request': document, 'duplicate': bool(duplicate)}
        if delivery_error:
            body['delivery_error'] = delivery_error
        response = jsonify(body)
        response.status_code = 200 if duplicate else 201
        summary = '%s запрос №%s' % ('повтор:' if duplicate else 'создан', document['id'])
        return response, summary, {'request_id': document['id'], 'external_id': document.get('external_id')}

    @bp.route('/requests', methods=['GET'])
    @guarded
    def cc_requests(key):
        result = partner.list_requests(
            key, status=(request.args.get('status') or '').strip() or None,
            author=(request.args.get('author_external_user_id') or '').strip() or None,
            chat_id=(request.args.get('chat_id') or '').strip() or None,
            updated_since=(request.args.get('updated_since') or '').strip() or None,
            cursor_token=(request.args.get('cursor') or '').strip() or None,
            limit=_int_arg('limit', 50, 1, 100))
        return jsonify(result), 'запросы: %d' % len(result['items']), None

    @bp.route('/requests/<int:request_id>', methods=['GET'])
    @guarded
    def cc_request(key, request_id):
        return jsonify({'request': partner.get_request(key, request_id)}), 'запрос №%d' % request_id, None

    @bp.route('/requests/external/<path:external_id>', methods=['GET'])
    @guarded
    def cc_request_external(key, external_id):
        document = partner.get_by_external(key, external_id)
        return jsonify({'request': document}), 'запрос по номеру %s' % external_id, None

    @bp.route('/requests/<int:request_id>/messages', methods=['POST'])
    @guarded
    def cc_request_message(key, request_id):
        payload, uploads = _payload_and_uploads()
        document, duplicate, delivery_error = partner.post_message(key, request_id, payload, uploads)
        body = {'request': document, 'duplicate': bool(duplicate)}
        if delivery_error:
            body['delivery_error'] = delivery_error
        response = jsonify(body)
        response.status_code = 200 if duplicate else 201
        return response, '%s в запрос №%d' % ('повтор сообщения' if duplicate else 'сообщение', request_id), None

    @bp.route('/requests/<int:request_id>/reopen', methods=['POST'])
    @guarded
    def cc_request_reopen(key, request_id):
        document = partner.reopen(key, request_id, _json_body())
        return jsonify({'request': document}), 'возврат в работу №%d' % request_id, None

    @bp.route('/requests/<int:request_id>/files/<int:message_id>', methods=['GET'])
    @guarded
    def cc_request_file(key, request_id, message_id):
        result = partner.request_file(key, request_id, message_id)
        if result.get('url'):
            return redirect(result['url'], code=302), 'файл %d/%d' % (request_id, message_id), None
        response = send_file(BytesIO(result['data']), mimetype=result.get('mime') or 'application/octet-stream',
                             as_attachment=True, download_name=card_files.safe_name(result.get('name')))
        return response, 'файл %d/%d (Telegram)' % (request_id, message_id), None

    @bp.route('/accounts/<kind>/<int:tez_id>/requests', methods=['GET'])
    @guarded
    def cc_account_requests(key, kind, tez_id):
        result = partner.account_requests(key, kind, tez_id)
        return jsonify(result), 'открытые по %s %d: %d' % (kind, tez_id, len(result['items'])), None

    # ── Обращения из чата без запроса (v1.1) ─────────────────────────────────
    @bp.route('/contacts/<path:external_id>', methods=['PUT'])
    @guarded
    def cc_contact_put(key, external_id):
        contact, created = partner.put_contact(key, external_id, _json_body())
        response = jsonify({'contact': contact, 'created': bool(created)})
        response.status_code = 201 if created else 200
        return response, '%s обращение %s' % ('новое' if created else 'обновлено', external_id), \
            {'card_id': contact['id'], 'reasons': len(contact['reasons'])}

    @bp.route('/contacts/<path:external_id>', methods=['GET'])
    @guarded
    def cc_contact_get(key, external_id):
        return jsonify({'contact': partner.get_contact(key, external_id)}), 'обращение %s' % external_id, None

    @bp.route('/contacts/<path:external_id>', methods=['DELETE'])
    @guarded
    def cc_contact_delete(key, external_id):
        return jsonify({'contact': partner.delete_contact(key, external_id)}), 'обращение удалено: %s' % external_id, None

    # ── Подписка на события ─────────────────────────────────────────────────
    def _subscription_public(item, stats=None):
        if not item:
            return None
        public = {field: item.get(field) for field in (
            'url', 'events', 'enabled', 'created_at', 'updated_at', 'last_delivered_at',
            'last_error', 'last_error_at', 'failures_in_row')}
        public['events'] = item.get('events') or list(EVENTS)
        if stats is not None:
            public['deliveries'] = stats
        return public

    def _signature_help():
        return {'header': partner_webhooks.SIGNATURE_HEADER, 'timestamp_header': partner_webhooks.TIMESTAMP_HEADER,
                'scheme': 'sha256=hex(hmac_sha256(secret, timestamp + "." + body))',
                'event_header': partner_webhooks.EVENT_HEADER, 'delivery_header': partner_webhooks.DELIVERY_HEADER}

    def _subscription(key_id):
        with db._get_cursor() as cursor:
            item = partner_webhooks.get_subscription(cursor, key_id, SCOPE)
            stats = partner_webhooks.delivery_stats(cursor, item['id']) if item else None
        return item, stats

    @bp.route('/webhook', methods=['GET'])
    @guarded
    def cc_webhook_get(key):
        item, stats = _subscription(key['id'])
        return jsonify({'subscription': _subscription_public(item, stats), 'events': list(EVENTS),
                        'signature': _signature_help()}), 'подписка: чтение', None

    @bp.route('/webhook', methods=['PUT'])
    @guarded
    def cc_webhook_put(key):
        body = _json_body()
        url, problem = partner_webhooks.validate_url(body.get('url'))
        if problem:
            raise PartnerError(problem, 'CC_BAD_REQUEST')
        secret, problem = partner_webhooks.normalize_secret(body.get('secret'))
        if problem:
            raise PartnerError(problem, 'CC_BAD_REQUEST')
        events, problem = partner_webhooks.normalize_events(body.get('events'), EVENTS)
        if problem:
            raise PartnerError(problem, 'CC_BAD_REQUEST')
        generated = secret is None
        if generated:
            secret = partner_webhooks.generate_secret()
        with db._get_cursor() as cursor:
            item = partner_webhooks.upsert_subscription(cursor, key['id'], SCOPE, url=url, secret=secret, events=events)
        # Новая подписка — справочник придёт событием на ближайшей сверке (раз в минуту).
        partner.forget_catalog(key['id'])
        payload = {'status': 'saved', 'subscription': _subscription_public(item), 'signature': _signature_help()}
        if generated:
            # Секрет выпустили мы — показывается один раз.
            payload['secret'] = secret
        return jsonify(payload), 'подписка на события: %s' % url, {'url': url, 'events': events or list(EVENTS)}

    @bp.route('/webhook', methods=['DELETE'])
    @guarded
    def cc_webhook_delete(key):
        with db._get_cursor() as cursor:
            deleted = partner_webhooks.delete_subscription(cursor, key['id'], SCOPE)
        if not deleted:
            raise PartnerError('Подписки нет', 'CC_NO_SUBSCRIPTION', 404)
        return jsonify({'status': 'deleted'}), 'подписка снята', None

    @bp.route('/webhook/deliveries', methods=['GET'])
    @guarded
    def cc_webhook_deliveries(key):
        with db._get_cursor() as cursor:
            item = partner_webhooks.get_subscription(cursor, key['id'], SCOPE)
            items = partner_webhooks.recent_deliveries(cursor, item['id'], _int_arg('limit', 50, 1, 200)) \
                if item else None
        if items is None:
            raise PartnerError('Подписки нет', 'CC_NO_SUBSCRIPTION', 404)
        return jsonify({'deliveries': items}), 'доставки: %d' % len(items), None

    @bp.route('/webhook/test', methods=['POST'])
    @guarded
    def cc_webhook_test(key):
        item, _stats = _subscription(key['id'])
        if not item:
            raise PartnerError('Подписки нет — сначала PUT /api/cc-requests/webhook', 'CC_NO_SUBSCRIPTION', 404)
        if not partner.ping(key['id']):
            raise PartnerError('Подписка выключена или ключу закрыта область — событие не отправлено',
                               'CC_SUBSCRIPTION_DISABLED', 409)
        return jsonify({'status': 'queued', 'event': partner_webhooks.PING_EVENT}), 'проверка приёмника', None

    return bp
