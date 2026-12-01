# -*- coding: utf-8 -*-
"""HTTP журнала телефона: ручка телефона и три ручки суперадмина.

POST /api/operator/phone_diag                         телефон присылает кусок своего журнала
    {"data": "<base64 сырых байт, целые строки>", "file": "icore-diag.log", "file_id": "…",
     "offset": 123456, "machine": "RM87", "win_user": "s.niftalieva", "version": "3.22.72"}
    → {"status": "success", "stored": true|false, "duplicate": bool, "enabled": bool, "next_s": 300}
    Чей журнал — решает токен (как у status_event), не тело. next_s — через сколько секунд слать
    следующий кусок; stored=false с enabled=false или reason="quota" — данные отброшены намеренно,
    телефон двигает смещение дальше и не шлёт их снова.

GET /api/admin/phone-diag/phones?q=                   чьи телефоны присылали журнал за срок хранения
GET /api/admin/phone-diag/days?user_id=|sip=|login=   за какие дни журнал есть
GET /api/admin/phone-diag/log?user_id=|sip=|login=&date=YYYY-MM-DD[&from=ЧЧ:ММ][&to=ЧЧ:ММ][&view=phone]
    журнал файлом text/plain; view=phone — без дампов SIP (строки телефона: статусы, звонки, отказы).

Окружение (читается на каждый запрос — меняется без выпуска телефона):
    ICORE_PHONE_DIAG_UPLOAD          0 — выгрузка выключена: телефон отправит кусок раз в час, сервер его отбросит
    ICORE_PHONE_DIAG_INTERVAL_SEC    как часто телефон шлёт новый хвост (300, 60…3600)
    ICORE_PHONE_DIAG_RETENTION_DAYS  сколько суток хранить (7, 1…60)
    ICORE_PHONE_DIAG_DAILY_MB        потолок сырых данных на сотрудника за сутки (64): сверх — отбрасываются

Фабрика получает зависимости аргументами: обратный импорт из монолита был бы циклом.
"""
import logging
import os
import threading
import time
from datetime import datetime

from flask import Blueprint, Response, jsonify, request

from . import crypto, logtext, schema, store

log = logging.getLogger(__name__)

PHONE_VERSION_HEADER = 'X-ICore-Phone-Version'
DISABLED_NEXT_S = 3600
QUOTA_NEXT_S = 3600
MAX_LOG_RAW_BYTES = 64 * 1024 * 1024
PRUNE_EVERY_SEC = 600
PHONES_LIMIT = 200

_prune_lock = threading.Lock()
_last_prune = 0.0


def _env_int(name, default, minimum, maximum):
    try:
        value = int(str(os.getenv(name, '')).strip() or default)
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _env_bool(name, default=True):
    raw = str(os.getenv(name, '')).strip().lower()
    if not raw:
        return default
    return raw not in ('0', 'false', 'no', 'off', 'нет')


def upload_enabled():
    return _env_bool('ICORE_PHONE_DIAG_UPLOAD', True)


def interval_seconds():
    return _env_int('ICORE_PHONE_DIAG_INTERVAL_SEC', 300, 60, 3600)


def retention_days():
    return _env_int('ICORE_PHONE_DIAG_RETENTION_DAYS', 7, 1, 60)


def daily_cap_bytes():
    return _env_int('ICORE_PHONE_DIAG_DAILY_MB', 64, 1, 1024) * 1024 * 1024


def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def _maybe_prune(db):
    """Старые куски — раз в 10 минут на процесс, своей транзакцией: сбой уборки не портит приём."""
    global _last_prune
    now = time.monotonic()
    if _last_prune and now - _last_prune < PRUNE_EVERY_SEC:
        return
    if not _prune_lock.acquire(blocking=False):
        return
    try:
        _last_prune = now
        with db._get_cursor() as cursor:
            removed = store.prune(cursor, retention_days())
        if removed:
            log.info('Журнал телефона: удалено %d кусков старше %d сут.', removed, retention_days())
    except Exception:
        log.exception('Журнал телефона: уборка старых кусков не удалась')
    finally:
        _prune_lock.release()


