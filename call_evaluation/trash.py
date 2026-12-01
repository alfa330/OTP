"""«Недавно удалённые» журнала оценок: удаление оценки руководителем отдела с возвратом 15 дней.

Владелец 01.12.2026: «Надо быстро добавить возможность удалить оценку Руководителю отдела, она
должна попасть в недавно удаленные но уже не влиять на показатели и качество где в течении 15 дней
лежит и по итогу реально удаляется».

Удалённая оценка ПЕРЕНОСИТСЯ из calls в call_evaluation_trash, а не помечается флагом: таблицу
calls читают около сотни запросов (средний балл, «прослушано», зарплата, отчёты, выгрузки, «Мои
оценки», бот), и флаг пришлось бы дописать в каждый — пропущенный тихо продолжал бы считать
удалённое. Перенос убирает оценку из всех показателей сразу, восстановление возвращает строки как
были, с теми же id.

Что уходит вместе (иначе удалённое всплыло бы снова или осталось бы висеть):
  * все строки ключа журнала (оператор, номер, месяц, дата обращения) — журнал и качество берут
    последнюю версию по этому ключу, и при удалении одной версии всплыла бы предыдущая;
  * все версии по previous_version_id в обе стороны, даже с другим ключом;
  * строки ИИ того же разговора (imported_call_id / c2d_snapshot_id, SZOV-7);
  * их обратная связь (call_feedbacks — каскадом) и точки «Контроля» по ней (operator_checkpoints,
    каскадом от обратной связи) — копией, чтобы вернуть при восстановлении.

Через 15 дней (purge_after) задание по расписанию стирает копии строк (rows, feedbacks,
checkpoints → NULL, purged_at): оценка удалена насовсем. Остаётся только метка «ключ и разговор
удалены руководителем» (keys, imported_call_ids, c2d_snapshot_ids, ai_subjects): без неё
синхронизация оценок ИИ в качестве (call_qa.ai_journal, каждые 15 минут) вернула бы удалённую
оценку ИИ в журнал. Восстановление метку снимает.

Пул звонков (imported_calls.status) не трогаем: удалённая оценка не возвращает звонок в
очередь «не оценён» — его оценили по ошибке, а не недооценили.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from psycopg2.extras import Json

TRASH_DAYS = 15
_GROUP_ROUNDS = 12


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS call_evaluation_trash (
    id                SERIAL PRIMARY KEY,
    operator_id       INTEGER,
    month             VARCHAR(7),
    phone_number      VARCHAR(255),
    appeal_date       TIMESTAMP,
    keys              JSONB   NOT NULL DEFAULT '[]'::jsonb,
    imported_call_ids INTEGER[] NOT NULL DEFAULT '{}',
    c2d_snapshot_ids  INTEGER[] NOT NULL DEFAULT '{}',
    ai_subjects       TEXT[]  NOT NULL DEFAULT '{}',
    call_ids          INTEGER[] NOT NULL DEFAULT '{}',
    rows              JSONB,
    feedbacks         JSONB,
    checkpoints       JSONB,
    deleted_by        INTEGER REFERENCES users(id) ON DELETE SET NULL,
    deleted_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    purge_after       TIMESTAMPTZ NOT NULL,
    purged_at         TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_call_evaluation_trash_live
    ON call_evaluation_trash (purge_after) WHERE purged_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_call_evaluation_trash_operator
    ON call_evaluation_trash (operator_id);
"""


def init_schema(cursor):
    cursor.execute(SCHEMA_SQL)


def _appeal_key(value) -> str | None:
    """Дата обращения ключом метки: 'ГГГГ-ММ-ДДTЧЧ:ММ:СС' — так её строит и синхронизация ИИ."""
    if value is None or value == '':
        return None
    if isinstance(value, (datetime, date)):
        value = value.isoformat()
    text = str(value).strip().replace(' ', 'T')
    return text[:19] or None


def _key(operator_id, month, phone_number, appeal_date) -> tuple:
    return (int(operator_id), str(month or ''), str(phone_number or ''), _appeal_key(appeal_date))


def _table_exists(cur, name: str) -> bool:
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (name,))
    return bool(cur.fetchone()[0])


