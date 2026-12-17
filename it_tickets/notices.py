# -*- coding: utf-8 -*-
"""Уведомления по заявкам в IT (IC-4, ТЗ §9; владелец 03.12.2026: «Уведомления тоже надо сделать»).

Событие → кому → канал, на обычной доске ITH «Задач»:
  • новая заявка — исполнителям доски ITH (смен IT в графике нет — все исполнители доски), у
    Disaster и High ещё руководителю IT; Disaster/High — колокол + Telegram, Medium/Low — колокол.
    Исполнители самой задачи узнают обычным «Новая задача» — им ничего сверх;
  • 75 % срока SLA — исполнителю: колокол + Telegram;
  • SLA просрочен — исполнителю и руководителю IT: колокол + Telegram. Просрочку «Решить» исполнитель
    и так видит в колоколе «Задач» («Просрочена»: срок решения — дедлайн задачи) — ему только Telegram;
  • изменён уровень — заявителю: колокол, с комментарием IT;
  • нужен ответ заявителя («Ожидание: ждём пользователя») — вопросом в задаче (запрос информации:
    колокол «Исполнителю не хватает информации», ответ снимает паузу) + Telegram отсюда;
  • обновление по Disaster / High — заявителю и главе его отдела каждые 30 мин / 1 ч, пока открыта.
«Взята в работу» и «Решено, подтвердите» — обычные уведомления задач, здесь их нет. Ночного
дежурного (ТЗ §5) в системе пока нет: ночью новая Disaster/High уходит тем же исполнителям доски.

Строка it_ticket_notices — одному человеку об одном событии; dedupe_key не даёт повторить событие
(у срока — вместе со сроком: сдвинули паузой — новое предупреждение). Колокол и Telegram берут
только живые строки (RELEVANT_SQL): «новая» гаснет, когда заявку взяли; предупреждение — когда срок
выполнен, сдвинут или уже прошёл; «обновление» — кроме последнего. Telegram уходит фоном — заданием
worker раз в минуту (send_pending), не в запросе; погасшее до отправки не отправляется.

Модуль без Flask; база — через переданный курсор (транзакция вызывающего), как it_tickets/sla.py.
"""
import html
import logging
from datetime import timedelta

import task_projects
from it_tickets import sla
from it_tickets import workflow as w

OPEN_STATUSES = ('assigned', 'in_progress', 'returned')
KINDS = ('new', 'warn', 'overdue', 'relevel', 'waiting', 'update')
URGENT = ('Disaster', 'High')
LEVEL_MARK = {'Disaster': '🔴', 'High': '🟠', 'Medium': '🔵', 'Low': '⚪'}
STATUS_WORDS = {'assigned': 'ещё не взята', 'in_progress': 'в работе', 'returned': 'в работе после возврата'}
TELEGRAM_BATCH = 20   # за минуту; остальное — в следующую
TELEGRAM_TRIES = 5    # сбои сети и Telegram; потом строка — failed
RELEVEL_DAYS = 3      # «уровень изменён» висит в колоколе, пока не прочтут, но не дольше

_LIVE_PEOPLE_SQL = "COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')"


# ─── Текст ──────────────────────────────────────────────────────────────────
def format_minutes(minutes):
    """«36 мин», «1 ч 32 мин», «2 д 3 ч» — как formatSlaMinutes на доске (helpdeskSla.js)."""
    raw = float(minutes or 0)
    value = int(round(abs(raw)))
    sign = '−' if raw < 0 else ''
    if value < 60:
        return f'{sign}{value} мин'
    if value < 24 * 60:
        hours, rest = divmod(value, 60)
        return f'{sign}{hours} ч' + (f' {rest} мин' if rest else '')
    days, rest = divmod(value, 24 * 60)
    hours = rest // 60
    return f'{sign}{days} д' + (f' {hours} ч' if hours else '')


def format_moment(moment, now):
    """«14:26» сегодня, «04.12 10:05» в другой день — как formatSlaMoment."""
    if moment is None:
        return ''
    time_text = moment.strftime('%H:%M')
    return time_text if moment.date() == now.date() else moment.strftime('%d.%m ') + time_text


