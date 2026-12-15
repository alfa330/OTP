"""SQL окна Syntony поверх готового курсора. Ни Flask, ни сети.

Время — наивное время Алматы, как в остальных таблицах портала этого года
(schema._NOW). Наружу оно уходит строкой ISO без пояса.
"""

from . import rules
from .schema import _NOW

_WORKING = "COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')"

# Глава ДЕЙСТВУЮЩЕГО отдела: по нему правило QR отличает руководителя от рядового
# (назначение главой заменяет базовую роль — так считает весь портал).
_IS_HEAD = """EXISTS (SELECT 1 FROM departments hd
                      WHERE hd.head_user_id = u.id AND COALESCE(hd.is_active, TRUE))"""

# Отдел и модель расчёта направления человека. Отдел нужен разделам окна: оператору СЗоВ «Заявок
# Syntony» нет (access.can_open_leads), «Чаты» с 11.12.2026 открыты и ему.
_ACCESS_CONTEXT_SQL = """
    SELECT u.name, u.role, u.status, {is_head},
           (a.user_id IS NOT NULL), COALESCE(a.email, ''), COALESCE(a.link_state, ''),
           lower(COALESCE(d.code, '')), lower(COALESCE(dr.calculation_model_code, ''))
      FROM users u
      LEFT JOIN syntony_window_access a ON a.user_id = u.id
      LEFT JOIN departments d ON d.id = u.department_id
      LEFT JOIN directions dr ON dr.id = u.direction_id
     WHERE u.id = %s
""".format(is_head=_IS_HEAD)


def load_access_context(cursor, user_id):
    """Профиль и строка доступа одним запросом. None — учётки нет."""
    cursor.execute(_ACCESS_CONTEXT_SQL, (int(user_id),))
    row = cursor.fetchone()
    if not row:
        return None
    return {
        'user_id': int(user_id),
        'name': row[0] or '',
        'role': str(row[1] or '').strip().lower(),
        'status': row[2],
        'is_head': bool(row[3]),
        'granted': bool(row[4]),
        'email': row[5] or '',
        'link_state': row[6] or '',
        'department_code': (row[7] if len(row) > 7 else '') or '',
        'direction_model': (row[8] if len(row) > 8 else '') or '',
    }


def conversation_phones(cursor, conversation_id):
    """Номера водителя этого диалога Syntony. Пусто — диалога нет или он без номера (OLX)."""
    cursor.execute("""
        SELECT contact_phone, CASE WHEN channel_type = 'whatsapp' THEN contact_external_id END
          FROM syntony_chat_conversations WHERE id = %s
    """, (conversation_id,))
    return [phone for phone in cursor.fetchone() or () if phone]


def _iso(value):
    return value.isoformat(timespec='seconds') if hasattr(value, 'isoformat') else None


_ITEM_SQL = """
    SELECT u.id, u.name, u.role, ({working}) AS working, d.name,
           a.email, a.granted_at, g.name, a.link_state, a.link_checked_at
      FROM syntony_window_access a
      JOIN users u ON u.id = a.user_id
      LEFT JOIN departments d ON d.id = u.department_id
      LEFT JOIN users g ON g.id = a.granted_by
""".format(working=_WORKING)


def _item(row):
    state = row[8] if row[8] in rules.LINK_STATES else rules.LINK_UNKNOWN
    return {
        'id': int(row[0]),
        'name': row[1] or '',
        'role': str(row[2] or '').strip().lower(),
        'working': bool(row[3]),
        'department': row[4] or '',
        'email': row[5] or '',
        'granted_at': _iso(row[6]),
        'granted_by': row[7] or '',
        'link_state': state,
        'link_checked_at': _iso(row[9]),
    }


def list_access(cursor):
    """Весь список доступа по алфавиту. Уволенные тоже: окно им уже не открыть, но
    строку видно, чтобы снять (и чтобы администратор Syntony снял связь у себя)."""
    cursor.execute(_ITEM_SQL + " ORDER BY lower(u.name), u.id")
    return [_item(row) for row in cursor.fetchall()]


