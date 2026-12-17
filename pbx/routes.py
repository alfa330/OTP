# -*- coding: utf-8 -*-
"""Ручки раздела «АТС».

Коннектор (без логина портала, подпись Ed25519 — cdr/agent_auth.py, ключи CDR_AGENT_KEYS):
    POST /api/pbx/agent/sync     {agent_id, hostname, version, ami: {connected, host, error,
                                  events_total}, snapshot, stream, events: [звонки],
                                  results: [итоги], lines?: {префикс: {number, name}}}
                                 → {status, stored, commands}
                                 Коннектор шлёт пачку СРАЗУ по изменению на станции (и пульс раз
                                 в 15 с). Команды в ответе — только если у него нет канала команд
                                 (`stream: false`): это запасной путь, а не основной.
    POST /api/pbx/agent/stream   канал команд: SSE, держится открытым; команда уходит коннектору
                                 в момент постановки (тычок NOTIFY), без опроса.

Люди (cookie/JWT портала, периметр «Касаний»):
    GET  /api/pbx/stream               SSE: живые звонки и коннектор, изменения — сразу
    GET  /api/pbx/live                 то же одним ответом (запасной путь, если поток недоступен)
    POST /api/pbx/call                 {phone, prefix?, line_number?, linkedid?} → {command_id}
    POST /api/pbx/hangup               {linkedid} → {command_id}
    POST /api/pbx/spy                  {linkedid, mode: listen|whisper|barge} → {command_id}
    GET  /api/pbx/commands/<id>        {status, message, linkedid}
    GET  /api/pbx/queues               состав очередей станции и журнал сторожа очередей
    POST /api/pbx/queues/remove        {queue, interface} → {command_id}: убрать участника из очереди
    POST /api/pbx/queues/mode          {mode: auto|report|off} — режим сторожа очередей

Что закреплено в ручках, а не в SQL: тело от коннектора режется и нормализуется до записи
(queries.clean_call); команда ставится в очередь только после проверки прав и формы набора
(dial_string) — коннектор исполняет её как есть, вторая проверка у него только на форму.

Сторож очередей (коннектор 2.1): отчёт о составе очередей (`queues`) и события сторожа
(`queue_events`) приходят той же пачкой; ответ на пачку называет режим (`queue_guard`). Отчёт
пишется под своим SAVEPOINT: что бы в нём ни было, живые звонки пачки сохраняются. Режим выбирает
глобальный админ на экране «Очереди»; переменная окружения PBX_QUEUE_GUARD (auto|report|off),
если задана, сильнее — аварийный выключатель для девопса.
"""

import logging
import os
import time
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import Blueprint, Response, g, jsonify, request

from cdr import (agent_auth, config as cdr_config, directory as directory_mod, lines as lines_mod,
                 pbx_calls, queries as cdr_queries, touches as touches_mod, zones)

from . import access, queries, realtime, schema

log = logging.getLogger(__name__)

# Пачка изменений коннектора — до 500 звонков, полный снимок — до 2000 (идущие и законченные за
# минуту; cdr_bridge/pbx_connector.py MAX_SNAPSHOT_CALLS).
MAX_EVENTS = 2000
MAX_RESULTS = 200
MAX_LINES = 200
MAX_QUEUE_EVENTS = 200
QUEUE_LOG_LIMIT = 150
CONNECTOR_SILENT_SECONDS = realtime.CONNECTOR_SILENT_SECONDS
# Законченные звонки держатся на экране столько секунд: человек видит «только что
# закончился» и чем кончилось, потом строка уходит сама.
ENDED_VISIBLE_SECONDS = 90
LINE_PARKS_WINDOW_DAYS = 60
SPY_MODES = ('listen', 'whisper', 'barge')

# Канал команд коннектора: пульс (он же «коннектор жив» и страховка от потерянного тычка) и
# предел жизни соединения — после него коннектор переподключается сам, а нить waitress не
# висит сутками на соединении, которое могло умереть без единого байта.
AGENT_HEARTBEAT_SECONDS = 15
AGENT_STREAM_MAX_SECONDS = 600
# Поток браузера: пульс SSE-комментарием и тот же предел жизни (переподключение заодно
# освежает справочник имён и линий потока).
STREAM_HEARTBEAT_SECONDS = 20
STREAM_MAX_SECONDS = 600

_ALMATY = timezone(timedelta(hours=5))
# Статусы телефонов для паузы по iCORE (сторож очередей 2.2): считаются не чаще раза в столько секунд.
ICORE_STATUSES_TTL = 10.0
_icore_cache = {'at': 0.0, 'value': None}
# Кому iCORE разрешает входящие очереди и какие очереди входящие (сторож 2.2): раз в минуту.
QUEUE_ALLOW_TTL = 60.0
_allow_cache = {'at': 0.0, 'value': None}
_schema_ready = {'ok': False}
_queues_schema_ready = {'ok': False}

# Пустые звонки коннектора (queries.is_noise_call) в журнал — сводкой не чаще раза в столько
# секунд: при переборе номеров их сотни в минуту, по строке на пачку журнал утонул бы.
NOISE_LOG_SECONDS = 600


