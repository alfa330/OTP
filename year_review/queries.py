"""«Итоги года»: выборки. Только чтение готовых таблиц «Учёта часов» — своих таблиц у раздела нет.

work_hours  — месячные суммы оператора (их показывает «Учёт часов», в часах);
daily_hours — дни: звонки и часы на линии, для серии смен и самого загруженного дня.
"""


def load_person(cursor, user_id):
    """{'id', 'name', 'role', 'status', 'hire_date', 'department'} или None."""
    cursor.execute(
        """
        SELECT u.id, u.name, u.role, u.status, u.hire_date, d.name
        FROM users u
        LEFT JOIN departments d ON d.id = u.department_id
        WHERE u.id = %s
        """,
        (int(user_id),),
    )
    row = cursor.fetchone()
    if not row:
        return None
    return {
        'id': int(row[0]), 'name': row[1] or '', 'role': str(row[2] or '').strip().lower(),
        'status': row[3], 'hire_date': row[4], 'department': row[5] or '',
    }


def load_months(cursor, operator_id, year):
    """[(«ГГГГ-ММ», часы разговора, звонки, часы на линии)] за год — как в «Учёте часов»."""
    cursor.execute(
        """
        SELECT month, COALESCE(total_talk_time, 0), COALESCE(total_calls, 0), COALESCE(regular_hours, 0)
        FROM work_hours
        WHERE operator_id = %s AND month >= %s AND month <= %s
        ORDER BY month
        """,
        (int(operator_id), '{:04d}-01'.format(year), '{:04d}-12'.format(year)),
    )
    return [(row[0], float(row[1]), int(row[2]), float(row[3])) for row in cursor.fetchall()]


def load_days(cursor, operator_id, start, end):
    """[(дата, звонки, часы на линии)] — только дни, когда человек работал."""
    cursor.execute(
        """
        SELECT day, COALESCE(calls, 0), COALESCE(work_time, 0)
        FROM daily_hours
        WHERE operator_id = %s AND day >= %s AND day <= %s
          AND (COALESCE(calls, 0) > 0 OR COALESCE(work_time, 0) > 0)
        ORDER BY day
        """,
        (int(operator_id), start, end),
    )
    return [(row[0], int(row[1]), float(row[2])) for row in cursor.fetchall()]


def load_population(cursor, year, start, end):
    """Показатели всех, у кого за год были звонки или разговор: {'talk', 'calls', 'hours', 'days'},
    каждый — {id: значение}. Два запроса на весь год вместо запроса на человека."""
    cursor.execute(
        """
        SELECT operator_id, SUM(COALESCE(total_talk_time, 0)), SUM(COALESCE(total_calls, 0)),
               SUM(COALESCE(regular_hours, 0))
        FROM work_hours
        WHERE month >= %s AND month <= %s
        GROUP BY operator_id
        HAVING SUM(COALESCE(total_talk_time, 0)) > 0 OR SUM(COALESCE(total_calls, 0)) > 0
        """,
        ('{:04d}-01'.format(year), '{:04d}-12'.format(year)),
    )
    talk, calls, hours = {}, {}, {}
    for operator_id, talk_hours, total_calls, line_hours in cursor.fetchall():
        operator_id = int(operator_id)
        talk[operator_id] = int(round(float(talk_hours or 0) * 60))
        calls[operator_id] = int(total_calls or 0)
        hours[operator_id] = float(line_hours or 0)
    days = {}
    if talk:
        cursor.execute(
            """
            SELECT operator_id, COUNT(*)
            FROM daily_hours
            WHERE day >= %s AND day <= %s
              AND operator_id = ANY(%s)
              AND (COALESCE(calls, 0) > 0 OR COALESCE(work_time, 0) > 0)
            GROUP BY operator_id
            """,
            (start, end, list(talk)),
        )
        days = {int(operator_id): int(count) for operator_id, count in cursor.fetchall()}
    return {'talk': talk, 'calls': calls, 'hours': hours, 'days': days}


# ── Чат-менеджер ────────────────────────────────────────────────────────────────────────────────

def load_chat_days(cursor, operator_id, start, end):
    """[(дата, чаты, score_sum, score_count, avg_score, время ответа, с)] — дни из chat_manager_daily_metrics.
    chats_count — общий счётчик (WhatsApp + Name/Requests, db/chat_ratings.py)."""
    cursor.execute(
        """
        SELECT day, COALESCE(chats_count, 0), score_sum, score_count, avg_score, avg_response_time_seconds
        FROM chat_manager_daily_metrics
        WHERE operator_id = %s AND day >= %s AND day <= %s
        ORDER BY day
        """,
        (int(operator_id), start, end),
    )
    return [(row[0], int(row[1]), row[2], row[3], row[4], row[5]) for row in cursor.fetchall()]


def load_chat_population(cursor, start, end):
    """Все чат-менеджеры года: {'chats', 'response', 'rating', 'rating_count', 'days'} — {id: значение}.
    Оценка — взвешенно, как в «Учёте часов»; время ответа — среднее дневных."""
    cursor.execute(
        """
        SELECT operator_id,
               SUM(COALESCE(chats_count, 0)),
               COALESCE(SUM(score_sum) FILTER (WHERE score_count > 0 AND score_sum IS NOT NULL), 0)
                 + COALESCE(SUM(avg_score) FILTER (WHERE NOT (COALESCE(score_count, 0) > 0 AND score_sum IS NOT NULL)
                                                   AND avg_score IS NOT NULL), 0),
               COALESCE(SUM(score_count) FILTER (WHERE score_count > 0 AND score_sum IS NOT NULL), 0)
                 + COUNT(avg_score) FILTER (WHERE NOT (COALESCE(score_count, 0) > 0 AND score_sum IS NOT NULL)),
               AVG(avg_response_time_seconds),
               COUNT(*) FILTER (WHERE COALESCE(chats_count, 0) > 0)
        FROM chat_manager_daily_metrics
        WHERE day >= %s AND day <= %s
        GROUP BY operator_id
        HAVING SUM(COALESCE(chats_count, 0)) > 0
        """,
        (start, end),
    )
    out = {'chats': {}, 'response': {}, 'rating': {}, 'rating_count': {}, 'days': {}}
    for operator_id, chats, score_total, score_count, response, days in cursor.fetchall():
        operator_id = int(operator_id)
        out['chats'][operator_id] = int(chats or 0)
        out['days'][operator_id] = int(days or 0)
        if response is not None:
            out['response'][operator_id] = float(response)
        if score_count:
            out['rating_count'][operator_id] = int(score_count)
            out['rating'][operator_id] = float(score_total) / int(score_count)
    return out


def normalize_name(name):
    """ФИО для сравнения имён из разных систем: строчные, «ё» как «е», пробелы схлопнуты."""
    return ' '.join(str(name or '').lower().replace('ё', 'е').split())


_NAME_SQL = "regexp_replace(translate(lower(btrim({column})), 'ё', 'е'), '[[:space:]]+', ' ', 'g')"


