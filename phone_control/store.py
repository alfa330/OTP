# -*- coding: utf-8 -*-
"""SQL связи телефона с сервером. Каждая функция получает курсор: транзакцию держит вызывающий.

Время — часы базы (NOW()), а не процесса: подов несколько, и «на связи» должно считаться одними часами
для всех (память процесса на проде врёт — у /api несколько процессов).

Тычки живого канала (live.notify) уходят из тех же транзакций, что и то, о чём они: команда записана —
тычок её компьютеру; вход вытеснил другие компьютеры — тычок им. NOTIFY доставляется при коммите, поэтому
телефон, спросивший по тычку, всегда видит записанное."""

from . import live, rules

_DEVICE_COLUMNS = ('id', 'user_id', 'device_id', 'machine', 'win_user', 'phone_version', 'session_id', 'status',
                   'statuses', 'in_call', 'first_seen_at', 'last_seen_at', 'claimed_at', 'superseded_at',
                   'superseded_by', 'logged_out_at', 'stream_id', 'stream_at', 'stream_closed_at', 'reassert_at')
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


def _live_rival(cursor, user_id, device_id, poll_sec, since=None):
    """Другой рабочий компьютер оператора, который сейчас на связи (строка), или None. «На связи» — то же
    правило, что видит руководитель (rules.is_online): одни часы базы, одна формула.

    since — заявка самого перезапускающегося компьютера, если он и так рабочий: тогда уступать только тому, кто
    заявил ПОЗЖЕ. Двух рабочих компьютеров обычно не бывает, но рубильники (ICORE_PHONE_CONTROL,
    ICORE_PHONE_SINGLE_DEVICE) их допускают, и после включения перезапуск того, за которым оператор сидит, не должен
    уступать забытому (разбор 03.12.2026)."""
    cursor.execute(
        'SELECT NOW(), ' + _DEVICE_SELECT + """
          FROM icore_phone_devices
         WHERE user_id = %s AND device_id <> %s
           AND claimed_at IS NOT NULL AND superseded_at IS NULL AND logged_out_at IS NULL
         ORDER BY last_seen_at DESC
        """,
        (int(user_id), device_id))
    for row in cursor.fetchall():
        rival = _device_row(row[1:])
        if since is not None and rival.get('claimed_at') is not None and rival['claimed_at'] <= since:
            continue
        if rules.is_online(rival, row[0], poll_sec):
            return rival
    return None


def _ask_reassert(cursor, user_id, device_ids):
    """Рабочему компьютеру — повторить регистрацию линии и статус: другой компьютер оператора только что их
    трогал (проснулся вытесненным и зарегистрировался, перезапуск уступил после старта). Регистрация линии и
    presence у сотрудника общие на все компьютеры, и уходящий своим выходом снял бы их с рабочего (разбор
    03.12.2026). Тычок — сразу; не чаще раза в минуту на компьютер."""
    ids = [d for d in (device_ids or []) if d]
    if not ids:
        return []
    cursor.execute(
        """
        UPDATE icore_phone_devices SET reassert_at = NOW()
         WHERE user_id = %s AND device_id = ANY(%s)
           AND (reassert_at IS NULL OR reassert_at < NOW() - INTERVAL '1 minute')
        RETURNING device_id
        """,
        (int(user_id), ids))
    marked = [row[0] for row in cursor.fetchall()]
    if marked:
        live.notify(cursor, user_id, marked)
    return marked


