# -*- coding: utf-8 -*-
"""HTTP связи iCORE Phone с сервером: сверка и живой канал телефона, три ручки руководителя.

Владелец 03.12.2026: опрос раз в 10 с заменён постоянным каналом («Пуш но максимально безопасный вариант,
самый безопасный»). Телефон не спрашивает сервер по кругу — он держит один поток и спрашивает, только когда
поток его разбудил:

POST /api/operator/phone/sync                       сверка iCORE Phone: при запуске и входе (заявка), по тычку
                                                    канала, с итогом команды, при смене набора статусов
    {"device_id": "{GUID}", "machine": "RM87", "win_user": "s.ivanova", "version": "3.22.75",
     "claim": "open"|"resume"|null, "bye": false, "status": "outbound", "statuses": ["active", …],
     "in_call": false, "acks": [{"id": 12, "ok": true, "text": ""}]}
    → {"status": "success", "enabled": true, "poll_s": 60, "replaced_devices": 0,
       ["stream": {"path": "/api/notifications/stream?client=icore-phone", "hb_s": 25, "max_s": 600},]
       ["superseded": {"machine": "RM12", "at": "…", "age_s": 4},] ["reassert": true,]
       "commands": [{"id": 12, "kind": "set_status"|"logout", "status": "break"|"", "by": "ФИО"}]}
    Чей запрос — решает токен (как у status_event), не тело. superseded — только у вытесненного компьютера
    (оператор открыл телефон на другом): этот выходит из аккаунта, не трогая статус (его ведёт тот компьютер).
    reassert — только у рабочего: другой компьютер оператора только что трогал общую линию и presence (проснулся
    вытесненным, перезапуск уступил) — повторить регистрацию и статус. stream — где держать живой канал; нет
    ключа (канал выключен) — телефон сверяется сам раз в poll_s секунд. Рубильник ICORE_PHONE_CONTROL=0 —
    {"enabled": false, "poll_s": 300}: заявка и выход записываются без вытеснения, команд и канала нет.
    null нигде не шлётся: jsoncpp телефона считает null и объектом, и массивом.

GET /api/notifications/stream?client=icore-phone    живой канал (build_phone_stream; путь колокола — на проде
    только он из подходящих ведёт на поды realtime). Заголовки X-ICore-Device и Authorization. События:
    hello {"v":1,"hb_s":25,"max_s":600} — первым; sync — «спроси /sync»; bye — сервер закрывает поток (предел
    жизни, тот же компьютер открыл новый), переподключиться; комментарий раз в hb_s — живость.

GET  /api/phone_control/operators?ids=1,2,3        компьютеры операторов, которыми руководитель может управлять
POST /api/phone_control/commands                   {"user_id": 7, "kind": "set_status", "status": "break"}
                                                   | {"user_id": 7, "kind": "logout"}
GET  /api/phone_control/commands/<id>              чем кончилась команда

Окружение (читается на каждый запрос — меняется без выпуска телефона):
    ICORE_PHONE_CONTROL            0 — всё выключено: телефон спрашивает раз в 5 минут, команд нет,
                                   вытеснения нет, события статусов пускаются как раньше
    ICORE_PHONE_SINGLE_DEVICE      0 — «один компьютер» выключен: вход на втором компьютере первый не выкидывает
    ICORE_PHONE_STREAM             0 — живой канал не предлагается: телефоны сверяются сами раз в poll_s
                                   (откат на опрос без выпуска телефона)
    ICORE_PHONE_POLL_SEC           запасной опрос телефона без канала (60, 30…600)
    ICORE_PHONE_COMMAND_TTL_SEC    сколько команда ждёт телефон (120, 30…900)

Фабрика получает зависимости аргументами: обратный импорт из монолита был бы циклом.
"""
import json
import logging
import os
import time
import uuid
from datetime import datetime, timezone

from flask import Blueprint, Response, g, jsonify, request

from . import live, rules, schema, store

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
# Развилка в notifications/routes.py: поток телефона живёт на пути колокола (см. live.py).
STREAM_CLIENT = 'icore-phone'
STREAM_PATH = '/api/notifications/stream?client=' + STREAM_CLIENT


def _env_bool(name, default=True):
    raw = str(os.getenv(name, '')).strip().lower()
    if not raw:
        return default
    return raw not in ('0', 'false', 'no', 'off', 'нет')


def control_enabled():
    return _env_bool('ICORE_PHONE_CONTROL', True)


def single_device_enabled():
    return _env_bool('ICORE_PHONE_SINGLE_DEVICE', True)


def stream_enabled():
    return _env_bool('ICORE_PHONE_STREAM', True)


