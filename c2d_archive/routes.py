"""/api/c2d_archive/* — архив переписки Chat2Desk в разделе «Чаты ОП».

Читать — супер-админы и поимённо Омарова Ару (c2d_archive/access.py; владелец 01.12.2026:
«сделай чтобы доступы были у Ару Омаровой и у суперадминов»). Остальной аудитории «Чатов ОП»,
верификатору, «Потоку» и окну CRM архив закрыт.

Загружать — только супер-админу (scripts/c2d_archive_push.py), обычным входом.

    GET  /summary         период, сверка суток, сколько диалогов, чатов и файлов, таксопарки
    GET  /dialogs         список диалогов, как в Chat2Desk (водитель в канале): q (имя, телефон,
                          текст, № обращения), from, to (ГГГГ-ММ-ДД), park, cursor — свежие сверху,
                          по 50; с поиском — диалоги с найденным обращением (hit_chat_id)
    GET  /dialogs/<id>    диалог целиком: обращения по порядку, сообщения, «Карточка клиента»;
                          файлы — подписанные ссылки на час
    POST /import          часть суток: {chats: […], day: {…} | null, meta: {…} | null};
                          тело можно прислать сжатым (Content-Encoding: gzip)
"""
import gzip
import io
import json
import logging
from datetime import date

from flask import Blueprint, g, jsonify, request

from c2d_archive import access
from c2d_archive import files as archive_files
from c2d_archive import schema, store

log = logging.getLogger(__name__)

MAX_IMPORT_BYTES = 64 * 1024 * 1024     # распакованное тело одной части


def _day(value):
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def build_c2d_archive_blueprint(*, db, require_api_key, is_super_admin, get_gcs_client, signer=None):
    bp = Blueprint('c2d_archive', __name__, url_prefix='/api/c2d_archive')
    signer = signer or archive_files.Signer(get_gcs_client)

    def fail(message, status, code=None):
        payload = {'error': message}
        if code:
            payload['code'] = code
        return jsonify(payload), status

    def guarded(handler):
        def wrapper(*args, **kwargs):
            if not access.may_read(getattr(g, 'user_id', None), is_super_admin, getattr(g, 'auth_scope', None)):
                return fail('Архив Chat2Desk открыт супер-админам и главе СЗоВ', 403, 'FORBIDDEN')
            if not schema.ensure_schema(db):
                return fail('Архив временно недоступен', 503, 'SCHEMA')
            try:
                return handler(*args, **kwargs)
            except Exception:  # noqa: BLE001
                log.exception('Архив Chat2Desk: ошибка в %s', request.path)
                return fail('Внутренняя ошибка архива', 500, 'INTERNAL')
        wrapper.__name__ = handler.__name__
        return wrapper

    @bp.route('/summary', methods=['GET', 'OPTIONS'])
    @require_api_key
    @guarded
    def archive_summary():
        with db._get_cursor() as cursor:
            return jsonify(store.summary(cursor))

    @bp.route('/dialogs', methods=['GET', 'OPTIONS'])
    @require_api_key
    @guarded
    def archive_dialogs():
        args = request.args
        with db._get_cursor() as cursor:
            return jsonify(store.list_dialogs(
                cursor, query=args.get('q', ''), day_from=_day(args.get('from')),
                day_to=_day(args.get('to')), park=(args.get('park') or None),
                cursor_value=args.get('cursor') or None, limit=args.get('limit', type=int)))

    @bp.route('/dialogs/<int:dialog_id>', methods=['GET', 'OPTIONS'])
    @require_api_key
    @guarded
    def archive_dialog(dialog_id):
        with db._get_cursor() as cursor:
            result = store.get_dialog(cursor, dialog_id, signer)
        if result is None:
            return fail('Диалог не найден', 404, 'NOT_FOUND')
        return jsonify(result)

    @bp.route('/import', methods=['POST', 'OPTIONS'])
    @require_api_key
    def archive_import():
        user_id = getattr(g, 'user_id', None)
        if user_id is None or not is_super_admin(user_id) or getattr(g, 'auth_scope', None):
            return fail('Загружать архив может только супер-админ', 403, 'FORBIDDEN')
        if not schema.ensure_schema(db):
            return fail('Архив временно недоступен', 503, 'SCHEMA')
        raw = request.get_data(cache=False) or b''
        try:
            if request.headers.get('Content-Encoding', '').lower() == 'gzip' or raw[:2] == b'\x1f\x8b':
                with gzip.GzipFile(fileobj=io.BytesIO(raw)) as handle:
                    raw = handle.read(MAX_IMPORT_BYTES + 1)
            if len(raw) > MAX_IMPORT_BYTES:
                return fail('Слишком большая часть — делите сутки мельче', 413, 'TOO_LARGE')
            payload = json.loads(raw.decode('utf-8'))
        except (OSError, ValueError):
            return fail('Тело не читается: нужен JSON (можно gzip)', 400, 'BAD_BODY')
        if not isinstance(payload, dict):
            return fail('Тело не читается: нужен объект JSON', 400, 'BAD_BODY')
        day = payload.get('day') if isinstance(payload.get('day'), dict) else None
        if day and not _day(day.get('day')):
            return fail('day.day — ГГГГ-ММ-ДД', 400, 'BAD_DAY')
        try:
            with db._get_cursor() as cursor:
                chats, files = store.save_chats(cursor, payload.get('chats') or [])
                store.save_meta(cursor, payload.get('meta'))
                if day:
                    store.save_day(cursor, day, int(user_id))
        except Exception:  # noqa: BLE001
            log.exception('Архив Chat2Desk: часть суток %s не записана', (day or {}).get('day'))
            return fail('Часть не записана — смотрите лог', 500, 'INTERNAL')
        return jsonify({'chats': chats, 'files': files, 'day': (day or {}).get('day')})

    return bp