def sync(cursor, *, user_id, device_id, machine, win_user, version, session_id, status, statuses, in_call,
         claim=None, bye=False, exclusive=True, poll_sec=rules.POLL_DEFAULT_SEC):
    """Записать сверку компьютера. → {'device': строка, 'superseded': [вытесненные компьютеры], 'lost': машина}.

    claim — первая сверка после входа или запуска (rules.CLAIMS): компьютер становится рабочим, все прочие
    рабочие компьютеры оператора — вытесненными (и получают тычок канала — узнают сразу), а невыполненные
    команды — отменёнными (их отдавали прошлому сеансу: «выйти», доставленное новому входу, выкинуло бы
    оператора сразу после входа). Заявка resume (телефон перезапустился сам) уступает рабочему компьютеру на
    связи: тогда вытесняется сама ('lost'). Заявки одного оператора идут по очереди (рекомендательная
    блокировка на оператора): из двух компьютеров, запущенных разом, рабочим остаётся заявивший последним.
    exclusive=False — рубильник «один компьютер» выключен: заявка никого не вытесняет.
    bye — телефон вышел из аккаунта или закрывается: компьютер больше не рабочий."""
    user_id = int(user_id)
    lost = None
    rival = None
    keep_claimed_at = False
    if claim:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext('icore_phone_claim'), %s)", (user_id,))
        if claim == rules.CLAIM_RESUME and exclusive:
            # Перезапуск того, кто и так рабочий, уступает только более поздней заявке и свою не освежает: иначе
            # забытый компьютер своим перезапуском обгонял бы тот, за которым оператор сидит.
            mine = device(cursor, user_id, device_id)
            since = mine['claimed_at'] if rules.is_active(mine) else None
            keep_claimed_at = since is not None
            rival = _live_rival(cursor, user_id, device_id, poll_sec, since=since)
            lost = (rival.get('machine') or '?') if rival else None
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
            claimed_at = CASE WHEN %(claim)s AND NOT %(keep_claimed_at)s THEN NOW()
                              ELSE icore_phone_devices.claimed_at END,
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
            'keep_claimed_at': keep_claimed_at,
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
        if superseded:
            # Вытесненные узнают сразу: поток будит телефон, тот сверяется и выходит.
            live.notify(cursor, user_id, [d['device_id'] for d in superseded])
    if claim and lost is None:
        # Просроченные — «просрочено», а не «отменено входом»; отданные телефону ждут своего ответа (или
        # срока): их исполнение уже случилось, и журнал не должен говорить «отменена» (разбор 03.12.2026).
        expire_commands(cursor, user_id)
        cursor.execute(
            """
            UPDATE icore_phone_commands
               SET done_at = NOW(), result = %s,
                   result_text = 'Оператор заново вошёл в телефон — команда отменена'
             WHERE user_id = %s AND done_at IS NULL AND delivered_at IS NULL
            """,
            (rules.RESULT_SUPERSEDED, user_id))
    if rival is not None:
        # Перезапуск уступил рабочему компьютеру — но до сверки уже успел зарегистрировать линию.
        _ask_reassert(cursor, user_id, [rival['device_id']])
    elif row is not None and row.get('superseded_at') is not None and not claim and exclusive:
        # Вытесненный компьютер вышел на связь (проснулся, вернулась сеть): до этой сверки он мог занять
        # общую линию и presence. Рабочим — повторить своё. И прощание (bye) тоже: телефон, узнавший о
        # вытеснении, уходит тихо и прощания не шлёт — значит, это был обычный выход того, кто НЕ знал, и он только
        # что снял общую регистрацию, поставил «Неактивен» и вышел из FOP2 (разбор 03.12.2026).
        cursor.execute(
            """
            SELECT device_id FROM icore_phone_devices
             WHERE user_id = %s AND device_id <> %s
               AND claimed_at IS NOT NULL AND superseded_at IS NULL AND logged_out_at IS NULL
            """,
            (user_id, device_id))
        _ask_reassert(cursor, user_id, [r[0] for r in cursor.fetchall()])
    reassert = False
    if (row is not None and row.get('reassert_at') is not None and row.get('superseded_at') is None
            and row.get('logged_out_at') is None and not bye):
        reassert = True
        cursor.execute('UPDATE icore_phone_devices SET reassert_at = NULL WHERE id = %s', (row['id'],))
    return {'device': row, 'superseded': superseded, 'lost': lost, 'reassert': reassert}