def load_chat_messages(cursor, person_id, person_name, start, end):
    """{дата: сообщений} в чатах человека: Syntony — syntony_chat_billing_operators (сотрудник портала по id, как
    в «Группировке»: только дни, когда он сам отвечал в диалоге), Chat2Desk — архив c2d_archive_chats (по имени
    оператора: ФИО из портала и имена Chat2Desk из снимков его оценённых чатов). Сообщения — обе стороны."""
    from datetime import timedelta
    by_day = {}
    if table_exists(cursor, 'syntony_chat_billing_operators'):
        cursor.execute(
            """
            SELECT day, SUM(incoming_messages + outgoing_messages)
            FROM syntony_chat_billing_operators
            WHERE operator_id = %s AND replied AND day >= %s AND day <= %s
            GROUP BY day
            """,
            (int(person_id), start, end),
        )
        for day, count in cursor.fetchall():
            by_day[day] = by_day.get(day, 0) + int(count or 0)
    if table_exists(cursor, 'c2d_archive_chats'):
        names = {normalize_name(person_name)}
        if table_exists(cursor, 'c2d_chat_snapshots'):
            cursor.execute(
                'SELECT DISTINCT c2d_operator_name FROM c2d_chat_snapshots WHERE operator_id = %s AND c2d_operator_name IS NOT NULL',
                (int(person_id),),
            )
            names |= {normalize_name(row[0]) for row in cursor.fetchall()}
        names.discard('')
        if names:
            cursor.execute(
                f"""
                SELECT started_at::date, SUM(messages_count)
                FROM c2d_archive_chats
                WHERE NOT service_only AND started_at >= %s AND started_at < %s
                  AND {_NAME_SQL.format(column='operator_name')} = ANY(%s)
                GROUP BY 1
                """,
                (start, end + timedelta(days=1), sorted(names)),
            )
            for day, count in cursor.fetchall():
                by_day[day] = by_day.get(day, 0) + int(count or 0)
    return by_day


def load_operator_model(cursor, operator_id, start, end):
    """Модель расчёта группы, в которой человек дольше всего был за период (chat_manager, operator, tez_op…);
    None — групп не было."""
    cursor.execute(
        """
        SELECT g.calculation_model_code,
               SUM(LEAST(COALESCE(gom.end_date, %(end)s), %(end)s) - GREATEST(gom.start_date, %(start)s) + 1) AS days
        FROM group_operator_memberships gom
        JOIN groups g ON g.id = gom.group_id
        WHERE gom.operator_id = %(op)s AND gom.start_date <= %(end)s AND COALESCE(gom.end_date, %(end)s) >= %(start)s
        GROUP BY g.calculation_model_code
        ORDER BY days DESC
        LIMIT 1
        """,
        {'op': int(operator_id), 'start': start, 'end': end},
    )
    row = cursor.fetchone()
    return row[0] if row else None


# ── Супервайзер ─────────────────────────────────────────────────────────────────────────────────
# Работа команды — дни, когда оператор был в группе, где этот человек в тот же день был СВ (истории членства
# group_operator_memberships и group_supervisor_memberships). Разговор Тез КЦ — из extra_metrics (Binotel),
# как в «Учёте часов» (db/work_hours.py, _aggregate_month_from_daily_tx).

_TEAM_JOIN = """
    JOIN group_operator_memberships gom
      ON gom.operator_id = {table}.operator_id
     AND gom.start_date <= {table}.day AND (gom.end_date IS NULL OR gom.end_date >= {table}.day)
    JOIN group_supervisor_memberships gsm
      ON gsm.group_id = gom.group_id
     AND gsm.start_date <= {table}.day AND (gsm.end_date IS NULL OR gsm.end_date >= {table}.day)
    JOIN groups g ON g.id = gom.group_id
"""

_TALK_HOURS = """
    CASE WHEN g.calculation_model_code = 'tez_op'
         THEN CASE WHEN jsonb_typeof(COALESCE(dh.extra_metrics, '{}'::jsonb)->'talk_time') = 'number'
                   THEN (dh.extra_metrics->>'talk_time')::double precision ELSE 0 END
         ELSE COALESCE(dh.talk_time, 0) END
"""


def load_team_days(cursor, sv_id, start, end):
    """[(дата, часы разговора, звонки, чаты)] команды СВ по дням."""
    cursor.execute(
        f"""
        SELECT dh.day, SUM({_TALK_HOURS}), SUM(COALESCE(dh.calls, 0))
        FROM daily_hours dh
        {_TEAM_JOIN.format(table='dh')}
        WHERE gsm.supervisor_id = %s AND dh.day >= %s AND dh.day <= %s AND gom.operator_id <> gsm.supervisor_id
        GROUP BY dh.day
        """,
        (int(sv_id), start, end),
    )
    days = {row[0]: [float(row[1] or 0), int(row[2] or 0), 0] for row in cursor.fetchall()}
    cursor.execute(
        f"""
        SELECT cm.day, SUM(COALESCE(cm.chats_count, 0))
        FROM chat_manager_daily_metrics cm
        {_TEAM_JOIN.format(table='cm')}
        WHERE gsm.supervisor_id = %s AND cm.day >= %s AND cm.day <= %s AND gom.operator_id <> gsm.supervisor_id
        GROUP BY cm.day
        """,
        (int(sv_id), start, end),
    )
    for day, chats in cursor.fetchall():
        days.setdefault(day, [0.0, 0, 0])[2] += int(chats or 0)
    return sorted((day, *values) for day, values in days.items())


def load_sv_kind(cursor, sv_id, start, end, chat_models):
    """'chats' — все группы, которые СВ вёл за период, — чатники и верификаторы (chat_models); иначе 'calls'."""
    cursor.execute(
        """
        SELECT g.calculation_model_code
        FROM group_supervisor_memberships gsm
        JOIN groups g ON g.id = gsm.group_id
        WHERE gsm.supervisor_id = %s AND gsm.start_date <= %s AND COALESCE(gsm.end_date, %s) >= %s
        """,
        (int(sv_id), end, end, start),
    )
    models = {row[0] for row in cursor.fetchall()}
    return 'chats' if models and models <= set(chat_models) else 'calls'


def load_team_chat_stats(cursor, sv_id, start, end):
    """Чаты команды СВ по chat_manager_daily_metrics в дни, когда человек был в его группе: оценка клиентов —
    взвешенно (как в «Учёте часов»), время ответа — среднее дневных. {'rating', 'rating_count', 'response'}."""
    cursor.execute(
        f"""
        SELECT
            COALESCE(SUM(cm.score_sum) FILTER (WHERE cm.score_count > 0 AND cm.score_sum IS NOT NULL), 0)
              + COALESCE(SUM(cm.avg_score) FILTER (WHERE NOT (COALESCE(cm.score_count, 0) > 0 AND cm.score_sum IS NOT NULL)
                                                 AND cm.avg_score IS NOT NULL), 0),
            COALESCE(SUM(cm.score_count) FILTER (WHERE cm.score_count > 0 AND cm.score_sum IS NOT NULL), 0)
              + COUNT(cm.avg_score) FILTER (WHERE NOT (COALESCE(cm.score_count, 0) > 0 AND cm.score_sum IS NOT NULL)),
            AVG(cm.avg_response_time_seconds)
        FROM chat_manager_daily_metrics cm
        {_TEAM_JOIN.format(table='cm')}
        WHERE gsm.supervisor_id = %s AND cm.day >= %s AND cm.day <= %s AND gom.operator_id <> gsm.supervisor_id
        """,
        (int(sv_id), start, end),
    )
    total, count, response = cursor.fetchone()
    count = int(count or 0)
    return {'rating': float(total) / count if count else None, 'rating_count': count,
            'response': float(response) if response is not None else None}