def short_name(name):
    """«Иванов Иван Иванович» → «Иванов И.» (ТЗ §8: фамилия и инициал)."""
    parts = str(name or '').split()
    if len(parts) >= 2 and parts[1]:
        return f'{parts[0]} {parts[1][0]}.'
    return parts[0] if parts else ''


def title(code, number, subject):
    key = task_projects.format_task_key(code, number)
    subject = ' '.join(str(subject or '').split()) or 'Заявка в IT'
    return f'{key} · {subject}' if key else subject


# ─── Люди ───────────────────────────────────────────────────────────────────
def executor_ids_tx(cursor):
    """Действующие исполнители доски ITH — «сотрудники IT на смене» (смен IT в графике нет)."""
    cursor.execute(f"""
        SELECT DISTINCT m.user_id FROM task_project_members m
          JOIN task_projects p ON p.id = m.project_id
          JOIN users u ON u.id = m.user_id AND {_LIVE_PEOPLE_SQL}
         WHERE m.is_executor AND UPPER(BTRIM(p.code)) = %s AND NOT p.is_archived
    """, (task_projects.HELPDESK_PROJECT_CODE,))
    return sorted(int(row[0]) for row in cursor.fetchall())


def head_ids_tx(cursor):
    """Руководитель IT — глава отдела доски ITH или отдела с кодом it (как is_it_department_head)."""
    cursor.execute(f"""
        SELECT DISTINCT d.head_user_id FROM departments d
          JOIN users u ON u.id = d.head_user_id AND {_LIVE_PEOPLE_SQL}
         WHERE d.is_active
           AND (LOWER(BTRIM(d.code)) = 'it'
                OR d.id IN (SELECT p.department_id FROM task_projects p
                             WHERE UPPER(BTRIM(p.code)) = %s AND NOT p.is_archived))
    """, (task_projects.HELPDESK_PROJECT_CODE,))
    return sorted(int(row[0]) for row in cursor.fetchall())


def assignee_ids_tx(cursor, task_id, assigned_to=None):
    cursor.execute("SELECT user_id FROM task_assignees WHERE task_id = %s", (task_id,))
    ids = {int(row[0]) for row in cursor.fetchall()}
    if assigned_to:
        ids.add(int(assigned_to))
    return sorted(ids)


def department_head_tx(cursor, user_id):
    """Глава отдела сотрудника — «руководитель затронутого отдела» (ТЗ §9) — или None."""
    if not user_id:
        return None
    cursor.execute(f"""
        SELECT d.head_user_id FROM users e
          JOIN departments d ON d.id = e.department_id AND d.is_active
          JOIN users u ON u.id = d.head_user_id AND {_LIVE_PEOPLE_SQL}
         WHERE e.id = %s
    """, (int(user_id),))
    row = cursor.fetchone()
    return int(row[0]) if row and row[0] else None


def _names_tx(cursor, user_ids):
    ids = sorted({int(x) for x in user_ids or () if x})
    if not ids:
        return {}
    cursor.execute("SELECT id, name FROM users WHERE id = ANY(%s)", (ids,))
    return {int(row[0]): row[1] for row in cursor.fetchall()}


def _task_tx(cursor, task_id):
    cursor.execute("""
        SELECT t.subject, t.status, t.assigned_to, COALESCE(t.requested_by_id, t.created_by),
               p.code, t.project_number, t.info_request_id
          FROM tasks t LEFT JOIN task_projects p ON p.id = t.project_id
         WHERE t.id = %s
    """, (task_id,))
    row = cursor.fetchone()
    if not row:
        return None
    return {'subject': row[0] or '', 'status': row[1], 'assigned_to': row[2], 'requester_id': row[3],
            'title': title(row[4], row[5], row[0]), 'info_request_id': row[6]}


# ─── Запись ─────────────────────────────────────────────────────────────────
def push_tx(cursor, task_id, user_ids, kind, body, *, dedupe_key, now, stage=None, ref_at=None,
            tone='default', bell=True, telegram=False, exclude=()):
    """Строка каждому адресату (кроме exclude); повтор события (тот же dedupe_key) — ничего.

    Возвращает id созданных строк. telegram — строка встаёт в очередь отправки (send_pending).
    """
    if kind not in KINDS:
        raise ValueError(f'unknown IT notice kind {kind!r}')
    skip = {int(x) for x in exclude or () if x}
    targets = sorted({int(x) for x in user_ids or () if x and int(x) not in skip})
    created = []
    for user_id in targets:
        cursor.execute("""
            INSERT INTO it_ticket_notices (task_id, user_id, kind, stage, ref_at, dedupe_key, body, tone, bell,
                                           telegram_state, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (task_id, user_id, dedupe_key) DO NOTHING
            RETURNING id
        """, (task_id, user_id, kind, stage, ref_at, dedupe_key[:80], body, tone, bool(bell),
              'pending' if telegram else None, now))
        row = cursor.fetchone()
        if row:
            created.append(int(row[0]))
    return created