def _group_ids(cur, call_id: int) -> list[int]:
    """Строки, которые уходят вместе с оценкой call_id (см. шапку модуля)."""
    cur.execute("""SELECT operator_id, month, phone_number, appeal_date FROM calls WHERE id = %s""",
                (call_id,))
    row = cur.fetchone()
    if not row:
        return []
    ids = {int(call_id)}
    keys = {(row[0], row[1], row[2], row[3])}
    for _ in range(_GROUP_ROUNDS):
        before = len(ids)
        for operator_id, month, phone, appeal in list(keys):
            cur.execute("""SELECT id FROM calls
                            WHERE operator_id = %s AND month = %s AND phone_number = %s
                              AND appeal_date IS NOT DISTINCT FROM %s""",
                        (operator_id, month, phone, appeal))
            ids.update(int(r[0]) for r in cur.fetchall())
        cur.execute("""
            SELECT id FROM calls
             WHERE previous_version_id = ANY(%(ids)s)
                OR id IN (SELECT previous_version_id FROM calls
                           WHERE id = ANY(%(ids)s) AND previous_version_id IS NOT NULL)
                OR (ai_subject_kind IS NOT NULL AND (
                        imported_call_id IN (SELECT imported_call_id FROM calls
                                              WHERE id = ANY(%(ids)s) AND imported_call_id IS NOT NULL)
                     OR c2d_snapshot_id IN (SELECT c2d_snapshot_id FROM calls
                                             WHERE id = ANY(%(ids)s) AND c2d_snapshot_id IS NOT NULL)))
        """, {'ids': sorted(ids)})
        ids.update(int(r[0]) for r in cur.fetchall())
        cur.execute("""SELECT DISTINCT operator_id, month, phone_number, appeal_date
                         FROM calls WHERE id = ANY(%s)""", (sorted(ids),))
        keys = {tuple(r) for r in cur.fetchall()}
        if len(ids) == before:
            break
    return sorted(ids)


def move_to_trash(cur, call_id: int, *, deleted_by: int | None, now: datetime | None = None) -> dict | None:
    """Перенести оценку call_id (со всеми версиями, см. шапку) в «Недавно удалённые».

    None — оценки нет. Иначе {'trash_id', 'call_ids', 'operator_id', 'purge_after'}."""
    ids = _group_ids(cur, int(call_id))
    if not ids:
        return None
    # Блокировка строк до чтения копии: параллельная переоценка/ОС той же оценки дождётся
    # переноса и упрётся в «оценка не найдена», а не допишет в уже удалённое.
    cur.execute("SELECT id FROM calls WHERE id = ANY(%s) ORDER BY id FOR UPDATE", (ids,))
    ids = sorted(int(r[0]) for r in cur.fetchall())
    if not ids:
        return None
    cur.execute("SELECT to_jsonb(c) FROM calls c WHERE id = ANY(%s) ORDER BY id", (ids,))
    rows = [r[0] for r in cur.fetchall()]
    cur.execute("SELECT to_jsonb(f) FROM call_feedbacks f WHERE call_id = ANY(%s) ORDER BY id", (ids,))
    feedbacks = [r[0] for r in cur.fetchall()]
    checkpoints = []
    if _table_exists(cur, 'operator_checkpoints'):
        feedback_ids = [int(f['id']) for f in feedbacks if f.get('id') is not None]
        cur.execute("""SELECT to_jsonb(k) FROM operator_checkpoints k
                        WHERE feedback_id = ANY(%s) OR call_id = ANY(%s) ORDER BY id""",
                    (feedback_ids, ids))
        checkpoints = [r[0] for r in cur.fetchall()]

    the_row = next((r for r in rows if int(r['id']) == int(call_id)), rows[-1])
    keys = sorted({_key(r['operator_id'], r.get('month'), r.get('phone_number'), r.get('appeal_date'))
                   for r in rows}, key=str)
    imported = sorted({int(r['imported_call_id']) for r in rows if r.get('imported_call_id') is not None})
    snapshots = sorted({int(r['c2d_snapshot_id']) for r in rows if r.get('c2d_snapshot_id') is not None})
    subjects = sorted({'%s:%s' % (r['ai_subject_kind'], r['ai_subject_id'])
                       for r in rows if r.get('ai_subject_kind') and r.get('ai_subject_id') is not None})
    stamp = now or datetime.utcnow()
    purge_after = stamp + timedelta(days=TRASH_DAYS)
    cur.execute("""
        INSERT INTO call_evaluation_trash (
            operator_id, month, phone_number, appeal_date, keys, imported_call_ids, c2d_snapshot_ids,
            ai_subjects, call_ids, rows, feedbacks, checkpoints, deleted_by, deleted_at, purge_after)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s::timestamp AT TIME ZONE 'UTC', %s::timestamp AT TIME ZONE 'UTC')
        RETURNING id
    """, (the_row['operator_id'], the_row.get('month'), the_row.get('phone_number'),
          the_row.get('appeal_date'), Json([list(k) for k in keys]), imported, snapshots, subjects,
          ids, Json(rows), Json(feedbacks), Json(checkpoints), deleted_by, stamp, purge_after))
    trash_id = int(cur.fetchone()[0])
    # Одним оператором: версии ссылаются друг на друга, проверка внешнего ключа — в конце оператора.
    # call_feedbacks и их точки «Контроля» уходят каскадом (копии — выше).
    cur.execute("DELETE FROM calls WHERE id = ANY(%s)", (ids,))
    return {'trash_id': trash_id, 'call_ids': ids, 'operator_id': int(the_row['operator_id']),
            'purge_after': purge_after}


