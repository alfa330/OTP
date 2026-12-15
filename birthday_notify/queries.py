# -*- coding: utf-8 -*-
"""SQL отбивки о днях рождения (IC-2). Курсор приходит снаружи; транзакцией управляет вызывающий."""

from datetime import timedelta

# Журнал отправок нужен на день (не повторять) и до следующей отправки человеку (экран показывает отказ Telegram).
KEEP_DAYS = 30

FIRED_STATUSES = ('fired', 'dismissal')


def groups_in_scope(cursor, department_id=None, all_departments=False):
    """Активные группы, которые человек может выбрать: все — глобальному админу, иначе — своего отдела. Без отдела
    у обычного человека список пуст: дни рождения — личные данные, умолчание «ничего»."""
    if not all_departments and department_id is None:
        return []
    cursor.execute(
        """
        SELECT g.id, g.name, g.department_id, d.name
        FROM groups g
        LEFT JOIN departments d ON d.id = g.department_id
        WHERE g.status = 'active'
          AND (%(all)s OR g.department_id = %(dept)s)
        ORDER BY d.name NULLS LAST, g.department_id NULLS LAST, LOWER(g.name), g.id
        """,
        {'all': bool(all_departments), 'dept': department_id},
    )
    return [{'id': int(row[0]), 'name': row[1], 'department_id': row[2], 'department_name': row[3]}
            for row in cursor.fetchall()]


def chosen_group_ids(cursor, user_id):
    cursor.execute("SELECT group_id FROM birthday_notify_groups WHERE user_id = %s ORDER BY group_id",
                   (int(user_id),))
    return [int(row[0]) for row in cursor.fetchall()]


def set_group(cursor, user_id, group_id, enabled):
    if enabled:
        cursor.execute(
            """
            INSERT INTO birthday_notify_groups (user_id, group_id) VALUES (%s, %s)
            ON CONFLICT (user_id, group_id) DO NOTHING
            """,
            (int(user_id), int(group_id)),
        )
    else:
        cursor.execute("DELETE FROM birthday_notify_groups WHERE user_id = %s AND group_id = %s",
                       (int(user_id), int(group_id)))


def set_groups(cursor, user_id, group_ids, visible_ids):
    """Выбор групп целиком — так его присылает селектор. Меняется только среди групп, которые человек видит
    (visible_ids): строки архивных и ушедших из периметра групп не трогаем — группа вернётся из архива вместе с
    выбором, как при тумблерах."""
    visible = sorted({int(group_id) for group_id in visible_ids})
    wanted = sorted({int(group_id) for group_id in group_ids} & set(visible))
    cursor.execute(
        """
        DELETE FROM birthday_notify_groups
        WHERE user_id = %s AND group_id = ANY(%s::int[]) AND NOT (group_id = ANY(%s::int[]))
        """,
        (int(user_id), visible, wanted),
    )
    for group_id in wanted:
        set_group(cursor, user_id, group_id, True)


def personal_enabled(cursor, user_id):
    """Присылать ли отбивку самому человеку. Строки нет — присылать."""
    cursor.execute("SELECT personal FROM birthday_notify_settings WHERE user_id = %s", (int(user_id),))
    row = cursor.fetchone()
    return True if row is None else bool(row[0])


def set_personal(cursor, user_id, personal):
    cursor.execute(
        """
        INSERT INTO birthday_notify_settings (user_id, personal) VALUES (%s, %s)
        ON CONFLICT (user_id) DO UPDATE SET personal = EXCLUDED.personal, updated_at = CURRENT_TIMESTAMP
        """,
        (int(user_id), bool(personal)),
    )


def telegram_id(cursor, user_id):
    cursor.execute("SELECT telegram_id FROM users WHERE id = %s", (int(user_id),))
    row = cursor.fetchone()
    return int(row[0]) if row and row[0] is not None else None