def load_team_messages(cursor, sv_id, start, end):
    """{дата: сообщений} в чатах команды СВ — те же источники, что у чатника (load_chat_messages): Syntony по id,
    архив Chat2Desk по ФИО; в счёт идут только дни, когда человек был в группе этого СВ."""
    from datetime import timedelta
    by_day = {}
    if table_exists(cursor, 'syntony_chat_billing_operators'):
        cursor.execute(
            f"""
            SELECT b.day, SUM(b.incoming_messages + b.outgoing_messages)
            FROM syntony_chat_billing_operators b
            {_TEAM_JOIN.format(table='b')}
            WHERE gsm.supervisor_id = %s AND b.replied AND b.day >= %s AND b.day <= %s AND gom.operator_id <> gsm.supervisor_id
            GROUP BY b.day
            """,
            (int(sv_id), start, end),
        )
        for day, count in cursor.fetchall():
            by_day[day] = by_day.get(day, 0) + int(count or 0)
    if table_exists(cursor, 'c2d_archive_chats'):
        cursor.execute(
            f"""
            SELECT a.started_at::date, SUM(a.messages_count)
            FROM c2d_archive_chats a
            JOIN (SELECT DISTINCT ON ({_NAME_SQL.format(column='name')}) id, {_NAME_SQL.format(column='name')} AS key
                  FROM users ORDER BY {_NAME_SQL.format(column='name')}, id) u
              ON u.key = {_NAME_SQL.format(column='a.operator_name')}
            JOIN group_operator_memberships gom
              ON gom.operator_id = u.id AND gom.start_date <= a.started_at::date
             AND (gom.end_date IS NULL OR gom.end_date >= a.started_at::date)
            JOIN group_supervisor_memberships gsm
              ON gsm.group_id = gom.group_id AND gsm.start_date <= a.started_at::date
             AND (gsm.end_date IS NULL OR gsm.end_date >= a.started_at::date)
            WHERE gsm.supervisor_id = %s AND NOT a.service_only AND a.started_at >= %s AND a.started_at < %s
            GROUP BY 1
            """,
            (int(sv_id), start, end + timedelta(days=1)),
        )
        for day, count in cursor.fetchall():
            by_day[day] = by_day.get(day, 0) + int(count or 0)
    return by_day


def load_team_members(cursor, sv_id, start, end):
    """[(id, ФИО, минуты, звонки, чаты, в команде сейчас)] — все, кто за период был в группах СВ, пока он их вёл."""
    cursor.execute(
        """
        SELECT gom.operator_id, u.name,
               BOOL_OR(gsm.start_date <= %(end)s AND COALESCE(gsm.end_date, %(end)s) >= %(end)s
                       AND gom.start_date <= %(end)s AND COALESCE(gom.end_date, %(end)s) >= %(end)s)
        FROM group_supervisor_memberships gsm
        JOIN group_operator_memberships gom ON gom.group_id = gsm.group_id
        JOIN users u ON u.id = gom.operator_id
        WHERE gsm.supervisor_id = %(sv)s AND gom.operator_id <> gsm.supervisor_id
          AND GREATEST(gsm.start_date, gom.start_date, %(start)s)
              <= LEAST(COALESCE(gsm.end_date, %(end)s), COALESCE(gom.end_date, %(end)s), %(end)s)
        GROUP BY gom.operator_id, u.name
        """,
        {'sv': int(sv_id), 'start': start, 'end': end},
    )
    members = {int(row[0]): [row[1] or '', 0, 0, 0, bool(row[2])] for row in cursor.fetchall()}
    if not members:
        return []
    cursor.execute(
        f"""
        SELECT dh.operator_id, SUM({_TALK_HOURS}) * 60, SUM(COALESCE(dh.calls, 0))
        FROM daily_hours dh
        {_TEAM_JOIN.format(table='dh')}
        WHERE gsm.supervisor_id = %s AND dh.day >= %s AND dh.day <= %s
        GROUP BY dh.operator_id
        """,
        (int(sv_id), start, end),
    )
    for operator_id, minutes, calls in cursor.fetchall():
        if int(operator_id) in members:
            members[int(operator_id)][1] = int(round(float(minutes or 0)))
            members[int(operator_id)][2] = int(calls or 0)
    cursor.execute(
        f"""
        SELECT cm.operator_id, SUM(COALESCE(cm.chats_count, 0))
        FROM chat_manager_daily_metrics cm
        {_TEAM_JOIN.format(table='cm')}
        WHERE gsm.supervisor_id = %s AND cm.day >= %s AND cm.day <= %s
        GROUP BY cm.operator_id
        """,
        (int(sv_id), start, end),
    )
    for operator_id, chats in cursor.fetchall():
        if int(operator_id) in members:
            members[int(operator_id)][3] = int(chats or 0)
    return [(operator_id, *values) for operator_id, values in members.items()]


_LATEST_EVALUATIONS = """
    WITH latest AS (
        SELECT phone_number, operator_id, month, appeal_date, MAX(created_at) AS latest_at
        FROM calls
        WHERE is_draft = FALSE AND created_at >= %(start)s AND created_at < %(stop)s
        GROUP BY phone_number, operator_id, month, appeal_date
    )
    SELECT {select}
    FROM calls c
    JOIN latest l ON c.phone_number = l.phone_number AND c.operator_id = l.operator_id AND c.month = l.month
     AND ((c.appeal_date IS NULL AND l.appeal_date IS NULL) OR c.appeal_date = l.appeal_date)
     AND c.created_at = l.latest_at
    {joins}
    WHERE c.is_draft = FALSE AND c.ai_subject_kind IS NULL AND c.survey_response_id IS NULL
"""


def table_exists(cursor, name):
    """Есть ли таблица: архив Chat2Desk заводит свои таблицы при первом открытии раздела, чаты Syntony — своим
    SAVEPOINT'ом при старте; итоги без них просто идут без этих чисел."""
    cursor.execute('SELECT to_regclass(%s) IS NOT NULL', (name,))
    return bool(cursor.fetchone()[0])


