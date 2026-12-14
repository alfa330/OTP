# -*- coding: utf-8 -*-
"""Чтение и запись таблиц qa_nt_*. Курсор — psycopg2 (db._get_cursor), все запросы — с параметрами."""

from __future__ import annotations

import json

from . import rules

_LEAD_INSERT_FIELDS = (
    'lead_id', 'report_day', 'created_at', 'closed_at', 'reason', 'status_category', 'closed_by',
    'park_id', 'park_name', 'pipeline_name', 'source', 'channel', 'tags', 'utm_source', 'utm_medium',
    'utm_campaign', 'utm_content', 'form_name', 'direction', 'city', 'assigned_id', 'assigned_name',
    'phone_masked', 'phone', 'phone_source', 'stages', 'driver_registered', 'driver_first_ride',
    'is_active', 'current_stage', 'current_reason',
)
# При повторной выгрузке того же закрытия поля заявки обновляются, а разбор — нет: момент закрытия
# тот же, значит и разговоры те же. Другое закрытие (заявку вернули и закрыли снова в те же сутки)
# сбрасывает разбор — это новый факт, его надо проверить заново.
_LEAD_REFRESH_FIELDS = tuple(f for f in _LEAD_INSERT_FIELDS
                             if f not in ('lead_id', 'report_day', 'phone', 'phone_source'))

STATE_NEW = 'new'
STATE_WAITING = 'waiting'
STATE_DONE = 'done'
STATE_ERROR = 'error'
STATE_MERGED = 'merged'


def _json(value):
    return json.dumps(value, ensure_ascii=False, default=str) if value is not None else None


def load_settings(cursor):
    cursor.execute("SELECT doc, updated_by, updated_at FROM qa_nt_settings WHERE id = 1")
    row = cursor.fetchone()
    doc = row[0] if row else None
    if isinstance(doc, str):
        doc = json.loads(doc)
    settings = rules.normalize_settings(doc)
    meta = {'updated_by': row[1], 'updated_at': row[2]} if row else {'updated_by': None, 'updated_at': None}
    return settings, meta


def save_settings(cursor, settings, user_id):
    clean = rules.normalize_settings(settings)
    cursor.execute("""
        INSERT INTO qa_nt_settings (id, doc, updated_by, updated_at) VALUES (1, %s::jsonb, %s, now())
        ON CONFLICT (id) DO UPDATE SET doc = EXCLUDED.doc, updated_by = EXCLUDED.updated_by,
                                       updated_at = now()
    """, (_json(clean), user_id))
    return clean


# Другое закрытие той же заявки — новый факт: прежний разбор, разметка, реакция и отбивка
# относились к прошлому закрытию и сбрасываются вместе с ним.
_RESET_ANALYSIS_SQL = """
    state = 'new', attempts = 0, error = NULL, waiting_since = NULL, duplicate_of = NULL,
    timeline = NULL, facts = NULL, checklist = NULL, verdict = NULL, actual_reason = NULL,
    client_is_target = NULL, summary = NULL, action = NULL, ai_meta = NULL, analyzed_at = NULL,
    human_verdict = NULL, human_comment = NULL, human_by = NULL, human_at = NULL,
    reaction = NULL, reaction_comment = NULL, reaction_by = NULL, reaction_name = NULL,
    reaction_via = NULL, reaction_at = NULL, urgent_chat_id = NULL, urgent_message_id = NULL,
    urgent_sent_at = NULL, note_state = NULL, note_at = NULL,
"""


