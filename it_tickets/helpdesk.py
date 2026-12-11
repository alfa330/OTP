# -*- coding: utf-8 -*-
"""Заявка в IT, поставленная задачей на доску IT Helpdesk.

Владелец 27.11.2026: «В разделе тех причины есть возможность создавать тикеты
для айти, его надо полностью перенести в раздел задачи при отметке it helpdesk…
с таким же функционалом, что бы тикеты создавались там же и попадали в их же
доску». Форма заявки (src/components/tasks/HelpdeskTicketForm.jsx) ставит
обычную задачу на доску ITH через POST /api/tasks и кладёт рядом поле
it_ticket — тему, отдел, срочность в шкале ИИ и заполненные поля. Задача — то,
по чему IT работает; журнал it_tickets — данные заявок, как и раньше (по нему
сверяют качество ИИ: тема, срочность, поля), теперь со ссылкой на задачу.

Модуль — лист (json, logging, task_projects): гоняется тестами без базы.
Ошибка журнала задачу не роняет — она уже поставлена, исполнители уведомлены.
"""
import json
import logging

import task_projects

PROFILES = ('op', 'szov')
PRIORITIES = ('low', 'medium', 'high', 'critical')
MAX_FIELDS = 30
MAX_FIELD_KEY = 64
MAX_FIELD_VALUE = 2000
MAX_TOPIC = 255


def _text(value, limit):
    return ' '.join(str(value or '').split())[:limit]


def parse_ticket_meta(raw):
    """JSON поля it_ticket → словарь с проверенными значениями или None.

    Чужое поле: строки обрезаем, профиль и срочность — только из своих наборов,
    полей не больше MAX_FIELDS. Кривой JSON — None (журнал просто не пишется).
    """
    if raw is None or raw == '':
        return None
    try:
        data = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else raw
    except (TypeError, ValueError, RecursionError):
        # RecursionError — «[[[[…» глубже предела разбора: наследник RuntimeError,
        # а не ValueError, и без него подделанное поле роняло бы ответ 500.
        return None
    if not isinstance(data, dict):
        return None
    profile = str(data.get('profile') or '').strip().lower()
    priority = str(data.get('priority') or '').strip().lower()
    fields = {}
    raw_fields = data.get('fields')
    if isinstance(raw_fields, dict):
        for key, value in raw_fields.items():
            if len(fields) >= MAX_FIELDS:
                break
            key_text = str(key or '').strip()[:MAX_FIELD_KEY]
            value_text = str(value if value is not None else '').strip()[:MAX_FIELD_VALUE]
            if key_text and value_text:
                fields[key_text] = value_text
    return {
        'profile': profile if profile in PROFILES else 'op',
        'category': _text(data.get('category'), MAX_TOPIC),
        'subcategory': _text(data.get('subcategory'), MAX_TOPIC),
        'priority': priority if priority in PRIORITIES else 'medium',
        'fields': fields,
    }


def is_helpdesk_task(created):
    """Задача поставлена на доску заявок: её ключ — ITH-N."""
    parsed = task_projects.parse_task_key((created or {}).get('key'))
    return bool(parsed) and task_projects.is_helpdesk_code(parsed[0])


def _local_now():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo('Asia/Almaty')).replace(tzinfo=None, microsecond=0)


def ticket_plan(db, *, raw_meta, project_id, files, requester_id, requester_role, now=None):
    """Заявка с категорией (IC-4): приоритет и срок решения задачи по ТЗ — до её создания.

    None — заявка без категории (прежняя форма, вкладка, открытая до выкладки) или
    задача не на доску ITH: тогда всё как раньше. ValueError — понятный отказ: нет такой
    категории, не заполнено обязательное поле категории, ночной Disaster не от старшего.
    files — загружаемые файлы (mimetype): скриншот или аудио может заменить текст поля.
    """
    from it_tickets import workflow

    try:
        data = json.loads(raw_meta) if isinstance(raw_meta, (str, bytes, bytearray)) else raw_meta
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or not str(data.get('kind') or '').strip():
        return None
    if not task_projects.is_helpdesk_code(db.get_task_project_code(project_id)):
        return None
    settings, _ = db.get_it_ticket_request_settings()
    kind = next((t for t in settings['types'] if t['id'] == str(data.get('kind')).strip()), None)
    if not kind:
        raise ValueError('Такой категории больше нет — выберите категорию заново')
    details = data.get('details') if isinstance(data.get('details'), dict) else {}
    attachments = [{'content_type': getattr(f, 'mimetype', '') or ''} for f in (files or [])]
    values = workflow.validate_fields(kind['template'], details, attachments)
    now = now or _local_now()
    impact = str(data.get('impact') or '').strip()
    level = workflow.priority_for(kind['template'], impact, values, now.date())
    if (level == 'Disaster' and not workflow.in_shift(now)
            and not db.it_ticket_night_disaster_allowed(requester_id, requester_role)):
        raise ValueError('Ночью Disaster оформляет старший смены, руководитель линии или дежурный IT')
    response, restore, resolution = workflow.deadlines(now, level, kind['template'], values)
    from it_tickets import sla

    return {
        'kind': kind,
        'impact': impact,
        'level': level,
        'priority': workflow.TASK_PRIORITY[level],
        'due_at': resolution,
        'values': values,
        # Сроки SLA (ТЗ §4) — строкой it_ticket_sla вместе с задачей.
        'sla': sla.plan_row(level, now, response, restore, resolution),
    }


def record_task_ticket(db, *, raw_meta, created, subject, description, requester_id, requester_name, plan=None):
    """Пишет заявку в журнал it_tickets, если задача — с доски заявок.

    Возвращает запись журнала или None (не доска заявок, нет данных, сбой базы).
    Задачу с другой доски с полем it_ticket в журнал не пускаем: поле приходит
    от клиента, а журнал — про заявки в IT.
    """
    if not is_helpdesk_task(created):
        return None
    try:
        meta = parse_ticket_meta(raw_meta)
        if meta is None:
            return None
        fields = dict(meta['fields'])
        priority = meta['priority']
        if plan:
            # Категория и массовость — данные заявки; срочность журнала — по ТЗ, не ИИ.
            from it_tickets import workflow

            head = {'Категория': plan['kind']['name']}
            if plan.get('impact'):  # «Масштаб» по желанию: без ответа строки нет
                head['Сколько людей не может работать'] = str(plan['impact'])
            fields = {**head, **{k: str(v)[:MAX_FIELD_VALUE] for k, v in plan['values'].items()}, **fields}
            fields = dict(list(fields.items())[:MAX_FIELDS])
            priority = workflow.LOG_PRIORITY[plan['level']]
        return db.record_it_ticket(
            profile=meta['profile'],
            category=meta['category'],
            subcategory=meta['subcategory'],
            priority=priority,
            title=str(subject or '')[:480],
            body=str(description or subject or '').strip() or '—',
            fields=fields,
            channel_id=None,
            channel_chat_id=None,
            channel_title=None,
            telegram_message_id=None,
            status='task',
            created_by=requester_id,
            created_by_name=requester_name,
            task_id=(created or {}).get('id'),
        )
    except Exception:
        logging.warning('IT ticket journal write failed for task %s', (created or {}).get('id'), exc_info=True)
        return None