def load_evaluations_by(cursor, evaluator_id, start, end):
    """Оценки, которые человек сам поставил в журнале (последние версии, без ИИ и опросов): {'count' — всего,
    'calls', 'chats' (оценка чата — запись со снимком переписки c2d_snapshot_id), 'avg', 'listened_seconds' —
    длительность оценённых звонков (по imported_calls), 'linked_calls' — у скольких звонков длительность известна,
    'longest_seconds', 'chat_messages' — сообщений в оценённых чатах}."""
    from datetime import timedelta
    has_snapshots = table_exists(cursor, 'c2d_chat_snapshots')
    joins = 'LEFT JOIN imported_calls ic ON ic.id = c.imported_call_id'
    chat_flag = 'c.c2d_snapshot_id IS NOT NULL' if has_snapshots else 'FALSE'
    messages = '0'
    if has_snapshots:
        joins += ' LEFT JOIN c2d_chat_snapshots sn ON sn.id = c.c2d_snapshot_id'
        messages = 'COALESCE(SUM(sn.messages_count), 0)'
    select = f"""
        COUNT(*) FILTER (WHERE NOT ({chat_flag})),
        COUNT(*) FILTER (WHERE {chat_flag}),
        AVG(c.score),
        AVG(c.score) FILTER (WHERE NOT ({chat_flag})),
        AVG(c.score) FILTER (WHERE {chat_flag}),
        COALESCE(SUM(ic.duration_sec) FILTER (WHERE NOT ({chat_flag}) AND ic.duration_sec > 0), 0),
        COUNT(*) FILTER (WHERE NOT ({chat_flag}) AND ic.duration_sec > 0),
        MAX(ic.duration_sec) FILTER (WHERE NOT ({chat_flag})),
        {messages}
    """
    cursor.execute(
        _LATEST_EVALUATIONS.format(select=select, joins=joins) + ' AND c.evaluator_id = %(evaluator)s',
        {'start': start, 'stop': end + timedelta(days=1), 'evaluator': int(evaluator_id)},
    )
    calls, chats, avg, avg_calls, avg_chats, listened, linked, longest, chat_messages = cursor.fetchone()
    calls, chats = int(calls or 0), int(chats or 0)
    return {
        'count': calls + chats, 'calls': calls, 'chats': chats, 'avg': float(avg) if avg is not None else None,
        'avg_calls': float(avg_calls) if avg_calls is not None else None,
        'avg_chats': float(avg_chats) if avg_chats is not None else None,
        'listened_seconds': float(listened or 0), 'linked_calls': int(linked or 0),
        'longest_seconds': float(longest) if longest is not None else None, 'chat_messages': int(chat_messages or 0),
    }


def load_feedbacks_by(cursor, sv_id, start, end):
    """{'count', 'minutes'} — разборы с операторами (ОС), которые провёл СВ."""
    cursor.execute(
        """
        SELECT COUNT(*), COALESCE(SUM(GREATEST(EXTRACT(EPOCH FROM (end_time - start_time)) / 60.0, 0)), 0)
        FROM call_feedbacks
        WHERE supervisor_id = %s AND feedback_date >= %s AND feedback_date <= %s
        """,
        (int(sv_id), start, end),
    )
    count, minutes = cursor.fetchone()
    return {'count': int(count or 0), 'minutes': float(minutes or 0)}


def load_sv_population(cursor, start, end, chat_models=('chat_manager', 'op_verificator')):
    """Все СВ периода: {'team_size', 'contacts', 'evaluations', 'feedbacks', 'members'} — {id СВ: значение};
    members — {id СВ: множество id операторов} (для качества команды)."""
    from datetime import timedelta
    cursor.execute(
        """
        SELECT gsm.supervisor_id, gom.operator_id
        FROM group_supervisor_memberships gsm
        JOIN group_operator_memberships gom ON gom.group_id = gsm.group_id
        WHERE gom.operator_id <> gsm.supervisor_id
          AND GREATEST(gsm.start_date, gom.start_date, %(start)s)
              <= LEAST(COALESCE(gsm.end_date, %(end)s), COALESCE(gom.end_date, %(end)s), %(end)s)
        GROUP BY gsm.supervisor_id, gom.operator_id
        """,
        {'start': start, 'end': end},
    )
    members = {}
    for sv_id, operator_id in cursor.fetchall():
        members.setdefault(int(sv_id), set()).add(int(operator_id))
    out = {'team_size': {sv: len(ops) for sv, ops in members.items()}, 'contacts': {}, 'evaluations': {},
           'feedbacks': {}, 'members': members, 'kinds': {}, 'contacts_calls': {}, 'contacts_chats': {},
           'evaluations_calls': {}, 'evaluations_chats': {}}
    if not members:
        return out
    sv_ids = list(members)
    cursor.execute(
        """
        SELECT gsm.supervisor_id, ARRAY_AGG(DISTINCT g.calculation_model_code)
        FROM group_supervisor_memberships gsm
        JOIN groups g ON g.id = gsm.group_id
        WHERE gsm.supervisor_id = ANY(%s) AND gsm.start_date <= %s AND COALESCE(gsm.end_date, %s) >= %s
        GROUP BY gsm.supervisor_id
        """,
        (sv_ids, end, end, start),
    )
    for sv_id, models in cursor.fetchall():
        out['kinds'][int(sv_id)] = 'chats' if models and set(models) <= set(chat_models) else 'calls'
    cursor.execute(
        f"""
        SELECT gsm.supervisor_id, SUM(COALESCE(dh.calls, 0))
        FROM daily_hours dh
        {_TEAM_JOIN.format(table='dh')}
        WHERE gsm.supervisor_id = ANY(%s) AND dh.day >= %s AND dh.day <= %s
        GROUP BY gsm.supervisor_id
        """,
        (sv_ids, start, end),
    )
    for sv_id, calls in cursor.fetchall():
        out['contacts'][int(sv_id)] = int(calls or 0)
        out['contacts_calls'][int(sv_id)] = int(calls or 0)
    cursor.execute(
        f"""
        SELECT gsm.supervisor_id, SUM(COALESCE(cm.chats_count, 0))
        FROM chat_manager_daily_metrics cm
        {_TEAM_JOIN.format(table='cm')}
        WHERE gsm.supervisor_id = ANY(%s) AND cm.day >= %s AND cm.day <= %s
        GROUP BY gsm.supervisor_id
        """,
        (sv_ids, start, end),
    )
    for sv_id, chats in cursor.fetchall():
        out['contacts'][int(sv_id)] = out['contacts'].get(int(sv_id), 0) + int(chats or 0)
        out['contacts_chats'][int(sv_id)] = int(chats or 0)
    chat_flag = 'c.c2d_snapshot_id IS NOT NULL' if table_exists(cursor, 'c2d_chat_snapshots') else 'FALSE'
    cursor.execute(
        _LATEST_EVALUATIONS.format(
            select=f'c.evaluator_id, COUNT(*), COUNT(*) FILTER (WHERE NOT ({chat_flag})), COUNT(*) FILTER (WHERE {chat_flag})',
            joins='',
        ) + ' AND c.evaluator_id = ANY(%(svs)s) GROUP BY c.evaluator_id',
        {'start': start, 'stop': end + timedelta(days=1), 'svs': sv_ids},
    )
    for sv, count, calls, chats in cursor.fetchall():
        out['evaluations'][int(sv)] = int(count)
        out['evaluations_calls'][int(sv)] = int(calls)
        out['evaluations_chats'][int(sv)] = int(chats)
    cursor.execute(
        """
        SELECT supervisor_id, COUNT(*) FROM call_feedbacks
        WHERE supervisor_id = ANY(%s) AND feedback_date >= %s AND feedback_date <= %s
        GROUP BY supervisor_id
        """,
        (sv_ids, start, end),
    )
    out['feedbacks'] = {int(sv): int(count) for sv, count in cursor.fetchall()}
    return out