def resolve_user(cursor, args):
    """Сотрудник по user_id, sip или login из запроса. None — не найден; ValueError — не задан.

    Несколько учёток на одном номере — берётся та, чей телефон присылал журнал последним, затем работающая."""
    user_id = str(args.get('user_id') or '').strip()
    sip = str(args.get('sip') or '').strip()
    login = str(args.get('login') or '').strip()
    if user_id:
        try:
            users = store.find_users(cursor, user_id=int(user_id))
        except ValueError:
            raise ValueError('user_id — число')
    elif sip:
        users = store.find_users(cursor, sip=sip)
    elif login:
        users = store.find_users(cursor, login=login)
    else:
        raise ValueError('Нужен user_id, sip или login')
    if not users:
        return None
    if len(users) == 1:
        return users[0]
    last = store.last_upload_by_user(cursor, [u['id'] for u in users])

    def rank(user):
        seen = last.get(user['id'])
        return (1 if seen else 0, seen.timestamp() if seen else 0.0,
                1 if str(user['status']).lower() == 'working' else 0)

    return max(users, key=rank)


def save_piece(cursor, *, user_id, meta, offset, piece):
    """Записать часть журнала. True — записано что-то новое, False — всё это уже есть.

    Тот же кусок (машина, файл, смещение) уже лежит — повтор: ответ потерялся, телефон прислал снова.
    Если повтор длиннее записанного (за время повтора файл дорос), новый у него только хвост — он и
    дописывается своей строкой; иначе этот хвост пропал бы: телефон считает его отправленным."""
    stored = False
    while piece:
        known = store.piece_length(cursor, meta['machine'], meta['file_id'], offset) if meta['file_id'] else None
        if known is not None:
            if known >= len(piece):
                return stored
            offset += known
            piece = piece[known:]
            continue
        body = logtext.strip_bom(piece)
        first_at, last_at = logtext.line_span(body)
        if first_at is None and meta['file_id']:
            # Одни продолжения дампа без своей метки: время — от предыдущего куска того же файла.
            first_at = last_at = store.previous_line_at(cursor, meta['machine'], meta['file_id'], offset)
        sealed = crypto.seal(logtext.gzip_bytes(body), crypto.aad(user_id, meta['machine'], meta['file_id'], offset))
        stored = store.insert_chunk(
            cursor, user_id=user_id, machine=meta['machine'], win_user=meta['win_user'], version=meta['version'],
            file_name=meta['file'], file_id=meta['file_id'], file_offset=offset, raw_bytes=len(piece),
            first_at=first_at, last_at=last_at, body_sealed=sealed) or stored
        return stored
    return stored


def matches_query(item, query):
    """Поиск списка телефонов: часть ФИО или логина без учёта регистра, номер SIP — по началу."""
    text = str(query or '').strip().casefold()
    if not text:
        return True
    if text.isdigit():
        return item['sip_number'].startswith(text) or text in item['login'].casefold()
    return text in item['name'].casefold() or text in item['login'].casefold()


def build_log_text(chunks, start, end, drop_tags=frozenset(), user_id=0):
    """Склеить куски окна в один журнал: по машинам, с пометками о пропусках. → (текст, число строк).

    Кусок, который не расшифровался (сменили ключ), не роняет выдачу — на его месте пометка."""
    groups = []
    for chunk in chunks:
        if not groups or groups[-1]['machine'] != chunk['machine']:
            groups.append({'machine': chunk['machine'], 'chunks': []})
        groups[-1]['chunks'].append(chunk)

    out = []
    line_filter = logtext.LineFilter(start, end, drop_tags)
    for group in groups:
        users = sorted({c['win_user'] for c in group['chunks'] if c['win_user']})
        versions = sorted({c['version'] for c in group['chunks'] if c['version']})
        out.append('==== машина %s%s · iCORE Phone %s ====\n' % (
            group['machine'] or '?', (' · ' + ', '.join(users)) if users else '',
            ', '.join(versions) or '?'))
        line_filter.reset()
        previous = None
        for chunk in group['chunks']:
            if previous is not None and previous['file_id'] == chunk['file_id']:
                gap = chunk['file_offset'] - (previous['file_offset'] + previous['raw_bytes'])
                if gap > 0:
                    out.append('…… пропуск в выгрузке: %s журнала не дошло до сервера ……\n' % logtext.human_bytes(gap))
            elif previous is not None:
                line_filter.reset()
            try:
                plain = crypto.unseal(chunk['body_sealed'], crypto.aad(
                    user_id, chunk['machine'], chunk['file_id'], chunk['file_offset']))
            except ValueError as exc:
                out.append('…… кусок журнала (%s) не прочитан: %s ……\n' % (logtext.human_bytes(chunk['raw_bytes']), exc))
                line_filter.reset()
                previous = chunk
                continue
            text = logtext.gunzip_bytes(plain).decode('utf-8', 'replace')
            if text and not text.endswith('\n'):
                text += '\n'
            out.append(line_filter.feed(text))
            previous = chunk
    return ''.join(out), line_filter.kept_lines


