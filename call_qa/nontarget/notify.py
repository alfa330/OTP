# -*- coding: utf-8 -*-
"""Отбивки разбора нецелевых (БФТ, ФТ-5): сводка дня, срочные по 🔴 с кнопками, комментарий в Syntony.

Канал — Telegram-чат, выбранный в настройках вкладки «Маркетинг» из чатов, куда добавлен бот
(it_ticket_channels — реестр, который пополняет сам бот при добавлении в группу). Без чата отбивки
не уходят, а вкладка честно пишет «чат не выбран».

Сводка дня — одно сообщение за отчётные сутки в час из настроек (по умолчанию 10:00), включая
выходные; с «Выходные — в понедельник» сводки субботы и воскресенья уходят в понедельник двумя
сообщениями (БФТ, раздел 3). Не разобранное к этому часу не задерживает сводку — она уходит с
пометкой «не разобрано N» (НФТ).

Срочная — по заявке 🔴: упоминание ответственного (если его учётка в iCORE связана с Telegram) и
две кнопки — «Вернули в работу» и «Оспорить». Нажать может сотрудник отдела продаж или
администратор; реакция пишется в заявку, сообщение обновляется с подписью, кто и когда.

Защита данных (БФТ 8.4): номер — маской «+7 7** *** 12 34», имени клиента в отбивках нет вовсе.
Токен бота — только из окружения (BOT_TOKEN); в журнал не пишется ни он, ни текст сообщения.
"""

from __future__ import annotations

import html
import logging
import os
from datetime import datetime, timedelta

import requests

from . import report, rules, store
from .syntony import ALMATY

logger = logging.getLogger(__name__)

CALLBACK_PREFIX = 'ntl:'
ACTIONS = {'r': 'returned', 'd': 'disputed'}
REACTION_LABELS = {'returned': '✅ Вернули в работу', 'disputed': '⚖️ Оспорили'}
CATCH_UP_DAYS = 3        # сводки старше не догоняются: чат не заваливаем прошлым при первом включении
TELEGRAM_TIMEOUT = (5, 20)


def _token():
    return (os.getenv('BOT_TOKEN') or '').strip()


def telegram(method, payload, *, post=None):
    """Вызов Bot API → (result | None, ошибка | None). Без токена в тексте ошибки."""
    token = _token()
    if not token:
        return None, 'BOT_TOKEN не задан'
    try:
        response = (post or requests.post)('https://api.telegram.org/bot%s/%s' % (token, method),
                                           json=payload, timeout=TELEGRAM_TIMEOUT)
        data = response.json()
    except Exception as exc:  # noqa: BLE001 — текст исключения requests несёт адрес с токеном
        return None, 'Telegram не ответил (%s)' % type(exc).__name__
    if not data.get('ok'):
        return None, str(data.get('description') or 'HTTP %s' % getattr(response, 'status_code', '?'))[:300]
    return data.get('result'), None


def web_base():
    return (os.getenv('TASK_WEB_APP_BASE_URL') or 'https://icorehub.kz').strip().rstrip('/')


def card_link(lead_id):
    """Карточка разбора в iCORE: вкладка «Маркетинг» раздела «ИИ-оценка»."""
    return '%s/?view=ai_qa&nt=%s' % (web_base(), lead_id)


def day_link(day):
    return '%s/?view=ai_qa&nt_day=%s' % (web_base(), day.isoformat())


# ── Когда слать сводку ───────────────────────────────────────────────────────

def _clock(value):
    hours, minutes = str(value or '10:00').split(':')
    return int(hours), int(minutes)


def summary_due_at(day, settings):
    """Момент отправки сводки за день: следующие сутки в час из настроек; с «Выходные — в
    понедельник» суббота и воскресенье сдвигаются на понедельник."""
    hours, minutes = _clock(settings['notify']['send_time'])
    moment = datetime(day.year, day.month, day.day, hours, minutes, tzinfo=ALMATY) + timedelta(days=1)
    if settings['notify'].get('weekend_hold'):
        while moment.weekday() in (5, 6):
            moment += timedelta(days=1)
    return moment