# ── Кому показываются (audience.py) и показ сезона (schema.py) ────────────────────────────────────

def load_audience_inputs(cursor, today, departments, user_ids=None):
    """(users, memberships, heads) для audience.build_audience на дату today. user_ids — только эти люди (проверка
    одного человека при открытии итогов идёт тем же путём, что и список, — правило одно).

    heads — {id: [коды отделов, которыми он руководит]}: глава СЗоВ или ОП получает итоги руководителя (15.12.2026),
    глава другого отдела — нет; поэтому глава СЗоВ/ОП берётся в users при любой роли."""
    ids = None if user_ids is None else sorted({int(value) for value in user_ids})
    wanted = [str(code).lower() for code in departments]
    cursor.execute(
        """
        SELECT head_user_id, lower(COALESCE(code, ''))
        FROM departments
        WHERE head_user_id IS NOT NULL AND COALESCE(is_active, TRUE)
          AND (%(ids)s::int[] IS NULL OR head_user_id = ANY(%(ids)s::int[]))
        """,
        {'ids': ids},
    )
    heads = {}
    for user_id, code in cursor.fetchall():
        heads.setdefault(int(user_id), []).append(code)
    leaders = sorted(user_id for user_id, codes in heads.items() if any(code in wanted for code in codes))
    cursor.execute(
        """
        SELECT u.id, u.name, u.role, d.code
        FROM users u
        LEFT JOIN departments d ON d.id = u.department_id
        WHERE COALESCE(u.status, '') NOT IN ('fired', 'dismissal')
          AND (lower(btrim(COALESCE(u.role, ''))) IN ('operator', 'sv', 'supervisor') OR u.id = ANY(%(leaders)s::int[]))
          AND (%(ids)s::int[] IS NULL OR u.id = ANY(%(ids)s::int[]))
        """,
        {'ids': ids, 'leaders': leaders},
    )
    users = [{'id': int(row[0]), 'name': row[1] or '', 'role': row[2], 'department_code': row[3]}
             for row in cursor.fetchall()]
    if not users:
        return [], [], heads
    user_list = [user['id'] for user in users]
    cursor.execute(
        """
        SELECT m.user_id, m.kind, g.id, g.name, g.calculation_model_code, d.code
        FROM (
            SELECT operator_id AS user_id, 'operator' AS kind, group_id, start_date, end_date
            FROM group_operator_memberships
            UNION ALL
            SELECT supervisor_id, 'sv', group_id, start_date, end_date
            FROM group_supervisor_memberships
        ) m
        JOIN groups g ON g.id = m.group_id
        JOIN departments d ON d.id = g.department_id
        WHERE m.user_id = ANY(%(ids)s)
          AND m.start_date <= %(today)s AND (m.end_date IS NULL OR m.end_date >= %(today)s)
          AND COALESCE(g.status, 'active') = 'active'
          AND lower(d.code) = ANY(%(departments)s)
        """,
        {'ids': user_list, 'today': today, 'departments': wanted},
    )
    memberships = [{'user_id': int(row[0]), 'kind': row[1], 'group_id': int(row[2]), 'group_name': row[3] or '',
                    'model': row[4], 'department_code': row[5]} for row in cursor.fetchall()]
    return users, memberships, heads


def load_show_state(cursor, year):
    """(показ включён, {id скрытых}) сезона year."""
    cursor.execute('SELECT enabled FROM year_review_settings WHERE year = %s', (int(year),))
    row = cursor.fetchone()
    cursor.execute('SELECT user_id FROM year_review_hidden WHERE year = %s', (int(year),))
    return bool(row and row[0]), {int(item[0]) for item in cursor.fetchall()}


def save_enabled(cursor, year, enabled, actor_id):
    cursor.execute(
        """
        INSERT INTO year_review_settings (year, enabled, updated_by, updated_at)
        VALUES (%s, %s, %s, CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
        ON CONFLICT (year) DO UPDATE SET enabled = EXCLUDED.enabled, updated_by = EXCLUDED.updated_by,
                                         updated_at = EXCLUDED.updated_at
        """,
        (int(year), bool(enabled), actor_id),
    )


def save_hidden(cursor, year, user_id, hidden, actor_id):
    if hidden:
        cursor.execute(
            """
            INSERT INTO year_review_hidden (year, user_id, hidden_by) VALUES (%s, %s, %s)
            ON CONFLICT (year, user_id) DO NOTHING
            """,
            (int(year), int(user_id), actor_id),
        )
    else:
        cursor.execute('DELETE FROM year_review_hidden WHERE year = %s AND user_id = %s', (int(year), int(user_id)))


# ── Звонки ОП — из «Касаний» ──────────────────────────────────────────────────────────────────────
# Звонки итогов — из «Учёта часов» (Oktell и iCORE Phone), а ОП звонит через свою АТС: его звонки есть только в
# «Касаниях» (cdr_touches, мост станции, с 01.10.2026). Владелец 14.12.2026: «да можешь добавить» — звонки ОП
# в итогах берутся отсюда, с подписью «с <первый день>».

def load_touch_table(cursor, start, end):
    """(первый день касаний за период или None, {ФИО (normalize_name): {дата: (звонки с разговором, секунды)}}).

    Номер → человек — справочником раздела (cdr_operators: периоды владения номером) на сутки звонка, как в разрезе
    «Операторы» «Касаний»: номер уволившегося отдают новому сотруднику. Счёт — тот же разрез
    (cdr.queries.operator_stats): без не дошедших до очереди, коротких сбросов и тестовых номеров; звонок — касание
    с разговором."""
    if not (table_exists(cursor, 'cdr_touches') and table_exists(cursor, 'cdr_operators')):
        return None, {}
    from datetime import date as day_type

    from cdr import directory as cdr_directory
    from cdr import queries as cdr_queries

    rows = cdr_queries.operator_stats(cursor, start, end)
    resolve = cdr_directory.resolver(cdr_queries.load_directory(cursor))
    first = None
    table = {}
    for row in rows:
        day = day_type.fromisoformat(row['day'])
        if first is None or day < first:
            first = day
        if not row['talks']:
            continue
        name, _direction = resolve(row['ext'], row['day'])
        key = normalize_name(name)
        if not key:
            continue
        per_day = table.setdefault(key, {})
        calls, seconds = per_day.get(day, (0, 0))
        per_day[day] = (calls + int(row['talks']), seconds + int(row['talk_seconds']))
    return first, table