def build_phone_diag_blueprints(*, db, require_api_key, preflight, resolve_requester, is_super_admin):
    phone_bp = Blueprint('phone_diag_phone', __name__, url_prefix='/api/operator')
    admin_bp = Blueprint('phone_diag_admin', __name__, url_prefix='/api/admin/phone-diag')

    @phone_bp.route('/phone_diag', methods=['POST', 'OPTIONS'])
    @require_api_key
    def upload():
        if request.method == 'OPTIONS':
            return preflight()
        requester_id, _requester, error = resolve_requester()
        if error:
            message, status = error
            return jsonify({"error": message}), status
        if not upload_enabled():
            return jsonify({"status": "success", "stored": False, "enabled": False,
                            "next_s": DISABLED_NEXT_S}), 200
        if not schema.ensure_schema(db):
            return jsonify({"error": "Журнал телефона временно недоступен"}), 503
        if not crypto.key_ready():
            # Шифровать нечем — не принимаем вовсе, а не пишем открытым (телефон повторит позже).
            log.error('Журнал телефона: нет ключа шифрования (%s, JWT_SECRET) — куски не принимаются', crypto.ENV_KEY)
            return jsonify({"error": "Журнал телефона временно недоступен"}), 503
        data = request.get_json(silent=True) or {}
        try:
            raw = logtext.decode_chunk(data.get('data'))
            offset = int(data.get('offset') or 0)
            if offset < 0:
                raise logtext.ChunkError('offset < 0')
        except logtext.ChunkError as exc:
            return jsonify({"error": str(exc)}), exc.status
        except (TypeError, ValueError):
            return jsonify({"error": "offset — число"}), 400
        meta = {key: logtext.clean_meta(data.get(key), limit) for key, limit in logtext.META_LIMITS.items()}
        if not meta['version']:
            meta['version'] = logtext.clean_meta(request.headers.get(PHONE_VERSION_HEADER), logtext.META_LIMITS['version'])
        next_s = interval_seconds()
        try:
            with db._get_cursor() as cursor:
                if store.received_bytes_since(cursor, requester_id) + len(raw) > daily_cap_bytes():
                    log.warning('Журнал телефона: сотрудник %s превысил суточный потолок — кусок %s отброшен',
                                requester_id, logtext.human_bytes(len(raw)))
                    return jsonify({"status": "success", "stored": False, "enabled": True, "reason": "quota",
                                    "next_s": QUOTA_NEXT_S}), 200
                # Кусок через полночь — частями по дням: иначе он лёг бы днём своей последней строки.
                stored = False
                for start, end in logtext.split_by_day(raw):
                    stored = save_piece(cursor, user_id=requester_id, meta=meta, offset=offset + start,
                                        piece=raw[start:end]) or stored
        except Exception:
            log.exception('Журнал телефона: кусок сотрудника %s не записан', requester_id)
            return jsonify({"error": "Не удалось сохранить журнал"}), 500
        _maybe_prune(db)
        return jsonify({"status": "success", "stored": stored, "duplicate": not stored, "enabled": True,
                        "next_s": next_s}), 200

    def _admin_guard():
        requester_id, requester, error = resolve_requester()
        if error:
            message, status = error
            return None, (jsonify({"error": message}), status)
        if not is_super_admin(requester_id, requester):
            return None, (jsonify({"error": "Только суперадмин"}), 403)
        if not schema.ensure_schema(db):
            return None, (jsonify({"error": "Журнал телефона временно недоступен"}), 503)
        return requester_id, None

    @admin_bp.route('/phones', methods=['GET', 'OPTIONS'])
    @require_api_key
    def phones():
        if request.method == 'OPTIONS':
            return preflight()
        _requester_id, refusal = _admin_guard()
        if refusal:
            return refusal
        try:
            with db._get_cursor() as cursor:
                items = store.phones(cursor, retention_days())
        except Exception:
            log.exception('Журнал телефона: список телефонов не прочитан')
            return jsonify({"error": "Не удалось прочитать список"}), 500
        query = request.args.get('q')
        items = [item for item in items if matches_query(item, query)][:PHONES_LIMIT]
        for item in items:
            item['last_received_at'] = _iso(item['last_received_at'])
            item['last_line_at'] = _iso(item['last_line_at'])
        return jsonify({"status": "success", "items": items, "retention_days": retention_days(),
                        "interval_s": interval_seconds(), "enabled": upload_enabled()}), 200

    @admin_bp.route('/days', methods=['GET', 'OPTIONS'])
    @require_api_key
    def days():
        if request.method == 'OPTIONS':
            return preflight()
        _requester_id, refusal = _admin_guard()
        if refusal:
            return refusal
        try:
            with db._get_cursor() as cursor:
                user = resolve_user(cursor, request.args)
                if user is None:
                    return jsonify({"error": "Сотрудник не найден"}), 404
                items = store.days(cursor, user['id'])
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception:
            log.exception('Журнал телефона: дни не прочитаны')
            return jsonify({"error": "Не удалось прочитать журнал"}), 500
        for item in items:
            item['first_line_at'] = _iso(item['first_line_at'])
            item['last_line_at'] = _iso(item['last_line_at'])
        return jsonify({"status": "success", "user": user, "days": items,
                        "retention_days": retention_days()}), 200

    @admin_bp.route('/log', methods=['GET', 'OPTIONS'])
    @require_api_key
    def download():
        if request.method == 'OPTIONS':
            return preflight()
        requester_id, refusal = _admin_guard()
        if refusal:
            return refusal
        view = str(request.args.get('view') or 'all').strip().lower()
        drop_tags = logtext.SIP_TAGS if view == 'phone' else frozenset()
        try:
            start, end = logtext.day_window(request.args.get('date') or '', request.args.get('from'),
                                            request.args.get('to'))
        except ValueError as exc:
            message = str(exc)
            if 'isoformat' in message or 'Invalid' in message or not message:
                message = 'date — ГГГГ-ММ-ДД, например 2026-11-29'
            return jsonify({"error": message}), 400
        try:
            with db._get_cursor() as cursor:
                user = resolve_user(cursor, request.args)
                if user is None:
                    return jsonify({"error": "Сотрудник не найден"}), 404
                chunks = store.chunks_between(cursor, user['id'], start, end)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception:
            log.exception('Журнал телефона: куски не прочитаны')
            return jsonify({"error": "Не удалось прочитать журнал"}), 500
        if not chunks:
            return jsonify({"error": "За это время журнала нет"}), 404
        if sum(c['raw_bytes'] for c in chunks) > MAX_LOG_RAW_BYTES:
            return jsonify({"error": "Слишком большой период — сузьте время «с» и «по»"}), 413
        text, lines = build_log_text(chunks, start, end, drop_tags, user_id=user['id'])
        if not lines:
            return jsonify({"error": "За это время журнала нет"}), 404
        # Кто скачал чужой журнал — строкой в базе. Не записалось — журнал не отдаём: доступ без следа хуже отказа.
        try:
            with db._get_cursor() as cursor:
                store.log_access(cursor, admin_id=requester_id, user_id=user['id'], start=start, end=end,
                                 view='phone' if drop_tags else 'all', lines=lines)
        except Exception:
            log.exception('Журнал телефона: доступ суперадмина %s не записан — журнал не отдан', requester_id)
            return jsonify({"error": "Не удалось записать доступ к журналу"}), 500
        log.info('Журнал телефона: суперадмин %s скачал журнал сотрудника %s (%s) за %s–%s%s, строк %d',
                 requester_id, user['id'], user['sip_number'] or user['login'], start, end,
                 ' без SIP' if drop_tags else '', lines)
        tail = '-'.join(filter(None, [
            user['sip_number'] or str(user['id']), start.strftime('%Y-%m-%d'),
            start.strftime('%H%M') if request.args.get('from') else '',
            'phone' if drop_tags else '']))
        name = 'icore-diag-%s.log' % tail
        # BOM — как у самого файла на компьютере оператора: журнал открывают «Блокнотом».
        body = logtext.UTF8_BOM + text.encode('utf-8')
        return Response(body, status=200, mimetype='text/plain', headers={
            'Content-Type': 'text/plain; charset=utf-8',
            'Content-Disposition': 'attachment; filename="%s"' % name,
            # Портал на другом адресе, чем API: без этого браузер не отдаёт странице имя файла.
            'Access-Control-Expose-Headers': 'Content-Disposition',
            'Cache-Control': 'no-store',
        })

    return [phone_bp, admin_bp]