def bot_group_chats(cursor):
    """Группы Telegram, где состоит бот портала, — реестр, который пополняет обработчик my_chat_member (тот же, из
    которого выбирают группу IT-заявки, «Обращения» и отбивка табло). Только группы: личных чатов и каналов здесь
    нет; у добавленных вручную тип бывает пустым — такие берём."""
    cursor.execute(
        """
        SELECT chat_id, COALESCE(NULLIF(btrim(title), ''), NULLIF(btrim(username), ''), chat_id::text)
        FROM it_ticket_channels
        WHERE is_active
          AND chat_id < 0
          AND (chat_type IS NULL OR chat_type IN ('group', 'supergroup'))
        ORDER BY LOWER(COALESCE(NULLIF(btrim(title), ''), NULLIF(btrim(username), ''), chat_id::text)), chat_id
        """
    )
    return [{'chat_id': int(row[0]), 'title': row[1]} for row in cursor.fetchall()]


def chosen_chats(cursor, user_id):
    """Выбранные человеком группы Telegram: название (живое из реестра, иначе снимок при выборе), есть ли там бот и
    последний отказ Telegram этой группе, если после него ничего не дошло."""
    cursor.execute(
        """
        SELECT c.chat_id,
               COALESCE(NULLIF(btrim(r.title), ''), NULLIF(btrim(c.title), ''), c.chat_id::text),
               COALESCE(r.is_active, FALSE),
               (SELECT CASE WHEN x.state = 'dropped' THEN x.error END
                FROM birthday_notify_chat_sent x
                WHERE x.chat_id = c.chat_id
                ORDER BY x.sent_at DESC
                LIMIT 1)
        FROM birthday_notify_chats c
        LEFT JOIN it_ticket_channels r ON r.chat_id = c.chat_id
        WHERE c.user_id = %s
        ORDER BY LOWER(COALESCE(NULLIF(btrim(r.title), ''), NULLIF(btrim(c.title), ''), c.chat_id::text)), c.chat_id
        """,
        (int(user_id),),
    )
    return [{'chat_id': int(row[0]), 'title': row[1], 'bot_in_chat': bool(row[2]), 'error': row[3]}
            for row in cursor.fetchall()]


def set_chats(cursor, user_id, chats):
    """Выбор групп Telegram целиком: chats — [{chat_id, title}]. Уже выбранная группа сохраняет своё название-снимок."""
    ids = sorted({int(chat['chat_id']) for chat in chats})
    cursor.execute("DELETE FROM birthday_notify_chats WHERE user_id = %s AND NOT (chat_id = ANY(%s::bigint[]))",
                   (int(user_id), ids))
    for chat in chats:
        cursor.execute(
            """
            INSERT INTO birthday_notify_chats (user_id, chat_id, title) VALUES (%s, %s, %s)
            ON CONFLICT (user_id, chat_id) DO NOTHING
            """,
            (int(user_id), int(chat['chat_id']), chat.get('title')),
        )


def move_chat(cursor, old_chat_id, new_chat_id):
    """Группа стала супергруппой — у неё новый id, старый Telegram больше не принимает: выбор переезжает за ней."""
    cursor.execute(
        """
        INSERT INTO birthday_notify_chats (user_id, chat_id, title, created_at)
        SELECT user_id, %s, title, created_at FROM birthday_notify_chats WHERE chat_id = %s
        ON CONFLICT (user_id, chat_id) DO NOTHING
        """,
        (int(new_chat_id), int(old_chat_id)),
    )
    cursor.execute("DELETE FROM birthday_notify_chats WHERE chat_id = %s", (int(old_chat_id),))


def telegram_state(cursor, user_id):
    """(Telegram привязан, текст последнего отказа Telegram этому чату или None).

    Отказ показываем, только если он про нынешний чат человека и после него ничего не дошло: привязал Telegram
    заново или следующая отбивка прошла — предупреждение уходит само."""
    cursor.execute(
        """
        SELECT u.telegram_id IS NOT NULL,
               (SELECT CASE WHEN s.state = 'dropped' AND s.chat_id = u.telegram_id THEN s.error END
                FROM birthday_notify_sent s
                WHERE s.user_id = u.id
                ORDER BY s.sent_at DESC
                LIMIT 1)
        FROM users u
        WHERE u.id = %s
        """,
        (int(user_id),),
    )
    row = cursor.fetchone()
    if not row:
        return False, None
    return bool(row[0]), (row[1] if row[0] else None)


