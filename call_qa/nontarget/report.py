# -*- coding: utf-8 -*-
"""Сводка дня, неделя и выгрузка в Excel (БФТ, разделы 8 и 9).

Доли — «что из чего» с явным знаменателем: нецелевых из ЗАКРЫТЫХ за день (закрытие нецелевым —
подмножество закрытий дня; заявки «созданные за день» знаменателем быть не могут — часть нецелевых
дня создана раньше). Знаменатели собирает выгрузка дня (collect) в qa_nt_day_totals по тем же
измерениям, что и сводка: канал, источник, кампания, парк, менеджер.
"""

from __future__ import annotations

import html
import io
import json
from collections import Counter, defaultdict
from datetime import timedelta

from . import rules

DIMENSIONS = ('all', 'channel', 'source', 'campaign', 'park', 'manager')
MIN_SHARE_BASE = 5   # канал с меньшим числом закрытий в «топ по доле» не попадает: 1 из 1 — не сигнал

CHANNEL_LABELS = {
    'phone': 'Звонок', 'web_form': 'Форма сайта', 'lead_ads': 'Лид-форма', 'mcp': 'WhatsApp',
    'yandex_garage': 'Яндекс Гараж', 'olx': 'OLX', 'ui': 'Вручную', 'cron': 'Рассылка',
}


def channel_label(code):
    return CHANNEL_LABELS.get(code or '', code or '—')


def _source_of(lead):
    return lead.get('utm_source') or lead.get('source') or None


def closure_dimensions(lead):
    """Значения измерений заявки — одинаково для знаменателя (все закрытия) и числителя."""
    return {
        'all': 'all',
        'channel': lead.get('channel') or None,
        'source': _source_of(lead),
        'campaign': lead.get('utm_campaign') or None,
        'park': lead.get('park_name') or None,
        'manager': lead.get('assigned_name') or None,
    }


def day_totals(items, day, closed_moment, row_of):
    """Все закрытия дня (любой исход) → {(измерение, значение): число}."""
    from .syntony import day_bounds
    start, end = day_bounds(day)
    totals = Counter()
    for item in items or []:
        moment = closed_moment(item)
        if moment is None or not (start <= moment < end):
            continue
        for dimension, value in closure_dimensions(row_of(item)).items():
            if value:
                totals[(dimension, str(value)[:300])] += 1
    return totals


# ── Сводка дня ───────────────────────────────────────────────────────────────

DAY_SQL = """
SELECT lead_id, verdict, state, reason, actual_reason, assigned_name, operator_id, park_name,
       utm_source, source, utm_campaign, channel, checklist, reaction, human_verdict,
       driver_registered, phone_masked, phone, city, direction, summary, action, duplicate_of
  FROM qa_nt_leads
 WHERE report_day BETWEEN %s AND %s
"""
DAY_FIELDS = ('lead_id', 'verdict', 'state', 'reason', 'actual_reason', 'assigned_name', 'operator_id',
              'park_name', 'utm_source', 'source', 'utm_campaign', 'channel', 'checklist', 'reaction',
              'human_verdict', 'driver_registered', 'phone_masked', 'phone', 'city', 'direction',
              'summary', 'action', 'duplicate_of')


def _load(cursor, day_from, day_to):
    cursor.execute(DAY_SQL, (day_from, day_to))
    rows = []
    for row in cursor.fetchall():
        item = dict(zip(DAY_FIELDS, row))
        if isinstance(item.get('checklist'), str):
            item['checklist'] = json.loads(item['checklist'])
        rows.append(item)
    return rows


def load_totals(cursor, day_from, day_to):
    cursor.execute("""
        SELECT dimension, value, sum(total) FROM qa_nt_day_totals
         WHERE day BETWEEN %s AND %s GROUP BY dimension, value
    """, (day_from, day_to))
    return {(row[0], row[1]): int(row[2]) for row in cursor.fetchall()}