# ── Чаты верификаторов ОП (владелец 18.12.2026: у верификатора в итогах «не все данные … проверь по сообщениям») ──
# Верификатор — участник группы модели op_verificator — отвечает клиентам в чатах, а итоги брали только звонки и смены.
# Чаты по дням лежат в двух местах: до перехода ОП в Syntony — «Воронка ОП» (op_funnel_daily, направление op_verificator,
# переписка Wazzup, с 01.09.2026), с дня перехода (syntony_chats.verifiers.first_day(), 17.11.2026) — «Учёт часов»
# (daily_hours.extra_metrics.chats, Syntony). Граница та же, что у табло ОП «Чат» и у записи чатов в «Учёт часов»: до неё
# — Wazzup, с неё — только Syntony. Сутки — только когда человек в группе верификаторов: так их пишет «Учёт часов», а
# ключом extra_metrics.chats пишет и Тез ОП. Сообщений здесь нет: переписку Wazzup портал хранит 45 суток, Syntony — 30,
# годового счёта сообщений у верификаторов нет нигде.

VERIFIER_MODEL = 'op_verificator'

_VERIFIER_DAY = """
    EXISTS (
        SELECT 1
        FROM group_operator_memberships vm
        JOIN groups vg ON vg.id = vm.group_id
        WHERE vm.operator_id = {operator} AND vg.calculation_model_code = %(verifier_model)s
          AND vm.start_date <= {day} AND (vm.end_date IS NULL OR vm.end_date >= {day})
    )
"""


def load_verifier_chats(cursor, start, end, syntony_from, operator_ids=None):
    """{id: {дата: чатов}} верификаторов за период: Wazzup («Воронка ОП») до syntony_from, Syntony («Учёт часов») с
    него; syntony_from None — Syntony у верификаторов не включён, все сутки — Wazzup. operator_ids — только эти люди
    (None — все: показатели коллег)."""
    ids = None if operator_ids is None else sorted({int(value) for value in operator_ids})
    if ids == []:
        return {}
    params = {'start': start, 'end': end, 'cut': syntony_from, 'ids': ids, 'verifier_model': VERIFIER_MODEL}
    parts = []
    if table_exists(cursor, 'op_funnel_daily'):
        parts.append(f"""
            SELECT f.user_id, f.work_day, f.chats
            FROM op_funnel_daily f
            WHERE f.direction_code = %(verifier_model)s AND f.chats > 0
              AND f.work_day >= %(start)s AND f.work_day <= %(end)s
              AND (%(cut)s::date IS NULL OR f.work_day < %(cut)s::date)
              AND (%(ids)s::int[] IS NULL OR f.user_id = ANY(%(ids)s::int[]))
              AND {_VERIFIER_DAY.format(operator='f.user_id', day='f.work_day')}
        """)
    if syntony_from is not None:
        parts.append(f"""
            SELECT dh.operator_id, dh.day, ROUND((dh.extra_metrics->>'chats')::numeric)::int
            FROM daily_hours dh
            WHERE jsonb_typeof(dh.extra_metrics->'chats') = 'number'
              AND dh.day >= %(start)s AND dh.day <= %(end)s AND dh.day >= %(cut)s::date
              AND (%(ids)s::int[] IS NULL OR dh.operator_id = ANY(%(ids)s::int[]))
              AND {_VERIFIER_DAY.format(operator='dh.operator_id', day='dh.day')}
        """)
    if not parts:
        return {}
    cursor.execute(' UNION ALL '.join(parts), params)
    out = {}
    for operator_id, day, chats in cursor.fetchall():
        if chats is not None and int(chats) > 0:
            per_day = out.setdefault(int(operator_id), {})
            per_day[day] = per_day.get(day, 0) + int(chats)
    return out


def load_verifier_chats_start(cursor, syntony_from):
    """Первые сутки, с которых у портала есть чаты верификаторов: начало «Воронки ОП» по ним (01.09.2026), без неё — день
    перехода в Syntony; None — брать их неоткуда. Нужен для подписи «с 1 сентября»: раньше чаты нигде не записаны."""
    first = None
    if table_exists(cursor, 'op_funnel_daily'):
        cursor.execute('SELECT MIN(work_day) FROM op_funnel_daily WHERE direction_code = %s', (VERIFIER_MODEL,))
        first = cursor.fetchone()[0]
    candidates = [day for day in (first, syntony_from) if day is not None]
    return min(candidates) if candidates else None


def load_hours_by_operator(cursor, operator_ids, start, end):
    """{id: часы на линии} за период — по дням daily_hours (темп звонков ОП — по часам того же периода, что звонки)."""
    ids = sorted({int(value) for value in operator_ids or ()})
    if not ids:
        return {}
    cursor.execute(
        """
        SELECT operator_id, SUM(COALESCE(work_time, 0))
        FROM daily_hours
        WHERE operator_id = ANY(%s) AND day >= %s AND day <= %s
        GROUP BY operator_id
        """,
        (ids, start, end),
    )
    return {int(row[0]): float(row[1] or 0) for row in cursor.fetchall()}


def load_work_days(cursor, operator_ids, start, end):
    """{id: {дата}} — дни с часами на линии (смены ОП: часы — из «Учёта часов», звонки — из «Касаний»)."""
    ids = sorted({int(value) for value in operator_ids or ()})
    if not ids:
        return {}
    cursor.execute(
        """
        SELECT operator_id, day FROM daily_hours
        WHERE operator_id = ANY(%s) AND day >= %s AND day <= %s AND COALESCE(work_time, 0) > 0
        """,
        (ids, start, end),
    )
    out = {}
    for operator_id, day in cursor.fetchall():
        out.setdefault(int(operator_id), set()).add(day)
    return out


def load_team_intervals(cursor, sv_id, start, end):
    """{id оператора: [(с, по)]} — когда оператор был в группе, пока этот человек её вёл (в пределах периода)."""
    cursor.execute(
        """
        SELECT gom.operator_id,
               GREATEST(gsm.start_date, gom.start_date, %(start)s),
               LEAST(COALESCE(gsm.end_date, %(end)s), COALESCE(gom.end_date, %(end)s), %(end)s)
        FROM group_supervisor_memberships gsm
        JOIN group_operator_memberships gom ON gom.group_id = gsm.group_id
        WHERE gsm.supervisor_id = %(sv)s AND gom.operator_id <> gsm.supervisor_id
          AND GREATEST(gsm.start_date, gom.start_date, %(start)s)
              <= LEAST(COALESCE(gsm.end_date, %(end)s), COALESCE(gom.end_date, %(end)s), %(end)s)
        """,
        {'sv': int(sv_id), 'start': start, 'end': end},
    )
    out = {}
    for operator_id, since, until in cursor.fetchall():
        out.setdefault(int(operator_id), []).append((since, until))
    return out


# ── Человек не в списке: причина и включение вручную (владелец 15.12.2026) ─────────────────────

def load_included(cursor, year):
    """{id} — кому админ включил итоги сезона вручную, хотя правило их не берёт."""
    cursor.execute('SELECT user_id FROM year_review_included WHERE year = %s', (int(year),))
    return {int(row[0]) for row in cursor.fetchall()}


def save_included(cursor, year, user_id, included, actor_id):
    if included:
        cursor.execute(
            """
            INSERT INTO year_review_included (year, user_id, included_by) VALUES (%s, %s, %s)
            ON CONFLICT (year, user_id) DO NOTHING
            """,
            (int(year), int(user_id), actor_id),
        )
    else:
        cursor.execute('DELETE FROM year_review_included WHERE year = %s AND user_id = %s', (int(year), int(user_id)))