def has_subscriptions(cursor):
    """Выбрал ли кто-нибудь хоть одну группу — пока нет, заходу расписания делать нечего."""
    cursor.execute("SELECT EXISTS (SELECT 1 FROM birthday_notify_groups)")
    return bool(cursor.fetchone()[0])


def pending(cursor, day, dates):
    """Кому о чьём дне рождения сегодня ещё не писали: строки «подписчик × именинник × группа».

    day — сегодняшняя дата (Алматы), dates — дни рождения строками 'ММ-ДД' (rules.birthday_dates). Подписчик
    работает, привязал Telegram и не выключил личные сообщения, группа активна. Именинник — оператор или СВ группы,
    чьё членство покрывает этот день; не стажёр, не уволен и не сам подписчик. Что подписчик вправе видеть, решает
    rules.visible — правило отдела живёт в bot_schedule2, в SQL его не дублируем."""
    cursor.execute(
        """
        WITH subs AS (
            SELECT s.user_id, s.group_id, COUNT(*) OVER (PARTITION BY s.user_id) AS groups_total
            FROM birthday_notify_groups s
            JOIN groups g ON g.id = s.group_id AND g.status = 'active'
        ),
        members AS (
            SELECT gom.group_id, gom.operator_id AS employee_id
            FROM group_operator_memberships gom
            WHERE gom.group_id IN (SELECT group_id FROM subs)
              AND gom.start_date <= %(day)s
              AND (gom.end_date IS NULL OR gom.end_date >= %(day)s)
            UNION
            SELECT gsm.group_id, gsm.supervisor_id
            FROM group_supervisor_memberships gsm
            WHERE gsm.group_id IN (SELECT group_id FROM subs)
              AND gsm.start_date <= %(day)s
              AND (gsm.end_date IS NULL OR gsm.end_date >= %(day)s)
        )
        SELECT s.user_id, r.role, r.telegram_id, s.groups_total,
               g.id, g.name, g.department_id,
               u.id, u.name, NULLIF(btrim(COALESCE(u.city, '')), '')
        FROM subs s
        JOIN users r ON r.id = s.user_id
        JOIN groups g ON g.id = s.group_id
        JOIN members m ON m.group_id = s.group_id
        JOIN users u ON u.id = m.employee_id
        LEFT JOIN birthday_notify_settings st ON st.user_id = s.user_id
        WHERE r.telegram_id IS NOT NULL
          AND COALESCE(st.personal, TRUE)
          AND COALESCE(r.status, '') NOT IN %(fired)s
          AND u.birth_date IS NOT NULL
          AND to_char(u.birth_date, 'MM-DD') = ANY(%(dates)s)
          AND COALESCE(u.status, '') NOT IN %(fired)s
          AND LOWER(COALESCE(u.role, '')) <> 'trainee'
          AND u.id <> s.user_id
          AND NOT EXISTS (
              SELECT 1 FROM birthday_notify_sent x
              WHERE x.user_id = s.user_id AND x.employee_id = u.id AND x.day = %(day)s
          )
        ORDER BY s.user_id, u.name, g.name
        """,
        {'day': day, 'dates': list(dates), 'fired': FIRED_STATUSES},
    )
    return [
        {
            'user_id': int(row[0]), 'role': row[1], 'chat_id': int(row[2]), 'groups_total': int(row[3] or 0),
            'group_id': int(row[4]), 'group_name': row[5], 'group_department_id': row[6],
            'employee_id': int(row[7]), 'employee_name': row[8], 'city': row[9],
        }
        for row in cursor.fetchall()
    ]


def mark(cursor, user_id, employee_ids, day, chat_id, state, error=None):
    """Записать итог письма на каждого именинника в нём. Повтор той же пары за день ничего не меняет."""
    for employee_id in employee_ids:
        cursor.execute(
            """
            INSERT INTO birthday_notify_sent (user_id, employee_id, day, chat_id, state, error)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (user_id, employee_id, day) DO NOTHING
            """,
            (int(user_id), int(employee_id), day, chat_id, state, error),
        )