def _summary(row: dict, rows: list) -> dict:
    """Карточка удалённой оценки для списка: последняя версия ключа удалённой строки."""
    latest = None
    for item in rows or []:
        same_key = (item.get('phone_number') == row.get('phone_number')
                    and item.get('month') == row.get('month')
                    and _appeal_key(item.get('appeal_date')) == _appeal_key(row.get('appeal_date')))
        if not same_key:
            continue
        if latest is None or str(item.get('created_at') or '') > str(latest.get('created_at') or ''):
            latest = item
    latest = latest or (rows[-1] if rows else {})
    return {
        'score': latest.get('score'),
        'evaluator_id': latest.get('evaluator_id'),
        'is_ai': bool(latest.get('ai_subject_kind')),
        'is_chat': latest.get('c2d_snapshot_id') is not None,
        'is_correction': bool(latest.get('is_correction')),
        'versions': len(rows or []),
        'comment': latest.get('comment'),
    }


def list_trash(cur, *, now: datetime | None = None) -> list[dict]:
    """Не стёртые удалённые оценки (свежие сверху) — с именами для экрана."""
    stamp = now or datetime.utcnow()
    cur.execute("""
        SELECT t.id, t.operator_id, op.name, t.month, t.phone_number,
               TO_CHAR(t.appeal_date, 'YYYY-MM-DD"T"HH24:MI:SS'), t.rows, t.deleted_by, du.name,
               t.deleted_at, t.purge_after
          FROM call_evaluation_trash t
          LEFT JOIN users op ON op.id = t.operator_id
          LEFT JOIN users du ON du.id = t.deleted_by
         WHERE t.purged_at IS NULL AND t.purge_after > %s::timestamp AT TIME ZONE 'UTC'
         ORDER BY t.deleted_at DESC, t.id DESC
    """, (stamp,))
    out = []
    evaluator_ids = set()
    for (trash_id, operator_id, operator_name, month, phone, appeal, rows, deleted_by, deleted_by_name,
         deleted_at, purge_after) in cur.fetchall():
        base = {'phone_number': phone, 'month': month, 'appeal_date': appeal}
        summary = _summary(base, rows or [])
        if summary.get('evaluator_id') is not None:
            evaluator_ids.add(int(summary['evaluator_id']))
        out.append({
            'id': int(trash_id), 'operator_id': operator_id, 'operator_name': operator_name,
            'month': month, 'phone_number': phone, 'appeal_date': appeal,
            'deleted_by': deleted_by, 'deleted_by_name': deleted_by_name,
            'deleted_at': deleted_at.isoformat() if deleted_at else None,
            'purge_after': purge_after.isoformat() if purge_after else None,
            **summary,
        })
    if evaluator_ids:
        cur.execute("SELECT id, name FROM users WHERE id = ANY(%s)", (sorted(evaluator_ids),))
        names = {int(r[0]): r[1] for r in cur.fetchall()}
        for item in out:
            item['evaluator_name'] = names.get(item.get('evaluator_id')) if item.get('evaluator_id') else None
    return out


class TrashError(ValueError):
    """Отказ с текстом для человека; http_status — код ответа ручки."""

    def __init__(self, message, http_status=409):
        super().__init__(message)
        self.http_status = http_status


def _insert_rows(cur, table: str, rows: list):
    for item in rows:
        cur.execute(f"INSERT INTO {table} SELECT * FROM jsonb_populate_record(NULL::{table}, %s)",
                    (Json(item),))