def stats(rows, totals):
    """Цифры дня или периода из строк заявок и знаменателей."""
    live = [row for row in rows if row.get('state') != 'merged']
    done = [row for row in live if row.get('state') == 'done' and row.get('verdict')]
    by_verdict = Counter(row['verdict'] for row in done)
    violations = Counter()
    for row in done:
        for item in row.get('checklist') or []:
            if item.get('status') == rules.STATUS_VIOLATED:
                violations[item.get('code')] += 1
    managers = defaultdict(lambda: {'total': 0, 'red': 0, 'yellow': 0, 'orange': 0})
    for row in live:
        name = row.get('assigned_name') or 'Не указан'
        managers[name]['total'] += 1
        tone = rules.VERDICTS.get(row.get('verdict'), {}).get('tone')
        if tone == 'red':
            managers[name]['red'] += 1
        elif tone == 'yellow':
            managers[name]['yellow'] += 1
        elif tone == 'orange':
            managers[name]['orange'] += 1
    actual = Counter(row['actual_reason'] for row in done
                     if row.get('actual_reason') and row['actual_reason'] != rules.UNKNOWN_REASON)
    syntony_reasons = Counter(row.get('reason') or '—' for row in live)

    def shares(dimension, key):
        counts = Counter(key(row) for row in live if key(row))
        out = []
        for value, count in counts.items():
            base = totals.get((dimension, str(value)[:300]))
            out.append({'value': value, 'count': count, 'base': base,
                        'share': (count / base) if base else None})
        out.sort(key=lambda item: (-(item['share'] or 0) if (item['base'] or 0) >= MIN_SHARE_BASE else 1,
                                   -item['count']))
        return out

    red = [row for row in done if rules.VERDICTS[row['verdict']]['urgent']]
    returned = [row for row in red if row.get('reaction') == 'returned']
    marked = [row for row in done if row.get('human_verdict')]
    agree = [row for row in marked if row['human_verdict'] == row['verdict']]
    all_base = totals.get(('all', 'all'))
    return {
        'total': len(live),
        'done': len(done),
        'pending': len(live) - len(done),
        'closed_total': all_base,
        'share': (len(live) / all_base) if all_base else None,
        'by_verdict': {code: by_verdict.get(code, 0) for code in rules.VERDICT_ORDER},
        'violations': [{'code': code, 'label': rules.CRITERIA_BY_CODE[code]['violation'], 'count': n}
                       for code, n in violations.most_common() if code in rules.CRITERIA_BY_CODE],
        'managers': sorted(({'name': name, **data} for name, data in managers.items()),
                           key=lambda item: (-item['red'], -item['total'], item['name'])),
        'actual_reasons': [{'reason': reason, 'count': n} for reason, n in actual.most_common()],
        'syntony_reasons': [{'reason': reason, 'count': n} for reason, n in syntony_reasons.most_common()],
        'channels': shares('channel', lambda row: row.get('channel')),
        'sources': shares('source', _source_of),
        'campaigns': shares('campaign', lambda row: row.get('utm_campaign')),
        'parks': shares('park', lambda row: row.get('park_name')),
        'red': len(red),
        'returned': len(returned),
        'returned_registered': len([row for row in returned if row.get('driver_registered')]),
        'disputed': len([row for row in red if row.get('reaction') == 'disputed']),
        'no_reaction': len([row for row in red if not row.get('reaction')]),
        'marked': len(marked),
        'agreement': (len(agree) / len(marked)) if marked else None,
        # Номер клиента не нашёлся — звонков в разборе нет, такие заявки уходят в «⚪ Нет данных».
        'no_phone': len([row for row in live if not row.get('phone')]),
    }


def day_summary(cursor, day):
    rows = _load(cursor, day, day)
    return stats(rows, load_totals(cursor, day, day)), rows


def period_summary(cursor, day_from, day_to):
    """Неделя (или любой период до 62 дней): цифры периода и разбивка по дням."""
    rows = _load(cursor, day_from, day_to)
    totals = load_totals(cursor, day_from, day_to)
    cursor.execute("""
        SELECT report_day, verdict, count(*) FROM qa_nt_leads
         WHERE report_day BETWEEN %s AND %s AND state = 'done' AND verdict IS NOT NULL
         GROUP BY report_day, verdict
    """, (day_from, day_to))
    by_day = defaultdict(lambda: {code: 0 for code in rules.VERDICT_ORDER})
    for day, verdict, count in cursor.fetchall():
        if verdict in rules.VERDICTS:
            by_day[day.isoformat()][verdict] = int(count)
    cursor.execute("""
        SELECT day, total FROM qa_nt_day_totals WHERE day BETWEEN %s AND %s AND dimension = 'all'
    """, (day_from, day_to))
    closed = {row[0].isoformat(): int(row[1]) for row in cursor.fetchall()}
    days = []
    current = day_from
    while current <= day_to:
        key = current.isoformat()
        counts = by_day.get(key) or {code: 0 for code in rules.VERDICT_ORDER}
        days.append({'day': key, 'verdicts': counts, 'total': sum(counts.values()),
                     'closed_total': closed.get(key)})
        current += timedelta(days=1)
    result = stats(rows, totals)
    result['days'] = days
    return result