def get_item(cursor, user_id):
    cursor.execute(_ITEM_SQL + " WHERE a.user_id = %s", (int(user_id),))
    row = cursor.fetchone()
    return _item(row) if row else None


def person(cursor, user_id):
    """Сотрудник для выдачи доступа: имя, работает ли, почта из карточки. None — нет учётки."""
    cursor.execute("""
        SELECT u.id, u.name, ({working}), COALESCE(u.email, '')
          FROM users u
         WHERE u.id = %s
    """.format(working=_WORKING), (int(user_id),))
    row = cursor.fetchone()
    if not row:
        return None
    return {'id': int(row[0]), 'name': row[1] or '', 'working': bool(row[2]),
            'card_email': rules.clean_email(row[3])}


def search_people(cursor, query, limit=30):
    """Кого можно добавить: работающие сотрудники, которых в списке ещё нет.

    card_email — рабочая почта из карточки сотрудника: окно предложит её как почту
    для Syntony, а человек, выдающий доступ, поправит, если учётная запись Syntony
    заведена на другой адрес.
    """
    text = ' '.join(str(query or '').split())
    params = {'limit': int(limit)}
    name_clause = ''
    if text:
        params['pattern'] = '%' + text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        name_clause = 'AND (u.name ILIKE %(pattern)s OR u.login ILIKE %(pattern)s)'
    cursor.execute("""
        SELECT u.id, u.name, d.name, COALESCE(u.email, '')
          FROM users u
          LEFT JOIN departments d ON d.id = u.department_id
         WHERE {working}
           AND NOT EXISTS (SELECT 1 FROM syntony_window_access a WHERE a.user_id = u.id)
           {name_clause}
         ORDER BY lower(u.name), u.id
         LIMIT %(limit)s
    """.format(working=_WORKING, name_clause=name_clause), params)
    return [{'id': int(row[0]), 'name': row[1] or '', 'department': row[2] or '',
             'card_email': rules.clean_email(row[3])}
            for row in cursor.fetchall()]


def email_owner(cursor, email, except_user_id):
    """Чья это почта в списке (кроме самого человека) — имя или None.

    Одна почта — один сотрудник Syntony: двух операторов iCORE на неё не связать.
    """
    if not email:
        return None
    cursor.execute("""
        SELECT u.name
          FROM syntony_window_access a
          JOIN users u ON u.id = a.user_id
         WHERE a.email = %s AND a.user_id <> %s
         LIMIT 1
    """, (email, int(except_user_id)))
    row = cursor.fetchone()
    return (row[0] or 'другого сотрудника') if row else None


def grant(cursor, user_id, email, actor_id):
    """Добавить человека в список. False — он там уже есть (строка не тронута)."""
    cursor.execute("""
        INSERT INTO syntony_window_access (user_id, email, granted_by)
        VALUES (%s, %s, %s)
        ON CONFLICT (user_id) DO NOTHING
        RETURNING user_id
    """, (int(user_id), email or '', int(actor_id) if actor_id is not None else None))
    return cursor.fetchone() is not None


def set_email(cursor, user_id, email):
    """Сменить почту. Вернёт None (человека нет в списке), False (та же) или True.

    Новая почта — новая личность для Syntony: прежний ответ о связи к ней не
    относится, поэтому состояние сбрасывается в «не спрашивали».
    """
    cursor.execute("SELECT email FROM syntony_window_access WHERE user_id = %s FOR UPDATE",
                   (int(user_id),))
    row = cursor.fetchone()
    if not row:
        return None
    if (row[0] or '') == (email or ''):
        return False
    cursor.execute("""
        UPDATE syntony_window_access
           SET email = %s, link_state = %s, link_checked_at = NULL
         WHERE user_id = %s
    """, (email or '', rules.LINK_UNKNOWN, int(user_id)))
    return True


def revoke(cursor, user_id):
    """Убрать из списка. Вернёт почту снятой строки или None, если строки не было."""
    cursor.execute("DELETE FROM syntony_window_access WHERE user_id = %s RETURNING email",
                   (int(user_id),))
    row = cursor.fetchone()
    return (row[0] or '') if row else None


