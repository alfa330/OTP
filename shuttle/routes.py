# -*- coding: utf-8 -*-
"""HTTP-эндпоинты раздела «Шаттл» (Flask Blueprint /api/shuttle).

Устроен как complaints/routes.py: фабрика получает зависимости аргументами
(обратный импорт из bot_schedule2 был бы циклом), каждый роут проходит общий
каркас — preflight, авторизация, контекст доступа, гейт раздела, — ошибки
отдаются {"error": "..."} по-русски.

    GET  /board?q=                 новые целиком (до NEW_LIST_LIMIT) + первая
                                   порция обработанных + счётчики и права;
                                   q — поиск по ФИО, телефону, driver_id, ВУ
    GET  /done?offset=N&q=         следующая порция обработанных
    POST /exports                  «Выгрузить»: все новые → файл, они
                                   становятся обработанными
    GET  /exports                  журнал выгрузок (суперадмин)
    GET  /exports/<id>/file        файл выгрузки ещё раз (суперадмин)
    POST /exports/<id>/rollback    откат выгрузки (суперадмин)

QR-замка нет: раздел открыт только СВ, главе и админам, а им подтверждать
доступ не у кого (то же правило, что crm/access.requires_sensitive_qr).
"""

import logging
from functools import wraps

from flask import Blueprint, jsonify, request, send_file

from . import access, queries, report, schema

DONE_PAGE_SIZE = 50
JOURNAL_PAGE_SIZE = 50


def _int_arg(name, default=0):
    try:
        return max(0, int(request.args.get(name, default)))
    except (TypeError, ValueError):
        return default


def _send_workbook(stream, name, export_id=None, count=None):
    response = send_file(stream, mimetype=report.XLSX_MIME, as_attachment=True,
                         download_name=name)
    # Страница и API — разные origin: без Expose-Headers fetch не видит имени
    # файла и скачивает запасное, а два файла подряд браузер перезапишет одним.
    exposed = ['Content-Disposition']
    if export_id is not None:
        response.headers['X-Shuttle-Export-Id'] = str(export_id)
        response.headers['X-Shuttle-Export-Count'] = str(count or 0)
        exposed += ['X-Shuttle-Export-Id', 'X-Shuttle-Export-Count']
    response.headers['Access-Control-Expose-Headers'] = ', '.join(exposed)
    return response