def upsert_leads(cursor, rows):
    """Строки выгрузки → qa_nt_leads. Возвращает (новых, закрытых заново — разбор с нуля)."""
    created = reopened = 0
    insert_sql = "INSERT INTO qa_nt_leads (%s, synced_at) VALUES (%s, now())" % (
        ', '.join(_LEAD_INSERT_FIELDS), ', '.join(['%s'] * len(_LEAD_INSERT_FIELDS)))
    update_sql = ("UPDATE qa_nt_leads SET %s, report_day = %%s, synced_at = now(), updated_at = now() "
                  "WHERE lead_id = %%s") % ', '.join('%s = %%s' % f for f in _LEAD_REFRESH_FIELDS)
    reset_sql = ("UPDATE qa_nt_leads SET %s %s, report_day = %%s, synced_at = now(), updated_at = now() "
                 "WHERE lead_id = %%s") % (_RESET_ANALYSIS_SQL,
                                           ', '.join('%s = %%s' % f for f in _LEAD_REFRESH_FIELDS))
    for row in rows:
        cursor.execute("SELECT closed_at FROM qa_nt_leads WHERE lead_id = %s FOR UPDATE", (row['lead_id'],))
        existing = cursor.fetchone()
        if existing is None:
            cursor.execute(insert_sql, [_json(row[f]) if f == 'stages' else row.get(f)
                                        for f in _LEAD_INSERT_FIELDS])
            created += 1
            continue
        values = [_json(row[f]) if f == 'stages' else row.get(f) for f in _LEAD_REFRESH_FIELDS]
        values += [row['report_day'], row['lead_id']]
        if existing[0] != row['closed_at']:
            cursor.execute(reset_sql, values)
            reopened += 1
        else:
            cursor.execute(update_sql, values)
    return created, reopened


def refresh_states(cursor, states):
    """Свежее состояние уже разобранных заявок: {lead_id: rules state_fields}. → обновлено строк.

    Заявку, которую вернули в работу (стала активной после разбора 🔴), отмечаем реакцией
    «вернули» сами: это тот же факт, что и кнопка в отбивке, только из Syntony."""
    if not states:
        return 0
    cursor.execute("SELECT lead_id FROM qa_nt_leads WHERE lead_id = ANY(%s)", (list(states),))
    known = [row[0] for row in cursor.fetchall()]
    for lead_id in known:
        state = states[lead_id]
        cursor.execute("""
            UPDATE qa_nt_leads
               SET is_active = %(is_active)s, current_stage = %(current_stage)s,
                   current_reason = %(current_reason)s,
                   driver_registered = COALESCE(%(driver_registered)s, driver_registered),
                   driver_first_ride = COALESCE(%(driver_first_ride)s, driver_first_ride),
                   synced_at = now(),
                   reaction = CASE WHEN reaction IS NULL AND %(is_active)s IS TRUE
                                        AND verdict IN %(urgent)s THEN 'returned' ELSE reaction END,
                   reaction_via = CASE WHEN reaction IS NULL AND %(is_active)s IS TRUE
                                        AND verdict IN %(urgent)s THEN 'syntony' ELSE reaction_via END,
                   reaction_at = CASE WHEN reaction IS NULL AND %(is_active)s IS TRUE
                                        AND verdict IN %(urgent)s THEN now() ELSE reaction_at END
             WHERE lead_id = %(lead_id)s
        """, dict(state, lead_id=lead_id, urgent=tuple(rules.URGENT_VERDICTS)))
    return len(known)


def leads_for_day(cursor, day):
    cursor.execute("""
        SELECT lead_id, phone, closed_at, created_at FROM qa_nt_leads WHERE report_day = %s
    """, (day,))
    return [{'lead_id': r[0], 'phone': r[1], 'closed_at': r[2], 'created_at': r[3]} for r in cursor.fetchall()]


LEAD_COLUMNS = (
    'lead_id', 'report_day', 'created_at', 'closed_at', 'reason', 'status_category', 'closed_by',
    'park_id', 'park_name', 'pipeline_name', 'source', 'channel', 'tags', 'utm_source', 'utm_medium',
    'utm_campaign', 'utm_content', 'form_name', 'direction', 'city', 'assigned_id', 'assigned_name',
    'operator_id', 'phone_masked', 'phone', 'phone_source', 'stages', 'driver_registered',
    'driver_first_ride', 'is_active', 'current_stage', 'current_reason', 'synced_at', 'duplicate_of',
    'state', 'attempts', 'error', 'waiting_since', 'timeline', 'facts', 'checklist', 'verdict',
    'actual_reason', 'client_is_target', 'summary', 'action', 'ai_meta', 'analyzed_at',
    'human_verdict', 'human_comment', 'human_by', 'human_at', 'reaction', 'reaction_comment',
    'reaction_by', 'reaction_name', 'reaction_via', 'reaction_at', 'urgent_chat_id',
    'urgent_message_id', 'urgent_sent_at', 'note_state', 'note_at', 'updated_at',
)