def on_created_tx(cursor, task_id, level, *, creator_id, assignee_ids=(), response_due=None, now):
    """Новая заявка с категорией: исполнителям доски ITH, у Disaster/High — и руководителю IT."""
    task = _task_tx(cursor, task_id)
    if not task or level not in w.SLA:
        return []
    urgent = level in URGENT
    recipients = set(executor_ids_tx(cursor))
    if urgent:
        recipients |= set(head_ids_tx(cursor))
    requester = short_name(_names_tx(cursor, [task['requester_id']]).get(task['requester_id']))
    # Главное — первым: в строке колокола текст обрезается справа.
    parts = [f'Новая {level}']
    if response_due:
        parts.append(f'взять до {format_moment(response_due, now)}')
    if requester:
        parts.append(f'от {requester}')
    return push_tx(cursor, task_id, recipients, 'new', ' · '.join(parts), dedupe_key='new', now=now,
                   tone='warning' if urgent else 'default', telegram=urgent,
                   exclude={creator_id, task['requester_id'], task['assigned_to'], *(assignee_ids or ())})


def on_relevel_tx(cursor, task_id, old_level, new_level, *, actor_id, note=None, now):
    """Уровень сменил IT — заявителю в колокол, с комментарием (ТЗ §9: «система, с комментарием IT»)."""
    if not old_level or not new_level or old_level == new_level:
        return []
    task = _task_tx(cursor, task_id)
    if not task:
        return []
    body = f'Уровень изменён: {old_level} → {new_level}'
    actor = short_name(_names_tx(cursor, [actor_id]).get(int(actor_id))) if actor_id else ''
    if actor:
        body += f' · {actor}'
    note = ' '.join(str(note or '').split())
    if note:
        body += f' — «{note[:300]}»'
    return push_tx(cursor, task_id, [task['requester_id']], 'relevel', body, now=now, ref_at=now,
                   dedupe_key=f'relevel:{now:%Y%m%d%H%M%S}:{new_level}', exclude=[actor_id])


def on_waiting_tx(cursor, task_id, *, actor_id, comment, paused_at, now):
    """«Ожидание: ждём пользователя» — вопрос заявителю запросом информации задачи.

    Колокол заявителя — обычная строка «Задач» «Исполнителю не хватает информации» (ответ в
    карточке закрывает запрос и снимает паузу: sla.resume_on_answer_tx); Telegram — отсюда, фоном.
    Возвращает id сообщения-запроса или None: спросить некого (заявка своя) или вопрос уже открыт.
    """
    task = _task_tx(cursor, task_id)
    requester_id = task and task['requester_id']
    if not requester_id or int(requester_id) == int(actor_id) or task['info_request_id']:
        return None
    text = ' '.join(str(comment or '').split())
    cursor.execute("""
        INSERT INTO task_messages (task_id, author_id, kind, body, reply_to_id, created_at)
        VALUES (%s, %s, 'request', %s, NULL, %s)
        RETURNING id
    """, (task_id, actor_id, text, now))
    message_id = int(cursor.fetchone()[0])
    # Те же поля, что у запроса информации из карточки (Database.create_task_message): по ним
    # бейдж «ждут вас» и колокол заявителя, а UPDATE задачи будит его колокол.
    cursor.execute("""
        UPDATE tasks SET info_request_id = %s, info_request_at = %s, updated_at = %s WHERE id = %s
    """, (message_id, now, now, task_id))
    push_tx(cursor, task_id, [requester_id], 'waiting', f'IT ждёт вашего ответа: {text[:500]}', now=now,
            ref_at=paused_at, dedupe_key=f'waiting:{paused_at:%Y%m%d%H%M%S}', bell=False, telegram=True)
    return message_id