def build_shuttle_blueprint(*, db, require_api_key, build_cors_preflight_response,
                            resolve_requester, excel_text_warning=None):
    bp = Blueprint('shuttle', __name__, url_prefix='/api/shuttle')

    def route(rule, methods=('GET',), journal=False, rollback=False):
        all_methods = tuple(methods) + ('OPTIONS',)

        def decorator(handler):
            @bp.route(rule, methods=list(all_methods), endpoint=handler.__name__)
            @require_api_key
            @wraps(handler)
            def wrapper(*args, **kwargs):
                if request.method == 'OPTIONS':
                    return build_cors_preflight_response()
                try:
                    requester_id, _requester, error = resolve_requester()
                    if error:
                        message, status = error
                        return jsonify({"error": message}), status
                    with db._get_cursor() as cursor:
                        ctx = queries.load_access_context(cursor, requester_id)
                        ready = schema.schema_is_ready(cursor) if ctx else False
                    if not ctx:
                        return jsonify({"error": "Пользователь не найден"}), 404
                    if not access.can_open_section(ctx):
                        return jsonify({"error": "Раздел «Шаттл» вам не открыт",
                                        "code": "SHUTTLE_SECTION_CLOSED"}), 403
                    if journal and not access.can_view_journal(ctx):
                        return jsonify({"error": "Журнал выгрузок открыт только суперадминам",
                                        "code": "SHUTTLE_FORBIDDEN"}), 403
                    if rollback and not access.can_rollback(ctx):
                        return jsonify({"error": "Откатывать выгрузки могут только суперадмины",
                                        "code": "SHUTTLE_FORBIDDEN"}), 403
                    if not ready:
                        return jsonify({"error": "Раздел ещё не готов: таблицы не созданы",
                                        "code": "SHUTTLE_SCHEMA_NOT_READY"}), 503
                    return handler(*args, ctx=ctx, **kwargs)
                except Exception as exc:  # noqa: BLE001
                    logging.exception('shuttle: ошибка в %s', rule)
                    return jsonify({"error": "Внутренняя ошибка раздела «Шаттл»",
                                    "detail": str(exc)[:200]}), 500
            return wrapper
        return decorator

    @route('/board')
    def shuttle_board(ctx):
        q = request.args.get('q', '')
        with db._get_cursor() as cursor:
            # Счётчики — всегда по всей доске: по ним кнопка «Выгрузить», а
            # выгрузка забирает все новые, что бы ни было в поиске.
            counters = queries.counters(cursor)
            matched = queries.counters(cursor, q) if queries.search_clause(q)[0] else None
            new = queries.list_new(cursor, q=q)
            done = queries.list_done(cursor, limit=DONE_PAGE_SIZE, q=q)
        shown = matched or counters
        return jsonify({
            'capabilities': access.capabilities(ctx),
            'counters': counters,
            'matched': matched,
            'new': [queries.public_item(item) for item in new],
            # Новых больше, чем показано: выгрузка всё равно заберёт все.
            'new_truncated': shown['new'] > len(new),
            'done': [queries.public_item(item) for item in done],
            'done_has_more': shown['done'] > len(done),
        })

    @route('/done')
    def shuttle_done(ctx):
        offset = _int_arg('offset')
        with db._get_cursor() as cursor:
            items = queries.list_done(cursor, limit=DONE_PAGE_SIZE + 1, offset=offset,
                                      q=request.args.get('q', ''))
        return jsonify({
            'items': [queries.public_item(item) for item in items[:DONE_PAGE_SIZE]],
            'has_more': len(items) > DONE_PAGE_SIZE,
        })

    @route('/exports', methods=('POST',))
    def shuttle_export(ctx):
        """Все новые — в файл тому, кто нажал, и в обработанные.

        Файл собирается в той же транзакции, что и отметка: не собрался —
        откат, и обращения остаются новыми, а не «обработанными» без файла.
        """
        with db._get_cursor() as cursor:
            made = queries.export_new(cursor, user_id=ctx['user_id'], user_name=ctx.get('name'))
            if not made:
                return jsonify({"error": "Новых обращений нет — выгружать нечего",
                                "code": "SHUTTLE_NOTHING_NEW"}), 409
            export_id, created_at = made
            items = queries.export_items(cursor, export_id)
            stream = report.build_workbook(items, text_warning_patch=excel_text_warning)
        logging.info('shuttle: выгрузка %s — %d обращений, %s', export_id, len(items),
                     ctx.get('name'))
        return _send_workbook(stream, report.filename(export_id, created_at),
                              export_id=export_id, count=len(items))

    @route('/exports', journal=True)
    def shuttle_journal(ctx):
        offset = _int_arg('offset')
        with db._get_cursor() as cursor:
            items = queries.journal(cursor, limit=JOURNAL_PAGE_SIZE + 1, offset=offset)
        return jsonify({
            'items': [queries.public_export(item) for item in items[:JOURNAL_PAGE_SIZE]],
            'has_more': len(items) > JOURNAL_PAGE_SIZE,
        })

    @route('/exports/<int:export_id>/file', journal=True)
    def shuttle_export_file(export_id, ctx):
        with db._get_cursor() as cursor:
            export = queries.get_export(cursor, export_id)
            if not export:
                return jsonify({"error": "Выгрузка не найдена"}), 404
            items = queries.export_items(cursor, export_id)
        if not items:
            return jsonify({"error": "Обращений этой выгрузки больше нет в «Обращениях»"}), 410
        stream = report.build_workbook(items, text_warning_patch=excel_text_warning)
        return _send_workbook(stream, report.filename(export_id, export['created_at']))

    @route('/exports/<int:export_id>/rollback', methods=('POST',), rollback=True)
    def shuttle_rollback(export_id, ctx):
        with db._get_cursor() as cursor:
            export = queries.get_export(cursor, export_id)
            if not export:
                return jsonify({"error": "Выгрузка не найдена"}), 404
            returned = queries.rollback(cursor, export_id, user_id=ctx['user_id'],
                                        user_name=ctx.get('name'))
            if returned is None:
                return jsonify({"error": "Эта выгрузка уже откатана",
                                "code": "SHUTTLE_ALREADY_ROLLED_BACK"}), 409
            export = queries.get_export(cursor, export_id)
        logging.info('shuttle: откат выгрузки %s — %d обращений снова новые, %s',
                     export_id, returned, ctx.get('name'))
        return jsonify({'ok': True, 'returned': returned,
                        'export': queries.public_export(export)})

    return bp