def poll_seconds():
    return rules.poll_seconds(os.getenv('ICORE_PHONE_POLL_SEC'))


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
    вытеснен. Без заголовка (телефон без связи с сервером), без схемы, с выключенным рубильником и при любом
    сбое — пускать: защита от второго компьютера не должна стоить оператору событий статуса."""
    device_id = rules.clean_device_id(device_id)
    if not device_id or not control_enabled() or not single_device_enabled() or not schema.is_ready():
        return True, None
    try:
        with db._get_cursor() as cursor:
            row = store.device(cursor, user_id, device_id)
    except Exception:  # noqa: BLE001
        log.exception('Связь телефона: проверка компьютера %s у %s не удалась — запрос пропущен', device_id, user_id)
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


def _device_public(device, now, poll_sec):
    """Компьютер для руководителя. Текущего статуса и «в разговоре» здесь нет: телефон не шлёт их по кругу,
    и снимок последней сверки врал бы — статус руководитель видит на самом табло."""
    if not device:
        return None
    last_seen = device.get('last_seen_at')
    return {
        'device_id': device['device_id'],
        'machine': device.get('machine') or '',
        'version': device.get('phone_version') or '',
        'statuses': device.get('statuses') or [],
        'online': rules.is_online(device, now, poll_sec),
        # Канал открыт: команда дойдёт за секунды. Иначе телефон сам сверяется раз в poll_s.
        'live': rules.stream_open_now(device, now),
        'active': rules.is_active(device),
        'last_seen_at': _iso(last_seen),
        'last_seen_s': int(max(0, (now - last_seen).total_seconds())) if last_seen else None,
        'superseded_by': device.get('superseded_by') or '',
        'logged_out': device.get('logged_out_at') is not None,
    }


def _stream_offer(stream_available):
    if not (stream_available and stream_enabled()):
        return None
    return {"path": STREAM_PATH, "hb_s": live.HEARTBEAT_SECONDS, "max_s": live.STREAM_MAX_SECONDS}


def build_phone_stream(*, db, resolve_requester, listen_connect=None, stream_limit=300):
    """Живой канал телефона — обработчик для развилки notifications/routes.py (?client=icore-phone).

    Безопасность прода прежде всего: места свои (stream_limit на процесс, сверх — 503 и Retry-After), второй
    поток того же компьютера в процессе закрывает первый, цикл переподключения одного компьютера — 429,
    предел жизни потока — live.STREAM_MAX_SECONDS. База — только на открытии и закрытии потока."""

    def _refuse(code, status, retry_after, text):
        response = jsonify({"error": text, "code": code})
        if retry_after:
            response.headers['Retry-After'] = str(int(retry_after))
        return response, status

    def phone_stream():
        if listen_connect is None or not control_enabled() or not stream_enabled():
            return _refuse('PHONE_STREAM_OFF', 503, 600, 'Живой канал телефонов выключен')
        requester_id, _requester_row, error = resolve_requester()
        if error:
            message, status = error
            return jsonify({"error": message}), status
        device_id = rules.clean_device_id(request.headers.get(DEVICE_HEADER))
        if not device_id:
            return jsonify({"error": "Нет заголовка X-ICore-Device — идентификатора компьютера"}), 400
        if not schema.ensure_schema(db):
            return _refuse('PHONE_STREAM_UNAVAILABLE', 503, 60, 'Живой канал телефонов временно недоступен')
        user_id = int(requester_id)
        live.ensure_listener(listen_connect)
        generation, refused = live.open_stream(user_id, device_id, stream_limit)
        if refused == 'busy':
            log.warning('Канал телефонов: места процесса кончились (%s) — %s/%s подождёт', stream_limit, user_id,
                        device_id)
            return _refuse('PHONE_STREAM_BUSY', 503, 60, 'Все места живого канала заняты')
        if refused:
            return _refuse('PHONE_STREAM_TOO_OFTEN', 429, 5, 'Поток этого компьютера открывается слишком часто')
        stream_id = uuid.uuid4().hex
        # Курсор — ДО записи открытия: тычок, пришедший между проверкой «ждёт ли команда» и ожиданием, не
        # потеряется — он окажется в кольце после курсора.
        start_seq = live.current_seq()
        try:
            with db._get_cursor() as cursor:
                opened = store.stream_open(cursor, user_id, device_id, stream_id)
        except Exception:  # noqa: BLE001
            live.close_stream(user_id, device_id, generation)
            log.exception('Канал телефонов: открытие потока %s/%s не записано', user_id, device_id)
            return _refuse('PHONE_STREAM_UNAVAILABLE', 503, 60, 'Живой канал телефонов временно недоступен')

        hello = json.dumps({"v": 1, "hb_s": live.HEARTBEAT_SECONDS, "max_s": live.STREAM_MAX_SECONDS},
                           separators=(',', ':'))

        def generate():
            yield 'event: hello\ndata: %s\n\n' % hello
            if opened.get('sync'):
                yield 'event: sync\ndata: {}\n\n'
            cursor_seq = start_seq
            deadline = time.monotonic() + live.STREAM_MAX_SECONDS
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    yield 'event: bye\ndata: {"reason":"lifetime"}\n\n'
                    return
                poked, alive, cursor_seq = live.wait_for_poke(
                    cursor_seq, user_id, device_id, generation, min(live.HEARTBEAT_SECONDS, remaining))
                if not alive:
                    yield 'event: bye\ndata: {"reason":"replaced"}\n\n'
                    return
                if poked:
                    yield 'event: sync\ndata: {}\n\n'
                else:
                    yield ': hb %d\n\n' % int(time.time())

        def on_close():
            live.close_stream(user_id, device_id, generation)
            try:
                with db._get_cursor() as cursor:
                    store.stream_close(cursor, user_id, device_id, stream_id)
            except Exception:  # noqa: BLE001
                log.warning('Канал телефонов: закрытие потока %s/%s не записано', user_id, device_id,
                            exc_info=True)

        response = Response(generate(), mimetype='text/event-stream')
        response.headers['Cache-Control'] = 'no-cache'
        response.headers['X-Accel-Buffering'] = 'no'
        # Место и отметка закрытия — на закрытии ответа: у ни разу не прочитанного генератора finally не
        # выполнился бы (как у колокола).
        response.call_on_close(on_close)
        return response

    return phone_stream


def build_phone_control_blueprints(*, db, require_api_key, preflight, resolve_requester, can_control,
                                   allowed_ids=None, stream_available=False):
    """can_control(requester_id, requester, user_id) → bool: вправе ли руководитель управлять телефоном
    оператора (глобальный админ, глава отдела оператора, СВ отдела оператора — решает монолит);
    allowed_ids(requester_id, requester, ids) → множество — то же пачкой (список табло — одним запросом);
    stream_available — у процесса есть соединение для LISTEN (живой канал можно предлагать телефонам)."""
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

    @phone_bp.route('/sync', methods=['POST', 'OPTIONS'])
    @require_api_key
    def sync():
        if request.method == 'OPTIONS':
            return preflight()
        requester_id, _requester_row, error = _requester()
        if error:
            return error
        enabled = control_enabled()
        data = request.get_json(silent=True) or {}
        device_id = rules.clean_device_id(data.get('device_id') or request.headers.get(DEVICE_HEADER))
        if not device_id:
            if not enabled:
                return jsonify({"status": "success", "enabled": False, "poll_s": rules.POLL_DISABLED_SEC,
                                "commands": []}), 200
            return jsonify({"error": "device_id — идентификатор компьютера (GUID)"}), 400
        if not schema.ensure_schema(db):
            return jsonify({"error": "Связь телефона временно недоступна"}), 503
        poll_sec = poll_seconds() if enabled else rules.POLL_DISABLED_SEC
        claim = rules.clean_claim(data.get('claim'))
        version = rules.clean_text(data.get('version') or request.headers.get(PHONE_VERSION_HEADER),
                                   rules.TEXT_LIMITS['version'])
        try:
            with db._get_cursor() as cursor:
                result = store.sync(
                    cursor, user_id=requester_id, device_id=device_id,
                    machine=rules.clean_text(data.get('machine'), rules.TEXT_LIMITS['machine']),
                    win_user=rules.clean_text(data.get('win_user'), rules.TEXT_LIMITS['win_user']),
                    version=version, session_id=str(getattr(g, 'auth_session_id', '') or ''),
                    status=rules.clean_status(data.get('status')) or '',
                    statuses=rules.clean_statuses(data.get('statuses')),
                    in_call=bool(data.get('in_call')), claim=claim, bye=bool(data.get('bye')),
                    # Рубильник выключен — заявку и выход всё равно записываем, но никого не вытесняем: иначе
                    # после включения рабочие телефоны оставались бы «не заявленными» или «вытесненными»
                    # прошлым днём и выходили бы посреди смены (разбор 03.12.2026).
                    exclusive=enabled and single_device_enabled(), poll_sec=poll_sec)
                acks = rules.parse_acks(data.get('acks'))
                if acks:
                    store.apply_acks(cursor, requester_id, acks)
                device = result['device']
                superseded = None
                commands = []
                if not enabled:
                    pass  # ни вытеснения, ни команд, ни канала
                elif device and device.get('superseded_at') is not None:
                    # age_s — сколько секунд назад вытеснен, по часам базы (часы компьютера могут врать): телефон
                    # в режиме автодозвона при свежем вытеснении ещё и выходит из FOP2 номера автодозвона.
                    age = (store.db_now(cursor) - device['superseded_at']).total_seconds()
                    superseded = {"machine": device.get('superseded_by') or '', "at": _iso(device['superseded_at']),
                                  "age_s": int(max(0, age))}
                elif not data.get('bye'):
                    commands = store.take_commands(cursor, requester_id, device_id)
                names = store.user_names(cursor, [c.get('created_by') for c in commands])
        except Exception:  # noqa: BLE001
            log.exception('Связь телефона: сверка сотрудника %s не записана', requester_id)
            return jsonify({"error": "Связь телефона временно недоступна"}), 503
        if claim and result.get('superseded'):
            log.info('Связь телефона: сотрудник %s открыл телефон на %s — вытеснены: %s', requester_id,
                     device.get('machine') or device_id,
                     ', '.join(d.get('machine') or d.get('device_id') for d in result['superseded']))
        if result.get('lost'):
            log.info('Связь телефона: сотрудник %s — перезапуск телефона на %s уступил рабочему компьютеру %s',
                     requester_id, device.get('machine') or device_id, result['lost'])
        for command in commands:
            log.info('Связь телефона: команда %s («%s») отдана телефону сотрудника %s', command['id'],
                     rules.describe_command(command['kind'], command['status']), requester_id)
        if not enabled:
            return jsonify({"status": "success", "enabled": False, "poll_s": poll_sec, "commands": []}), 200
        payload = {
            "status": "success",
            "enabled": True,
            "poll_s": poll_sec,
            "replaced_devices": len(result.get('superseded') or []),
            "commands": [{"id": c['id'], "kind": c['kind'], "status": c['status'] or ""} for c in commands],
        }
        for item, command in zip(payload["commands"], commands):
            item["by"] = names.get(command.get('created_by')) or ''
        offer = None if superseded else _stream_offer(stream_available)
        if offer:
            payload["stream"] = offer
        if result.get('reassert') and not superseded:
            # Другой компьютер оператора только что трогал общую линию и presence — повторить своё.
            payload["reassert"] = True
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
        poll_sec = poll_seconds()
        base = {"enabled": control_enabled(), "poll_s": poll_sec,
                "statuses": [{"code": code, "label": rules.STATUS_LABELS[code]} for code in rules.COMMANDABLE]}
        if not allowed or not control_enabled():
            return jsonify(dict(base, operators=[])), 200
        if not schema.ensure_schema(db):
            return jsonify({"error": "Связь телефона временно недоступна"}), 503
        with db._get_cursor() as cursor:
            now = store.db_now(cursor)
            devices = store.devices_for(cursor, allowed)
            last = store.last_commands(cursor, allowed)
            names = store.user_names(cursor, [c.get('created_by') for c in last.values()])
        out = []
        for user_id in allowed:
            device = rules.pick_device(devices.get(user_id), now, poll_sec)
            out.append({
                "user_id": user_id,
                "device": _device_public(device, now, poll_sec),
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
            return jsonify({"error": "Связь телефона временно недоступна"}), 503
        poll_sec = poll_seconds()
        with db._get_cursor() as cursor:
            now = store.db_now(cursor)
            device = rules.pick_device(store.devices_for(cursor, [user_id]).get(user_id), now, poll_sec)
            if not device:
                return jsonify({"error": "Телефон оператора не выходил на связь: старая версия (обновится сама при "
                                         "входе) или он выключен"}), 409
            if not rules.is_active(device) or not rules.is_online(device, now, poll_sec):
                return jsonify({"error": "Телефон оператора сейчас не на связи — команда не дойдёт"}), 409
            statuses = device.get('statuses') or []
            if status and status != 'offline' and statuses and status not in statuses:
                return jsonify({"error": "У оператора нет статуса «%s»" % rules.STATUS_LABELS[status]}), 400
            command = store.create_command(cursor, user_id=user_id, device_id=device['device_id'], kind=kind,
                                           status=status, created_by=requester_id, ttl_sec=command_ttl_seconds())
            names = store.user_names(cursor, [requester_id])
        log.info('Связь телефона: %s отдал команду %s («%s») телефону сотрудника %s на %s', requester_id,
                 command['id'], rules.describe_command(kind, status), user_id, device.get('machine') or '?')
        return jsonify({"status": "success", "command": _command_public(command, now, names),
                        "device": _device_public(device, now, poll_sec), "poll_s": poll_sec}), 200

    @admin_bp.route('/commands/<int:command_id>', methods=['GET', 'OPTIONS'])
    @require_api_key
    def command_status(command_id):
        if request.method == 'OPTIONS':
            return preflight()
        requester_id, requester, error = _requester()
        if error:
            return error
        if not schema.ensure_schema(db):
            return jsonify({"error": "Связь телефона временно недоступна"}), 503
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
