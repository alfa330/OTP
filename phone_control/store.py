# -*- coding: utf-8 -*-
"""SQL пульса телефона. Каждая функция получает курсор: транзакцию держит вызывающий.

Время — часы базы (NOW()), а не процесса: подов несколько, и «на связи» должно считаться одними часами
для всех (память процесса на проде врёт — у /api несколько процессов)."""

from . import rules

_DEVICE_COLUMNS = ('id', 'user_id', 'device_id', 'machine', 'win_user', 'phone_version', 'session_id', 'status',
                   'statuses', 'in_call', 'first_seen_at', 'last_seen_at', 'claimed_at', 'superseded_at',
                   'superseded_by', 'logged_out_at')
_COMMAND_COLUMNS = ('id', 'user_id', 'device_id', 'kind', 'status', 'created_by', 'created_at', 'expires_at',
                    'delivered_at', 'done_at', 'result', 'result_text')
_DEVICE_SELECT = ', '.join(_DEVICE_COLUMNS)
_COMMAND_SELECT = ', '.join(_COMMAND_COLUMNS)


def _device_row(row):
    if not row:
        return None
    item = dict(zip(_DEVICE_COLUMNS, row))
    item['statuses'] = [code for code in str(item.get('statuses') or '').split(',') if code]
    return item


def _command_row(row):
    return dict(zip(_COMMAND_COLUMNS, row)) if row else None


def db_now(cursor):
    cursor.execute('SELECT NOW()')
    return cursor.fetchone()[0]


def device(cursor, user_id, device_id):
    cursor.execute('SELECT ' + _DEVICE_SELECT + ' FROM icore_phone_devices WHERE user_id = %s AND device_id = %s',
                   (int(user_id), str(device_id)))
    return _device_row(cursor.fetchone())


def _live_rival(cursor, user_id, device_id, online_sec):
    """Другой рабочий компьютер оператора, который сейчас на связи (имя машины), или None."""
    cursor.execute(
        """
        SELECT machine FROM icore_phone_devices
         WHERE user_id = %s AND device_id <> %s
           AND claimed_at IS NOT NULL AND superseded_at IS NULL AND logged_out_at IS NULL
           AND last_seen_at > NOW() - make_interval(secs => %s)
         ORDER BY last_seen_at DESC
         LIMIT 1
        """,
        (int(user_id), device_id, int(online_sec)))
    row = cursor.fetchone()
    return (row[0] or '?') if row else None