def due_days(cursor, now, settings):
    """Дни, чья сводка пора и ещё не ушла (не старше CATCH_UP_DAYS)."""
    oldest = now.date() - timedelta(days=CATCH_UP_DAYS)
    cursor.execute("""
        SELECT DISTINCT l.report_day FROM qa_nt_leads l
          LEFT JOIN qa_nt_summaries s ON s.day = l.report_day
         WHERE l.report_day >= %s AND l.report_day < %s AND s.sent_at IS NULL
         ORDER BY 1
    """, (oldest, now.date()))
    return [row[0] for row in cursor.fetchall() if now >= summary_due_at(row[0], settings)]


# ── Сводка ───────────────────────────────────────────────────────────────────

def send_summary(db, day, settings, *, post=None):
    """Сводка дня в чат. → (отправлена ли, ошибка)."""
    chat_id = settings['notify'].get('chat_id')
    if not chat_id or not settings['notify'].get('summary'):
        return False, 'чат не выбран или сводка выключена'
    with db._get_cursor() as cursor:
        data, rows = report.day_summary(cursor, day)
    text = report.summary_text(day, data, rows, link_for=card_link, portal_link=day_link(day),
                               react_until=settings['notify']['react_until'])
    result, error = telegram('sendMessage', {'chat_id': chat_id, 'text': text, 'parse_mode': 'HTML',
                                             'disable_web_page_preview': True}, post=post)
    with db._get_cursor() as cursor:
        store.save_summary(cursor, day, sent=result is not None, chat_id=chat_id,
                           message_id=(result or {}).get('message_id'), text=text,
                           pending=data['pending'], error=error)
    if error:
        logger.warning('nontarget: сводка за %s не ушла: %s', day, error)
    return result is not None, error


def send_failure(db, day, settings, *, post=None):
    """Сводки нет, потому что выгрузка из Syntony не удалась (НФТ: «отбивка о сбое»)."""
    chat_id = settings['notify'].get('chat_id')
    if not chat_id:
        return False
    text = ('⚠️ <b>Сводка нецелевых за %s не собрана</b>\nSyntony не отдала заявки — разбор повторится '
            'автоматически, сводка придёт, как только данные будут.' % day.strftime('%d.%m.%Y'))
    result, error = telegram('sendMessage', {'chat_id': chat_id, 'text': text, 'parse_mode': 'HTML'},
                             post=post)
    with db._get_cursor() as cursor:
        store.save_summary(cursor, day, sent=False, chat_id=chat_id, text=text,
                           error='выгрузка не удалась' + ('' if result else '; ' + str(error)))
    return result is not None


# ── Срочные ──────────────────────────────────────────────────────────────────

def _mention(cursor, lead):
    """Ответственный: ссылка-упоминание по Telegram учётки iCORE, иначе просто ФИО Syntony."""
    name = lead.get('assigned_name') or 'не указан'
    user_id = lead.get('operator_id')
    if user_id:
        cursor.execute("SELECT name, telegram_id FROM users WHERE id = %s", (int(user_id),))
        row = cursor.fetchone()
        if row and row[1]:
            return '<a href="tg://user?id=%d">%s</a>' % (int(row[1]), html.escape(row[0] or name, quote=False))
    return html.escape(name, quote=False)


