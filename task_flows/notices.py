# -*- coding: utf-8 -*-
"""Telegram «Процессов»: задача этапа поступила — исполнителям; процесс прошёл все этапы —
тому, кто его запустил.

Шлёт задание worker раз в минуту, а не ручка: задача этапа появляется и в ответ на
смену статуса чужой задачи (сдали прошлый этап), и по таймеру «поступает через N часов», а
Telegram с прода отвечает с перебоями — ждать его в обработчике запроса нельзя
(30.11.2026, «Оспорить» висело до двух минут). Колокол о новой задаче срабатывает сам:
задача — обычная строка tasks (trg_bell_tasks).
"""

import logging

from . import service

log = logging.getLogger(__name__)


def _line(escape, label, value, limit=200):
    return '<b>%s:</b> %s' % (label, escape(value, limit))


def step_html(item, escape, link, format_due):
    subject = escape(item.get('subject') or 'Задача процесса', 220)
    if link:
        subject = '<a href="%s">%s</a>' % (escape(link, 500), subject)
    key = item.get('key')
    lines = [
        '<b>🧩 Новая задача процесса</b>',
        '',
        _line(escape, 'Процесс', item.get('name') or ''),
        _line(escape, 'Для', item.get('title') or ''),
        '<b>Этап:</b> %d из %d' % (int(item.get('stage') or 1), int(item.get('stages') or 1)),
        '<b>Задача:</b> %s%s' % ('%s · ' % escape(key, 20) if key else '', subject),
    ]
    due = format_due(item.get('due_at')) if item.get('due_at') else ''
    if due:
        lines.append(_line(escape, 'Срок', due, 80))
    if item.get('launcher_name'):
        lines.append(_line(escape, 'Запустил', item['launcher_name'], 80))
    return '\n'.join(lines)


def run_done_html(item, escape):
    return '\n'.join([
        '<b>✅ Процесс завершён</b>',
        '',
        '<b>%s</b> · %s' % (escape(item.get('name') or '', 120), escape(item.get('title') or '', 200)),
        'Все отделы выполнили свою часть.',
    ])


def _button(text, link):
    return {'inline_keyboard': [[{'text': text, 'url': link}]]} if link else None


def _outcome(responses):
    """'sent' — дошло хоть до одного; 'retry' — сеть (повторим); 'dropped' — Telegram отказал."""
    if any(not isinstance(item, Exception) and getattr(item, 'status_code', 0) == 200 for item in responses):
        return 'sent'
    if any(isinstance(item, Exception) or getattr(item, 'status_code', 0) >= 500 for item in responses):
        return 'retry'
    return 'dropped'


def send_pending(db, *, send, escape, task_link, run_link, format_due):
    """send(chat_id, html, markup) → ответ Telegram; ссылки — от адреса портала из настроек."""
    stats = {'sent': 0, 'dropped': 0, 'retry': 0}
    steps, runs = service.pending_notices(db)
    for item in steps:
        if not item.get('task_id') or not item.get('chat_ids'):
            service.mark_step_notice(db, item['step_id'], 'dropped')
            stats['dropped'] += 1
            continue
        link = task_link(item)
        html = step_html(item, escape, link, format_due)
        responses = []
        for chat_id in item['chat_ids']:
            try:
                responses.append(send(chat_id, html, _button('Открыть задачу', link)))
            except Exception as error:  # noqa: BLE001 — сбой одного чата не держит остальных
                responses.append(error)
        outcome = _outcome(responses)
        service.mark_step_notice(db, item['step_id'], outcome)
        stats[outcome] += 1
    for item in runs:
        if not item.get('chat_id'):
            service.mark_run_notice(db, item['run_id'], 'dropped')
            stats['dropped'] += 1
            continue
        link = run_link(item)
        try:
            response = send(item['chat_id'], run_done_html(item, escape), _button('Открыть процесс', link))
        except Exception as error:  # noqa: BLE001
            response = error
        outcome = _outcome([response])
        service.mark_run_notice(db, item['run_id'], outcome)
        stats[outcome] += 1
    return stats