def _count_noise(stats, noise, now=None):
    """Учесть пустые звонки пачки; вернуть текст сводки, когда подошло время, иначе None.
    stats — словарь в замыкании ручки (процесс считает свои пачки сам)."""
    now = time.monotonic() if now is None else now
    if stats.get('since') is None:
        stats.update(count=0, exts={}, since=now)
    stats['count'] += len(noise)
    for call in noise:
        ext = call.get('ext') or '?'
        stats['exts'][ext] = stats['exts'].get(ext, 0) + 1
    if not stats['count'] or now - stats['since'] < NOISE_LOG_SECONDS:
        return None
    top = sorted(stats['exts'].items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    text = 'АТС: за %d мин отброшено %d пустых звонков (без направления и набора), с номеров: %s' % (
        round((now - stats['since']) / 60), stats['count'], ', '.join('%s — %d' % kv for kv in top))
    stats.update(count=0, exts={}, since=now)
    return text


def _queues_ready(cursor):
    if not _queues_schema_ready['ok']:
        _queues_schema_ready['ok'] = schema.queues_ready(cursor)
    return _queues_schema_ready['ok']


def env_queue_guard_mode():
    """Аварийный выключатель девопса: PBX_QUEUE_GUARD=auto|report|off сильнее выбора на экране."""
    value = (os.getenv('PBX_QUEUE_GUARD') or '').strip().lower()
    return value if value in queries.QUEUE_GUARD_MODES else None


def effective_queue_guard_mode(cursor):
    """Режим, который получает коннектор: выключатель окружения, иначе выбранный на экране."""
    return env_queue_guard_mode() or queries.queue_guard_mode(cursor)[0]


def _stream_response(generate, release):
    response = Response(generate(), mimetype='text/event-stream')
    response.headers['Cache-Control'] = 'no-cache'
    response.headers['X-Accel-Buffering'] = 'no'
    # Место возвращается на закрытии ответа — надёжнее finally в генераторе: у ни разу не
    # прочитанного генератора finally не выполнится, и место утекло бы.
    response.call_on_close(release)
    return response


def build_pbx_blueprint(*, db, require_api_key, build_cors_preflight_response, resolve_requester,
                        listen_connect=None, stream_limit=10, agent_stream_limit=2, hub=None):
    """listen_connect() → новое соединение Postgres для LISTEN (вне пула). Без него живых
    потоков нет: ручки потоков отвечают 503, коннектор и браузер остаются на запасном опросе."""
    bp = Blueprint('pbx', __name__, url_prefix='/api/pbx')
    live_hub = hub or realtime.hub
    # Сводка отброшенных пустых звонков для журнала (_count_noise): одна на экземпляр ручки.
    noise_stats = {}

    def _ready(cursor):
        if not _schema_ready['ok']:
            _schema_ready['ok'] = schema.schema_is_ready(cursor)
        return _schema_ready['ok']

    def _start_listener():
        if listen_connect is None:
            return False
        realtime.ensure_listener(listen_connect, live_hub)
        return True

    # ── каркас роута моста ───────────────────────────────────────────────────

    def _authenticate_agent():
        raw_keys = cdr_config.agent_keys_raw()
        if not raw_keys:
            return None, (jsonify({"error": "Коннектор не настроен на сервере: нет открытых ключей"}), 503)
        try:
            keys = agent_auth.parse_public_keys(raw_keys)
        except ValueError as exc:
            log.error('АТС: CDR_AGENT_KEYS задан с ошибкой: %s', exc)
            return None, (jsonify({"error": "Коннектор не настроен на сервере: ключи заданы с ошибкой"}), 503)
        kid, reason = agent_auth.verify(request.headers, request.method, request.path,
                                        request.get_data(cache=True), keys)
        if kid is None:
            log.warning('АТС: коннектор не авторизован — %s', reason)
            return None, (jsonify({"error": "Коннектор не авторизован"}), 401)
        return kid, None

    def agent_route(rule):
        def decorator(handler):
            @bp.route(rule, methods=['POST', 'OPTIONS'], endpoint='agent_' + handler.__name__)
            @wraps(handler)
            def wrapper():
                if request.method == 'OPTIONS':
                    return build_cors_preflight_response()
                key_id, refusal = _authenticate_agent()
                if refusal is not None:
                    return refusal
                g.pbx_agent_key = key_id
                try:
                    payload = request.get_json(silent=True) or {}
                    if not _schema_ready['ok']:
                        # Соединение из пула — только пока схема не подтверждена: коннектор
                        # приходит раз в несколько секунд, и каждый раз занимать его незачем.
                        with db._get_cursor() as cursor:
                            if not _ready(cursor):
                                return jsonify({"error": "Раздел «АТС» не развернулся: нет таблиц",
                                                "code": "PBX_SCHEMA_MISSING"}), 503
                    return handler(payload)
                except ValueError as exc:
                    return jsonify({"error": str(exc)}), 400
                except Exception as exc:  # noqa: BLE001
                    log.exception('АТС: ошибка в ручке коннектора %s', rule)
                    return jsonify({"error": "Внутренняя ошибка", "detail": str(exc)[:200]}), 500
            return wrapper
        return decorator

    # ── каркас пользовательского роута ───────────────────────────────────────

    def pbx_route(rule, methods=('GET',)):
        all_methods = tuple(methods) + ('OPTIONS',)

        def decorator(handler):
            @bp.route(rule, methods=list(all_methods), endpoint=handler.__name__)
            @require_api_key
            @wraps(handler)
            def wrapper(*args, **kwargs):
                if request.method == 'OPTIONS':
                    return build_cors_preflight_response()
                try:
                    requester_id, _row, error = resolve_requester()
                    if error:
                        message, status = error
                        return jsonify({"error": message}), status
                    with db._get_cursor() as cursor:
                        if not _ready(cursor):
                            return jsonify({"error": "Раздел «АТС» не развернулся: нет таблиц.",
                                            "code": "PBX_SCHEMA_MISSING"}), 503
                        ctx = queries.load_access_context(cursor, requester_id)
                        my_ext = queries.user_ext(cursor, requester_id) if ctx else ''
                    if not ctx:
                        return jsonify({"error": "Пользователь не найден"}), 404
                    if not access.can_open_section(ctx):
                        return jsonify({"error": "Раздел вам не открыт", "code": "PBX_SECTION_CLOSED"}), 403
                    return handler(*args, ctx=ctx, my_ext=my_ext, **kwargs)
                except ValueError as exc:
                    return jsonify({"error": str(exc)}), 400
                except Exception as exc:  # noqa: BLE001
                    log.exception('АТС: ошибка в %s', rule)
                    return jsonify({"error": "Внутренняя ошибка раздела «АТС»",
                                    "detail": str(exc)[:200]}), 500
            return wrapper
        return decorator

    # ── коннектор ────────────────────────────────────────────────────────────

    @agent_route('/agent/sync')
    def sync(payload):
        events = payload.get('events')
        if events is None:
            events = []
        if not isinstance(events, list) or len(events) > MAX_EVENTS:
            raise ValueError('Поле events — список не длиннее %d' % MAX_EVENTS)
        results = payload.get('results') or []
        if not isinstance(results, list) or len(results) > MAX_RESULTS:
            raise ValueError('Поле results — список не длиннее %d' % MAX_RESULTS)
        lines = payload.get('lines')
        if lines is not None and (not isinstance(lines, dict) or len(lines) > MAX_LINES):
            raise ValueError('Поле lines — словарь не больше %d линий' % MAX_LINES)
        queues_report = payload.get('queues')
        if queues_report is not None and not isinstance(queues_report, dict):
            raise ValueError('Поле queues — объект')
        queue_events = payload.get('queue_events') or []
        if not isinstance(queue_events, list) or len(queue_events) > MAX_QUEUE_EVENTS:
            raise ValueError('Поле queue_events — список не длиннее %d' % MAX_QUEUE_EVENTS)
        ami = payload.get('ami') if isinstance(payload.get('ami'), dict) else {}
        snapshot = bool(payload.get('snapshot'))
        # У коннектора есть живой канал команд — в ответе на пачку команды ему не нужны:
        # раздай их здесь, и команда ушла бы дважды разными путями (сюда и в канал).
        has_stream = bool(payload.get('stream'))
        calls = [call for call in (queries.clean_call(item) for item in events) if call]
        # Перебор номеров с подобранного внутреннего — не звонки: ни в базу, ни зрителям.
        noise = [call for call in calls if queries.is_noise_call(call)]
        if noise:
            calls = [call for call in calls if not queries.is_noise_call(call)]
            summary = _count_noise(noise_stats, noise)
            if summary:
                log.warning(summary)
        version = str(payload.get('version') or '')[:40] or None
        with db._get_cursor() as cursor:
            queries.connector_seen(
                cursor, hostname=str(payload.get('hostname') or '')[:120] or None,
                version=version, agent_key=g.get('pbx_agent_key'), ami=ami, snapshot=snapshot)
            changed = queries.upsert_calls(cursor, calls)
            closed = queries.close_missing(cursor, [c['linkedid'] for c in calls]) if snapshot else 0
            for call in calls:
                # Звонок, набранный отсюда: команде — её linkedid, чтобы кнопка знала, что дальше.
                if call['origin'] == 'portal' and call['command_id']:
                    queries.finish_command(cursor, call['command_id'], 'accepted', '', call['linkedid'])
            for result in results:
                if not isinstance(result, dict):
                    continue
                try:
                    command_id = int(result.get('command_id'))
                except (TypeError, ValueError):
                    continue
                queries.finish_command(cursor, command_id, str(result.get('status') or ''),
                                       str(result.get('message') or '')[:500],
                                       str(result.get('linkedid') or '')[:64] or None)
            if lines is not None:
                queries.save_lines(cursor, _clean_lines(lines))
            guard_mode = _save_queue_report(cursor, queues_report, queue_events)
            icore = _icore_statuses(cursor) if guard_mode and guard_mode != 'off' else None
            commands = [] if has_stream else queries.claim_commands(cursor)
            # Тычки уходят при коммите — вместе с тем, о чём сообщают.
            realtime.notify(cursor, 'conn', seen=time.time(), ami=bool(ami.get('connected')),
                            err=(str(ami.get('error'))[:200] if ami.get('error') else None), ver=version)
            if changed or closed:
                realtime.notify(cursor, 'calls')
            if not calls and not commands and queries.cleanup_due(cursor):
                removed = queries.drop_expired(cursor)
                if removed:
                    log.info('АТС: убрано %d старых строк', removed)
        if closed:
            log.info('АТС: по снимку закрыто %d звонков без события отбоя', closed)
        # После транзакции пачки: список читает «Настройки SIP» своим соединением пула — двух разом не держим.
        allow = _queue_allow() if guard_mode and guard_mode != 'off' else None
        reply = {'status': 'ok', 'stored': len(changed), 'commands': commands}
        if guard_mode:
            reply['queue_guard'] = guard_mode
        if icore is not None:
            # Пауза по статусу iCORE (коннектор 2.2): номер → [статус телефона, секунд в нём].
            reply['icore'] = {'statuses': icore}
        if allow is not None:
            # Входящие очереди — только разрешённым (коннектор 2.2): кому можно и какие очереди входящие.
            reply['queue_allow'] = allow
        return jsonify(reply)

    def _queue_allow():
        """{'exts': номера, которым iCORE разрешает входящие очереди, 'queues': входящие очереди ОП,
        'zones': то же для очередей СЗоВ} — кэш процесса на QUEUE_ALLOW_TTL. Разрешены: оператор или
        стажёр, не уволен, отдел на локальной АТС, действующий вход в FOP2 (своё значение или правило
        группы; «Настройки SIP», то же правило, что получает телефон). Сбой чтения — None: коннектор не
        получает список и никого по нему не убирает.

        Списки отделов раздельные (перенос СЗоВ, 12.2026): оператору СЗоВ вход в FOP2 нужен, но
        очереди ОП ему от этого не положены — и наоборот. exts и queues — только ОП: по ним судит и
        коннектор до 2.3, который zones не читает, и очередей СЗоВ он тогда не касается вовсе."""
        moment = time.monotonic()
        if _allow_cache['value'] is not None and moment - _allow_cache['at'] < QUEUE_ALLOW_TTL:
            return _allow_cache['value']
        try:
            operators = db.get_sip_operators()
            with db._get_cursor() as cursor:
                queues = queries.inbound_queues(cursor)
        except Exception:  # noqa: BLE001
            log.exception('АТС: список разрешённых во входящих очередях не прочитался')
            return None
        exts = {zones.OP: set(), zones.SZOV: set()}
        for op in operators:
            ext = str(op.get('sip_number') or '').strip()
            if (not op.get('fop2_enabled') or (op.get('department_provider') or 'asterisk') != 'asterisk'
                    or not pbx_calls.EXT_RE.match(ext)):
                continue
            if str(op.get('department_code') or '').strip().lower() != zones.DEPARTMENT_SZOV:
                exts[zones.OP].add(ext)
            elif zones.is_szov_ext(ext):
                # Логин Oktell, оставшийся в карточке СЗоВ, на станции — номер продавца: мимо обоих списков.
                exts[zones.SZOV].add(ext)
        value = {'exts': sorted(exts[zones.OP]), 'queues': queues,
                 'zones': [{'name': 'СЗоВ', 'exts': sorted(exts[zones.SZOV]), 'queues': sorted(zones.SZOV_LINES)}]}
        _allow_cache.update(at=moment, value=value)
        return value

    def _icore_statuses(cursor):
        """Статусы телефонов для сторожа очередей — из кэша процесса (ICORE_STATUSES_TTL): пачки
        коннектора идут по каждому событию станции, и считать статусы на каждую незачем. Возраст
        статуса досчитывается на момент ответа. Чтение под своим SAVEPOINT: сбой не роняет пачку
        живых звонков, коннектор тогда просто не получает карту и паузы не ставит."""
        moment = time.monotonic()
        cached = _icore_cache.get('value')
        if cached is None or moment - _icore_cache['at'] >= ICORE_STATUSES_TTL:
            cursor.execute('SAVEPOINT pbx_icore')
            try:
                cached = queries.icore_statuses(cursor)
            except Exception:  # noqa: BLE001
                cursor.execute('ROLLBACK TO SAVEPOINT pbx_icore')
                log.exception('АТС: статусы телефонов для сторожа очередей не прочитались')
                return None
            cursor.execute('RELEASE SAVEPOINT pbx_icore')
            _icore_cache.update(at=moment, value=cached)
        elapsed = int(max(0.0, moment - _icore_cache['at']))
        return {ext: [status, age + elapsed] for ext, (status, age) in cached.items()}

    def _save_queue_report(cursor, report, events):
        """Отчёт сторожа очередей под своим SAVEPOINT → режим сторожа для ответа (None — таблиц
        сторожа нет или отчёт не записался: коннектор тогда остаётся «только сообщать»)."""
        if not _queues_ready(cursor):
            return None
        cursor.execute('SAVEPOINT pbx_queues')
        try:
            if report is not None:
                queries.save_queue_report(cursor, report)
            if events:
                stored = queries.add_queue_events(cursor, events)
                removed = [e for e in events if isinstance(e, dict) and e.get('action') == 'removed']
                if removed:
                    log.warning('АТС: сторож очередей убрал %d участников: %s', len(removed), ', '.join(
                        '%s из %s' % (e.get('ext') or e.get('interface'), e.get('queue') or 'очередей') for e in removed[:20]))
                elif stored:
                    log.info('АТС: сторож очередей — событий %d', stored)
            mode = effective_queue_guard_mode(cursor)
        except Exception:  # noqa: BLE001
            cursor.execute('ROLLBACK TO SAVEPOINT pbx_queues')
            log.exception('АТС: отчёт сторожа очередей не записался — живые звонки пачки сохранены')
            return None
        cursor.execute('RELEASE SAVEPOINT pbx_queues')
        return mode

    @agent_route('/agent/stream')
    def agent_stream(payload):
        """Канал команд коннектора. Команды уходят в момент постановки; пульс раз в
        AGENT_HEARTBEAT_SECONDS отмечает коннектор живым и подбирает команду, чей тычок мог
        потеряться (слушатель переподключался)."""
        if not _start_listener():
            return jsonify({"error": "Живой канал выключен на сервере", "code": "PBX_STREAM_OFF"}), 503
        if not live_hub.acquire('agent', agent_stream_limit):
            response = jsonify({"error": "Канал команд уже занят", "code": "PBX_STREAM_BUSY"})
            response.headers['Retry-After'] = '15'
            return response, 503
        generation = live_hub.new_agent_stream()
        agent_key = g.get('pbx_agent_key')
        hostname = str(payload.get('hostname') or '')[:120] or None
        version = str(payload.get('version') or '')[:40] or None

        def beat():
            with db._get_cursor() as cursor:
                queries.connector_seen(cursor, hostname=hostname, version=version,
                                       agent_key=agent_key, stream=True)
                realtime.notify(cursor, 'conn', seen=time.time(), stream=time.time())

        def claim():
            with db._get_cursor() as cursor:
                return queries.claim_commands(cursor)

        def generate():
            cmd_cursor = live_hub.current_cmd_seq()
            deadline = time.monotonic() + AGENT_STREAM_MAX_SECONDS
            next_beat = 0.0
            claim_now = True
            yield ': connected %d\n\n' % int(time.time())
            while True:
                now = time.monotonic()
                if now >= next_beat:
                    beat()
                    next_beat = now + AGENT_HEARTBEAT_SECONDS
                    yield ': ping %d\n\n' % int(time.time())
                    claim_now = True
                if claim_now:
                    claim_now = False
                    # Сначала байт в канал, потом выдача: соединение, которое коннектор уже
                    # закрыл, waitress обнаружит на этой записи — и команда останется в очереди
                    # для живого канала, а не уйдёт «отправленной» в никуда.
                    yield ': ping %d\n\n' % int(time.time())
                    for command in claim():
                        yield realtime.sse('command', command)
                if now >= deadline:
                    yield realtime.sse('bye', {'reason': 'lifetime'})
                    return
                timeout = max(0.0, min(next_beat, deadline) - time.monotonic())
                woke, cmd_cursor, alive = live_hub.wait_commands(cmd_cursor, generation, timeout)
                if not alive:
                    yield realtime.sse('bye', {'reason': 'superseded'})
                    return
                if woke:
                    claim_now = True

        return _stream_response(generate, lambda: live_hub.release('agent'))

    # ── люди ─────────────────────────────────────────────────────────────────

    def _resolver(cursor):
        return directory_mod.resolver(cdr_queries.load_directory(cursor))

    def _known_lines(cursor):
        since = cdr_queries.today_almaty() - timedelta(days=LINE_PARKS_WINDOW_DAYS)
        return lines_mod.line_queues(cdr_queries.line_queue_rows(cursor, since))

    def _line_options(state_lines, known):
        """Линии для выбора: префикс, номер, подпись парка (по очереди, куда звонят на номер)
        или имя маршрута станции."""
        out = []
        for prefix, line in sorted((state_lines or {}).items()):
            number = str((line or {}).get('number') or '')
            park = lines_mod.park_of_queue(known.get(number)) if number in known else ''
            out.append({'prefix': prefix, 'number': number,
                        'label': park or str((line or {}).get('name') or '') or number})
        return out

    def _own_zone(calls):
        """Только звонки ОП: раздел и его права (подключиться, положить трубку) — отдела продаж, а
        на станции с 12.2026 идут и звонки СЗоВ (cdr/zones.py)."""
        return [call for call in calls if zones.zone_of_live(call) == zones.OP]

    @pbx_route('/live')
    def live(ctx, my_ext):
        with db._get_cursor() as cursor:
            state = queries.connector_state(cursor)
            calls = _own_zone(queries.live_calls(cursor, ENDED_VISIBLE_SECONDS))
            resolve = _resolver(cursor)
            known = _known_lines(cursor)
        return jsonify({
            'connector': _connector_view(state),
            'calls': [_call_view(call, resolve, known, my_ext) for call in calls],
            'me': access.capabilities(ctx, my_ext),
            'lines': _line_options(state.get('lines'), known),
            'now': _local_now(),
            # Экран «Очереди» есть на этом сервере: фронт выкладывается пушем раньше бэкенда и без
            # этого флага кнопку не рисует (старый сервер ответил бы на /queues ошибкой).
            'queues_screen': True,
        })

    @pbx_route('/stream')
    def stream(ctx, my_ext):
        """Живой поток раздела: первым кадром `state` (то же, что /live), дальше `calls` —
        изменившиеся звонки — и `connector`, когда коннектор теряет или находит станцию."""
        if not _start_listener():
            return jsonify({"error": "Живой канал выключен на сервере", "code": "PBX_STREAM_OFF"}), 503
        if not live_hub.acquire('browser', stream_limit):
            response = jsonify({"status": "busy"})
            response.headers['Retry-After'] = '120'
            return response, 503
        try:
            realtime.wait_ready(live_hub, timeout=5.0)
            with db._get_cursor() as cursor:
                state = queries.connector_state(cursor)
                resolve = _resolver(cursor)
                known = _known_lines(cursor)
        except Exception:
            live_hub.release('browser')
            raise
        me = access.capabilities(ctx, my_ext)
        lines = _line_options(state.get('lines'), known)

        def views(calls):
            return [_call_view(call, resolve, known, my_ext) for call in calls]

        def visible(calls):
            edge = (datetime.now(_ALMATY).replace(tzinfo=None)
                    - timedelta(seconds=ENDED_VISIBLE_SECONDS)).strftime('%Y-%m-%dT%H:%M:%S')
            return [c for c in _own_zone(calls)
                    if c.get('state') != 'ended' or str(c.get('ended_at') or '') >= edge]

        def generate():
            cursor_seq, calls, _ = live_hub.snapshot()
            connector = live_hub.connector_view()
            yield realtime.sse('state', {'connector': connector, 'calls': views(visible(calls)),
                                         'me': me, 'lines': lines, 'now': _local_now(), 'queues_screen': True})
            last_write = time.monotonic()
            deadline = time.monotonic() + STREAM_MAX_SECONDS
            while time.monotonic() < deadline:
                # Пульс — по времени с последней записи, а не «если событий не было»: тычки о
                # статусах телефонов приходят со всей компании каждые несколько секунд, и без
                # этого поток мог бы минутами молчать — браузер счёл бы соединение мёртвым.
                if time.monotonic() - last_write >= STREAM_HEARTBEAT_SECONDS:
                    yield ': ping %d\n\n' % int(time.time())
                    last_write = time.monotonic()
                timeout = max(0.05, STREAM_HEARTBEAT_SECONDS - (time.monotonic() - last_write))
                events, cursor_seq = live_hub.wait(cursor_seq, timeout)
                fresh, reset, unavailable = {}, False, False
                for event in events:
                    kind = event.get('kind')
                    if kind == 'calls':
                        for call in event.get('calls') or []:
                            fresh[call['linkedid']] = call
                    elif kind == 'reset':
                        reset = True
                    elif kind == 'unavailable':
                        unavailable = True
                if reset:
                    _seq, calls, _ = live_hub.snapshot()
                    yield realtime.sse('state', {'connector': live_hub.connector_view(),
                                                 'calls': views(visible(calls)), 'me': me,
                                                 'lines': lines, 'now': _local_now(), 'queues_screen': True})
                    last_write = time.monotonic()
                    connector = live_hub.connector_view()
                    continue
                if unavailable:
                    # Слушатель потерял базу: показывать «тишину» вместо данных нельзя.
                    yield realtime.sse('unavailable', {'now': _local_now()})
                    last_write = time.monotonic()
                fresh = _own_zone(fresh.values())
                if fresh:
                    yield realtime.sse('calls', {'calls': views(fresh), 'now': _local_now()})
                    last_write = time.monotonic()
                current = live_hub.connector_view()
                if current != connector:
                    connector = current
                    yield realtime.sse('connector', {'connector': connector, 'now': _local_now()})
                    last_write = time.monotonic()
            yield realtime.sse('bye', {'reason': 'lifetime'})

        return _stream_response(generate, lambda: live_hub.release('browser'))

    @pbx_route('/call', methods=('POST',))
    def call(ctx, my_ext):
        if not access.can_call(ctx, my_ext):
            return jsonify({"error": "У вас не указан внутренний номер станции — звонить нечем. "
                                     "Номер заполняется в карточке сотрудника."}), 400
        body = request.get_json(silent=True) or {}
        phone = touches_mod.norm_phone(body.get('phone'))
        if not phone:
            raise ValueError('Номер клиента должен содержать десять цифр')
        prefix = str(body.get('prefix') or '').strip()
        with db._get_cursor() as cursor:
            state = queries.connector_state(cursor)
            if not prefix:
                prefix = _prefix_for(cursor, state.get('lines') or {}, body, my_ext)
            if not prefix:
                return jsonify({"error": "Не выбрана линия, с которой звонить", "code": "PBX_LINE_NEEDED"}), 400
            if prefix not in (state.get('lines') or {}):
                raise ValueError('Линии с префиксом %s на станции нет' % prefix)
            if not _connector_alive(state):
                return jsonify({"error": "Коннектор станции не на связи — позвонить сейчас нельзя",
                                "code": "PBX_CONNECTOR_DOWN"}), 503
            dial = pbx_calls.dial_string(prefix, phone)
            command_id = queries.enqueue_command(cursor, 'originate', {
                'ext': my_ext, 'dial': dial, 'caller_name': _pretty_phone(phone),
            }, requested_by=ctx['user_id'])
            realtime.notify(cursor, 'cmd')
        log.info('АТС: пользователь %s звонит с %s на …%s через %s (команда %d)',
                 ctx['user_id'], my_ext, phone[-4:], prefix, command_id)
        return jsonify({'status': 'queued', 'command_id': command_id, 'dial': dial})

    def _prefix_for(cursor, lines, body, my_ext):
        """Линия, если её не назвали: по номеру линии звонка (перезвон туда, откуда звонили),
        иначе — последний маршрут, которым этот оператор набирал."""
        number = touches_mod.norm_phone(body.get('line_number'))
        linkedid = str(body.get('linkedid') or '')[:64]
        if not number and linkedid:
            source = queries.call_by_linkedid(cursor, linkedid)
            if source:
                if source.get('dial_prefix'):
                    return source['dial_prefix']
                number = touches_mod.norm_phone(source.get('did'))
        if number:
            for prefix, line in lines.items():
                if str((line or {}).get('number') or '') == number:
                    return prefix
        return queries.last_prefix_for_ext(cursor, my_ext)

    @pbx_route('/hangup', methods=('POST',))
    def hangup(ctx, my_ext):
        body = request.get_json(silent=True) or {}
        linkedid = str(body.get('linkedid') or '')[:64]
        if not linkedid:
            raise ValueError('Не назван звонок')
        with db._get_cursor() as cursor:
            target = queries.call_by_linkedid(cursor, linkedid)
            if not target or target['state'] == 'ended' or zones.zone_of_live(target) != zones.OP:
                return jsonify({"error": "Звонок уже закончился"}), 409
            if not access.can_hangup(ctx, target, my_ext):
                return jsonify({"error": "Положить трубку можно только в своём звонке"}), 403
            channel = target['agent_channel'] or target['channel']
            if not channel:
                return jsonify({"error": "У звонка ещё нет канала, который можно отбить"}), 409
            command_id = queries.enqueue_command(cursor, 'hangup', {'channel': channel},
                                                 requested_by=ctx['user_id'], linkedid=linkedid)
            realtime.notify(cursor, 'cmd')
        return jsonify({'status': 'queued', 'command_id': command_id})

    @pbx_route('/spy', methods=('POST',))
    def spy(ctx, my_ext):
        if not access.can_spy(ctx):
            return jsonify({"error": "Подключаться к разговорам могут руководители и супервайзеры"}), 403
        if not my_ext:
            return jsonify({"error": "У вас не указан внутренний номер станции — подключаться нечем"}), 400
        body = request.get_json(silent=True) or {}
        linkedid = str(body.get('linkedid') or '')[:64]
        mode = str(body.get('mode') or 'listen')
        if mode not in SPY_MODES:
            raise ValueError('Режим: listen, whisper или barge')
        with db._get_cursor() as cursor:
            target = queries.call_by_linkedid(cursor, linkedid)
            if (not target or target['state'] != 'talking' or not target['agent_channel']
                    or zones.zone_of_live(target) != zones.OP):
                return jsonify({"error": "Подключиться можно только к идущему разговору"}), 409
            if pbx_calls.ext_of_channel(target['agent_channel']) == my_ext or my_ext == target.get('peer_ext'):
                return jsonify({"error": "Это ваш собственный разговор"}), 409
            command_id = queries.enqueue_command(cursor, 'spy', {
                'ext': my_ext, 'target_channel': target['agent_channel'], 'mode': mode,
            }, requested_by=ctx['user_id'], linkedid=linkedid)
            realtime.notify(cursor, 'cmd')
        log.info('АТС: пользователь %s подключается (%s) к звонку %s с %s (команда %d)',
                 ctx['user_id'], mode, linkedid, my_ext, command_id)
        return jsonify({'status': 'queued', 'command_id': command_id})

    @pbx_route('/commands/<int:command_id>')
    def command_status(ctx, my_ext, command_id):
        with db._get_cursor() as cursor:
            item = queries.command(cursor, command_id)
        if not item:
            return jsonify({"error": "Команда не найдена"}), 404
        if item['requested_by'] != ctx['user_id'] and not access.can_spy(ctx):
            return jsonify({"error": "Чужая команда"}), 403
        return jsonify({'id': item['id'], 'kind': item['kind'], 'status': item['status'],
                        'message': item['message'], 'linkedid': item['linkedid']})

    # ── очереди станции (сторож очередей) ────────────────────────────────────

    def _queues_closed():
        return jsonify({"error": "Состав очередей ещё не развернулся на сервере",
                        "code": "PBX_QUEUES_SCHEMA_MISSING"}), 503

    @pbx_route('/queues')
    def queues(ctx, my_ext):
        with db._get_cursor() as cursor:
            if not _queues_ready(cursor):
                return _queues_closed()
            state = queries.connector_state(cursor)
            queue_state = queries.queue_state(cursor)
            members = queries.queue_members(cursor)
            log_rows = queries.queue_log(cursor, limit=QUEUE_LOG_LIMIT)
            chosen, chosen_by, chosen_at = queries.queue_guard_mode(cursor)
            resolve = _resolver(cursor)
            names = _user_names(cursor, {row['requested_by'] for row in log_rows} | {chosen_by})
        env_mode = env_queue_guard_mode()
        today = cdr_queries.today_almaty().isoformat()
        member_views = [_queue_member_view(member, resolve, today) for member in members]
        return jsonify({
            'connector': _connector_view(state),
            'guard': {
                'mode': env_mode or chosen, 'chosen': chosen, 'env': env_mode,
                'chosen_by': names.get(chosen_by) or None, 'chosen_at': chosen_at,
                'reported_at': queue_state['at'], 'error': queue_state['error'],
                'directory': queue_state['directory'], 'directory_error': queue_state['directory_error'],
            },
            'queues': _queue_views(queue_state['params'], member_views),
            'members': member_views,
            'log': [_queue_log_view(row, resolve, names) for row in log_rows],
            'me': access.queue_capabilities(ctx),
            'now': _local_now(),
        })

    @pbx_route('/queues/remove', methods=('POST',))
    def queue_remove(ctx, my_ext):
        if not access.can_manage_queues(ctx):
            return jsonify({"error": "Убирать участников из очередей могут глобальные админы и глава отдела продаж"}), 403
        body = request.get_json(silent=True) or {}
        queue = str(body.get('queue') or '').strip()
        interface = str(body.get('interface') or '').strip()
        if not queue or not interface:
            raise ValueError('Не названы очередь и участник')
        with db._get_cursor() as cursor:
            if not _queues_ready(cursor):
                return _queues_closed()
            if not queries.queue_member(cursor, queue, interface):
                return jsonify({"error": "Такого участника в очереди уже нет — обновите состав"}), 409
            if not _connector_alive(queries.connector_state(cursor)):
                return jsonify({"error": "Коннектор станции не на связи — убрать сейчас нельзя",
                                "code": "PBX_CONNECTOR_DOWN"}), 503
            command_id = queries.enqueue_command(cursor, 'queue_remove', {
                'queue': queue, 'interface': interface, 'by': ctx['user_id'],
            }, requested_by=ctx['user_id'])
            realtime.notify(cursor, 'cmd')
        log.info('АТС: пользователь %s убирает %s из очереди %s (команда %d)', ctx['user_id'], interface,
                 queue, command_id)
        return jsonify({'status': 'queued', 'command_id': command_id})

    @pbx_route('/queues/mode', methods=('POST',))
    def queue_guard_mode(ctx, my_ext):
        if not access.can_set_queue_guard(ctx):
            return jsonify({"error": "Режим сторожа очередей меняют только глобальные админы"}), 403
        body = request.get_json(silent=True) or {}
        mode = str(body.get('mode') or '').strip().lower()
        if mode not in queries.QUEUE_GUARD_MODES:
            raise ValueError('Режим сторожа: auto, report или off')
        with db._get_cursor() as cursor:
            if not _queues_ready(cursor):
                return _queues_closed()
            queries.set_queue_guard_mode(cursor, mode, ctx['user_id'])
        log.warning('АТС: пользователь %s поставил режим сторожа очередей %s', ctx['user_id'], mode)
        return jsonify({'status': 'ok', 'mode': env_queue_guard_mode() or mode, 'chosen': mode,
                        'env': env_queue_guard_mode()})

    def _user_names(cursor, user_ids):
        ids = sorted({int(x) for x in user_ids if x})
        if not ids:
            return {}
        cursor.execute("SELECT id, name FROM users WHERE id = ANY(%s)", (ids,))
        return {int(row[0]): row[1] for row in cursor.fetchall()}

    return bp


# ── представления ────────────────────────────────────────────────────────────

def _local_now():
    return datetime.now(_ALMATY).replace(tzinfo=None).strftime('%Y-%m-%dT%H:%M:%S')


def _connector_alive(state, now=None):
    """«На связи» — здоровался не дольше CONNECTOR_SILENT_SECONDS назад. last_seen_at —
    ISO с поясом (TIMESTAMPTZ, сессия Postgres в UTC), сравниваем в абсолютном времени."""
    last_seen = state.get('last_seen_at')
    if not last_seen:
        return False
    try:
        parsed = datetime.fromisoformat(str(last_seen))
    except ValueError:
        return False
    if parsed.tzinfo is not None:
        # now_almaty() — наивное время Алматы (UTC+5); приводим отметку к нему же.
        parsed = parsed.astimezone(_ALMATY).replace(tzinfo=None)
    moment = now or cdr_queries.now_almaty()
    return (moment - parsed).total_seconds() <= CONNECTOR_SILENT_SECONDS


def _connector_view(state):
    """Состояние коннектора для экрана — та же форма, что Hub.connector_view() в потоке."""
    state = dict(state or {})
    connected = _connector_alive(state)
    stream_at = state.get('stream_at')
    return {
        'connected': connected,
        'ami_connected': bool(state.get('ami_connected')),
        'online': connected and bool(state.get('ami_connected')),
        'stream': bool(stream_at) and _connector_alive({'last_seen_at': stream_at}),
        'ami_error': state.get('ami_error') or None,
        'version': state.get('version') or None,
    }


def _pretty_phone(digits):
    digits = str(digits or '')
    if len(digits) != 10:
        return digits
    return '+7 %s %s-%s-%s' % (digits[:3], digits[3:6], digits[6:8], digits[8:])


def _call_view(call, resolve, known, my_ext):
    """Звонок для экрана: номер клиента, оператор по справочнику, парк линии, мои ли."""
    out = {key: call.get(key) for key in (
        'linkedid', 'direction', 'phone', 'did', 'queue', 'ext', 'peer_ext', 'ringing', 'state',
        'started_at', 'queued_at', 'ringing_at', 'answered_at', 'ended_at', 'wait_seconds',
        'hangup_cause', 'hangup_side', 'dial_prefix', 'dial_status', 'recording_file', 'origin',
        'command_id', 'rev')}
    out['ringing'] = list(call.get('ringing') or [])
    out['has_agent_channel'] = bool(call.get('agent_channel'))
    when = call.get('started_at')
    out['operator'] = resolve(call['ext'], when)[0] if call.get('ext') else ''
    out['peer_operator'] = resolve(call['peer_ext'], when)[0] if call.get('peer_ext') else ''
    out['ringing_operators'] = [resolve(ext, when)[0] for ext in out['ringing']]
    number = touches_mod.norm_phone(call.get('did')) if call.get('direction') == pbx_calls.DIRECTION_IN else ''
    queue = call.get('queue') or (known.get(number) if number else '')
    out['park'] = lines_mod.park_of_queue(queue) if queue else ''
    out['line_number'] = number
    out['mine'] = access.is_own_call(call, my_ext)
    return out


# Состояния устройства Asterisk, при которых телефона на номере нет (cdr_bridge/queue_guard.py):
# неизвестно, нет такого, не зарегистрирован.
_NOT_LIVE_STATES = (0, 4, 5)


def _queue_member_view(member, resolve, when):
    """Участник очереди для экрана: подпись очереди, оператор по справочнику «Касаний», есть ли
    телефон на номере и есть ли сам номер на станции."""
    out = dict(member)
    ext = member.get('ext') or ''
    operator, direction = resolve(ext, when) if ext else ('', '')
    out['operator'] = operator
    out['direction'] = direction if direction != 'нет в справочнике' else ''
    out['label'] = lines_mod.park_of_queue(member.get('queue'))
    status = member.get('status')
    out['phone_online'] = None if status is None else status not in _NOT_LIVE_STATES
    out['missing'] = member.get('on_station') is False
    return out


def _queue_views(params, members):
    """Очереди станции: подпись, стратегия, сколько ждёт, сколько участников и кто из них живой."""
    by_queue = {}
    for member in members:
        by_queue.setdefault(member['queue'], []).append(member)
    out = []
    for queue in sorted(set(params or {}) | set(by_queue), key=lambda q: (len(q), q)):
        info = (params or {}).get(queue) or {}
        rows = by_queue.get(queue, [])
        out.append({
            'queue': queue,
            'label': lines_mod.park_of_queue(queue),
            'strategy': info.get('strategy') or '',
            'waiting': int(info.get('calls') or 0),
            'members': len(rows),
            'missing': sum(1 for m in rows if m['missing']),
            'online': sum(1 for m in rows if m['phone_online'] and not m['paused']),
            'paused': sum(1 for m in rows if m['paused']),
        })
    return out


def _queue_log_view(row, resolve, names):
    out = dict(row)
    ext = row.get('ext') or ''
    out['operator'] = resolve(ext, row.get('at'))[0] if ext else ''
    out['label'] = lines_mod.park_of_queue(row.get('queue')) if row.get('queue') else ''
    out['by'] = names.get(row.get('requested_by')) or None
    return out


def _clean_lines(lines):
    out = {}
    for prefix, line in list(lines.items())[:MAX_LINES]:
        prefix = str(prefix or '')[:8]
        if not prefix.isdigit() or not isinstance(line, dict):
            continue
        number = touches_mod.norm_phone(line.get('number'))
        if not number:
            continue
        out[prefix] = {'number': number, 'name': str(line.get('name') or '')[:60]}
    return out