def urgent_text(lead, settings, mention, reaction_line=None):
    info = rules.VERDICTS.get(lead.get('verdict')) or {}
    place = ', '.join(part for part in (lead.get('park_name'), lead.get('city')) if part) or 'Парк не указан'
    phone = rules.mask_phone(lead.get('phone'), lead.get('phone_masked'))
    lines = ['%s <b>%s</b> · %s до %s' % (info.get('emoji', '🔴'), html.escape(info.get('label', '')),
                                          html.escape(info.get('action', '').lower() or 'разобрать'),
                                          html.escape(settings['notify']['react_until'])),
             '%s%s' % (html.escape(place), (' · ' + phone) if phone else ''),
             'Менеджер: %s' % mention,
             'Причина в Syntony: %s' % html.escape(lead.get('reason') or '—')]
    actual = lead.get('actual_reason')
    if actual and actual != rules.UNKNOWN_REASON and rules.reason_key(actual) != rules.reason_key(lead.get('reason')):
        lines.append('По разговору: %s' % html.escape(actual))
    if lead.get('summary'):
        lines.append('<i>%s</i>' % html.escape(lead['summary'][:400]))
    if lead.get('action'):
        lines.append('Что сделать: %s' % html.escape(lead['action'][:300]))
    lines.append('<a href="%s">Карточка разбора</a>' % html.escape(card_link(lead['lead_id']), quote=True))
    if reaction_line:
        lines.append('')
        lines.append(reaction_line)
    return '\n'.join(lines)


def _keyboard(lead_id):
    return {'inline_keyboard': [[
        {'text': '✅ Вернули в работу', 'callback_data': CALLBACK_PREFIX + 'r:' + lead_id},
        {'text': '⚖️ Оспорить', 'callback_data': CALLBACK_PREFIX + 'd:' + lead_id},
    ]]}


def send_urgent(db, day, settings, *, post=None, limit=40):
    """Срочные по 🔴 дня, которые ещё не уходили. → число отправленных."""
    chat_id = settings['notify'].get('chat_id')
    if not chat_id or not settings['notify'].get('urgent'):
        return 0
    with db._get_cursor() as cursor:
        cursor.execute("SELECT %s FROM qa_nt_leads WHERE report_day = %%s AND state = 'done' "
                       "AND verdict = ANY(%%s) AND urgent_sent_at IS NULL AND reaction IS NULL "
                       "ORDER BY closed_at LIMIT %%s" % ', '.join(store.LEAD_COLUMNS),
                       (day, list(rules.URGENT_VERDICTS), int(limit)))
        leads = [store._row(row) for row in cursor.fetchall()]
        mentions = {lead['lead_id']: _mention(cursor, lead) for lead in leads}
    sent = 0
    for lead in leads:
        text = urgent_text(lead, settings, mentions[lead['lead_id']])
        result, error = telegram('sendMessage', {'chat_id': chat_id, 'text': text, 'parse_mode': 'HTML',
                                                 'disable_web_page_preview': True,
                                                 'reply_markup': _keyboard(lead['lead_id'])}, post=post)
        if error:
            logger.warning('nontarget: срочная по заявке %s не ушла: %s', lead['lead_id'], error)
            continue
        with db._get_cursor() as cursor:
            cursor.execute("""
                UPDATE qa_nt_leads SET urgent_chat_id = %s, urgent_message_id = %s, urgent_sent_at = now()
                 WHERE lead_id = %s
            """, (chat_id, (result or {}).get('message_id'), lead['lead_id']))
        sent += 1
    return sent


# ── Реакция ──────────────────────────────────────────────────────────────────

def _local_now():
    return datetime.now(ALMATY)


def record_reaction(db, lead_id, action, *, user_id, user_name, via, comment=None):
    """Реакция ОП на 🔴 → строка заявки. → (заявка, была ли уже реакция)."""
    with db._get_cursor() as cursor:
        lead = store.get_lead(cursor, lead_id, for_update=True)
        if lead is None:
            raise LookupError('Заявка не найдена')
        already = lead.get('reaction')
        cursor.execute("""
            UPDATE qa_nt_leads
               SET reaction = %s, reaction_by = %s, reaction_name = %s, reaction_via = %s,
                   reaction_comment = COALESCE(%s, reaction_comment), reaction_at = now(), updated_at = now()
             WHERE lead_id = %s
        """, (action, user_id, user_name, via, (comment or None), lead_id))
        lead = store.get_lead(cursor, lead_id)
    return lead, already


def reaction_line(lead):
    label = REACTION_LABELS.get(lead.get('reaction'))
    if not label:
        return None
    moment = lead.get('reaction_at')
    when = moment.astimezone(ALMATY).strftime('%d.%m %H:%M') if hasattr(moment, 'astimezone') else ''
    return '%s — %s%s' % (label, html.escape(lead.get('reaction_name') or ''), (', ' + when) if when else '')