def restore(cur, trash_id: int, *, now: datetime | None = None) -> dict:
    """Вернуть удалённую оценку в журнал как была (те же id, ОС, «Контроль»)."""
    stamp = now or datetime.utcnow()
    cur.execute("""SELECT id, operator_id, keys, rows, feedbacks, checkpoints, purge_after, purged_at,
                          purge_after <= %s::timestamp AT TIME ZONE 'UTC'
                     FROM call_evaluation_trash WHERE id = %s FOR UPDATE""", (stamp, trash_id))
    row = cur.fetchone()
    if not row:
        raise TrashError("Удалённая оценка не найдена — обновите список", 404)
    _id, operator_id, keys, rows, feedbacks, checkpoints, _purge_after, purged_at, expired = row
    if purged_at is not None or expired or rows is None:
        raise TrashError("Срок хранения вышел — оценка удалена насовсем", 410)
    ids = [int(r['id']) for r in rows]
    cur.execute("SELECT id FROM calls WHERE id = ANY(%s) LIMIT 1", (ids,))
    if cur.fetchone():
        raise TrashError("Оценка уже в журнале")
    for operator, month, phone, appeal in keys or []:
        cur.execute("""SELECT 1 FROM calls
                        WHERE operator_id = %s AND month = %s AND phone_number = %s
                          AND (appeal_date IS NOT DISTINCT FROM %s::timestamp)
                        LIMIT 1""", (operator, month, phone, appeal))
        if cur.fetchone():
            raise TrashError("Этот звонок за это время оценили заново — вернуть старую оценку нельзя, "
                             "иначе у звонка будет две оценки")
    subjects = [(r['ai_subject_kind'], r['ai_subject_id']) for r in rows
                if r.get('ai_subject_kind') and r.get('ai_subject_id') is not None]
    for kind, subject_id in subjects:
        cur.execute("""SELECT 1 FROM calls WHERE ai_subject_kind = %s AND ai_subject_id = %s LIMIT 1""",
                    (kind, subject_id))
        if cur.fetchone():
            raise TrashError("Оценка ИИ этого разговора уже снова в журнале — вернуть нельзя")
    restoring = set(ids)
    ordered = sorted(rows, key=lambda r: int(r['id']))
    referenced = sorted({int(r['previous_version_id']) for r in ordered
                         if r.get('previous_version_id') is not None
                         and int(r['previous_version_id']) not in restoring})
    present = set()
    if referenced:
        cur.execute("SELECT id FROM calls WHERE id = ANY(%s)", (referenced,))
        present = {int(r[0]) for r in cur.fetchall()}
    for item in ordered:
        prev = item.get('previous_version_id')
        if prev is not None and int(prev) not in restoring and int(prev) not in present:
            item = dict(item, previous_version_id=None)  # прошлой версии больше нет в базе
        _insert_rows(cur, 'calls', [item])
    if feedbacks:
        _insert_rows(cur, 'call_feedbacks', feedbacks)
    if checkpoints and _table_exists(cur, 'operator_checkpoints'):
        for item in checkpoints:
            cur.execute("""INSERT INTO operator_checkpoints
                           SELECT * FROM jsonb_populate_record(NULL::operator_checkpoints, %s)
                           ON CONFLICT (id) DO NOTHING""", (Json(item),))
    cur.execute("DELETE FROM call_evaluation_trash WHERE id = %s", (trash_id,))
    return {'trash_id': int(trash_id), 'call_ids': ids, 'operator_id': operator_id}


def purge_expired(cur, *, now: datetime | None = None) -> int:
    """Стереть копии оценок, у которых вышли 15 дней: оценка удалена насовсем. Остаётся только
    метка ключа (см. шапку). Файл записи звонка в облаке не трогаем — он принадлежит звонку
    (пулу imported_calls и разделу «ИИ-оценка»), а не оценке. → сколько стёрто."""
    stamp = now or datetime.utcnow()
    cur.execute("""UPDATE call_evaluation_trash
                      SET rows = NULL, feedbacks = NULL, checkpoints = NULL,
                          purged_at = %s::timestamp AT TIME ZONE 'UTC'
                    WHERE purged_at IS NULL AND purge_after <= %s::timestamp AT TIME ZONE 'UTC'""",
                (stamp, stamp))
    return cur.rowcount


def removed_marks(cur) -> dict | None:
    """Метки «удалено руководителем» для синхронизации оценок ИИ (call_qa.ai_journal):
    ключи журнала, звонки, снапшоты переписки и субъекты ИИ. None — таблицы ещё нет."""
    if not _table_exists(cur, 'call_evaluation_trash'):
        return None
    cur.execute("""SELECT keys, imported_call_ids, c2d_snapshot_ids, ai_subjects
                     FROM call_evaluation_trash""")
    marks = {'keys': set(), 'imported': set(), 'snapshots': set(), 'subjects': set()}
    for keys, imported, snapshots, subjects in cur.fetchall():
        for operator, month, phone, appeal in keys or []:
            marks['keys'].add(_key(operator, month, phone, appeal))
        marks['imported'].update(int(i) for i in imported or [])
        marks['snapshots'].update(int(i) for i in snapshots or [])
        marks['subjects'].update(str(s) for s in subjects or [])
    return marks


def is_removed(marks: dict | None, row: dict, subject: tuple | None = None) -> bool:
    """Строка плана синхронизации ИИ попадает под метку «удалено руководителем»."""
    if not marks:
        return False
    if subject is not None and '%s:%s' % (subject[0], subject[1]) in marks['subjects']:
        return True
    if row.get('imported_call_id') is not None and int(row['imported_call_id']) in marks['imported']:
        return True
    if row.get('c2d_snapshot_id') is not None and int(row['c2d_snapshot_id']) in marks['snapshots']:
        return True
    try:
        key = _key(row['operator_id'], row.get('month'), row.get('phone_number'), row.get('appeal_date'))
    except (KeyError, TypeError, ValueError):
        return False
    return key in marks['keys']