def load_people(cursor, user_ids=None, name_query=None, limit=30):
    """[{'id', 'name', 'role', 'status', 'department_code', 'department_name'}] — по id или по части ФИО (поиск во
    вкладке: строчные, «ё» как «е», пробелы схлопнуты). Уволенные тоже: причина «уволен» понятнее пустоты."""
    clauses, params = [], {'limit': int(limit)}
    if user_ids is not None:
        clauses.append('u.id = ANY(%(ids)s)')
        params['ids'] = sorted({int(value) for value in user_ids})
    if name_query is not None:
        pattern = normalize_name(name_query).replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        clauses.append(f"{_NAME_SQL.format(column='u.name')} LIKE %(pattern)s")
        params['pattern'] = f'%{pattern}%'
    where = ' AND '.join(clauses) if clauses else 'TRUE'
    cursor.execute(
        f"""
        SELECT u.id, u.name, u.role, u.status, d.code, d.name
        FROM users u
        LEFT JOIN departments d ON d.id = u.department_id
        WHERE {where}
        ORDER BY COALESCE(u.status, '') IN ('fired', 'dismissal'), u.name, u.id
        LIMIT %(limit)s
        """,
        params,
    )
    return [{'id': int(row[0]), 'name': row[1] or '', 'role': row[2], 'status': row[3], 'department_code': row[4],
             'department_name': row[5] or ''} for row in cursor.fetchall()]


def load_explain_inputs(cursor, today, user_ids):
    """(memberships, headed) для audience.explain: группы людей на сегодня в ЛЮБЫХ отделах — {id: [{'kind', 'group_name',
    'model', 'department_code', 'department_name'}]} — и отделы, которыми они руководят, — {id: [название]}."""
    ids = sorted({int(value) for value in user_ids or ()})
    if not ids:
        return {}, {}
    cursor.execute(
        """
        SELECT m.user_id, m.kind, g.id, g.name, g.calculation_model_code, d.code, d.name
        FROM (
            SELECT operator_id AS user_id, 'operator' AS kind, group_id, start_date, end_date
            FROM group_operator_memberships
            UNION ALL
            SELECT supervisor_id, 'sv', group_id, start_date, end_date
            FROM group_supervisor_memberships
        ) m
        JOIN groups g ON g.id = m.group_id
        LEFT JOIN departments d ON d.id = g.department_id
        WHERE m.user_id = ANY(%(ids)s)
          AND m.start_date <= %(today)s AND (m.end_date IS NULL OR m.end_date >= %(today)s)
          AND COALESCE(g.status, 'active') = 'active'
        ORDER BY g.name, g.id
        """,
        {'ids': ids, 'today': today},
    )
    memberships = {}
    for user_id, kind, group_id, group_name, model, code, name in cursor.fetchall():
        memberships.setdefault(int(user_id), []).append({
            'kind': kind, 'group_id': int(group_id), 'group_name': group_name or '', 'model': model,
            'department_code': code, 'department_name': name or '',
        })
    cursor.execute(
        "SELECT head_user_id, name FROM departments WHERE head_user_id = ANY(%s) AND COALESCE(is_active, TRUE) ORDER BY name",
        (ids,),
    )
    headed = {}
    for user_id, name in cursor.fetchall():
        headed.setdefault(int(user_id), []).append(name or '')
    return memberships, headed


# ── Руководитель отдела: итоги по отделу целиком (владелец 15.12.2026: «нужно сделать такие же итоги для руководителя
# сзов и оп … отдельно для Ару и Абдраман Зарины») ───────────────────────────────────────────────────────────────
# Человек в отделе в день — оператор группы этого отдела в этот день (EXISTS: дубли пары «оператор — группа» в
# истории членства не удваивают числа).

_IN_DEPARTMENT = """
    EXISTS (
        SELECT 1
        FROM group_operator_memberships gom
        JOIN groups g ON g.id = gom.group_id
        JOIN departments d ON d.id = g.department_id
        WHERE gom.operator_id = {table}.operator_id
          AND gom.start_date <= {table}.day AND (gom.end_date IS NULL OR gom.end_date >= {table}.day)
          AND lower(d.code) = ANY(%(codes)s)
    )
"""


def load_headed_departments(cursor, user_id, codes):
    """[{'code', 'name'}] — отделы из codes, которыми человек руководит (поле «Глава» в «Отделах»)."""
    cursor.execute(
        """
        SELECT lower(code), name FROM departments
        WHERE head_user_id = %s AND COALESCE(is_active, TRUE) AND lower(COALESCE(code, '')) = ANY(%s)
        ORDER BY id
        """,
        (int(user_id), [str(code).lower() for code in codes]),
    )
    return [{'code': row[0], 'name': row[1] or ''} for row in cursor.fetchall()]


def load_department_days(cursor, codes, start, end):
    """[(дата, часы разговора, звонки, чаты, часы на линии, смены)] отдела по дням: смена — оператор с часами в этот
    день. Звонки и разговор — «Учёт часов» (у ОП их заменяют «Касания»)."""
    params = {'codes': [str(code).lower() for code in codes], 'start': start, 'end': end}
    cursor.execute(
        f"""
        SELECT dh.day, SUM(COALESCE(dh.talk_time, 0)), SUM(COALESCE(dh.calls, 0)), SUM(COALESCE(dh.work_time, 0)),
               COUNT(*) FILTER (WHERE COALESCE(dh.work_time, 0) > 0)
        FROM daily_hours dh
        WHERE dh.day >= %(start)s AND dh.day <= %(end)s AND {_IN_DEPARTMENT.format(table='dh')}
        GROUP BY dh.day
        """,
        params,
    )
    days = {row[0]: [float(row[1] or 0), int(row[2] or 0), 0, float(row[3] or 0), int(row[4] or 0)]
            for row in cursor.fetchall()}
    cursor.execute(
        f"""
        SELECT cm.day, SUM(COALESCE(cm.chats_count, 0))
        FROM chat_manager_daily_metrics cm
        WHERE cm.day >= %(start)s AND cm.day <= %(end)s AND {_IN_DEPARTMENT.format(table='cm')}
        GROUP BY cm.day
        """,
        params,
    )
    for day, chats in cursor.fetchall():
        days.setdefault(day, [0.0, 0, 0, 0.0, 0])[2] += int(chats or 0)
    return sorted((day, *values) for day, values in days.items())