def _row(row):
    item = dict(zip(LEAD_COLUMNS, row))
    for key in ('stages', 'timeline', 'facts', 'checklist', 'ai_meta'):
        if isinstance(item.get(key), str):
            item[key] = json.loads(item[key])
    return item


def get_lead(cursor, lead_id, for_update=False):
    cursor.execute("SELECT %s FROM qa_nt_leads WHERE lead_id = %%s%s" % (
        ', '.join(LEAD_COLUMNS), ' FOR UPDATE' if for_update else ''), (lead_id,))
    row = cursor.fetchone()
    return _row(row) if row else None


def leads_to_process(cursor, day, limit=500):
    """Незаконченные заявки дня по порядку закрытия. «Не разобрана» (error) сюда не входит —
    её возвращает в разбор только «Переразобрать» в карточке."""
    cursor.execute("SELECT %s FROM qa_nt_leads WHERE report_day = %%s AND state IN ('new', 'waiting') "
                   "ORDER BY closed_at LIMIT %%s" % ', '.join(LEAD_COLUMNS), (day, int(limit)))
    return [_row(row) for row in cursor.fetchall()]


def set_phone(cursor, lead_id, phone, source):
    cursor.execute("""
        UPDATE qa_nt_leads SET phone = %s, phone_source = %s, updated_at = now() WHERE lead_id = %s
    """, (phone, source, lead_id))


def set_operator(cursor, lead_id, operator_id):
    cursor.execute("UPDATE qa_nt_leads SET operator_id = %s WHERE lead_id = %s", (operator_id, lead_id))


def mark_merged(cursor, merged):
    """Дубли номера: строка сведена к заявке с последним закрытием."""
    for lead_id, keeper in merged.items():
        cursor.execute("""
            UPDATE qa_nt_leads SET duplicate_of = %s, state = 'merged', updated_at = now()
             WHERE lead_id = %s AND (duplicate_of IS DISTINCT FROM %s OR state <> 'merged')
        """, (keeper, lead_id, keeper))


def set_waiting(cursor, lead_id, timeline, facts):
    cursor.execute("""
        UPDATE qa_nt_leads
           SET state = 'waiting', waiting_since = COALESCE(waiting_since, now()),
               timeline = %s::jsonb, facts = %s::jsonb, updated_at = now()
         WHERE lead_id = %s
    """, (_json(timeline), _json(facts), lead_id))


def save_result(cursor, lead_id, *, timeline, facts, checklist, verdict, ai, ai_meta):
    cursor.execute("""
        UPDATE qa_nt_leads
           SET state = 'done', error = NULL, timeline = %s::jsonb, facts = %s::jsonb,
               checklist = %s::jsonb, verdict = %s, actual_reason = %s, client_is_target = %s,
               summary = %s, action = %s, ai_meta = %s::jsonb, analyzed_at = now(), updated_at = now()
         WHERE lead_id = %s
    """, (_json(timeline), _json(facts), _json(checklist), verdict,
          (ai or {}).get('actual_reason') if ai else None,
          (ai or {}).get('client_is_target') if ai else None,
          (ai or {}).get('summary') if ai else None, (ai or {}).get('action') if ai else None,
          _json(ai_meta), lead_id))


def save_error(cursor, lead_id, error, give_up):
    cursor.execute("""
        UPDATE qa_nt_leads
           SET attempts = attempts + 1, error = %s,
               state = CASE WHEN %s THEN 'error' ELSE state END, updated_at = now()
         WHERE lead_id = %s
    """, (str(error)[:500], bool(give_up), lead_id))


# ── Звонки ───────────────────────────────────────────────────────────────────

