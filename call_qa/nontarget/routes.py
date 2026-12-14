# -*- coding: utf-8 -*-
"""Ручки вкладки «Маркетинг» раздела «ИИ-оценка»: /api/ai-qa/nontarget/*.

Кто что может, решает access(requester_id) из монолита (bot_schedule2._ai_qa_nontarget_access) —
одним словарём: view (вкладка видна), manage (настройки, ручной проход, повтор сводки), review
(разметка РОП — правильный вердикт), react (реакция ОП на 🔴). Здесь эти флаги только сверяются.

Номер клиента наружу не отдаётся вовсе — только маской, как в отбивках (БФТ 8.4): полный номер
живёт в Syntony, и кому он нужен, тот видит его там.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from urllib.parse import quote

from flask import Blueprint, Response, g, jsonify, request

from . import notify, report, rules, schema, store
from .syntony import ALMATY

logger = logging.getLogger(__name__)

MAX_PERIOD_DAYS = 62
_BACKGROUND = ThreadPoolExecutor(max_workers=1, thread_name_prefix='nt-api')
_RUNNING = set()
_RUNNING_LOCK = threading.Lock()


def _iso_local(value):
    """Момент → стенные часы Алматы без пояса ('2026-12-13T10:42:05'); дата → '2026-12-13'."""
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(ALMATY).replace(tzinfo=None)
        return value.strftime('%Y-%m-%dT%H:%M:%S')
    if isinstance(value, date):
        return value.isoformat()
    return value


def _parse_day(value):
    try:
        return datetime.strptime(str(value or '').strip()[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def _today():
    return datetime.now(ALMATY).date()


def _lead_row(lead):
    """Строка списка дня — без ленты и чек-листа целиком."""
    checklist = lead.get('checklist') or []
    info = rules.VERDICTS.get(lead.get('verdict')) or {}
    return {
        'lead_id': lead['lead_id'],
        'closed_at': _iso_local(lead.get('closed_at')),
        'created_at': _iso_local(lead.get('created_at')),
        'park_name': lead.get('park_name'),
        'city': lead.get('city'),
        'channel': lead.get('channel'),
        'channel_label': report.channel_label(lead.get('channel')),
        'source': lead.get('utm_source') or lead.get('source'),
        'campaign': lead.get('utm_campaign'),
        'direction': lead.get('direction'),
        'assigned_name': lead.get('assigned_name'),
        'reason': lead.get('reason'),
        'actual_reason': lead.get('actual_reason') if lead.get('actual_reason') != rules.UNKNOWN_REASON else None,
        'verdict': lead.get('verdict'),
        'verdict_tone': info.get('tone'),
        'state': lead.get('state'),
        'error': lead.get('error') if lead.get('state') == 'error' else None,
        'phone_display': rules.mask_phone(lead.get('phone'), lead.get('phone_masked')),
        'violations': rules.violations(checklist),
        'summary': lead.get('summary'),
        'reaction': lead.get('reaction'),
        'human_verdict': lead.get('human_verdict'),
        'duplicate_of': lead.get('duplicate_of'),
        'urgent_sent': bool(lead.get('urgent_sent_at')),
        'driver_registered': lead.get('driver_registered'),
        'is_active': lead.get('is_active'),
    }


def build_nontarget_blueprint(*, db, require_api_key, build_cors_preflight, access, user_names,
                              chat_channels, run_day, reanalyze):
    """access(requester_id) → {view, manage, review, react}; user_names([id]) → {id: ФИО};
    chat_channels() → [{chat_id, title}] — чаты, где есть бот; run_day(day, triggered_by) и
    reanalyze(lead_id) — проход и переразбор (зовутся фоном)."""
    bp = Blueprint('ai_qa_nontarget', __name__, url_prefix='/api/ai-qa/nontarget')

    def guard(flag='view'):
        requester_id = getattr(g, 'user_id', None)
        rights = access(requester_id) if requester_id else {}
        if not rights.get('view') or not rights.get(flag):
            return None, rights, (jsonify({'error': 'Вкладка «Маркетинг» вам не открыта'}), 403)
        with db._get_cursor() as cursor:
            if not schema.schema_is_ready(cursor):
                return None, rights, (jsonify({'error': 'Разбор нецелевых ещё не развёрнут на сервере'}), 503)
        return requester_id, rights, None

    def background(key, fn, *args):
        with _RUNNING_LOCK:
            if key in _RUNNING:
                return False
            _RUNNING.add(key)

        def job():
            try:
                fn(*args)
            except Exception:  # noqa: BLE001
                logger.exception('nontarget: фоновая задача %s упала', key)
            finally:
                with _RUNNING_LOCK:
                    _RUNNING.discard(key)
        _BACKGROUND.submit(job)
        return True

    @bp.route('/days', methods=['GET', 'OPTIONS'])
    @require_api_key
    def days():
        if request.method == 'OPTIONS':
            return build_cors_preflight()
        _uid, rights, err = guard()
        if err:
            return err
        with db._get_cursor() as cursor:
            items = report.days_list(cursor)
            settings, _meta = store.load_settings(cursor)
            runs = store.recent_runs(cursor, 1)
        for item in items:
            item['sent_at'] = _iso_local(item.get('sent_at'))
        return jsonify({'status': 'success', 'items': items, 'rights': rights,
                        'chat_ready': bool(settings['notify'].get('chat_id')),
                        'enabled': settings['enabled'],
                        'last_run': _run_public(runs[0]) if runs else None,
                        'verdicts': _verdicts_public()}), 200

    @bp.route('/day', methods=['GET', 'OPTIONS'])
    @require_api_key
    def day_view():
        if request.method == 'OPTIONS':
            return build_cors_preflight()
        _uid, rights, err = guard()
        if err:
            return err
        day = _parse_day(request.args.get('day'))
        if day is None:
            return jsonify({'error': 'Укажите день'}), 400
        with db._get_cursor() as cursor:
            data, _rows = report.day_summary(cursor, day)
            cursor.execute("SELECT %s FROM qa_nt_leads WHERE report_day = %%s ORDER BY closed_at DESC"
                           % ', '.join(store.LEAD_COLUMNS), (day,))
            leads = [store._row(row) for row in cursor.fetchall()]
            summary = store.summary_row(cursor, day)
        merged_count = {}
        for lead in leads:
            if lead.get('duplicate_of'):
                merged_count[lead['duplicate_of']] = merged_count.get(lead['duplicate_of'], 0) + 1
        rows = []
        for lead in leads:
            if lead.get('state') == 'merged':
                continue
            row = _lead_row(lead)
            row['duplicates'] = merged_count.get(lead['lead_id'], 0)
            rows.append(row)
        return jsonify({'status': 'success', 'day': day.isoformat(), 'stats': data, 'items': rows,
                        'summary': _summary_public(summary), 'rights': rights}), 200

    @bp.route('/period', methods=['GET', 'OPTIONS'])
    @require_api_key
    def period_view():
        if request.method == 'OPTIONS':
            return build_cors_preflight()
        _uid, _rights, err = guard()
        if err:
            return err
        day_from, day_to = _parse_day(request.args.get('from')), _parse_day(request.args.get('to'))
        if not day_from or not day_to or day_from > day_to:
            return jsonify({'error': 'Укажите период'}), 400
        if (day_to - day_from).days >= MAX_PERIOD_DAYS:
            return jsonify({'error': 'Период — не больше %d дней' % MAX_PERIOD_DAYS}), 400
        with db._get_cursor() as cursor:
            data = report.period_summary(cursor, day_from, day_to)
        return jsonify({'status': 'success', 'from': day_from.isoformat(), 'to': day_to.isoformat(),
                        'stats': data}), 200

    @bp.route('/lead/<lead_id>', methods=['GET', 'OPTIONS'])
    @require_api_key
    def lead_view(lead_id):
        if request.method == 'OPTIONS':
            return build_cors_preflight()
        _uid, rights, err = guard()
        if err:
            return err
        with db._get_cursor() as cursor:
            lead = store.get_lead(cursor, lead_id)
            if lead is None:
                return jsonify({'error': 'Заявка не найдена'}), 404
            if lead.get('duplicate_of'):
                keeper = store.get_lead(cursor, lead['duplicate_of'])
                if keeper is not None:
                    lead = keeper
            cursor.execute("SELECT lead_id, closed_at, reason FROM qa_nt_leads WHERE duplicate_of = %s "
                           "ORDER BY closed_at", (lead['lead_id'],))
            duplicates = [{'lead_id': r[0], 'closed_at': _iso_local(r[1]), 'reason': r[2]}
                          for r in cursor.fetchall()]
            audio = {}
            ids = [item['id'] for item in (lead.get('timeline') or []) if item.get('kind') == 'call']
            if ids:
                cursor.execute("SELECT linkedid, audio_path FROM qa_nt_calls WHERE linkedid = ANY(%s) "
                               "AND audio_path IS NOT NULL", (ids,))
                audio = {row[0]: row[1] for row in cursor.fetchall()}
        from . import media
        names = user_names([uid for uid in (lead.get('human_by'), lead.get('reaction_by')) if uid])
        timeline = []
        for item in lead.get('timeline') or []:
            item = dict(item)
            if item.get('kind') == 'call' and audio.get(item['id']):
                item['audio_url'] = media.signed_url(audio[item['id']])
            timeline.append(item)
        info = rules.VERDICTS.get(lead.get('verdict')) or {}
        out = _lead_row(lead)
        out.update({
            'report_day': _iso_local(lead.get('report_day')),
            'status_category': lead.get('status_category'),
            'pipeline_name': lead.get('pipeline_name'),
            'utm_medium': lead.get('utm_medium'), 'utm_content': lead.get('utm_content'),
            'form_name': lead.get('form_name'), 'tags': lead.get('tags'),
            'direction_label': rules.DIRECTION_LABELS.get(lead.get('direction')),
            'phone_found': bool(lead.get('phone')), 'phone_source': lead.get('phone_source'),
            'verdict_label': info.get('label'), 'verdict_action': info.get('action'),
            'client_is_target': lead.get('client_is_target'),
            'action': lead.get('action'),
            'checklist': lead.get('checklist') or [],
            'facts': lead.get('facts') or {},
            'timeline': timeline,
            'analyzed_at': _iso_local(lead.get('analyzed_at')),
            'model': (lead.get('ai_meta') or {}).get('model'),
            'attempts': lead.get('attempts'),
            'human_comment': lead.get('human_comment'),
            'human_by_name': names.get(lead.get('human_by')),
            'human_at': _iso_local(lead.get('human_at')),
            'reaction_comment': lead.get('reaction_comment'),
            'reaction_name': lead.get('reaction_name') or names.get(lead.get('reaction_by')),
            'reaction_via': lead.get('reaction_via'),
            'reaction_at': _iso_local(lead.get('reaction_at')),
            'current_stage': lead.get('current_stage'),
            'driver_first_ride': lead.get('driver_first_ride'),
            'urgent_sent_at': _iso_local(lead.get('urgent_sent_at')),
            'duplicates_list': duplicates,
            'stages': lead.get('stages') or [],
        })
        return jsonify({'status': 'success', 'lead': out, 'rights': rights,
                        'reanalyzing': ('lead', lead['lead_id']) in _RUNNING}), 200

    @bp.route('/lead/<lead_id>/review', methods=['POST', 'OPTIONS'])
    @require_api_key
    def lead_review(lead_id):
        """Разметка РОП: правильный вердикт (или снять разметку) и комментарий."""
        if request.method == 'OPTIONS':
            return build_cors_preflight()
        uid, _rights, err = guard('review')
        if err:
            return err
        body = request.get_json(silent=True) or {}
        verdict = body.get('verdict')
        if verdict is not None and verdict not in rules.VERDICTS:
            return jsonify({'error': 'Неизвестный вердикт'}), 400
        comment = str(body.get('comment') or '').strip()[:1000] or None
        with db._get_cursor() as cursor:
            cursor.execute("""
                UPDATE qa_nt_leads
                   SET human_verdict = %s, human_comment = %s,
                       human_by = CASE WHEN %s IS NULL THEN NULL ELSE %s END,
                       human_at = CASE WHEN %s IS NULL THEN NULL ELSE now() END, updated_at = now()
                 WHERE lead_id = %s AND state = 'done'
                RETURNING human_at
            """, (verdict, comment if verdict else None, verdict, uid, verdict, lead_id))
            row = cursor.fetchone()
        if row is None:
            return jsonify({'error': 'Разметить можно только разобранную заявку'}), 409
        return jsonify({'status': 'success', 'human_verdict': verdict, 'human_at': _iso_local(row[0])}), 200

    @bp.route('/lead/<lead_id>/reaction', methods=['POST', 'OPTIONS'])
    @require_api_key
    def lead_reaction(lead_id):
        """Реакция ОП из портала — то же, что кнопки срочной в Telegram."""
        if request.method == 'OPTIONS':
            return build_cors_preflight()
        uid, _rights, err = guard('react')
        if err:
            return err
        body = request.get_json(silent=True) or {}
        action = body.get('action')
        comment = str(body.get('comment') or '').strip()[:1000] or None
        if action not in ('returned', 'disputed'):
            return jsonify({'error': 'Неизвестная реакция'}), 400
        name = user_names([uid]).get(uid)
        try:
            lead, _already = notify.record_reaction(db, lead_id, action, user_id=uid, user_name=name,
                                                    via='portal', comment=comment)
        except LookupError:
            return jsonify({'error': 'Заявка не найдена'}), 404
        try:
            with db._get_cursor() as cursor:
                settings, _meta = store.load_settings(cursor)
            notify.refresh_urgent_message(db, lead, settings)
        except Exception:  # noqa: BLE001 — реакция записана, сообщение в чате обновится не всегда
            logger.warning('nontarget: сообщение срочной не обновлено', exc_info=True)
        return jsonify({'status': 'success', 'reaction': lead.get('reaction'),
                        'reaction_name': lead.get('reaction_name'),
                        'reaction_at': _iso_local(lead.get('reaction_at')),
                        'reaction_comment': lead.get('reaction_comment')}), 200

    @bp.route('/lead/<lead_id>/reanalyze', methods=['POST', 'OPTIONS'])
    @require_api_key
    def lead_reanalyze(lead_id):
        if request.method == 'OPTIONS':
            return build_cors_preflight()
        _uid, _rights, err = guard('manage')
        if err:
            return err
        started = background(('lead', lead_id), reanalyze, lead_id)
        return jsonify({'status': 'started' if started else 'running'}), 202

    @bp.route('/settings', methods=['GET', 'PUT', 'OPTIONS'])
    @require_api_key
    def settings_view():
        if request.method == 'OPTIONS':
            return build_cors_preflight()
        uid, rights, err = guard('view' if request.method == 'GET' else 'manage')
        if err:
            return err
        if request.method == 'PUT':
            body = request.get_json(silent=True) or {}
            with db._get_cursor() as cursor:
                current, _meta = store.load_settings(cursor)
                merged = dict(current)
                for key in ('sla', 'notify', 'syntony_note'):
                    if isinstance(body.get(key), dict):
                        merged[key] = dict(current[key], **body[key])
                for key in ('extra_reasons', 'reasons', 'guidance', 'enabled', 'retention_days'):
                    if key in body:
                        merged[key] = body[key]
                chat_id = (merged.get('notify') or {}).get('chat_id')
                if chat_id:
                    titles = {str(item['chat_id']): item.get('title') for item in chat_channels()}
                    if str(chat_id) not in titles:
                        return jsonify({'error': 'Бота нет в этом чате — добавьте его в группу и выберите снова'}), 400
                    merged['notify']['chat_title'] = titles[str(chat_id)]
                store.save_settings(cursor, merged, uid)
        with db._get_cursor() as cursor:
            settings, meta = store.load_settings(cursor)
        names = user_names([meta['updated_by']] if meta.get('updated_by') else [])
        return jsonify({'status': 'success', 'settings': settings, 'rights': rights,
                        'defaults': rules.DEFAULT_SETTINGS,
                        'chats': [{'chat_id': item['chat_id'], 'title': item.get('title')}
                                  for item in chat_channels()] if rights.get('manage') else [],
                        'updated_by': names.get(meta.get('updated_by')),
                        'updated_at': _iso_local(meta.get('updated_at')),
                        'criteria': [dict(item) for item in rules.CRITERIA],
                        'groups': list(rules.REASON_GROUPS)}), 200

    @bp.route('/run', methods=['POST', 'OPTIONS'])
    @require_api_key
    def run_now():
        """Проход дня вручную: повторить выгрузку и разобрать незаконченное."""
        if request.method == 'OPTIONS':
            return build_cors_preflight()
        uid, _rights, err = guard('manage')
        if err:
            return err
        body = request.get_json(silent=True) or {}
        day = _parse_day(body.get('day')) or (_today() - timedelta(days=1))
        if day >= _today() or day < _today() - timedelta(days=30):
            return jsonify({'error': 'Разобрать можно завершённый день за последние 30 дней'}), 400
        started = background(('day', day.isoformat()), run_day, day, 'portal:%s' % uid)
        return jsonify({'status': 'started' if started else 'running', 'day': day.isoformat()}), 202

    @bp.route('/send-summary', methods=['POST', 'OPTIONS'])
    @require_api_key
    def send_summary_now():
        if request.method == 'OPTIONS':
            return build_cors_preflight()
        _uid, _rights, err = guard('manage')
        if err:
            return err
        body = request.get_json(silent=True) or {}
        day = _parse_day(body.get('day'))
        if day is None or day >= _today():
            return jsonify({'error': 'Укажите завершённый день'}), 400
        with db._get_cursor() as cursor:
            settings, _meta = store.load_settings(cursor)
        if not settings['notify'].get('chat_id'):
            return jsonify({'error': 'Чат для отбивок не выбран — его выбирают в настройках вкладки'}), 409
        ok, error = notify.send_summary(db, day, dict(settings, notify=dict(settings['notify'], summary=True)))
        if not ok:
            return jsonify({'error': 'Сводка не ушла: %s' % (error or 'нет ответа Telegram')}), 502
        sent = notify.send_urgent(db, day, settings)
        return jsonify({'status': 'success', 'urgent_sent': sent}), 200

    @bp.route('/runs', methods=['GET', 'OPTIONS'])
    @require_api_key
    def runs_view():
        if request.method == 'OPTIONS':
            return build_cors_preflight()
        _uid, _rights, err = guard()
        if err:
            return err
        with db._get_cursor() as cursor:
            runs = store.recent_runs(cursor, 40)
        return jsonify({'status': 'success', 'items': [_run_public(run) for run in runs]}), 200

    @bp.route('/export', methods=['GET', 'OPTIONS'])
    @require_api_key
    def export_view():
        if request.method == 'OPTIONS':
            return build_cors_preflight()
        _uid, _rights, err = guard()
        if err:
            return err
        day_from, day_to = _parse_day(request.args.get('from')), _parse_day(request.args.get('to'))
        if not day_from or not day_to or day_from > day_to or (day_to - day_from).days >= MAX_PERIOD_DAYS:
            return jsonify({'error': 'Укажите период не длиннее %d дней' % MAX_PERIOD_DAYS}), 400
        with db._get_cursor() as cursor:
            content = report.export_xlsx(cursor, day_from, day_to, notify.card_link)
        title = ('Нецелевые %s.xlsx' % day_from.strftime('%d.%m.%Y') if day_from == day_to
                 else 'Нецелевые %s–%s.xlsx' % (day_from.strftime('%d.%m'), day_to.strftime('%d.%m.%Y')))
        ascii_name = 'nontarget_%s_%s.xlsx' % (day_from.isoformat(), day_to.isoformat())
        return Response(content, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        headers={'Content-Disposition': "attachment; filename=\"%s\"; filename*=UTF-8''%s"
                                 % (ascii_name, quote(title)),
                                 'Access-Control-Expose-Headers': 'Content-Disposition',
                                 'Cache-Control': 'no-store'})

    return bp


def _run_public(run):
    return {key: (_iso_local(value) if key in ('started_at', 'finished_at') else value)
            for key, value in run.items()}


def _summary_public(summary):
    if not summary:
        return None
    return {'sent_at': _iso_local(summary.get('sent_at')), 'pending': summary.get('pending'),
            'error': summary.get('error')}


def _verdicts_public():
    return [dict(code=code, **{k: v for k, v in rules.VERDICTS[code].items()}) for code in rules.VERDICT_ORDER]
