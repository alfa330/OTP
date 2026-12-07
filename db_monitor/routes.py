# -*- coding: utf-8 -*-
"""HTTP раздела «База данных» — только суперадмин, только чтение.

GET /api/admin/db-monitor/overview?period=1h|6h|24h|7d|30d
    плитки «сейчас», итоги периода, ряды графиков (запросы, время, транзакции, соединения, диск, строки,
    ожидания, размер), пять самых тяжёлых запросов периода и состояние сборщика
GET /api/admin/db-monitor/queries?period=1h|6h|24h|7d&sort=time|calls|mean|rows|read&q=
    запросы периода по убыванию выбранного, с долей от итога; q — поиск по тексту (имя таблицы, слово)
GET /api/admin/db-monitor/queries/<ref>?period=
    карточка запроса: полный текст, итоги и ряд за период, счётчики «с начала учёта» из pg_stat_statements
GET /api/admin/db-monitor/live
    сеансы базы сейчас: кто держит соединения (роль и под портала), занятые запросы, ожидания блокировок
GET /api/admin/db-monitor/tables
    таблицы: размер, строки, мёртвые строки, сканы, когда чистились

Ответы не кэшируются (Cache-Control: no-store): в «Сейчас» текст запроса — как его выполняет база, со значениями.
Фабрика получает зависимости аргументами: обратный импорт из монолита был бы циклом.
"""
import logging
from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, request

from . import collect, rates, report, schema, store

log = logging.getLogger(__name__)

QUERY_LIMIT = 100
TOP_ON_OVERVIEW = 5
STATEMENT_TIMEOUT = '15s'
# Шаг точек в карточке запроса: окно сборщика — 10 минут, мельче не бывает.
QUERY_STEPS = {'1h': 600, '6h': 600, '24h': 1800, '7d': 3 * 3600}


def _now():
    return datetime.now(timezone.utc)


def _period(code, allowed=None):
    code = rates.period_of(code, allowed)
    seconds, step = rates.PERIODS[code]
    end = _now()
    return code, seconds, step, end - timedelta(seconds=seconds), end


def _period_json(code, seconds, step, start, end):
    return {'code': code, 'seconds': seconds, 'step': step, 'start': report.ms(start), 'end': report.ms(end)}


def _window_start(end, seconds):
    """С какого окна считать период по запросам: последние окна целиком (текущее ещё не записано)."""
    return rates.window_start(end) - timedelta(seconds=seconds)


def _no_store(response, status=200):
    response.headers['Cache-Control'] = 'no-store'
    return response, status


