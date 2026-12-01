# -*- coding: utf-8 -*-
"""SQL журнала телефона: весь запросный текст пакета живёт здесь.

Пишет одну свою таблицу (icore_phone_diag_chunks), читает users и departments — только имена для списка.
Кириллицу в SQL не сравниваем (LOWER/ILIKE зависят от локали базы, в «C» её не трогают — см.
phone_liveness/store.py): поиск по ФИО делает Python над коротким списком телефонов с выгрузками.
"""


def insert_chunk(cursor, *, user_id, machine, win_user, version, file_name, file_id, file_offset,
                 raw_bytes, first_at, last_at, body_sealed):
    """True — кусок записан; False — такой уже есть (повтор того же куска с той же машины).

    body_sealed — уже зашифрованное тело (crypto.seal): открытого журнала в базе не бывает."""
    cursor.execute(
        """
        INSERT INTO icore_phone_diag_chunks
            (user_id, machine, win_user, phone_version, file_name, file_id, file_offset,
             raw_bytes, first_line_at, last_line_at, body_sealed)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (machine, file_id, file_offset) WHERE file_id <> '' DO NOTHING
        RETURNING id
        """,
        (int(user_id), machine, win_user, version, file_name, file_id, int(file_offset),
         int(raw_bytes), first_at, last_at, body_sealed),
    )
    return cursor.fetchone() is not None