def beat(cursor, *, user_id, device_id, machine, win_user, version, session_id, status, statuses, in_call,
         claim=None, bye=False, exclusive=True, online_sec=rules.ONLINE_MIN_SEC):
    """Записать пульс компьютера. → {'device': строка, 'superseded': [вытесненные компьютеры], 'lost': машина}.

    claim — первый пульс после входа или запуска (rules.CLAIMS): компьютер становится рабочим, все прочие
    рабочие компьютеры оператора — вытесненными, а невыполненные команды — отменёнными (их отдавали прошлому
    сеансу: «выйти», доставленное новому входу, выкинуло бы оператора сразу после входа). Заявка resume
    (телефон перезапустился сам) уступает рабочему компьютеру на связи: тогда вытесняется сама ('lost').
    Заявки одного оператора идут по очереди (рекомендательная блокировка на оператора): из двух компьютеров,
    запущенных разом, рабочим остаётся заявивший последним.
    exclusive=False — рубильник «один компьютер» выключен: заявка никого не вытесняет.
    bye — телефон вышел из аккаунта или закрывается: компьютер больше не рабочий."""
    user_id = int(user_id)
    lost = None
    if claim:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext('icore_phone_claim'), %s)", (user_id,))
        if claim == rules.CLAIM_RESUME and exclusive:
            lost = _live_rival(cursor, user_id, device_id, online_sec)
    cursor.execute(
        """
        INSERT INTO icore_phone_devices
            (user_id, device_id, machine, win_user, phone_version, session_id, status, statuses, in_call,
             first_seen_at, last_seen_at, claimed_at, logged_out_at)
        VALUES (%(user_id)s, %(device_id)s, %(machine)s, %(win_user)s, %(version)s, %(session_id)s, %(status)s,
                %(statuses)s, %(in_call)s, NOW(), NOW(),
                CASE WHEN %(claim)s THEN NOW() END, CASE WHEN %(bye)s THEN NOW() END)
        ON CONFLICT (user_id, device_id) DO UPDATE SET
            machine = EXCLUDED.machine,
            win_user = EXCLUDED.win_user,
            phone_version = EXCLUDED.phone_version,
            session_id = EXCLUDED.session_id,
            status = EXCLUDED.status,
            statuses = EXCLUDED.statuses,
            in_call = EXCLUDED.in_call,
            last_seen_at = NOW(),
            claimed_at = CASE WHEN %(claim)s THEN NOW() ELSE icore_phone_devices.claimed_at END,
            superseded_at = CASE WHEN %(lost)s IS NOT NULL THEN NOW()
                                 WHEN %(claim)s THEN NULL
                                 ELSE icore_phone_devices.superseded_at END,
            superseded_by = CASE WHEN %(lost)s IS NOT NULL THEN %(lost)s
                                 WHEN %(claim)s THEN ''
                                 ELSE icore_phone_devices.superseded_by END,
            logged_out_at = CASE WHEN %(bye)s THEN NOW()
                                 WHEN %(claim)s THEN NULL
                                 ELSE icore_phone_devices.logged_out_at END
        RETURNING """ + _DEVICE_SELECT,
        {
            'user_id': user_id, 'device_id': device_id, 'machine': machine, 'win_user': win_user,
            'version': version, 'session_id': session_id, 'status': status, 'statuses': ','.join(statuses or []),
            'in_call': bool(in_call), 'claim': bool(claim), 'bye': bool(bye), 'lost': lost,
        })
    row = _device_row(cursor.fetchone())
    if lost is not None and row is not None and row.get('superseded_at') is None:
        # Новый компьютер (вставка, а не обновление): вытеснение ставим отдельно — в VALUES его нет.
        cursor.execute(
            'UPDATE icore_phone_devices SET superseded_at = NOW(), superseded_by = %s WHERE id = %s RETURNING '
            + _DEVICE_SELECT, (lost, row['id']))
        row = _device_row(cursor.fetchone())
    superseded = []
    if claim and lost is None and exclusive:
        cursor.execute(
            """
            UPDATE icore_phone_devices
               SET superseded_at = NOW(), superseded_by = %s
             WHERE user_id = %s AND device_id <> %s
               AND claimed_at IS NOT NULL AND superseded_at IS NULL AND logged_out_at IS NULL
            RETURNING """ + _DEVICE_SELECT,
            (machine or '', user_id, device_id))
        superseded = [_device_row(r) for r in cursor.fetchall()]
    if claim and lost is None:
        cursor.execute(
            """
            UPDATE icore_phone_commands
               SET done_at = NOW(), result = %s,
                   result_text = 'Оператор заново вошёл в телефон — команда отменена'
             WHERE user_id = %s AND done_at IS NULL
            """,
            (rules.RESULT_SUPERSEDED, user_id))
    return {'device': row, 'superseded': superseded, 'lost': lost}


def apply_acks(cursor, user_id, acks):
    """Ответы телефона на команды. Только открытые команды этого же оператора."""
    done = 0
    for command_id, ok, text in acks or []:
        cursor.execute(
            """
            UPDATE icore_phone_commands
               SET done_at = NOW(), result = %s, result_text = %s
             WHERE id = %s AND user_id = %s AND done_at IS NULL
            """,
            (rules.RESULT_OK if ok else rules.RESULT_REJECTED, text or '', int(command_id), int(user_id)))
        done += cursor.rowcount or 0
    return done


