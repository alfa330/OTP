# -*- coding: utf-8 -*-
"""HTTP «Чатов Тез»: приём вебхука ChatApp и его подключение.

    POST /api/chatapp/webhook/<секрет>   события ChatApp (message, messageStatus, messageDestroy).
                                         Без входа: подписи у ChatApp нет, доступ — секрет пути (как у
                                         Wazzup). Пустой POST — проверка адреса при подключении: 200.
    GET  /api/tez_chats/webhook          состояние: подключён ли вебхук, когда было последнее событие,
                                         сторож и загрузка истории (супер-админ, глава и СВ Тез КЦ)
    POST /api/tez_chats/webhook          подключить вебхук ChatApp на этот сервер (только супер-админ);
                                         {"rotate": true} — с новым секретом пути (прежний сразу недействителен)

Подключение — только руками и только супер-админом: адрес вебхука у приложения ChatApp один на
линию, и dev-сервер с теми же доступами, подключившись сам, увёл бы события у прода.

ChatApp ждёт ответ 4 секунды и после второй неудачи событие выбрасывает — приёмник только пишет
в базу и отвечает; всё медленное (шаблоны, имена) — из кэша процесса. В журнал — коды и счётчики.
"""

import hmac
import logging
import threading
import time
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request

from . import store, sync

logger = logging.getLogger(__name__)

WEBHOOK_EVENTS = ('message', 'messageStatus', 'messageDestroy')
SECRET_TTL_SECONDS = 60
# Не совпал секрет — перечитать его из базы, но не чаще этого: после смены секрета (или первого
# подключения) другой под иначе минуту отвечал бы ChatApp 404 — и на пробный POST подключения, и на события.
SECRET_REFRESH_ON_MISS_SECONDS = 5


class _SecretCache:
    def __init__(self, ttl=SECRET_TTL_SECONDS, clock=time.monotonic):
        self.ttl, self.clock = ttl, clock
        self.value, self.at = None, None
        self.lock = threading.Lock()

    def get(self, db):
        with self.lock:
            if self.at is not None and self.clock() - self.at < self.ttl:
                return self.value
        with db._get_cursor() as cursor:
            value = store.webhook_secret(cursor)
        with self.lock:
            self.value, self.at = value, self.clock()
        return value

    def reset(self):
        with self.lock:
            self.value, self.at = None, None

    def matches(self, db, token):
        """Совпадает ли секрет пути. Не совпал, а прочитан давно (секрет могли сменить на другом поде) —
        перечитать один раз; чаще SECRET_REFRESH_ON_MISS_SECONDS базу на чужие адреса не дёргаем."""
        token = str(token or '')
        value = self.get(db)
        if value and hmac.compare_digest(token, value):
            return True
        with self.lock:
            current = self.value
            fresh = self.at is not None and self.clock() - self.at < SECRET_REFRESH_ON_MISS_SECONDS
        # Соседний запрос мог перечитать секрет, пока мы сверялись со старым: «свежий» кэш — уже новое
        # значение (18.12.2026: два пробных POST ChatApp в одну миллисекунду — 200 и 404).
        if current and current != value and hmac.compare_digest(token, current):
            return True
        if fresh:
            return False
        self.reset()
        value = self.get(db)
        return bool(value) and hmac.compare_digest(token, value)


_secret = _SecretCache()
_seen_lock = threading.Lock()
_seen_written_at = [0.0]


def _note_event(db):
    """Отметка «вебхук жив» — не чаще раза в минуту (экран состояния показывает её)."""
    now = time.monotonic()
    with _seen_lock:
        if now - _seen_written_at[0] < 60:
            return
        _seen_written_at[0] = now
    try:
        with db._get_cursor() as cursor:
            store.set_mark(cursor, store.MARK_WEBHOOK_AT, datetime.now(timezone.utc).isoformat())
    except Exception:  # noqa: BLE001
        logger.warning('Чаты Тез: отметка вебхука не записана', exc_info=True)