def days_list(cursor, limit=120):
    """Дни с разбором: по дню — сколько заявок, сколько разобрано, по вердиктам, отправлена ли сводка."""
    cursor.execute("""
        SELECT l.report_day, count(*) FILTER (WHERE l.state <> 'merged'),
               count(*) FILTER (WHERE l.state = 'done'),
               count(*) FILTER (WHERE l.state = 'error'),
               max(s.sent_at)
          FROM qa_nt_leads l
          LEFT JOIN qa_nt_summaries s ON s.day = l.report_day
         GROUP BY l.report_day
         ORDER BY l.report_day DESC
         LIMIT %s
    """, (int(limit),))
    days = {}
    for day, total, done, failed, sent_at in cursor.fetchall():
        days[day] = {'day': day.isoformat(), 'total': int(total or 0), 'done': int(done or 0),
                     'failed': int(failed or 0), 'sent_at': sent_at,
                     'verdicts': {code: 0 for code in rules.VERDICT_ORDER}}
    if days:
        cursor.execute("""
            SELECT report_day, verdict, count(*) FROM qa_nt_leads
             WHERE report_day = ANY(%s) AND state = 'done' AND verdict IS NOT NULL
             GROUP BY report_day, verdict
        """, (list(days),))
        for day, verdict, count in cursor.fetchall():
            if verdict in rules.VERDICTS:
                days[day]['verdicts'][verdict] = int(count)
    return list(days.values())


# ── Текст сводки в Telegram (БФТ 8.2–8.4) ────────────────────────────────────

def _pct(value):
    return '%d%%' % round(value * 100) if value is not None else '—'


def _esc(value):
    return html.escape(str(value or ''), quote=False)


def lead_line(row, link):
    """«• iTaxi, Алматы — менеджер Иванова — есть авто, не запрошены документы» со ссылкой на карточку."""
    parts = [row.get('park_name') or 'Парк не указан']
    if row.get('city'):
        parts[0] += ', ' + row['city']
    who = row.get('assigned_name') or 'менеджер не указан'
    why = row.get('summary') or ', '.join(rules.violations(row.get('checklist') or [])) or ''
    if len(why) > 160:
        why = why[:157].rstrip() + '…'
    phone = rules.mask_phone(row.get('phone'), row.get('phone_masked'))
    head = '<a href="%s">%s</a>' % (html.escape(link, quote=True), _esc(phone or 'Заявка'))
    text = '%s — %s — %s' % (head, _esc(parts[0]), _esc(who))
    return text + (' — ' + _esc(why) if why else '')


def summary_text(day, data, rows, *, link_for, portal_link=None, react_until='14:00'):
    """Сообщение сводки дня. HTML Telegram: только b, i, a."""
    lines = ['📊 <b>Нецелевые за %s</b>' % day.strftime('%d.%m.%Y')]
    total_line = 'Всего: <b>%d</b>' % data['total']
    if data.get('closed_total'):
        total_line += ' (%s из %d закрытых за день)' % (_pct(data['share']), data['closed_total'])
    lines.append(total_line)
    if data['pending']:
        lines.append('⚠️ Не разобрано: %d — проверка ещё идёт или не удалась' % data['pending'])
    lines.append('')
    for code in rules.VERDICT_ORDER:
        info = rules.VERDICTS[code]
        lines.append('%s %s — %d' % (info['emoji'], info['label'], data['by_verdict'].get(code, 0)))
    if data['violations']:
        lines.append('')
        lines.append('<b>Топ нарушений:</b> ' + ', '.join(
            '%s (%d)' % (_esc(item['label']), item['count']) for item in data['violations'][:3]))
    if data['actual_reasons']:
        lines.append('<b>Топ причин:</b> ' + ', '.join(
            '%s (%d)' % (_esc(item['reason'].split(': ', 1)[-1].lower()), item['count'])
            for item in data['actual_reasons'][:3]))
    top = [item for item in (data['sources'] or []) if (item.get('base') or 0) >= MIN_SHARE_BASE]
    if top:
        best = top[0]
        lines.append('<b>Больше всего нецелевых:</b> %s — %s (%d из %d)' % (
            _esc(best['value']), _pct(best['share']), best['count'], best['base']))
    managers = [item for item in data['managers'] if item['total']][:5]
    if managers:
        lines.append('')
        lines.append('<b>По менеджерам</b> (нецелевых / 🔴 / 🟡):')
        for item in managers:
            lines.append('• %s — %d / %d / %d' % (_esc(item['name']), item['total'], item['red'], item['yellow']))
    red = [row for row in rows if row.get('state') == 'done' and row.get('verdict') in rules.URGENT_VERDICTS]
    if red:
        lines.append('')
        lines.append('🔴 <b>Вернуть в работу до %s:</b>' % _esc(react_until))
        for row in red[:15]:
            lines.append('• ' + lead_line(row, link_for(row['lead_id'])))
        if len(red) > 15:
            lines.append('… и ещё %d — в разделе' % (len(red) - 15))
    if portal_link:
        lines.append('')
        lines.append('<a href="%s">Полный отчёт в iCORE</a>' % html.escape(portal_link, quote=True))
    return '\n'.join(lines)