def refresh_urgent_message(db, lead, settings, *, post=None):
    """Сообщение срочной — с подписью реакции и без кнопок."""
    if not lead.get('urgent_chat_id') or not lead.get('urgent_message_id'):
        return
    with db._get_cursor() as cursor:
        mention = _mention(cursor, lead)
    text = urgent_text(lead, settings, mention, reaction_line(lead))
    telegram('editMessageText', {'chat_id': lead['urgent_chat_id'], 'message_id': lead['urgent_message_id'],
                                 'text': text, 'parse_mode': 'HTML', 'disable_web_page_preview': True},
             post=post)


def handle_callback(db, telegram_user_id, data, *, resolve_actor, post=None):
    """Нажатие кнопки срочной. resolve_actor(telegram_id) → (id, ФИО) сотрудника, которому можно
    реагировать, или None. → (текст всплывашки, показать ли окном)."""
    raw = str(data or '')
    if not raw.startswith(CALLBACK_PREFIX):
        return 'Кнопка устарела', True
    parts = raw[len(CALLBACK_PREFIX):].split(':', 1)
    if len(parts) != 2 or parts[0] not in ACTIONS:
        return 'Кнопка устарела', True
    actor = resolve_actor(telegram_user_id)
    if not actor:
        return 'Отметить может сотрудник отдела продаж с учёткой iCORE, связанной с этим Telegram', True
    user_id, user_name = actor
    try:
        lead, already = record_reaction(db, parts[1], ACTIONS[parts[0]], user_id=user_id,
                                        user_name=user_name, via='telegram')
    except LookupError:
        return 'Заявка не найдена', True
    with db._get_cursor() as cursor:
        settings, _meta = store.load_settings(cursor)
    try:
        refresh_urgent_message(db, lead, settings, post=post)
    except Exception:  # noqa: BLE001 — реакция уже записана
        logger.warning('nontarget: сообщение срочной не обновлено', exc_info=True)
    label = REACTION_LABELS[ACTIONS[parts[0]]]
    if already and already != ACTIONS[parts[0]]:
        return '%s — отметка изменена' % label, False
    return '%s — отмечено' % label, False


# ── Комментарий в Syntony ────────────────────────────────────────────────────

def note_text(lead):
    info = rules.VERDICTS.get(lead.get('verdict')) or {}
    lines = ['Проверка нецелевых iCORE: %s %s' % (info.get('emoji', ''), info.get('label', ''))]
    broken = rules.violations(lead.get('checklist') or [])
    if broken:
        lines.append('Нарушено: ' + ', '.join(broken))
    actual = lead.get('actual_reason')
    if actual and actual != rules.UNKNOWN_REASON:
        lines.append('Фактическая причина: ' + actual)
    lines.append('Разбор и расшифровка: ' + card_link(lead['lead_id']))
    return '\n'.join(lines)[:2000]


def send_note(lead, settings, *, post=None):
    """Комментарий с итогом в переписку Syntony (метод /v1/notes, ключ окна). → код итога."""
    from driver_chats import syntony_notes
    from syntony_window import client as window_client
    note = settings.get('syntony_note') or {}
    if not note.get('enabled') or not note.get('user_id') or not lead.get('phone'):
        return 'skipped'
    config = window_client.load_config()
    if config is None:
        return 'no_key'
    payload = syntony_notes.body(user_id=note['user_id'], text=note_text(lead),
                                 idempotency_key='icore-nt-%s-%s' % (lead['lead_id'], lead.get('verdict')),
                                 phone='+' + str(lead['phone']).lstrip('+'))
    outcome = syntony_notes.push(config, payload, post=post)
    if outcome.delivered:
        return 'delivered'
    # Отказ по существу (не связан с сотрудником, нет переписки) — итог; сеть, 429, 5xx — повтор.
    return outcome.final or 'retry'


def today_local(now=None):
    return (now or _local_now()).date()