def upsert_calls(cursor, calls):
    for call in calls:
        cursor.execute("""
            INSERT INTO qa_nt_calls (linkedid, phone, started_at, call_type, result, direction, ext,
                                     operator_name, talk_seconds, recording_url)
            VALUES (%(linkedid)s, %(phone)s, %(started_at)s, %(call_type)s, %(result)s, %(direction)s,
                    %(ext)s, %(operator_name)s, %(talk_seconds)s, %(recording_url)s)
            ON CONFLICT (linkedid, phone) DO UPDATE SET
                result = EXCLUDED.result, talk_seconds = EXCLUDED.talk_seconds,
                operator_name = COALESCE(EXCLUDED.operator_name, qa_nt_calls.operator_name),
                recording_url = COALESCE(EXCLUDED.recording_url, qa_nt_calls.recording_url),
                updated_at = now()
        """, call)


CALL_COLUMNS = ('linkedid', 'phone', 'started_at', 'call_type', 'result', 'direction', 'ext',
                'operator_name', 'talk_seconds', 'recording_url', 'audio_job_id', 'audio_path',
                'state', 'transcript', 'asr_meta', 'error', 'transcribed_at')


def calls_by_keys(cursor, keys):
    """{linkedid: строка} для пар (linkedid, phone)."""
    keys = [(str(a), str(b)) for a, b in keys]
    if not keys:
        return {}
    cursor.execute("SELECT %s FROM qa_nt_calls WHERE (linkedid, phone) IN (SELECT * FROM unnest(%%s::text[], %%s::text[]))"
                   % ', '.join(CALL_COLUMNS), ([k[0] for k in keys], [k[1] for k in keys]))
    out = {}
    for row in cursor.fetchall():
        item = dict(zip(CALL_COLUMNS, row))
        for key in ('transcript', 'asr_meta'):
            if isinstance(item.get(key), str):
                item[key] = json.loads(item[key])
        out[item['linkedid']] = item
    return out


def set_call_state(cursor, linkedid, phone, state, *, audio_job_id=None, audio_path=None, error=None):
    cursor.execute("""
        UPDATE qa_nt_calls
           SET state = %s, audio_job_id = COALESCE(%s, audio_job_id),
               audio_path = COALESCE(%s, audio_path), error = %s, updated_at = now()
         WHERE linkedid = %s AND phone = %s
    """, (state, audio_job_id, audio_path, error, linkedid, phone))


def save_transcript(cursor, linkedid, phone, transcript, meta):
    cursor.execute("""
        UPDATE qa_nt_calls
           SET state = 'done', transcript = %s::jsonb, asr_meta = %s::jsonb, error = NULL,
               transcribed_at = now(), updated_at = now()
         WHERE linkedid = %s AND phone = %s
    """, (_json(transcript), _json(meta), linkedid, phone))


def relabel_call(cursor, linkedid, transcript):
    cursor.execute("UPDATE qa_nt_calls SET transcript = %s::jsonb, updated_at = now() WHERE linkedid = %s",
                   (_json(transcript), linkedid))


# ── Голосовые ────────────────────────────────────────────────────────────────

def voices(cursor, message_ids):
    ids = [str(i) for i in message_ids if i]
    if not ids:
        return {}
    cursor.execute("SELECT message_id, text, state FROM qa_nt_voice WHERE message_id = ANY(%s)", (ids,))
    return {row[0]: {'text': row[1], 'state': row[2]} for row in cursor.fetchall()}


def save_voice(cursor, message_id, text, duration_ms=None, error=None):
    cursor.execute("""
        INSERT INTO qa_nt_voice (message_id, text, duration_ms, state, error)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (message_id) DO UPDATE SET text = EXCLUDED.text, duration_ms = EXCLUDED.duration_ms,
            state = EXCLUDED.state, error = EXCLUDED.error, transcribed_at = now()
    """, (str(message_id), text, duration_ms, 'error' if error else 'done', (str(error)[:300] if error else None)))


def replace_day_totals(cursor, day, totals):
    """Знаменатели долей дня: {(измерение, значение): число} — целиком на место прежних."""
    cursor.execute("DELETE FROM qa_nt_day_totals WHERE day = %s", (day,))
    for (dimension, value), total in totals.items():
        cursor.execute("INSERT INTO qa_nt_day_totals (day, dimension, value, total) VALUES (%s, %s, %s, %s)",
                       (day, dimension, value, int(total)))