def expire_commands(cursor, user_id):
    cursor.execute(
        """
        UPDATE icore_phone_commands
           SET done_at = NOW(), result = %s,
               result_text = CASE WHEN delivered_at IS NULL THEN 'Телефон не вышел на связь'
                                  ELSE 'Телефон не подтвердил исполнение' END
         WHERE user_id = %s AND done_at IS NULL AND expires_at <= NOW()
        """,
        (rules.RESULT_EXPIRED, int(user_id)))
    return cursor.rowcount or 0


def take_commands(cursor, user_id, device_id):
    """Команды для этого компьютера: ещё не отданные, не просроченные. Отдаются один раз — повторная выдача
    после потерянного ответа исполнила бы «выйти» дважды (второй раз — уже после нового входа)."""
    expire_commands(cursor, user_id)
    cursor.execute(
        """
        UPDATE icore_phone_commands
           SET delivered_at = NOW(), device_id = %s
         WHERE user_id = %s AND done_at IS NULL AND delivered_at IS NULL
           AND (device_id = %s OR device_id = '')
        RETURNING """ + _COMMAND_SELECT,
        (device_id, int(user_id), device_id))
    return sorted((_command_row(r) for r in cursor.fetchall()), key=lambda c: c['id'])


def create_command(cursor, *, user_id, device_id, kind, status, created_by, ttl_sec):
    """Новая команда. Прежние открытые команды того же оператора отменяются: действует последнее
    распоряжение (руководитель передумал и нажал другой статус)."""
    cursor.execute(
        """
        UPDATE icore_phone_commands
           SET done_at = NOW(), result = %s, result_text = 'Заменена новой командой'
         WHERE user_id = %s AND done_at IS NULL
        """,
        (rules.RESULT_CANCELLED, int(user_id)))
    cursor.execute(
        """
        INSERT INTO icore_phone_commands (user_id, device_id, kind, status, created_by, created_at, expires_at)
        VALUES (%s, %s, %s, %s, %s, NOW(), NOW() + make_interval(secs => %s))
        RETURNING """ + _COMMAND_SELECT,
        (int(user_id), device_id or '', kind, status or '', created_by, int(ttl_sec)))
    return _command_row(cursor.fetchone())


def command(cursor, command_id):
    cursor.execute('SELECT ' + _COMMAND_SELECT + ' FROM icore_phone_commands WHERE id = %s', (int(command_id),))
    return _command_row(cursor.fetchone())


def devices_for(cursor, user_ids):
    """Компьютеры операторов за последние сутки: {user_id: [строки]}."""
    ids = sorted({int(u) for u in (user_ids or [])})
    if not ids:
        return {}
    cursor.execute(
        'SELECT ' + _DEVICE_SELECT + """
          FROM icore_phone_devices
         WHERE user_id = ANY(%s) AND last_seen_at > NOW() - INTERVAL '1 day'
         ORDER BY last_seen_at DESC
        """,
        (ids,))
    out = {}
    for row in cursor.fetchall():
        item = _device_row(row)
        out.setdefault(item['user_id'], []).append(item)
    return out


def user_names(cursor, user_ids):
    ids = sorted({int(u) for u in (user_ids or []) if u})
    if not ids:
        return {}
    cursor.execute('SELECT id, name FROM users WHERE id = ANY(%s)', (ids,))
    return {row[0]: str(row[1] or '').strip() for row in cursor.fetchall()}


def last_commands(cursor, user_ids):
    """Последняя команда каждого оператора за полчаса — чтобы руководитель видел, чем кончилось."""
    ids = sorted({int(u) for u in (user_ids or [])})
    if not ids:
        return {}
    cursor.execute(
        'SELECT DISTINCT ON (user_id) ' + _COMMAND_SELECT + """
          FROM icore_phone_commands
         WHERE user_id = ANY(%s) AND created_at > NOW() - INTERVAL '30 minutes'
         ORDER BY user_id, id DESC
        """,
        (ids,))
    return {row[1]: _command_row(row) for row in cursor.fetchall()}