def _stage_text(stage, row, now):
    if stage['state'] == 'paused':
        return 'ожидание — ' + sla.PAUSE_REASONS.get(row.get('pause_reason'), 'пауза').lower()
    if stage['state'] == 'overdue':
        return f"{stage['label'].lower()}: просрочено на {format_minutes(-stage['left'])}"
    return (f"{stage['label'].lower()} до {format_moment(stage['due'], now)}"
            f" — осталось {format_minutes(stage['left'])}")


def _update_body(cursor, task_id, status, assignees, requester_id, row, states, now, period):
    status_text = STATUS_WORDS.get(status, 'открыта')
    names = [short_name(name) for _, name in sorted(_names_tx(cursor, assignees).items())]
    if names and status != 'assigned':
        status_text += ' у ' + ', '.join(name for name in names if name)
    parts = [f'Обновление: {status_text}']
    stage = sla.current_stage(states)
    if stage:
        parts.append(_stage_text(stage, row, now))
    cursor.execute("""
        SELECT body FROM task_messages
         WHERE task_id = %s AND author_id IS DISTINCT FROM %s AND created_at > %s AND BTRIM(COALESCE(body, '')) <> ''
         ORDER BY id DESC LIMIT 1
    """, (task_id, requester_id, now - timedelta(minutes=period)))
    message = cursor.fetchone()
    if message:
        parts.append('IT: «%s»' % ' '.join(str(message[0]).split())[:200])
    return ' · '.join(parts)