def stream_open(cursor, user_id, device_id, stream_id):
    """Поток компьютера открыт → {'known': знаком ли компьютер, 'sync': сверку телефону сразу}.

    Сверка сразу — если компьютер ещё не сверялся (первым открылся поток), уже вытеснен, его ждёт команда или
    просьба повторить регистрацию (reassert): тычок мог прийти, пока потока не было (переподключение раз в 10
    минут, перезапуск пода, обрыв). Иначе — тишина."""
    cursor.execute(
        """
        UPDATE icore_phone_devices
           SET stream_id = %(stream)s, stream_at = NOW(), stream_closed_at = NULL, last_seen_at = NOW()
         WHERE user_id = %(user)s AND device_id = %(device)s
        RETURNING superseded_at IS NOT NULL OR (reassert_at IS NOT NULL AND logged_out_at IS NULL),
                  EXISTS (SELECT 1 FROM icore_phone_commands c
                           WHERE c.user_id = %(user)s AND c.done_at IS NULL AND c.delivered_at IS NULL
                             AND c.expires_at > NOW() AND (c.device_id = %(device)s OR c.device_id = ''))
        """,
        {'stream': str(stream_id), 'user': int(user_id), 'device': str(device_id)})
    row = cursor.fetchone()
    if not row:
        return {'known': False, 'sync': True}
    return {'known': True, 'sync': bool(row[0] or row[1])}


def stream_close(cursor, user_id, device_id, stream_id):
    """Поток закрылся. Только свой: если компьютер уже открыл новый (переподключился раньше, чем сервер
    заметил обрыв старого), отметка нового потока не трогается."""
    cursor.execute(
        """
        UPDATE icore_phone_devices SET stream_closed_at = NOW()
         WHERE user_id = %s AND device_id = %s AND stream_id = %s AND stream_closed_at IS NULL
        """,
        (int(user_id), str(device_id), str(stream_id)))
    return cursor.rowcount or 0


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
    """Новая команда. Прежние, ещё не отданные телефону, отменяются: действует последнее распоряжение
    (руководитель передумал и нажал другой статус). Отданные ждут своего ответа — их исполнение уже идёт;
    просроченные закрываются как просроченные. Телефону — тычок канала."""
    expire_commands(cursor, user_id)
    cursor.execute(
        """
        UPDATE icore_phone_commands
           SET done_at = NOW(), result = %s, result_text = 'Заменена новой командой'
         WHERE user_id = %s AND done_at IS NULL AND delivered_at IS NULL
        """,
        (rules.RESULT_CANCELLED, int(user_id)))
    cursor.execute(
        """
        INSERT INTO icore_phone_commands (user_id, device_id, kind, status, created_by, created_at, expires_at)
        VALUES (%s, %s, %s, %s, %s, NOW(), NOW() + make_interval(secs => %s))
        RETURNING """ + _COMMAND_SELECT,
        (int(user_id), device_id or '', kind, status or '', created_by, int(ttl_sec)))
    row = _command_row(cursor.fetchone())
    live.notify(cursor, user_id, [device_id] if device_id else None)
    return row


def command(cursor, command_id):
    cursor.execute('SELECT ' + _COMMAND_SELECT + ' FROM icore_phone_commands WHERE id = %s', (int(command_id),))
    return _command_row(cursor.fetchone())


def devices_for(cursor, user_ids):
    """Компьютеры операторов за последние 30 дней: {user_id: [строки]}. Не сутки: выключенный со вчера
    телефон — «нет связи 2 дн», а не «старая версия» (разбор 03.12.2026)."""
    ids = sorted({int(u) for u in (user_ids or [])})
    if not ids:
        return {}
    cursor.execute(
        'SELECT ' + _DEVICE_SELECT + """
          FROM icore_phone_devices
         WHERE user_id = ANY(%s) AND last_seen_at > NOW() - INTERVAL '30 days'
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
