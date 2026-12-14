# -*- coding: utf-8 -*-
"""Расписание разбора нецелевых (bot_schedule2, роль worker): tick() раз в 10 минут — разбор,
deliver() раз в 5 минут — отбивки (БФТ, раздел 3: выгрузка в 06:00, отбивки в 10:00).

Что делает расписание:
    * с 06:00 — проход вчерашнего дня: выгрузка из Syntony (первым проходом и дальше раз в час —
      вдруг заявку закрыли задним числом), заказ записей, расшифровка и анализ того, что готово;
      до конца дня — пока не разобрано всё; заодно дни за трое суток назад с незаконченными;
    * раз в час — выгрузка сегодняшних закрытий без разбора: строка заявки появится, даже если до
      утра её вернут в работу, и состояние уже разобранных (возврат, регистрация) свежее;
    * в час сводки — сводка дня и срочные по 🔴; поздно разобранные 🔴 — следующими тиками;
    * комментарий с итогом в переписку Syntony — если включён в настройках;
    * в 04:xx — срок хранения: расшифровки и лента старше срока из настроек стираются (НФТ).
Сбой одной части не останавливает другие.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from . import notify, pipeline, schema, store
from .syntony import ALMATY

logger = logging.getLogger(__name__)

START_HOUR = 6
COLLECT_EVERY = timedelta(minutes=55)
BACKLOG_DAYS = 3
NOTES_PER_TICK = 30


def _collect_due(cursor, day, now):
    cursor.execute("""
        SELECT max(started_at) FROM qa_nt_runs WHERE step = 'collect' AND day = %s AND status <> 'error'
    """, (day,))
    row = cursor.fetchone()
    last = row[0] if row else None
    return last is None or now - last >= COLLECT_EVERY


def _unfinished_days(cursor, today):
    cursor.execute("""
        SELECT DISTINCT report_day FROM qa_nt_leads
         WHERE report_day >= %s AND report_day < %s AND state IN ('new', 'waiting')
         ORDER BY 1
    """, (today - timedelta(days=BACKLOG_DAYS), today))
    return [row[0] for row in cursor.fetchall()]


def _collect_failed(cursor, day):
    cursor.execute("""
        SELECT status, errors FROM qa_nt_runs WHERE step = 'collect' AND day = %s
         ORDER BY started_at DESC LIMIT 1
    """, (day,))
    row = cursor.fetchone()
    return bool(row and row[0] == 'error')


def tick(db, *, now=None, deps=None, triggered_by='scheduler'):
    now = now or datetime.now(ALMATY)
    deps = deps or pipeline.Deps()
    with db._get_cursor() as cursor:
        if not schema.schema_is_ready(cursor):
            return {'status': 'no_schema'}
        settings, _meta = store.load_settings(cursor)
    if not settings['enabled']:
        return {'status': 'disabled'}
    today = now.date()
    yesterday = today - timedelta(days=1)
    out = {'status': 'success'}

    if now.hour >= START_HOUR:
        with db._get_cursor() as cursor:
            days = sorted(set([yesterday] + _unfinished_days(cursor, today)))
            collect_yesterday = _collect_due(cursor, yesterday, now)
        for day in days:
            try:
                out[day.isoformat()] = pipeline.run_day(
                    db, day, triggered_by=triggered_by, deps=deps,
                    do_collect=(day == yesterday and collect_yesterday))
            except Exception:  # noqa: BLE001
                logger.exception('nontarget: проход за %s упал', day)

    # Срок хранения расшифровок — раз в сутки, ночью перед разбором (тик 04:xx).
    if now.hour == 4 and now.minute < 10:
        try:
            with db._get_cursor() as cursor:
                out['purged'] = store.purge_old(cursor, settings['retention_days'])
        except Exception:  # noqa: BLE001
            logger.exception('nontarget: чистка старых расшифровок упала')

    try:
        with db._get_cursor() as cursor:
            due_today = _collect_due(cursor, today, now)
        if due_today:
            out['today'] = pipeline.collect_day(db, today, triggered_by=triggered_by, deps=deps)
    except Exception:  # noqa: BLE001
        logger.exception('nontarget: выгрузка сегодняшних закрытий упала')

    return out


def deliver(db, *, now=None):
    """Отбивки — своим заданием раз в 5 минут: долгий проход разбора не должен задерживать
    сводку к её часу (НФТ: «до 10:00»)."""
    now = now or datetime.now(ALMATY)
    with db._get_cursor() as cursor:
        if not schema.schema_is_ready(cursor):
            return {'status': 'no_schema'}
        settings, _meta = store.load_settings(cursor)
    if not settings['enabled']:
        return {'status': 'disabled'}
    out = {'status': 'success'}
    try:
        out['notify'] = _notify(db, now, settings)
    except Exception:  # noqa: BLE001
        logger.exception('nontarget: отбивки упали')
    try:
        out['notes'] = _notes(db, now.date(), settings)
    except Exception:  # noqa: BLE001
        logger.exception('nontarget: комментарии в Syntony упали')
    return out


def _notify(db, now, settings):
    if not settings['notify'].get('chat_id'):
        return {'skipped': 'no_chat'}
    result = {'summaries': 0, 'urgent': 0}
    with db._get_cursor() as cursor:
        days = notify.due_days(cursor, now, settings)
        yesterday = now.date() - timedelta(days=1)
        failed = (now >= notify.summary_due_at(yesterday, settings)
                  and yesterday not in days and _collect_failed(cursor, yesterday)
                  and store.summary_row(cursor, yesterday) is None)
    # Срочные — только по вчерашнему дню: «вернуть в работу до 14:00» по заявке недельной давности
    # уже не срочно, а при первом выборе чата сводки трёх прошлых дней не должны тянуть за собой
    # десятки старых срочных. Старые 🔴 остаются в сводке и во вкладке.
    for day in days:
        ok, _error = notify.send_summary(db, day, settings)
        if ok:
            result['summaries'] += 1
            if day >= yesterday:
                result['urgent'] += notify.send_urgent(db, day, settings)
    if failed:
        notify.send_failure(db, yesterday, settings)
    # 🔴, разобранные уже после сводки своего дня, — следующими тиками.
    if yesterday not in days:
        with db._get_cursor() as cursor:
            summary = store.summary_row(cursor, yesterday)
        if summary and summary.get('sent_at'):
            result['urgent'] += notify.send_urgent(db, yesterday, settings)
    return result


def _notes(db, today, settings):
    if not (settings.get('syntony_note') or {}).get('enabled'):
        return {'skipped': 'off'}
    with db._get_cursor() as cursor:
        cursor.execute("SELECT %s FROM qa_nt_leads WHERE state = 'done' AND note_state IS NULL "
                       "AND phone IS NOT NULL AND report_day >= %%s ORDER BY analyzed_at LIMIT %%s"
                       % ', '.join(store.LEAD_COLUMNS), (today - timedelta(days=BACKLOG_DAYS), NOTES_PER_TICK))
        leads = [store._row(row) for row in cursor.fetchall()]
    sent = 0
    for lead in leads:
        code = notify.send_note(lead, settings)
        if code in ('retry', 'network', 'rate_limited'):
            continue
        with db._get_cursor() as cursor:
            cursor.execute("UPDATE qa_nt_leads SET note_state = %s, note_at = now() WHERE lead_id = %s",
                           (code[:40], lead['lead_id']))
        sent += 1 if code == 'delivered' else 0
    return {'sent': sent}