def pending_chats(cursor, day, dates):
    """Каким группам Telegram о чьём дне рождения сегодня ещё не писали: строки «группа Telegram × выбравший её ×
    именинник × группа портала».

    Выбравший работает; его группы портала активны. Именинники — те же, что у личной отбивки, но без «не сам
    выбравший»: группе Telegram день рождения её главы тоже нужен. groups_total — сколько разных групп портала
    уходит в эту группу Telegram от всех выбравших: по нему в письме подписана группа. Что выбравший вправе
    отправлять, решает rules.visible по его строке, как у личной отбивки."""
    cursor.execute(
        """
        WITH subs AS (
            SELECT c.chat_id, s.user_id, s.group_id
            FROM birthday_notify_chats c
            JOIN birthday_notify_groups s ON s.user_id = c.user_id
            JOIN groups g ON g.id = s.group_id AND g.status = 'active'
        ),
        totals AS (
            SELECT chat_id, COUNT(DISTINCT group_id) AS groups_total FROM subs GROUP BY chat_id
        ),
        members AS (
            SELECT gom.group_id, gom.operator_id AS employee_id
            FROM group_operator_memberships gom
            WHERE gom.group_id IN (SELECT group_id FROM subs)
              AND gom.start_date <= %(day)s
              AND (gom.end_date IS NULL OR gom.end_date >= %(day)s)
            UNION
            SELECT gsm.group_id, gsm.supervisor_id
            FROM group_supervisor_memberships gsm
            WHERE gsm.group_id IN (SELECT group_id FROM subs)
              AND gsm.start_date <= %(day)s
              AND (gsm.end_date IS NULL OR gsm.end_date >= %(day)s)
        )
        SELECT s.chat_id, s.user_id, o.role, t.groups_total,
               g.id, g.name, g.department_id,
               u.id, u.name, NULLIF(btrim(COALESCE(u.city, '')), '')
        FROM subs s
        JOIN totals t ON t.chat_id = s.chat_id
        JOIN users o ON o.id = s.user_id
        JOIN groups g ON g.id = s.group_id
        JOIN members m ON m.group_id = s.group_id
        JOIN users u ON u.id = m.employee_id
        WHERE COALESCE(o.status, '') NOT IN %(fired)s
          AND u.birth_date IS NOT NULL
          AND to_char(u.birth_date, 'MM-DD') = ANY(%(dates)s)
          AND COALESCE(u.status, '') NOT IN %(fired)s
          AND LOWER(COALESCE(u.role, '')) <> 'trainee'
          AND NOT EXISTS (
              SELECT 1 FROM birthday_notify_chat_sent x
              WHERE x.chat_id = s.chat_id AND x.employee_id = u.id AND x.day = %(day)s
          )
        ORDER BY s.chat_id, u.name, g.name, s.user_id
        """,
        {'day': day, 'dates': list(dates), 'fired': FIRED_STATUSES},
    )
    return [
        {
            'chat_id': int(row[0]), 'user_id': int(row[1]), 'role': row[2], 'groups_total': int(row[3] or 0),
            'group_id': int(row[4]), 'group_name': row[5], 'group_department_id': row[6],
            'employee_id': int(row[7]), 'employee_name': row[8], 'city': row[9],
        }
        for row in cursor.fetchall()
    ]


def mark_chat(cursor, chat_id, employee_ids, day, state, error=None):
    """Итог письма группе Telegram — на каждого именинника в нём. Повтор той же пары за день ничего не меняет."""
    for employee_id in employee_ids:
        cursor.execute(
            """
            INSERT INTO birthday_notify_chat_sent (chat_id, employee_id, day, state, error)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (chat_id, employee_id, day) DO NOTHING
            """,
            (int(chat_id), int(employee_id), day, state, error),
        )


def cleanup(cursor, today):
    """Журналы старше KEEP_DAYS — не нужны ни повтору, ни экрану."""
    edge = today - timedelta(days=KEEP_DAYS)
    cursor.execute("DELETE FROM birthday_notify_sent WHERE day < %s", (edge,))
    removed = cursor.rowcount
    cursor.execute("DELETE FROM birthday_notify_chat_sent WHERE day < %s", (edge,))
    return removed + cursor.rowcount
