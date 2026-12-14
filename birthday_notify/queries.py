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
    работает и привязал Telegram, группа активна. Именинник — оператор или СВ группы, чьё членство покрывает этот
    день; не стажёр, не уволен и не сам подписчик. Что подписчик вправе видеть, решает rules.visible — правило
    отдела живёт в bot_schedule2, в SQL его не дублируем."""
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
        WHERE r.telegram_id IS NOT NULL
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


def cleanup(cursor, today):
    """Журнал старше KEEP_DAYS — не нужен ни повтору, ни экрану."""
    cursor.execute("DELETE FROM birthday_notify_sent WHERE day < %s", (today - timedelta(days=KEEP_DAYS),))
    return cursor.rowcount