# ── Выгрузка в Excel (БФТ, раздел 9) ─────────────────────────────────────────

EXPORT_SQL = """
SELECT lead_id, report_day, created_at, closed_at, park_name, city, direction, channel, source,
       utm_source, utm_medium, utm_campaign, form_name, tags, assigned_name, reason, actual_reason,
       verdict, checklist, facts, summary, action, phone_masked, human_verdict, human_comment,
       reaction, reaction_name, reaction_at, reaction_comment, driver_registered, is_active,
       current_stage, state, duplicate_of
  FROM qa_nt_leads
 WHERE report_day BETWEEN %s AND %s
 ORDER BY report_day, closed_at
"""


def _local(moment):
    if moment is None:
        return None
    from .syntony import ALMATY
    if getattr(moment, 'tzinfo', None) is not None:
        moment = moment.astimezone(ALMATY).replace(tzinfo=None)
    return moment


def export_xlsx(cursor, day_from, day_to, link_for):
    """Таблица результатов за период → байты xlsx (одна строка — одна заявка)."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Alignment, Font

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet('Нецелевые')
    criteria = list(rules.CRITERIA)
    head = (['День', 'Заявка Syntony', 'Карточка в iCORE', 'Создана', 'Закрыта', 'Первое касание, мин',
             'Попыток дозвона', 'Звонков с разговором', 'Сообщений', 'Парк', 'Город', 'Направление',
             'Канал', 'Источник', 'utm_medium', 'Кампания', 'Форма', 'Теги', 'Менеджер',
             'Причина в Syntony', 'Фактическая причина', 'Вердикт']
            + ['%d. %s' % (item['n'], item['label']) for item in criteria]
            + ['Вывод ИИ', 'Что сделать', 'Телефон', 'Разметка РОП', 'Комментарий РОП', 'Реакция ОП',
               'Кто отреагировал', 'Когда', 'Комментарий к реакции', 'Зарегистрирован', 'Сейчас в Syntony'])
    bold = Font(bold=True)
    header = []
    for title in head:
        cell = WriteOnlyCell(sheet, value=title)
        cell.font = bold
        cell.alignment = Alignment(wrap_text=True, vertical='top')
        header.append(cell)
    sheet.append(header)
    cursor.execute(EXPORT_SQL, (day_from, day_to))
    reactions = {'returned': 'Вернули в работу', 'disputed': 'Оспорили'}
    for row in cursor:
        (lead_id, day, created, closed, park, city, direction, channel, source, utm_source, utm_medium,
         campaign, form, tags, manager, reason, actual, verdict, checklist, facts, summary, action,
         masked, human, human_comment, reaction, reaction_name, reaction_at, reaction_comment,
         registered, active, stage, state, duplicate_of) = row
        if state == 'merged':
            continue
        checklist = json.loads(checklist) if isinstance(checklist, str) else (checklist or [])
        facts = json.loads(facts) if isinstance(facts, str) else (facts or {})
        statuses = {item.get('code'): item for item in checklist}
        minutes = facts.get('first_touch_minutes')
        values = ([day, lead_id, link_for(lead_id), _local(created), _local(closed),
                   round(minutes) if minutes is not None else None, facts.get('attempts'),
                   facts.get('talks'), facts.get('messages'), park, city,
                   rules.DIRECTION_LABELS.get(direction, direction), channel_label(channel),
                   utm_source or source, utm_medium, campaign, form, tags, manager, reason,
                   None if actual in (None, rules.UNKNOWN_REASON) else actual,
                   rules.verdict_label(verdict) if verdict else ('Не разобрана' if state == 'error' else 'Разбирается')]
                  + [(rules.STATUS_LABELS.get((statuses.get(item['code']) or {}).get('status'), '')
                      + ((': ' + statuses[item['code']]['evidence'])
                         if statuses.get(item['code'], {}).get('evidence') else ''))
                     for item in criteria]
                  + [summary, action, rules.mask_phone(None, masked),
                     rules.verdict_label(human) if human else None, human_comment,
                     reactions.get(reaction), reaction_name, _local(reaction_at), reaction_comment,
                     'да' if registered else ('нет' if registered is False else None),
                     ('в работе — ' + (stage or '')) if active else (stage or None)])
        sheet.append(values)
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()
