# -*- coding: utf-8 -*-
"""HTTP пульса телефона: ручка телефона и три ручки руководителя.

POST /api/operator/phone/heartbeat                 пульс iCORE Phone 3.22.73+ (раз в heartbeat_s секунд)
    {"device_id": "{GUID}", "machine": "RM87", "win_user": "s.ivanova", "version": "3.22.73",
     "claim": "open"|"resume"|null, "bye": false, "status": "outbound", "statuses": ["active", …],
     "in_call": false, "acks": [{"id": 12, "ok": true, "text": ""}]}
    → {"status": "success", "enabled": true, "heartbeat_s": 10, "replaced_devices": 0,
       ["superseded": {"machine": "RM12", "at": "…"},]
       "commands": [{"id": 12, "kind": "set_status"|"logout", "status": "break"|"", "by": "ФИО"}]}
    Чей пульс — решает токен (как у status_event), не тело. superseded — только у вытесненного компьютера
    (оператор открыл телефон на другом): этот выходит из аккаунта, не трогая статус (его ведёт тот компьютер).
    null нигде не шлётся: jsoncpp телефона считает null и объектом, и массивом.

GET  /api/phone_control/operators?ids=1,2,3        компьютеры операторов, которыми руководитель может управлять
POST /api/phone_control/commands                   {"user_id": 7, "kind": "set_status", "status": "break"}
                                                   | {"user_id": 7, "kind": "logout"}
GET  /api/phone_control/commands/<id>              чем кончилась команда

Окружение (читается на каждый запрос — меняется без выпуска телефона):
    ICORE_PHONE_CONTROL            0 — пульс выключен целиком: телефон спрашивает раз в 5 минут, команд нет,
                                   вытеснения нет, события статусов пускаются как раньше
    ICORE_PHONE_SINGLE_DEVICE      0 — «один компьютер» выключен: вход на втором компьютере первый не выкидывает
    ICORE_PHONE_HEARTBEAT_SEC      как часто телефон выходит на связь (10, 5…120)
    ICORE_PHONE_COMMAND_TTL_SEC    сколько команда ждёт телефон (120, 30…900)

Фабрика получает зависимости аргументами: обратный импорт из монолита был бы циклом.
"""
import logging
import os
from datetime import datetime, timezone

from flask import Blueprint, g, jsonify, request

from . import rules, schema, store

try:
    from zoneinfo import ZoneInfo
    _ALMATY = ZoneInfo('Asia/Almaty')
except Exception:  # noqa: BLE001 — нет базы поясов: то же смещение числом
    from datetime import timedelta
    _ALMATY = timezone(timedelta(hours=5))

log = logging.getLogger(__name__)

DEVICE_HEADER = 'X-ICore-Device'
PHONE_VERSION_HEADER = 'X-ICore-Phone-Version'
OPERATORS_LIMIT = 300


def _env_bool(name, default=True):
    raw = str(os.getenv(name, '')).strip().lower()
    if not raw:
        return default
    return raw not in ('0', 'false', 'no', 'off', 'нет')


def control_enabled():
    return _env_bool('ICORE_PHONE_CONTROL', True)


def single_device_enabled():
    return _env_bool('ICORE_PHONE_SINGLE_DEVICE', True)


def heartbeat_seconds():
    return rules.heartbeat_seconds(os.getenv('ICORE_PHONE_HEARTBEAT_SEC'))


def command_ttl_seconds():
    return rules.command_ttl_seconds(os.getenv('ICORE_PHONE_COMMAND_TTL_SEC'))


def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def _aware_event_at(event_at):
    """Момент события статуса: телефон шлёт наивное время Алматы."""
    if event_at is None:
        return None
    if getattr(event_at, 'tzinfo', None) is None:
        return event_at.replace(tzinfo=_ALMATY)
    return event_at