def purge_old(cursor, days):
    """Срок хранения (НФТ): расшифровки звонков и голосовых и лента общения старше `days` дней
    стираются; вердикт, чек-лист, факты и реакция остаются. → сколько строк тронуто."""
    cursor.execute("""
        UPDATE qa_nt_calls SET transcript = NULL, asr_meta = NULL, state = 'purged', updated_at = now()
         WHERE transcribed_at < now() - make_interval(days => %s) AND transcript IS NOT NULL
    """, (int(days),))
    calls = cursor.rowcount
    cursor.execute("DELETE FROM qa_nt_voice WHERE transcribed_at < now() - make_interval(days => %s)", (int(days),))
    voices = cursor.rowcount
    cursor.execute("""
        UPDATE qa_nt_leads SET timeline = NULL, updated_at = now()
         WHERE report_day < (now() AT TIME ZONE 'Asia/Almaty')::date - %s AND timeline IS NOT NULL
    """, (int(days),))
    return {'calls': calls, 'voices': voices, 'leads': cursor.rowcount}


# ── Журнал прохода ───────────────────────────────────────────────────────────

def run_start(cursor, day, step, triggered_by):
    cursor.execute("""
        INSERT INTO qa_nt_runs (day, step, triggered_by) VALUES (%s, %s, %s) RETURNING id
    """, (day, step, str(triggered_by or '')[:60]))
    return int(cursor.fetchone()[0])


def run_finish(cursor, run_id, status, counts=None, errors=None):
    cursor.execute("""
        UPDATE qa_nt_runs SET finished_at = now(), status = %s, counts = %s::jsonb, errors = %s::jsonb
         WHERE id = %s
    """, (status, _json(counts or {}), _json((errors or [])[:50]), run_id))


def last_fetch_ok(cursor):
    """Начало последней удачной выгрузки — с какого момента читать «изменённое»."""
    cursor.execute("""
        SELECT max(started_at) FROM qa_nt_runs WHERE step = 'collect' AND status IN ('ok', 'partial')
    """)
    row = cursor.fetchone()
    return row[0] if row else None


def recent_runs(cursor, limit=30):
    cursor.execute("""
        SELECT id, day, step, triggered_by, started_at, finished_at, status, counts, errors
          FROM qa_nt_runs ORDER BY started_at DESC LIMIT %s
    """, (int(limit),))
    out = []
    for row in cursor.fetchall():
        counts, errors = row[7], row[8]
        out.append({'id': row[0], 'day': row[1].isoformat() if row[1] else None, 'step': row[2],
                    'triggered_by': row[3], 'started_at': row[4], 'finished_at': row[5],
                    'status': row[6], 'counts': counts if not isinstance(counts, str) else json.loads(counts),
                    'errors': errors if not isinstance(errors, str) else json.loads(errors)})
    return out


# ── Сводки ───────────────────────────────────────────────────────────────────

def summary_row(cursor, day):
    cursor.execute("SELECT day, sent_at, chat_id, message_id, text, pending, error FROM qa_nt_summaries "
                   "WHERE day = %s", (day,))
    row = cursor.fetchone()
    if not row:
        return None
    return dict(zip(('day', 'sent_at', 'chat_id', 'message_id', 'text', 'pending', 'error'), row))


def save_summary(cursor, day, *, sent, chat_id=None, message_id=None, text=None, pending=None, error=None):
    cursor.execute("""
        INSERT INTO qa_nt_summaries (day, sent_at, chat_id, message_id, text, pending, error, updated_at)
        VALUES (%s, CASE WHEN %s THEN now() END, %s, %s, %s, %s, %s, now())
        ON CONFLICT (day) DO UPDATE SET
            sent_at = CASE WHEN %s THEN now() ELSE qa_nt_summaries.sent_at END,
            chat_id = COALESCE(EXCLUDED.chat_id, qa_nt_summaries.chat_id),
            message_id = COALESCE(EXCLUDED.message_id, qa_nt_summaries.message_id),
            text = COALESCE(EXCLUDED.text, qa_nt_summaries.text),
            pending = EXCLUDED.pending, error = EXCLUDED.error, updated_at = now()
    """, (day, bool(sent), chat_id, message_id, text, pending, error, bool(sent)))