def set_link_state(cursor, user_id, state):
    """Записать, что Syntony ответила о связи. Строки нет (доступ успели снять) — молча."""
    cursor.execute("""
        UPDATE syntony_window_access
           SET link_state = %s, link_checked_at = {now}
         WHERE user_id = %s
    """.format(now=_NOW), (state, int(user_id)))
    return cursor.rowcount > 0


# ── Сторож автодобавления (autogrant.py) ──────────────────────────────────────

def new_staff(cursor, department_codes, limit):
    """Работающие сотрудники отделов department_codes, которых нет в списке и кого из него
    ни разу не убирали (снятие — решение супер-админа, сторож его не отменяет).

    [{'id', 'name', 'card_email'}] по возрастанию id; card_email — рабочая почта карточки
    (users.email; личная почта сюда не попадает), уже в одном виде или ''.
    """
    cursor.execute("""
        SELECT u.id, u.name, COALESCE(u.email, '')
          FROM users u
          JOIN departments d ON d.id = u.department_id
         WHERE lower(d.code) = ANY(%s)
           AND {working}
           AND NOT EXISTS (SELECT 1 FROM syntony_window_access a WHERE a.user_id = u.id)
           AND NOT EXISTS (SELECT 1 FROM syntony_window_access_log l
                            WHERE l.user_id = u.id AND l.action = 'revoke')
         ORDER BY u.id
         LIMIT %s
    """.format(working=_WORKING), ([str(code).lower() for code in department_codes], int(limit)))
    return [{'id': int(row[0]), 'name': row[1] or '', 'card_email': rules.clean_email(row[2])}
            for row in cursor.fetchall()]


def new_marketing_staff(cursor, scan=500):
    """Кандидаты «Маркетинга» в список: работающие сотрудники отдела 'marketing' и глава
    отдела, которых нет в списке и кого из него ни разу не убирали — как в new_staff.

    Окно им выдаёт не отдел целиком, а должность (таблица владельца 08.12.2026:
    глава, таргетолог, контекстолог), поэтому строки несут то, по чему её узнаёт
    common/marketing_access.position_of, а отбор делает сторож (autogrant).
    [{'id', 'name', 'card_email', 'role', 'department_code', 'job_title', 'status',
      'headed_codes'}] по возрастанию id. Предел scan — страховка, а не порция: отбор по
    должности идёт после выборки, и порция сторожа (BATCH) отсчитывается уже от отобранных —
    иначе SMM и видеограф, которым окно не положено, занимали бы её каждый прогон.
    """
    cursor.execute("""
        SELECT u.id, u.name, COALESCE(u.email, ''), u.role, lower(d.code), u.job_title, u.status,
               COALESCE((SELECT array_agg(lower(hd.code)) FROM departments hd
                          WHERE hd.head_user_id = u.id AND COALESCE(hd.is_active, TRUE)
                            AND hd.code IS NOT NULL), '{{}}')
          FROM users u
          LEFT JOIN departments d ON d.id = u.department_id
         WHERE (lower(d.code) = %s
                OR EXISTS (SELECT 1 FROM departments md
                            WHERE md.head_user_id = u.id AND lower(md.code) = %s
                              AND COALESCE(md.is_active, TRUE)))
           AND {working}
           AND NOT EXISTS (SELECT 1 FROM syntony_window_access a WHERE a.user_id = u.id)
           AND NOT EXISTS (SELECT 1 FROM syntony_window_access_log l
                            WHERE l.user_id = u.id AND l.action = 'revoke')
         ORDER BY u.id
         LIMIT %s
    """.format(working=_WORKING), ('marketing', 'marketing', int(scan)))
    return [{'id': int(row[0]), 'name': row[1] or '', 'card_email': rules.clean_email(row[2]),
             'role': row[3], 'department_code': row[4], 'job_title': row[5], 'status': row[6],
             'headed_codes': list(row[7] or [])}
            for row in cursor.fetchall()]