def build_db_monitor_blueprint(*, db, require_api_key, preflight, resolve_requester, is_super_admin):
    bp = Blueprint('db_monitor_admin', __name__, url_prefix='/api/admin/db-monitor')

    def _guard(needs_schema=True):
        requester_id, requester, error = resolve_requester()
        if error:
            message, status = error
            return jsonify({"error": message}), status
        if not is_super_admin(requester_id, requester):
            return jsonify({"error": "Только суперадмин"}), 403
        if needs_schema and not schema.ensure_schema(db):
            return jsonify({"error": "Раздел временно недоступен — схема не создана"}), 503
        return None

    def _read(handler, what):
        try:
            with db._get_cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = %s", (STATEMENT_TIMEOUT,))
                cursor.execute('SET TRANSACTION READ ONLY')
                return _no_store(jsonify(handler(cursor)))
        except Exception:
            log.exception('База данных (раздел): %s не прочитаны', what)
            return jsonify({"error": "Не удалось прочитать данные базы — попробуйте ещё раз"}), 500

    @bp.route('/overview', methods=['GET', 'OPTIONS'])
    @require_api_key
    def overview():
        if request.method == 'OPTIONS':
            return preflight()
        refusal = _guard()
        if refusal:
            return refusal
        code, seconds, step, start, end = _period(request.args.get('period'))

        def handler(cursor):
            limits = collect.limits(cursor)
            block = limits['block_size']
            rows = store.series(cursor, start, end, step)
            latest = store.latest(cursor)
            size_now, size_day_ago = store.last_size(cursor)
            source = collect.statements_source(cursor)
            now = report.build_now(latest, end)
            now['db_size_bytes'] = size_now
            now['db_size_day_ago'] = size_day_ago
            query_start = _window_start(end, min(seconds, rates.PERIODS['7d'][0]))
            totals = store.window_totals(cursor, query_start)
            top_rows, _matched = store.top_queries(cursor, query_start, 'time', None, TOP_ON_OVERVIEW)
            top, _other, _summary = report.build_queries(top_rows, totals, block, with_other=False)
            first = store.first_sample_at(cursor)
            return {
                'period': _period_json(code, seconds, step, start, end),
                'limits': dict(limits, started_at=report.ms(limits['started_at'])),
                'collector': {
                    'first_sample_at': report.ms(first),
                    'last_sample_at': now.get('at'),
                    'stale': now.get('stale', True),
                    'statements': source is not None,
                },
                'now': now,
                'totals': report.build_totals(rows, block),
                'series': report.build_series(rows, start, end, step, block),
                'top': top,
                'top_period': code if seconds <= rates.PERIODS['7d'][0] else '7d',
            }

        return _read(handler, 'обзор')

    @bp.route('/queries', methods=['GET', 'OPTIONS'])
    @require_api_key
    def queries():
        if request.method == 'OPTIONS':
            return preflight()
        refusal = _guard()
        if refusal:
            return refusal
        code, seconds, step, start, end = _period(request.args.get('period'), rates.QUERY_PERIODS)
        sort = request.args.get('sort') if request.args.get('sort') in store.SORTS else 'time'
        search = str(request.args.get('q') or '').strip()[:200] or None

        def handler(cursor):
            block = collect.limits(cursor)['block_size']
            window_start = _window_start(end, seconds)
            totals = store.window_totals(cursor, window_start)
            rows, matched = store.top_queries(cursor, window_start, sort, search, QUERY_LIMIT)
            items, other, summary = report.build_queries(rows, totals, block, with_other=not search)
            return {
                'period': _period_json(code, seconds, step, window_start, end),
                'sort': sort,
                'search': search,
                'statements': collect.statements_source(cursor) is not None,
                'summary': summary,
                'items': items,
                'matched': matched,
                'other': other if other and other['calls'] else None,
            }

        return _read(handler, 'запросы')

    @bp.route('/queries/<int:ref>', methods=['GET', 'OPTIONS'])
    @require_api_key
    def query_card(ref):
        if request.method == 'OPTIONS':
            return preflight()
        refusal = _guard()
        if refusal:
            return refusal
        code, seconds, _step, _start, end = _period(request.args.get('period'), rates.QUERY_PERIODS)
        step = QUERY_STEPS[code]

        def handler(cursor):
            row = store.query_row(cursor, ref)
            if not row:
                return None
            block = collect.limits(cursor)['block_size']
            window_start = _window_start(end, seconds)
            totals = store.window_totals(cursor, window_start)
            series_rows = store.query_series(cursor, ref, window_start, step)
            own = {'ref': ref, 'calls': sum(int(r['calls']) for r in series_rows),
                   'exec_ms': sum(float(r['exec_ms']) for r in series_rows),
                   'row_count': sum(int(r['row_count']) for r in series_rows),
                   'shared_read': sum(int(r['shared_read']) for r in series_rows),
                   'shared_hit': None, 'temp_written': 0, 'query': None, 'role': row['role'],
                   'toplevel': row['toplevel']}
            source = collect.statements_source(cursor)
            current = None
            if source is not None:
                cursor.execute('SAVEPOINT db_monitor_card')
                try:
                    current = collect.statement_now(cursor, source, row['userid'], row['queryid'], row['toplevel'])
                    cursor.execute('RELEASE SAVEPOINT db_monitor_card')
                except Exception:
                    cursor.execute('ROLLBACK TO SAVEPOINT db_monitor_card')
                    log.warning('База данных (раздел): счётчики запроса %s из pg_stat_statements не прочитаны', ref)
            period_totals = report.query_item(own, totals, block)
            return {
                'period': _period_json(code, seconds, step, window_start, end),
                'query': {
                    'ref': ref,
                    'text': row['query'],
                    'tables': rates.tables_in_query(row['query'], limit=12),
                    'role': row['role'],
                    'toplevel': bool(row['toplevel']),
                    'first_seen_at': report.ms(row['first_seen_at']),
                    'last_seen_at': report.ms(row['last_seen_at']),
                },
                'totals': {name: period_totals[name] for name in
                           ('calls', 'exec_ms', 'mean_ms', 'rows', 'read_bytes', 'share_time', 'share_calls')},
                'series': report.build_query_series(series_rows, window_start, end, step),
                'now': report.build_query_now(current, block),
            }

        try:
            with db._get_cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = %s", (STATEMENT_TIMEOUT,))
                cursor.execute('SET TRANSACTION READ ONLY')
                body = handler(cursor)
        except Exception:
            log.exception('База данных (раздел): карточка запроса %s не прочитана', ref)
            return jsonify({"error": "Не удалось прочитать запрос — попробуйте ещё раз"}), 500
        if body is None:
            return jsonify({"error": "Запрос не найден — его история уже убрана"}), 404
        return _no_store(jsonify(body))

    @bp.route('/live', methods=['GET', 'OPTIONS'])
    @require_api_key
    def live():
        if request.method == 'OPTIONS':
            return preflight()
        refusal = _guard(needs_schema=False)
        if refusal:
            return refusal

        def handler(cursor):
            limits = collect.limits(cursor)
            body = report.build_live(collect.sessions(cursor), limits['role'], _now())
            body['limits'] = dict(limits, started_at=report.ms(limits['started_at']))
            return body

        return _read(handler, 'сеансы')

    @bp.route('/tables', methods=['GET', 'OPTIONS'])
    @require_api_key
    def tables():
        if request.method == 'OPTIONS':
            return preflight()
        refusal = _guard(needs_schema=False)
        if refusal:
            return refusal

        def handler(cursor):
            items, totals = report.build_tables(collect.tables(cursor))
            return {'at': report.ms(_now()), 'items': items, 'totals': totals}

        return _read(handler, 'таблицы')

    return bp