def build_tez_chats_blueprint(*, db, require_api_key, preflight, viewer_guard, super_admin_guard,
                              public_origin, wake_voice=None):
    """viewer_guard() -> (user_id, error) — кто видит «Чаты Тез» целиком; super_admin_guard() — то же
    для супер-админа; public_origin() — адрес этого API снаружи (как его видит ChatApp)."""
    bp = Blueprint('tez_chats', __name__)
    try:
        sync.ensure_schema(db)
    except Exception:  # noqa: BLE001 — без таблиц приёмник ответит 404, сторож заведёт их сам
        logger.exception('Чаты Тез: таблицы раздела не заведены при старте')

    @bp.route('/api/chatapp/webhook/<token>', methods=['POST'])
    def chatapp_webhook(token):
        try:
            known = _secret.matches(db, token)
        except Exception:  # noqa: BLE001
            logger.warning('Чаты Тез: секрет вебхука не прочитан', exc_info=True)
            return jsonify({"error": "unavailable"}), 503
        if not known:
            return jsonify({"error": "not found"}), 404
        raw = request.get_data(cache=True)
        if not raw or not raw.strip():
            # Проверка адреса при подключении: ChatApp шлёт пустой POST и ждёт 2xx.
            return jsonify({"ok": True}), 200
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "bad request"}), 400
        if not sync.is_configured():
            return jsonify({"ok": True, "ignored": "not_configured"}), 200
        try:
            result = sync.handle_event(db, payload, sync.source(db))
        except Exception as error:  # noqa: BLE001 — в тексте ошибки драйвера бывают строки сообщений
            logger.error('Чаты Тез: вебхук ChatApp не записан (%s)', type(error).__name__)
            return jsonify({"error": "internal"}), 500
        _note_event(db)
        if wake_voice is not None and _has_audio(payload):
            try:
                wake_voice()
            except Exception:  # noqa: BLE001
                pass
        return jsonify({"ok": True, **result}), 200

    @bp.route('/api/tez_chats/webhook', methods=['GET', 'POST', 'OPTIONS'])
    @require_api_key
    def tez_chats_webhook_state():
        if request.method == 'OPTIONS':
            return preflight()
        if request.method == 'POST':
            _user_id, error = super_admin_guard()
            if error:
                return error
            return _connect()
        _user_id, error = viewer_guard()
        if error:
            return error
        return jsonify(_state())

    def _state():
        with db._get_cursor() as cursor:
            marks = store.get_marks(cursor)
        return {
            'configured': sync.is_configured(),
            'syncEnabled': sync.is_enabled(),
            'webhookConnected': bool(marks.get(store.MARK_WEBHOOK_URL)),
            'webhookLastEventAt': marks.get(store.MARK_WEBHOOK_AT),
            'backfillDone': marks.get(store.MARK_BACKFILL_DONE) == '1',
            'pollSeconds': sync.poll_seconds(),
        }

    def _connect():
        if not sync.is_configured():
            return jsonify({"error": "Нет доступов ChatApp (CHATAPP_EMAIL, CHATAPP_PASSWORD, CHATAPP_APP_ID)"}), 409
        rotate = bool((request.get_json(silent=True) or {}).get('rotate')) if request.is_json else False
        with db._get_cursor() as cursor:
            # rotate — новый секрет пути: прежний адрес сразу перестаёт принимать события (переподключение
            # после того, как адрес мог попасть в чужие руки).
            secret = store.rotate_webhook_secret(cursor) if rotate else store.webhook_secret(cursor, create=True)
        _secret.reset()
        url = f"{public_origin().rstrip('/')}/api/chatapp/webhook/{secret}"
        src = sync.source(db)
        done, failed = [], []
        for license_id, messenger_type in src.licenses():
            path = f'/v1/licenses/{int(license_id)}/messengers/{messenger_type}/callbackUrl'
            try:
                status, body = _put(src.client, path, {'events': list(WEBHOOK_EVENTS), 'url': url})
            except Exception as error:  # noqa: BLE001
                failed.append({'licenseId': license_id, 'error': type(error).__name__})
                continue
            if body.get('success'):
                done.append(license_id)
            else:
                err = body.get('error') if isinstance(body.get('error'), dict) else {}
                failed.append({'licenseId': license_id, 'error': str(err.get('message') or status)[:200]})
        if done:
            with db._get_cursor() as cursor:
                # Адрес — без секрета: экран показывает, куда смотрит вебхук, а не ключ.
                store.set_mark(cursor, store.MARK_WEBHOOK_URL, f"{public_origin().rstrip('/')}/api/chatapp/webhook/…")
        logger.info('Чаты Тез: вебхук ChatApp подключён на линиях %s, отказ %s', done, len(failed))
        return jsonify({'connected': done, 'failed': failed, 'rotated': rotate, **_state()}), (200 if done else 502)

    return bp


def _put(client, path, body):
    """PUT в API ChatApp с повтором протухшего токена (у клиента PUT нет)."""
    token = client.access_token()
    for retry in (True, False):
        response = client.session.put(f'{client.api_url}{path}', json=body,
                                      headers={'Authorization': token, 'Lang': 'ru'}, timeout=30)
        try:
            data = response.json() or {}
        except ValueError:
            data = {}
        error = data.get('error') if isinstance(data.get('error'), dict) else {}
        if not data.get('success') and error.get('code') == 'ApiInvalidTokenError' and retry:
            token = client.access_token(force_new=True)
            continue
        return response.status_code, data
    return response.status_code, data


def _has_audio(payload):
    meta = payload.get('meta') if isinstance(payload.get('meta'), dict) else {}
    if meta.get('type') != 'message':
        return False
    return any(isinstance(item, dict) and str(item.get('type') or '') in ('audio', 'voice')
               for item in (payload.get('data') or []))