def device_gate(db, user_id, device_id, event_at=None):
    """Пускать ли запрос телефона с компьютера device_id (заголовок X-ICore-Device).

    → (True, None) — пускать; (False, строка компьютера) — оператор уже работает на другом компьютере, а этот
    вытеснен. Без заголовка (телефон до 3.22.73), без схемы, с выключенным рубильником и при любом сбое —
    пускать: защита от второго компьютера не должна стоить оператору событий статуса."""
    device_id = rules.clean_device_id(device_id)
    if not device_id or not control_enabled() or not single_device_enabled() or not schema.is_ready():
        return True, None
    try:
        with db._get_cursor() as cursor:
            row = store.device(cursor, user_id, device_id)
    except Exception:  # noqa: BLE001
        log.exception('Пульс телефона: проверка компьютера %s у %s не удалась — запрос пропущен', device_id, user_id)
        return True, None
    if rules.event_allowed(row, _aware_event_at(event_at)):
        return True, None
    return False, row


def replaced_payload(row):
    """Тело ответа 409 для запроса вытесненного компьютера."""
    return {
        "error": "device_replaced",
        "message": "Оператор работает в iCORE Phone на другом компьютере%s" % (
            (' (%s)' % row.get('superseded_by')) if row and row.get('superseded_by') else ''),
    }


def _command_public(command, now, names=None):
    if not command:
        return None
    names = names or {}
    return {
        'id': command['id'],
        'user_id': command['user_id'],
        'kind': command['kind'],
        'status': command['status'] or None,
        'label': rules.describe_command(command['kind'], command['status']),
        'state': rules.command_state(command, now),
        'text': command.get('result_text') or '',
        'by': names.get(command.get('created_by')) or '',
        'created_at': _iso(command.get('created_at')),
        'delivered_at': _iso(command.get('delivered_at')),
        'done_at': _iso(command.get('done_at')),
    }


def _device_public(device, now, heartbeat_sec):
    if not device:
        return None
    last_seen = device.get('last_seen_at')
    return {
        'device_id': device['device_id'],
        'machine': device.get('machine') or '',
        'version': device.get('phone_version') or '',
        'status': device.get('status') or None,
        'status_label': rules.STATUS_LABELS.get(device.get('status') or '', ''),
        'statuses': device.get('statuses') or [],
        'in_call': bool(device.get('in_call')),
        'online': rules.is_online(last_seen, now, heartbeat_sec),
        'active': rules.is_active(device),
        'last_seen_at': _iso(last_seen),
        'last_seen_s': int(max(0, (now - last_seen).total_seconds())) if last_seen else None,
        'superseded_by': device.get('superseded_by') or '',
        'logged_out': device.get('logged_out_at') is not None,
    }