def load_department_chat_stats(cursor, codes, start, end):
    """{'rating', 'rating_count', 'response'} чатов отдела за период (как load_team_chat_stats у СВ)."""
    cursor.execute(
        f"""
        SELECT SUM(cm.score_sum), SUM(cm.score_count),
               SUM(cm.avg_response_time_seconds * cm.chats_count) FILTER (WHERE cm.avg_response_time_seconds IS NOT NULL),
               SUM(cm.chats_count) FILTER (WHERE cm.avg_response_time_seconds IS NOT NULL)
        FROM chat_manager_daily_metrics cm
        WHERE cm.day >= %(start)s AND cm.day <= %(end)s AND {_IN_DEPARTMENT.format(table='cm')}
        """,
        {'codes': [str(code).lower() for code in codes], 'start': start, 'end': end},
    )
    row = cursor.fetchone() or (None, None, None, None)
    score_sum, score_count, response_sum, response_chats = row
    rating = float(score_sum) / int(score_count) if score_sum is not None and score_count else None
    response = float(response_sum) / int(response_chats) if response_sum is not None and response_chats else None
    return {'rating': rating, 'rating_count': int(score_count or 0), 'response': response}


def load_department_people(cursor, codes, start, end, today):
    """(операторы, супервайзеры) отдела за период. Операторы — [(id, ФИО, дата найма, в отделе сейчас, минуты, звонки,
    чаты)] — минуты и звонки «Учёта часов» и чаты — только за дни в группах отдела; супервайзеры — [(id, ФИО, сейчас)]."""
    params = {'codes': [str(code).lower() for code in codes], 'start': start, 'end': end, 'today': today}
    cursor.execute(
        """
        SELECT gom.operator_id, u.name, u.hire_date,
               BOOL_OR(gom.start_date <= %(today)s AND (gom.end_date IS NULL OR gom.end_date >= %(today)s)
                       AND COALESCE(g.status, 'active') = 'active'
                       AND COALESCE(u.status, '') NOT IN ('fired', 'dismissal'))
        FROM group_operator_memberships gom
        JOIN groups g ON g.id = gom.group_id
        JOIN departments d ON d.id = g.department_id
        JOIN users u ON u.id = gom.operator_id
        WHERE lower(d.code) = ANY(%(codes)s) AND gom.start_date <= %(end)s AND COALESCE(gom.end_date, %(end)s) >= %(start)s
        GROUP BY gom.operator_id, u.name, u.hire_date
        """,
        params,
    )
    operators = {int(row[0]): [row[1] or '', row[2], bool(row[3]), 0, 0, 0] for row in cursor.fetchall()}
    if operators:
        cursor.execute(
            f"""
            SELECT dh.operator_id, SUM(COALESCE(dh.talk_time, 0)) * 60, SUM(COALESCE(dh.calls, 0))
            FROM daily_hours dh
            WHERE dh.day >= %(start)s AND dh.day <= %(end)s AND {_IN_DEPARTMENT.format(table='dh')}
            GROUP BY dh.operator_id
            """,
            params,
        )
        for operator_id, minutes, calls in cursor.fetchall():
            if int(operator_id) in operators:
                operators[int(operator_id)][3] = int(round(float(minutes or 0)))
                operators[int(operator_id)][4] = int(calls or 0)
        cursor.execute(
            f"""
            SELECT cm.operator_id, SUM(COALESCE(cm.chats_count, 0))
            FROM chat_manager_daily_metrics cm
            WHERE cm.day >= %(start)s AND cm.day <= %(end)s AND {_IN_DEPARTMENT.format(table='cm')}
            GROUP BY cm.operator_id
            """,
            params,
        )
        for operator_id, chats in cursor.fetchall():
            if int(operator_id) in operators:
                operators[int(operator_id)][5] = int(chats or 0)
    cursor.execute(
        """
        SELECT gsm.supervisor_id, u.name,
               BOOL_OR(gsm.start_date <= %(today)s AND (gsm.end_date IS NULL OR gsm.end_date >= %(today)s)
                       AND COALESCE(g.status, 'active') = 'active'
                       AND COALESCE(u.status, '') NOT IN ('fired', 'dismissal'))
        FROM group_supervisor_memberships gsm
        JOIN groups g ON g.id = gsm.group_id
        JOIN departments d ON d.id = g.department_id
        JOIN users u ON u.id = gsm.supervisor_id
        WHERE lower(d.code) = ANY(%(codes)s) AND gsm.start_date <= %(end)s AND COALESCE(gsm.end_date, %(end)s) >= %(start)s
        GROUP BY gsm.supervisor_id, u.name
        """,
        params,
    )
    supervisors = [(int(row[0]), row[1] or '', bool(row[2])) for row in cursor.fetchall()]
    return [(operator_id, *values) for operator_id, values in operators.items()], supervisors


def load_department_intervals(cursor, codes, start, end):
    """{id оператора: [(с, по)]} — когда оператор был в группах отдела (в пределах периода): звонки ОП из «Касаний»
    идут в отдел только за эти дни."""
    cursor.execute(
        """
        SELECT gom.operator_id, GREATEST(gom.start_date, %(start)s), LEAST(COALESCE(gom.end_date, %(end)s), %(end)s)
        FROM group_operator_memberships gom
        JOIN groups g ON g.id = gom.group_id
        JOIN departments d ON d.id = g.department_id
        WHERE lower(d.code) = ANY(%(codes)s) AND gom.start_date <= %(end)s AND COALESCE(gom.end_date, %(end)s) >= %(start)s
        """,
        {'codes': [str(code).lower() for code in codes], 'start': start, 'end': end},
    )
    out = {}
    for operator_id, since, until in cursor.fetchall():
        out.setdefault(int(operator_id), []).append((since, until))
    return out


def load_supervisor_teams(cursor, sv_ids, start, end):
    """{id СВ: {id оператора}} — кто за период был в группах СВ, пока он их вёл (лучшая команда отдела)."""
    ids = sorted({int(value) for value in sv_ids or ()})
    if not ids:
        return {}
    cursor.execute(
        """
        SELECT DISTINCT gsm.supervisor_id, gom.operator_id
        FROM group_supervisor_memberships gsm
        JOIN group_operator_memberships gom ON gom.group_id = gsm.group_id
        WHERE gsm.supervisor_id = ANY(%(svs)s) AND gom.operator_id <> gsm.supervisor_id
          AND GREATEST(gsm.start_date, gom.start_date, %(start)s)
              <= LEAST(COALESCE(gsm.end_date, %(end)s), COALESCE(gom.end_date, %(end)s), %(end)s)
        """,
        {'svs': ids, 'start': start, 'end': end},
    )
    out = {}
    for sv_id, operator_id in cursor.fetchall():
        out.setdefault(int(sv_id), set()).add(int(operator_id))
    return out


def load_department_feedbacks(cursor, operator_ids, start, end):
    """{'count', 'minutes'} — разборы с операторами отдела (ОС) за период."""
    ids = sorted({int(value) for value in operator_ids or ()})
    if not ids:
        return {'count': 0, 'minutes': 0.0}
    cursor.execute(
        """
        SELECT COUNT(*), COALESCE(SUM(GREATEST(EXTRACT(EPOCH FROM (end_time - start_time)), 0)), 0) / 60.0
        FROM call_feedbacks
        WHERE operator_id = ANY(%s) AND feedback_date >= %s AND feedback_date <= %s
        """,
        (ids, start, end),
    )
    row = cursor.fetchone() or (0, 0)
    return {'count': int(row[0] or 0), 'minutes': float(row[1] or 0)}
