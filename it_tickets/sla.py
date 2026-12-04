"""SLA заявки в IT по ТЗ IC-4 §4 (владелец 03.12.2026: «SLA нужно сделать обязательно»).

Три срока от создания заявки — «Реакция» (взять в работу), «Восстановить работу» (обходной
путь, только High и Disaster) и «Решить полностью»; Disaster и High считаются круглосуточно,
Medium и Low — в часы IT 9:00–21:00 (it_tickets/workflow.py). Строка it_ticket_sla
заводится вместе с задачей, когда заявку подают с категорией; у прочих задач её нет.

Правила таймера (ТЗ §4, §7):
  • «Реакция» засчитывается переходом в «В работе», «Решить» — переходом в «Решено»
    (у нашей доски — «На проверке», status completed);
  • «Ожидание» — пауза с обязательной причиной: таймер стоит, после паузы невыполненные
    сроки сдвигаются на её длину (у Medium и Low — в рабочих минутах); «ждём пользователя» —
    вопросом заявителю в задаче, и его ответ снимает паузу сам (it_tickets/notices.py);
  • «Не решено» (возврат из «На проверке» или «Принято») — «Решить полностью» заново от
    момента возврата;
  • смена уровня (срочность в правке задачи) — невыполненные сроки заново от создания.
Срок решения дублируется в tasks.due_at: на доске и в напоминаниях это обычный дедлайн.

Модуль без Flask; база — через переданный курсор (транзакция вызывающего).
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from it_tickets import workflow as w

PAUSE_REASONS = {
    'user': 'Ждём пользователя',
    'supplier': 'Ждём поставщика',
    'approval': 'Ждём согласования',
}
# Как часто IT обновляет статус открытой заявки (ТЗ §4), минут; у Medium и Low — при изменении.
UPDATE_EVERY_MINUTES = {'Disaster': 30, 'High': 60}
WARN_SHARE = 0.25  # жёлтая карточка: осталось 25 % срока и меньше (ТЗ: «при 75 % времени»)

STAGES = (
    # ключ, подпись, столбец срока, столбец выполнения, индекс в workflow.SLA
    ('response', 'Реакция', 'response_due', 'taken_at', 0),
    ('restore', 'Восстановить работу', 'restore_due', 'restored_at', 1),
    ('solve', 'Решить полностью', 'solve_due', 'resolved_at', 2),
)
COLUMNS = ('level', 'opened_at', 'response_due', 'restore_due', 'solve_due', 'taken_at', 'restored_at',
           'resolved_at', 'paused_at', 'pause_reason', 'pause_comment', 'paused_minutes')


def local_now():
    return datetime.now(ZoneInfo('Asia/Almaty')).replace(tzinfo=None, microsecond=0)


def budget_minutes(level, index):
    return w.SLA[level][index]


def stage_states(row, now):
    """Сроки заявки на «сейчас»: [{key, label, due, done_at, left, budget, state}].

    state — done (выполнено в срок), late (выполнено с опозданием), running, warn (≤ 25 %),
    overdue, paused. left — сколько осталось в минутах отсчёта уровня (у просрочки < 0).
    Один и тот же счёт — у доски (src/components/tasks/helpdeskSla.js) и у уведомлений.
    """
    level = row['level']
    restored_or_solved = row.get('restored_at') or row.get('resolved_at')
    out = []
    for key, label, due_col, done_col, index in STAGES:
        due = row.get(due_col)
        if due is None:
            continue
        done_at = restored_or_solved if key == 'restore' else row.get(done_col)
        budget = budget_minutes(level, index) or 0
        if done_at:
            state = 'done' if done_at <= due else 'late'
            left = None
        else:
            moment = row.get('paused_at') or now
            left = round(w.elapsed_minutes(moment, due, level))
            if row.get('paused_at'):
                state = 'paused'
            elif left < 0:
                state = 'overdue'
            elif budget and left <= budget * WARN_SHARE:
                state = 'warn'
            else:
                state = 'running'
        out.append({'key': key, 'label': label, 'due': due, 'done_at': done_at, 'left': left,
                    'budget': budget, 'state': state})
    return out


def current_stage(states):
    """Ближайший невыполненный срок — по нему таймер на карточке."""
    return next((s for s in states if s['state'] not in ('done', 'late')), None)


def plan_row(level, opened_at, response_due, restore_due, solve_due):
    return {'level': level, 'opened_at': opened_at, 'response_due': response_due,
            'restore_due': restore_due if level in ('Disaster', 'High') else None, 'solve_due': solve_due}


def insert_tx(cursor, task_id, row):
    cursor.execute("""
        INSERT INTO it_ticket_sla (task_id, level, opened_at, response_due, restore_due, solve_due)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (task_id) DO NOTHING
    """, (task_id, row['level'], row['opened_at'], row['response_due'], row['restore_due'], row['solve_due']))


def _load_tx(cursor, task_id):
    cursor.execute(f"SELECT {', '.join(COLUMNS)} FROM it_ticket_sla WHERE task_id = %s FOR UPDATE", (task_id,))
    found = cursor.fetchone()
    return dict(zip(COLUMNS, found)) if found else None


def _event_tx(cursor, task_id, kind, actor_id, reason=None, comment=None):
    cursor.execute("""
        INSERT INTO it_ticket_sla_events (task_id, kind, reason, comment, actor_id)
        VALUES (%s, %s, %s, %s, %s)
    """, (task_id, kind, reason, comment, actor_id))


def _save_tx(cursor, task_id, row):
    cursor.execute("""
        UPDATE it_ticket_sla
           SET level = %s, response_due = %s, restore_due = %s, solve_due = %s, taken_at = %s,
               restored_at = %s, resolved_at = %s, paused_at = %s, pause_reason = %s, pause_comment = %s,
               paused_minutes = %s, updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
         WHERE task_id = %s
    """, (row['level'], row['response_due'], row['restore_due'], row['solve_due'], row['taken_at'],
          row['restored_at'], row['resolved_at'], row['paused_at'], row['pause_reason'], row['pause_comment'],
          row['paused_minutes'], task_id))
    # Срок решения — он же дедлайн задачи на доске и в напоминаниях.
    cursor.execute("""
        UPDATE tasks SET due_at = %s, reminder_sent_at = NULL
         WHERE id = %s AND due_at IS DISTINCT FROM %s
    """, (row['solve_due'], task_id, row['solve_due']))


def _unpause(row, now):
    """Снять паузу: невыполненные сроки сдвигаются на её длину (в минутах отсчёта уровня)."""
    if not row['paused_at']:
        return 0
    level = row['level']
    pause = max(0.0, w.elapsed_minutes(row['paused_at'], now, level))
    if row['response_due'] and not row['taken_at']:
        row['response_due'] = w.add_minutes(row['response_due'], pause, level)
    if row['restore_due'] and not (row['restored_at'] or row['resolved_at']):
        row['restore_due'] = w.add_minutes(row['restore_due'], pause, level)
    if not row['resolved_at']:
        row['solve_due'] = w.add_minutes(row['solve_due'], pause, level)
    row['paused_minutes'] = int(row['paused_minutes'] or 0) + int(round(pause))
    row['paused_at'] = row['pause_reason'] = row['pause_comment'] = None
    return pause


def on_status_tx(cursor, task_id, to_status, action, actor_id=None, now=None):
    """Переход статуса задачи → сроки SLA. Задача без строки SLA (не заявка) — ничего."""
    row = _load_tx(cursor, task_id)
    if not row:
        return None
    now = now or local_now()
    level = row['level']
    if row['resolved_at'] and to_status in ('returned', 'in_progress', 'assigned'):
        # «Не решено», «Возобновить» после «Принято» или перенос назад: «Решить полностью» —
        # заново от возврата (ТЗ §7). Восстановление работы уже было — оно в силе.
        row['resolved_at'] = None
        row['solve_due'] = w.add_minutes(now, budget_minutes(level, 2), level)
        _event_tx(cursor, task_id, 'returned', actor_id)
    if to_status == 'in_progress':
        row['taken_at'] = row['taken_at'] or now
    elif to_status in ('completed', 'accepted') and not row['resolved_at']:
        _unpause(row, now)
        row['taken_at'] = row['taken_at'] or now
        row['resolved_at'] = now
        if row['restore_due'] and not row['restored_at']:
            row['restored_at'] = now  # решили — значит, и работа восстановлена
    _save_tx(cursor, task_id, row)
    return row


def pause_tx(cursor, task_id, reason, comment, actor_id, now=None):
    if reason not in PAUSE_REASONS:
        raise ValueError('Выберите причину ожидания')
    row = _load_tx(cursor, task_id)
    if not row:
        raise ValueError('У задачи нет SLA')
    if row['resolved_at']:
        raise ValueError('Заявка уже решена — пауза не нужна')
    if row['paused_at']:
        raise ValueError('Заявка уже на паузе')
    comment = (comment or '').strip()[:500] or None
    row['paused_at'] = now or local_now()
    row['pause_reason'] = reason
    row['pause_comment'] = comment
    _save_tx(cursor, task_id, row)
    _event_tx(cursor, task_id, 'pause', actor_id, reason, comment)
    return row


def resume_tx(cursor, task_id, actor_id, now=None):
    row = _load_tx(cursor, task_id)
    if not row or not row['paused_at']:
        raise ValueError('Заявка не на паузе')
    pause = _unpause(row, now or local_now())
    _save_tx(cursor, task_id, row)
    _event_tx(cursor, task_id, 'resume', actor_id, comment=f'{int(round(pause))} мин')
    return row


def restored_tx(cursor, task_id, actor_id, now=None):
    row = _load_tx(cursor, task_id)
    if not row or not row['restore_due']:
        raise ValueError('«Восстановить работу» — только у заявок High и Disaster')
    if row['restored_at'] or row['resolved_at']:
        raise ValueError('Работа уже восстановлена')
    if row['paused_at']:
        raise ValueError('Сначала снимите паузу')
    row['restored_at'] = now or local_now()
    _save_tx(cursor, task_id, row)
    _event_tx(cursor, task_id, 'restored', actor_id)
    return row


def resume_on_answer_tx(cursor, task_id, actor_id, now=None):
    """Заявитель ответил на вопрос IT — «Ожидание: ждём пользователя» кончилось, таймер идёт.

    Пауза по другой причине (поставщик, согласование) ответом заявителя не снимается.
    Задача без SLA или не на паузе — None.
    """
    row = _load_tx(cursor, task_id)
    if not row or not row['paused_at'] or row['pause_reason'] != 'user':
        return None
    pause = _unpause(row, now or local_now())
    _save_tx(cursor, task_id, row)
    _event_tx(cursor, task_id, 'resume', actor_id, 'user', f'ответ заявителя · {int(round(pause))} мин')
    return row


def relevel_tx(cursor, task_id, level, actor_id=None, note=None, now=None):
    """Уровень сменили (срочность в правке или «Изменить уровень» в блоке SLA): невыполненные
    сроки — заново от создания заявки. Прежний уровень, когда и почему сменили — в строке SLA
    (карточка показывает историю, ТЗ §8), note — комментарий IT для заявителя (ТЗ §9)."""
    row = _load_tx(cursor, task_id)
    if not row or level not in w.SLA or level == row['level']:
        return row
    previous = row['level']
    row['level'] = level
    opened, shift = row['opened_at'], int(row['paused_minutes'] or 0)
    if not row['taken_at']:
        row['response_due'] = w.add_minutes(opened, budget_minutes(level, 0) + shift, level)
    restore = budget_minutes(level, 1)
    if restore is None:
        row['restore_due'] = None
    elif not (row['restored_at'] or row['resolved_at']):
        row['restore_due'] = w.add_minutes(opened, restore + shift, level)
    if not row['resolved_at']:
        row['solve_due'] = w.add_minutes(opened, budget_minutes(level, 2) + shift, level)
    _save_tx(cursor, task_id, row)
    note = (note or '').strip()[:500] or None
    cursor.execute("""
        UPDATE it_ticket_sla
           SET level_from = %s, level_changed_at = %s, level_note = %s, level_changed_by = %s
         WHERE task_id = %s
    """, (previous, now or local_now(), note, actor_id, task_id))
    _event_tx(cursor, task_id, 'relevel', actor_id, comment=f'{level} · {note}' if note else level)
    return row