def log_access(cursor, *, admin_id, user_id, start, end, view, lines):
    """Суперадмин скачал журнал сотрудника: кто, чей, за какое окно, целиком или без SIP."""
    cursor.execute(
        """
        INSERT INTO icore_phone_diag_access (admin_id, user_id, window_start, window_end, view, lines)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (int(admin_id), int(user_id), start, end, str(view), int(lines)),
    )


def piece_length(cursor, machine, file_id, file_offset):
    """Сырой размер уже записанного куска с этой машины, из этого файла и с этого смещения; None — нет такого."""
    cursor.execute(
        """
        SELECT raw_bytes FROM icore_phone_diag_chunks
        WHERE machine = %s AND file_id = %s AND file_offset = %s AND file_id <> ''
        """,
        (machine, file_id, int(file_offset)),
    )
    row = cursor.fetchone()
    return int(row[0]) if row else None


def previous_line_at(cursor, machine, file_id, file_offset):
    """Время последней строки предыдущего куска того же файла — для куска из одних продолжений дампа."""
    cursor.execute(
        """
        SELECT last_line_at FROM icore_phone_diag_chunks
        WHERE machine = %s AND file_id = %s AND file_offset < %s AND file_id <> '' AND last_line_at IS NOT NULL
        ORDER BY file_offset DESC LIMIT 1
        """,
        (machine, file_id, int(file_offset)),
    )
    row = cursor.fetchone()
    return row[0] if row else None


def received_bytes_since(cursor, user_id, hours=24):
    """Сколько сырых байт журнала сотрудник прислал за последние часы — для суточного потолка."""
    cursor.execute(
        """
        SELECT COALESCE(SUM(raw_bytes), 0) FROM icore_phone_diag_chunks
        WHERE user_id = %s AND received_at >= NOW() - make_interval(hours => %s)
        """,
        (int(user_id), int(hours)),
    )
    return int(cursor.fetchone()[0] or 0)


def prune(cursor, retention_days):
    """Удалить куски старше срока хранения. Возвращает число удалённых строк."""
    cursor.execute(
        "DELETE FROM icore_phone_diag_chunks WHERE received_at < NOW() - make_interval(days => %s)",
        (int(retention_days),),
    )
    return cursor.rowcount or 0


def phones(cursor, since_days):
    """Сотрудники, чьи телефоны присылали журнал за последние сутки: последнее — машина, версия, время."""
    cursor.execute(
        """
        SELECT c.user_id, u.name, u.login, u.sip_number, dep.name,
               MAX(c.received_at), MAX(c.last_line_at),
               (ARRAY_AGG(c.machine ORDER BY c.id DESC))[1],
               (ARRAY_AGG(c.win_user ORDER BY c.id DESC))[1],
               (ARRAY_AGG(c.phone_version ORDER BY c.id DESC))[1],
               COALESCE(SUM(c.raw_bytes), 0)
        FROM icore_phone_diag_chunks c
        LEFT JOIN users u ON u.id = c.user_id
        LEFT JOIN departments dep ON dep.id = u.department_id
        WHERE c.received_at >= NOW() - make_interval(days => %s)
        GROUP BY c.user_id, u.name, u.login, u.sip_number, dep.name
        ORDER BY MAX(c.received_at) DESC
        """,
        (int(since_days),),
    )
    return [
        {
            'user_id': int(row[0]), 'name': row[1] or '', 'login': row[2] or '',
            'sip_number': (row[3] or '').strip(), 'department': row[4] or '',
            'last_received_at': row[5], 'last_line_at': row[6], 'machine': row[7] or '',
            'win_user': row[8] or '', 'version': row[9] or '', 'raw_bytes': int(row[10] or 0),
        }
        for row in cursor.fetchall()
    ]


def find_users(cursor, *, user_id=None, sip=None, login=None):
    """Сотрудники по id, номеру SIP или логину: [{'id', 'name', 'login', 'sip_number', 'status'}].

    У одного номера SIP бывает несколько учёток (уволенный и новый на том же месте) — решает вызывающий."""
    if user_id is not None:
        cursor.execute("SELECT id, name, login, sip_number, status FROM users WHERE id = %s", (int(user_id),))
    elif sip:
        cursor.execute(
            "SELECT id, name, login, sip_number, status FROM users WHERE TRIM(COALESCE(sip_number, '')) = %s",
            (str(sip).strip(),),
        )
    elif login:
        # Логины латиницей: LOWER здесь от локали не зависит.
        cursor.execute(
            "SELECT id, name, login, sip_number, status FROM users WHERE LOWER(login) = LOWER(%s)",
            (str(login).strip(),),
        )
    else:
        return []
    return [
        {'id': int(row[0]), 'name': row[1] or '', 'login': row[2] or '',
         'sip_number': (row[3] or '').strip(), 'status': row[4] or ''}
        for row in cursor.fetchall()
    ]


def last_upload_by_user(cursor, user_ids):
    """{user_id: последний received_at} — чтобы из нескольких учёток одного номера взять ту, чей телефон шлёт."""
    ids = sorted({int(v) for v in (user_ids or [])})
    if not ids:
        return {}
    cursor.execute(
        """
        SELECT user_id, MAX(received_at) FROM icore_phone_diag_chunks
        WHERE user_id = ANY(%s) GROUP BY user_id
        """,
        (ids,),
    )
    return {int(row[0]): row[1] for row in cursor.fetchall()}


def days(cursor, user_id):
    """Дни, за которые у сотрудника есть журнал: строки, размер, первая и последняя строка, машины."""
    cursor.execute(
        """
        SELECT last_line_at::date, COUNT(*), COALESCE(SUM(raw_bytes), 0),
               MIN(first_line_at), MAX(last_line_at),
               ARRAY_AGG(DISTINCT machine), ARRAY_AGG(DISTINCT phone_version)
        FROM icore_phone_diag_chunks
        WHERE user_id = %s AND last_line_at IS NOT NULL
        GROUP BY 1 ORDER BY 1 DESC
        """,
        (int(user_id),),
    )
    return [
        {
            'date': row[0].isoformat(), 'chunks': int(row[1]), 'raw_bytes': int(row[2] or 0),
            'first_line_at': row[3], 'last_line_at': row[4],
            'machines': sorted(m for m in (row[5] or []) if m),
            'versions': sorted(v for v in (row[6] or []) if v),
        }
        for row in cursor.fetchall()
    ]


def chunks_between(cursor, user_id, start, end):
    """Куски, задевающие окно [start, end), по машинам и по порядку внутри файла.

    Порядок — машина, затем время первой строки и смещение: журнал каждой машины идёт сплошным
    куском, хвост прошлого файла (после ротации) встаёт раньше начала нового."""
    cursor.execute(
        """
        SELECT machine, win_user, phone_version, file_id, file_offset, raw_bytes, first_line_at, body_sealed
        FROM icore_phone_diag_chunks
        WHERE user_id = %s AND last_line_at >= %s AND first_line_at < %s
        ORDER BY machine, first_line_at, file_offset, id
        """,
        (int(user_id), start, end),
    )
    return [
        {'machine': row[0] or '', 'win_user': row[1] or '', 'version': row[2] or '', 'file_id': row[3] or '',
         'file_offset': int(row[4] or 0), 'raw_bytes': int(row[5] or 0), 'first_line_at': row[6],
         'body_sealed': row[7]}
        for row in cursor.fetchall()
    ]