def build_phone_control_blueprints(*, db, require_api_key, preflight, resolve_requester, can_control,
                                   allowed_ids=None):
    """can_control(requester_id, requester, user_id) → bool: вправе ли руководитель управлять телефоном
    оператора (глобальный админ, глава отдела оператора, СВ отдела оператора — решает монолит);
    allowed_ids(requester_id, requester, ids) → множество — то же пачкой (список табло — одним запросом)."""
    if allowed_ids is None:
        def allowed_ids(requester_id, requester, ids):
            return {user_id for user_id in ids if can_control(requester_id, requester, user_id)}
    phone_bp = Blueprint('phone_control_phone', __name__, url_prefix='/api/operator/phone')
    admin_bp = Blueprint('phone_control_admin', __name__, url_prefix='/api/phone_control')

    def _requester():
        requester_id, requester, error = resolve_requester()
        if error:
            message, status = error
            return None, None, (jsonify({"error": message}), status)
        return requester_id, requester, None

    @phone_bp.route('/heartbeat', methods=['POST', 'OPTIONS'])
    @require_api_key
    def heartbeat():
        if request.method == 'OPTIONS':
            return preflight()
        requester_id, _requester_row, error = _requester()
        if error:
            return error
        if not control_enabled():
            return jsonify({"status": "success", "enabled": False, "heartbeat_s": rules.HEARTBEAT_DISABLED_SEC,
                            "commands": []}), 200
        data = request.get_json(silent=True) or {}
        device_id = rules.clean_device_id(data.get('device_id') or request.headers.get(DEVICE_HEADER))
        if not device_id:
            return jsonify({"error": "device_id — идентификатор компьютера (GUID)"}), 400
        if not schema.ensure_schema(db):
            return jsonify({"error": "Пульс телефона временно недоступен"}), 503
        heartbeat_sec = heartbeat_seconds()
        claim = rules.clean_claim(data.get('claim'))
        version = rules.clean_text(data.get('version') or request.headers.get(PHONE_VERSION_HEADER),
                                   rules.TEXT_LIMITS['version'])
        try:
            with db._get_cursor() as cursor:
                result = store.beat(
                    cursor, user_id=requester_id, device_id=device_id,
                    machine=rules.clean_text(data.get('machine'), rules.TEXT_LIMITS['machine']),
                    win_user=rules.clean_text(data.get('win_user'), rules.TEXT_LIMITS['win_user']),
                    version=version, session_id=str(getattr(g, 'auth_session_id', '') or ''),
                    status=rules.clean_status(data.get('status')) or '',
                    statuses=rules.clean_statuses(data.get('statuses')),
                    in_call=bool(data.get('in_call')), claim=claim, bye=bool(data.get('bye')),
                    exclusive=single_device_enabled(), online_sec=rules.online_window_seconds(heartbeat_sec))
                acks = rules.parse_acks(data.get('acks'))
                if acks:
                    store.apply_acks(cursor, requester_id, acks)
                device = result['device']
                superseded = None
                commands = []
                if device and device.get('superseded_at') is not None:
                    superseded = {"machine": device.get('superseded_by') or '', "at": _iso(device['superseded_at'])}
                elif not data.get('bye'):
                    commands = store.take_commands(cursor, requester_id, device_id)
                names = store.user_names(cursor, [c.get('created_by') for c in commands])
        except Exception:  # noqa: BLE001
            log.exception('Пульс телефона: пульс сотрудника %s не записан', requester_id)
            return jsonify({"error": "Пульс телефона временно недоступен"}), 503
        if claim and result.get('superseded'):
            log.info('Пульс телефона: сотрудник %s открыл телефон на %s — вытеснены: %s', requester_id,
                     device.get('machine') or device_id,
                     ', '.join(d.get('machine') or d.get('device_id') for d in result['superseded']))
        if result.get('lost'):
            log.info('Пульс телефона: сотрудник %s — перезапуск телефона на %s уступил рабочему компьютеру %s',
                     requester_id, device.get('machine') or device_id, result['lost'])
        for command in commands:
            log.info('Пульс телефона: команда %s («%s») отдана телефону сотрудника %s', command['id'],
                     rules.describe_command(command['kind'], command['status']), requester_id)
        payload = {
            "status": "success",
            "enabled": True,
            "heartbeat_s": heartbeat_sec,
            "replaced_devices": len(result.get('superseded') or []),
            "commands": [{"id": c['id'], "kind": c['kind'], "status": c['status'] or ""} for c in commands],
        }
        for item, command in zip(payload["commands"], commands):
            item["by"] = names.get(command.get('created_by')) or ''
        # Ключ — только когда компьютер вытеснен. null не шлём: jsoncpp телефона считает null объектом
        # (isObject() истинно и для null), и старый разбор принял бы его за «вас вытеснили».
        if superseded:
            payload["superseded"] = superseded
        return jsonify(payload), 200

    @admin_bp.route('/operators', methods=['GET', 'OPTIONS'])
    @require_api_key
    def operators():
        if request.method == 'OPTIONS':
            return preflight()
        requester_id, requester, error = _requester()
        if error:
            return error
        try:
            ids = [int(part) for part in str(request.args.get('ids') or '').split(',') if part.strip()]
        except ValueError:
            return jsonify({"error": "ids — номера сотрудников через запятую"}), 400
        ids = list(dict.fromkeys(ids))[:OPERATORS_LIMIT]
        permitted = allowed_ids(requester_id, requester, ids) or set()
        allowed = [user_id for user_id in ids if user_id in permitted]
        heartbeat_sec = heartbeat_seconds()
        base = {"enabled": control_enabled(), "heartbeat_s": heartbeat_sec,
                "statuses": [{"code": code, "label": rules.STATUS_LABELS[code]} for code in rules.COMMANDABLE]}
        if not allowed or not control_enabled():
            return jsonify(dict(base, operators=[])), 200
        if not schema.ensure_schema(db):
            return jsonify({"error": "Пульс телефона временно недоступен"}), 503
        with db._get_cursor() as cursor:
            now = store.db_now(cursor)
            devices = store.devices_for(cursor, allowed)
            last = store.last_commands(cursor, allowed)
            names = store.user_names(cursor, [c.get('created_by') for c in last.values()])
        out = []
        for user_id in allowed:
            device = rules.pick_device(devices.get(user_id), now, heartbeat_sec)
            out.append({
                "user_id": user_id,
                "device": _device_public(device, now, heartbeat_sec),
                "devices_today": len(devices.get(user_id) or []),
                "last_command": _command_public(last.get(user_id), now, names),
            })
        return jsonify(dict(base, operators=out)), 200

    @admin_bp.route('/commands', methods=['POST', 'OPTIONS'])
    @require_api_key
    def create_command():
        if request.method == 'OPTIONS':
            return preflight()
        requester_id, requester, error = _requester()
        if error:
            return error
        if not control_enabled():
            return jsonify({"error": "Управление телефонами выключено"}), 503
        data = request.get_json(silent=True) or {}
        try:
            user_id = int(data.get('user_id'))
        except (TypeError, ValueError):
            return jsonify({"error": "user_id — номер сотрудника"}), 400
        kind = str(data.get('kind') or '').strip()
        if kind not in rules.KINDS:
            return jsonify({"error": "kind — set_status или logout"}), 400
        status = None
        if kind == rules.KIND_SET_STATUS:
            status = rules.clean_status(data.get('status'))
            if status not in rules.COMMANDABLE:
                return jsonify({"error": "Такой статус удалённо не ставится"}), 400
        if not can_control(requester_id, requester, user_id):
            return jsonify({"error": "Нет прав управлять телефоном этого сотрудника"}), 403
        if not schema.ensure_schema(db):
            return jsonify({"error": "Пульс телефона временно недоступен"}), 503
        heartbeat_sec = heartbeat_seconds()
        with db._get_cursor() as cursor:
            now = store.db_now(cursor)
            device = rules.pick_device(store.devices_for(cursor, [user_id]).get(user_id), now, heartbeat_sec)
            if not device:
                return jsonify({"error": "Телефон оператора ещё не обновлён до версии с удалённым управлением — "
                                         "обновится сам при входе или в течение нескольких часов"}), 409
            if not rules.is_active(device) or not rules.is_online(device.get('last_seen_at'), now, heartbeat_sec):
                return jsonify({"error": "Телефон оператора сейчас не на связи — команда не дойдёт"}), 409
            statuses = device.get('statuses') or []
            if status and status != 'offline' and statuses and status not in statuses:
                return jsonify({"error": "У оператора нет статуса «%s»" % rules.STATUS_LABELS[status]}), 400
            command = store.create_command(cursor, user_id=user_id, device_id=device['device_id'], kind=kind,
                                           status=status, created_by=requester_id, ttl_sec=command_ttl_seconds())
            names = store.user_names(cursor, [requester_id])
        log.info('Пульс телефона: %s отдал команду %s («%s») телефону сотрудника %s на %s', requester_id,
                 command['id'], rules.describe_command(kind, status), user_id, device.get('machine') or '?')
        return jsonify({"status": "success", "command": _command_public(command, now, names),
                        "device": _device_public(device, now, heartbeat_sec)}), 200

    @admin_bp.route('/commands/<int:command_id>', methods=['GET', 'OPTIONS'])
    @require_api_key
    def command_status(command_id):
        if request.method == 'OPTIONS':
            return preflight()
        requester_id, requester, error = _requester()
        if error:
            return error
        if not schema.ensure_schema(db):
            return jsonify({"error": "Пульс телефона временно недоступен"}), 503
        with db._get_cursor() as cursor:
            now = store.db_now(cursor)
            command = store.command(cursor, command_id)
            if command and can_control(requester_id, requester, command['user_id']):
                names = store.user_names(cursor, [command.get('created_by')])
            else:
                command = None
        if not command:
            return jsonify({"error": "Команда не найдена"}), 404
        return jsonify({"status": "success", "command": _command_public(command, now, names)}), 200

    return [phone_bp, admin_bp]