def rows_awaiting_card_email(cursor, limit):
    """Строки списка без почты, чей работающий сотрудник уже записан в карточке с почтой.

    [{'id', 'name', 'card_email'}]; card_email — в одном виде, негодные адреса отброшены.
    """
    # Предел — после отбора годных: строки с негодной почтой в карточке не должны занимать
    # места годных (их не больше нескольких десятков — список целиком невелик).
    cursor.execute("""
        SELECT a.user_id, u.name, u.email
          FROM syntony_window_access a
          JOIN users u ON u.id = a.user_id
         WHERE a.email = ''
           AND btrim(COALESCE(u.email, '')) <> ''
           AND {working}
         ORDER BY a.user_id
    """.format(working=_WORKING))
    rows = [{'id': int(row[0]), 'name': row[1] or '', 'card_email': rules.clean_email(row[2])}
            for row in cursor.fetchall()]
    return [row for row in rows if row['card_email']][:int(limit)]


def fill_empty_email(cursor, user_id, email):
    """Почта в ПУСТУЮ строку списка (сторож). True — подставлена; у строки уже есть почта или
    строки нет — False, ничего не тронуто: вписанное руками сторож не перетирает, даже если
    супер-админ успел вписать почту между отбором и записью. Ответ Syntony о связи
    сбрасывается, как у set_email: новая почта — новая личность для Syntony."""
    cursor.execute("""
        UPDATE syntony_window_access
           SET email = %s, link_state = %s, link_checked_at = NULL
         WHERE user_id = %s AND email = ''
        RETURNING user_id
    """, (email, rules.LINK_UNKNOWN, int(user_id)))
    return cursor.fetchone() is not None


def unregistered(cursor, limit):
    """id работающих людей из списка, о чьей связи Syntony ещё ни разу не ответила.

    Сюда попадают и добавленные сторожем, и те, кому сменили почту (set_email сбрасывает
    ответ), и те, за кого запись у Syntony не прошла из-за сбоя."""
    cursor.execute("""
        SELECT a.user_id
          FROM syntony_window_access a
          JOIN users u ON u.id = a.user_id
         WHERE a.link_state = %s
           AND {working}
         ORDER BY a.granted_at, a.user_id
         LIMIT %s
    """.format(working=_WORKING), (rules.LINK_UNKNOWN, int(limit)))
    return [int(row[0]) for row in cursor.fetchall()]


def stale_not_linked(cursor, older_than_seconds, limit):
    """id работающих людей из списка, о ком Syntony ответила «не связан» раньше, чем
    older_than_seconds назад (или время ответа неизвестно). Давние — первыми.

    Связывает оператора администратор Syntony у себя и нам об этом не сообщает: узнать можно,
    только спросив снова. Пока спрашивали лишь тогда, когда человек сам открывал окно, в
    «Доступе» неделями висело «Ждёт связи» у уже связанных (20.11.2026 Syntony насчитала
    34 связанных в одном своём отделе, а в нашем списке связанных было 16)."""
    cursor.execute("""
        SELECT a.user_id
          FROM syntony_window_access a
          JOIN users u ON u.id = a.user_id
         WHERE a.link_state = %s
           AND (a.link_checked_at IS NULL
                OR a.link_checked_at < {now} - %s * INTERVAL '1 second')
           AND {working}
         ORDER BY a.link_checked_at NULLS FIRST, a.user_id
         LIMIT %s
    """.format(now=_NOW, working=_WORKING),
        (rules.LINK_NOT_LINKED, int(older_than_seconds), int(limit)))
    return [int(row[0]) for row in cursor.fetchall()]


def log(cursor, action, *, user_id, user_name, email, actor_id, actor_name):
    cursor.execute("""
        INSERT INTO syntony_window_access_log (action, user_id, user_name, email, actor_id, actor_name)
        VALUES (%s, %s, %s, %s, %s, %s)
    """, (action, int(user_id), (user_name or '')[:255], (email or '')[:255],
          int(actor_id) if actor_id is not None else None, (actor_name or '')[:255]))