def watch_tx(cursor, now):
    """Раз в минуту (задание worker): 75 % срока, просрочка и обновления по Disaster/High.

    Открытые заявки со SLA — по строке; события пишутся по dedupe_key один раз (повтор задания,
    второй под — ничего). Возвращает число новых строк.
    """
    columns = ', '.join('s.' + column for column in sla.COLUMNS)
    cursor.execute(f"""
        SELECT s.task_id, {columns}, t.status, t.assigned_to, COALESCE(t.requested_by_id, t.created_by)
          FROM it_ticket_sla s JOIN tasks t ON t.id = s.task_id
         WHERE t.status IN ('assigned', 'in_progress', 'returned') AND s.resolved_at IS NULL
           AND t.irrelevant_at IS NULL
         ORDER BY s.task_id
    """)
    rows = cursor.fetchall()
    width = len(sla.COLUMNS)
    executors = heads = None
    created = 0
    for found in rows:
        task_id = int(found[0])
        row = dict(zip(sla.COLUMNS, found[1:1 + width]))
        status, assigned_to, requester_id = found[1 + width:]
        assignees = assignee_ids_tx(cursor, task_id, assigned_to)
        states = sla.stage_states(row, now)
        for stage in states:
            if stage['state'] not in ('warn', 'overdue'):
                continue
            if not assignees and executors is None:
                executors = executor_ids_tx(cursor)
            doers = assignees or executors
            due = stage['due']
            key = f"{stage['key']}:{due:%Y%m%d%H%M}"
            if stage['state'] == 'warn':
                body = (f"SLA: осталось {format_minutes(stage['left'])} — {stage['label']}"
                        f" до {format_moment(due, now)}")
                created += len(push_tx(cursor, task_id, doers, 'warn', body, dedupe_key='warn:' + key, now=now,
                                       stage=stage['key'], ref_at=due, tone='warning', telegram=True))
                continue
            if heads is None:
                heads = head_ids_tx(cursor)
            body = f"SLA просрочен: {stage['label']} — срок был {format_moment(due, now)}"
            created += len(push_tx(cursor, task_id, doers, 'overdue', body, dedupe_key='overdue:' + key, now=now,
                                   stage=stage['key'], ref_at=due, tone='warning', telegram=True,
                                   bell=stage['key'] != 'solve'))
            created += len(push_tx(cursor, task_id, heads, 'overdue', body, dedupe_key='overdue:' + key, now=now,
                                   stage=stage['key'], ref_at=due, tone='warning', telegram=True, exclude=doers))
        period = sla.UPDATE_EVERY_MINUTES.get(row['level'])
        if not period or not row['opened_at'] or not requester_id:
            continue
        number = int((now - row['opened_at']).total_seconds() // (period * 60))
        if number < 1:
            continue
        key = f'update:{number}'
        cursor.execute("""
            SELECT 1 FROM it_ticket_notices WHERE task_id = %s AND kind = 'update' AND dedupe_key = %s LIMIT 1
        """, (task_id, key))
        if cursor.fetchone():
            continue
        body = _update_body(cursor, task_id, status, assignees, requester_id, row, states, now, period)
        created += len(push_tx(cursor, task_id, [requester_id, department_head_tx(cursor, requester_id)],
                               'update', body, dedupe_key=key, now=now, telegram=True))
    return created


# ─── Чтение: колокол и очередь Telegram ─────────────────────────────────────
_STAGE_OPEN_SQL = """
    CASE n.stage
        WHEN 'response' THEN s.taken_at IS NULL AND s.response_due = n.ref_at
        WHEN 'restore' THEN s.restored_at IS NULL AND s.resolved_at IS NULL AND s.restore_due = n.ref_at
        WHEN 'solve' THEN s.resolved_at IS NULL AND s.solve_due = n.ref_at
        ELSE FALSE
    END
"""
# Живая ли строка (n — it_ticket_notices, t — tasks, s — it_ticket_sla, параметр now). Одно правило
# у колокола и у очереди Telegram: что погасло в колоколе, то и не отправляется.
# Неактуальная заявка (раздел «Задачи», 17.12.2026) гасит свои строки: её сняли с доски.
RELEVANT_SQL = f"""
    (t.status IN ('assigned', 'in_progress', 'returned')
     AND t.irrelevant_at IS NULL
     AND CASE n.kind
         WHEN 'new' THEN t.status = 'assigned'
         WHEN 'warn' THEN n.ref_at > %(now)s AND COALESCE({_STAGE_OPEN_SQL}, FALSE)
         WHEN 'overdue' THEN COALESCE({_STAGE_OPEN_SQL}, FALSE)
         WHEN 'waiting' THEN COALESCE(s.paused_at = n.ref_at AND s.pause_reason = 'user', FALSE)
         WHEN 'update' THEN n.id = (SELECT MAX(l.id) FROM it_ticket_notices l
                                     WHERE l.task_id = n.task_id AND l.user_id = n.user_id
                                       AND l.kind = 'update')
         WHEN 'relevel' THEN n.created_at > %(now)s - INTERVAL '{RELEVEL_DAYS} days'
         ELSE FALSE
     END)
"""


def bell_rows_tx(cursor, user_id, now, limit):
    """(всего, строки) колокола «Заявки в IT» зрителя — живые и непрочитанные. Элементы колокола из
    них собирает notifications/sources.py::it_tickets."""
    cursor.execute(f"""
        SELECT n.id, n.task_id, n.body, n.tone, n.created_at, t.subject, p.code, t.project_number,
               COUNT(*) OVER () AS total
          FROM it_ticket_notices n
          JOIN tasks t ON t.id = n.task_id
          LEFT JOIN it_ticket_sla s ON s.task_id = n.task_id
          LEFT JOIN task_projects p ON p.id = t.project_id
         WHERE n.user_id = %(user_id)s AND n.read_at IS NULL AND n.bell AND {RELEVANT_SQL}
         ORDER BY n.id DESC
         LIMIT %(limit)s
    """, {'user_id': int(user_id), 'now': now, 'limit': int(limit)})
    rows = cursor.fetchall()
    total = int(rows[0][8]) if rows else 0
    return total, [{
        'id': int(row[0]),
        'task_id': int(row[1]),
        'title': title(row[6], row[7], row[5]),
        'body': row[2],
        'at': row[4],
        'warning': row[3] == 'warning',
    } for row in rows]


def mark_seen_tx(cursor, user_id, now):
    cursor.execute("UPDATE it_ticket_notices SET read_at = %s WHERE user_id = %s AND read_at IS NULL",
                   (now, int(user_id)))


def telegram_batch_tx(cursor, now, limit=TELEGRAM_BATCH):
    """Очередь Telegram по порядку: что слать и живо ли оно ещё (live)."""
    cursor.execute(f"""
        SELECT n.id, n.task_id, n.kind, n.body, u.telegram_id, t.subject, p.code, t.project_number, s.level,
               COALESCE({RELEVANT_SQL}, FALSE) AS live
          FROM it_ticket_notices n
          JOIN tasks t ON t.id = n.task_id
          JOIN users u ON u.id = n.user_id
          LEFT JOIN it_ticket_sla s ON s.task_id = n.task_id
          LEFT JOIN task_projects p ON p.id = t.project_id
         WHERE n.telegram_state = 'pending'
         ORDER BY n.id
         LIMIT %(limit)s
    """, {'now': now, 'limit': int(limit)})
    return [{
        'id': int(row[0]),
        'task_id': int(row[1]),
        'kind': row[2],
        'body': row[3],
        'chat_id': row[4],
        'title': title(row[6], row[7], row[5]),
        'key': task_projects.format_task_key(row[6], row[7]),
        'level': row[8],
        'live': bool(row[9]),
    } for row in cursor.fetchall()]


def telegram_mark_tx(cursor, notice_id, state, now):
    """sent / dropped — итог; retry — ещё попытка в следующую минуту (после TELEGRAM_TRIES — failed)."""
    if state == 'retry':
        cursor.execute("""
            UPDATE it_ticket_notices
               SET telegram_tries = telegram_tries + 1, telegram_at = %s,
                   telegram_state = CASE WHEN telegram_tries + 1 >= %s THEN 'failed' ELSE 'pending' END
             WHERE id = %s AND telegram_state = 'pending'
        """, (now, TELEGRAM_TRIES, int(notice_id)))
        return
    if state not in ('sent', 'dropped'):
        raise ValueError(f'unknown Telegram state {state!r}')
    cursor.execute("""
        UPDATE it_ticket_notices
           SET telegram_state = %s, telegram_at = %s,
               telegram_tries = telegram_tries + CASE WHEN %s = 'sent' THEN 1 ELSE 0 END
         WHERE id = %s AND telegram_state = 'pending'
    """, (state, now, state, int(notice_id)))


def telegram_html(item):
    mark = LEVEL_MARK.get(item.get('level'), '')
    head = html.escape(item.get('title') or 'Заявка в IT', quote=False)
    body = html.escape(item.get('body') or '', quote=False)
    return (f'{mark} ' if mark else '') + f'<b>{head}</b>\n{body}'


def _markup(link):
    return {'inline_keyboard': [[{'text': 'Открыть заявку', 'url': link}]]} if link else None


def send_pending(*, fetch, mark, send, link_for, limit=TELEGRAM_BATCH):
    """Отправить очередь Telegram. Вызывается заданием worker вне транзакции: fetch(limit) — пачка
    (telegram_batch_tx), mark(id, state) — итог каждой строки своей короткой транзакцией, send(chat_id,
    html, reply_markup) — ответ Telegram (status_code), link_for(item) — ссылка на заявку.

    Погасшая строка и адресат без Telegram — dropped без отправки. 400/403 (чата нет, бот
    заблокирован) — dropped: повтор не поможет. Сеть или сбой Telegram — retry и конец пачки: висеть
    по 20 секунд на каждой строке незачем, остальное уйдёт в следующую минуту. 429 — конец пачки.
    """
    stats = {'sent': 0, 'dropped': 0, 'retry': 0}
    for item in fetch(limit):
        if not item.get('live') or not item.get('chat_id'):
            mark(item['id'], 'dropped')
            stats['dropped'] += 1
            continue
        try:
            link = link_for(item)
        except Exception:  # noqa: BLE001 — ссылка украшает сообщение, без неё тоже шлём
            logging.warning('Заявки в IT: нет ссылки на задачу %s', item.get('task_id'), exc_info=True)
            link = None
        try:
            response = send(item['chat_id'], telegram_html(item), _markup(link))
        except Exception:  # noqa: BLE001
            logging.warning('Заявки в IT: Telegram не принял уведомление %s', item['id'], exc_info=True)
            mark(item['id'], 'retry')
            stats['retry'] += 1
            break
        status = getattr(response, 'status_code', None)
        if status == 200:
            mark(item['id'], 'sent')
            stats['sent'] += 1
        elif status in (400, 403):
            mark(item['id'], 'dropped')
            stats['dropped'] += 1
        else:
            if status != 429:
                mark(item['id'], 'retry')
                stats['retry'] += 1
            break
    return stats
