# -*- coding: utf-8 -*-
"""SQL-слой раздела «АТС». Функции принимают готовый курсор (Database._get_cursor) и не
управляют транзакцией — её держит вызывающий, как в cdr/queries.py.

Ловушки, учтённые здесь
-----------------------
* Пересылка живого состояния идёт пачками и после обрыва может прийти второй раз в старом
  виде. Поэтому законченный звонок никогда не «оживает»: запись с state='ended' обновляется
  только записью с тем же состоянием. Порядковый номер коннектора (seq) для этого не годится
  — после его перезапуска нумерация начинается заново.
* Строка переписывается и получает новую ревизию (`rev`), только если в ней что-то
  изменилось: полный снимок раз в минуту присылает все звонки заново, и без этого сравнения
  каждый снимок будил бы всех зрителей пачкой «изменений», которых не было.
* `pbx_connector_state` — TIMESTAMPTZ, сессия Postgres на Render живёт в UTC: наружу
  уходит ISO с поясом, фронт переводит сам. Время звонков — TIMESTAMP без пояса (местное
  станции), как у касаний: отдаётся строкой «YYYY-MM-DDTHH:MM:SS».
"""

import json
import re
from datetime import datetime, timedelta, timezone

from psycopg2.extras import Json, execute_values

from cdr import queries as cdr_queries, pbx_calls, touches as touches_mod, zones

from .schema import (COMMAND_TTL_SECONDS, PBX_CALLS_RETENTION_DAYS, PBX_COMMANDS_RETENTION_DAYS,
                     PBX_QUEUE_LOG_RETENTION_DAYS)

now_almaty = cdr_queries.now_almaty
load_access_context = cdr_queries.load_access_context

# Поля звонка в порядке коннектора (cdr/pbx_calls.CALL_FIELDS) — один список на обе стороны.
CALL_FIELDS = pbx_calls.CALL_FIELDS
# То, что читается из базы: поля звонка и его ревизия.
READ_FIELDS = CALL_FIELDS + ('rev',)
# Поля, по которым решается «строка изменилась»: всё, кроме номера коннектора.
_COMPARED_FIELDS = tuple(f for f in CALL_FIELDS if f not in ('linkedid', 'seq'))

_TIME_FIELDS = ('started_at', 'queued_at', 'ringing_at', 'answered_at', 'ended_at')

# Начало «живых» суток: старше этого незаконченный звонок — уже не живой, а потерянный отбой.
LIVE_WINDOW = timedelta(days=1)
# Коннектор подтверждает команду (accepted/failed) за секунду; отправленная без подтверждения
# дольше этого считается потерянной в оборванном канале. Экран следит за командой ~40 с.
SENT_ACK_SECONDS = 30


def _ts(value):
    """«YYYY-MM-DDTHH:MM:SS» → datetime или None. Мусор — None: лучше пустая ячейка, чем
    упавшая пачка."""
    text = str(value or '')[:19]
    if len(text) != 19:
        return None
    try:
        return datetime.strptime(text.replace(' ', 'T'), '%Y-%m-%dT%H:%M:%S')
    except ValueError:
        return None


def _stamp(value):
    if value is None:
        return ''
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%dT%H:%M:%S')
    return str(value)[:19].replace(' ', 'T')


def _int_or_none(value):
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def clean_call(item):
    """Звонок из тела запроса коннектора → то, что сохраним; мусор → None.

    Тело приходит снаружи: всё режется и нормализуется здесь, а не в SQL."""
    if not isinstance(item, dict):
        return None
    linkedid = str(item.get('linkedid') or '')[:64].strip()
    started = _ts(item.get('started_at'))
    if not linkedid or started is None:
        return None
    state = str(item.get('state') or 'new')
    if state not in pbx_calls.STATES:
        return None
    direction = str(item.get('direction') or '')[:12]
    if direction not in pbx_calls.DIRECTIONS:
        direction = ''
    ringing = item.get('ringing') or []
    if not isinstance(ringing, list):
        ringing = []
    ringing = sorted({str(x)[:8] for x in ringing if str(x).strip()})[:20]
    side = str(item.get('hangup_side') or '')
    return {
        'linkedid': linkedid,
        'direction': direction,
        'phone': touches_mod.norm_phone(item.get('phone')),
        'did': str(item.get('did') or '')[:24],
        'queue': str(item.get('queue') or '')[:8],
        'ext': str(item.get('ext') or '')[:8],
        'peer_ext': str(item.get('peer_ext') or '')[:8],
        'ringing': ringing,
        'state': state,
        'started_at': started,
        'queued_at': _ts(item.get('queued_at')),
        'ringing_at': _ts(item.get('ringing_at')),
        'answered_at': _ts(item.get('answered_at')),
        'ended_at': _ts(item.get('ended_at')),
        'wait_seconds': _int_or_none(item.get('wait_seconds')),
        'hangup_cause': _int_or_none(item.get('hangup_cause')),
        'hangup_side': side if side in ('operator', 'client') else '',
        'dial_prefix': str(item.get('dial_prefix') or '')[:8],
        'dial_status': str(item.get('dial_status') or '')[:16],
        'channel': str(item.get('channel') or '')[:120],
        'agent_channel': str(item.get('agent_channel') or '')[:120],
        'recording_file': str(item.get('recording_file') or '')[:200],
        'origin': 'portal' if item.get('origin') == 'portal' else '',
        'command_id': _int_or_none(item.get('command_id')),
        'seq': _int_or_none(item.get('seq')) or 0,
        # Восстановлен коннектором из списка каналов станции (вход в AMI): точных моментов в нём
        # нет — запись не должна затирать то, что база уже знает (upsert_calls, слияние).
        'partial': bool(item.get('partial')),
    }


def is_noise_call(call):
    """Звонок без единого признака разговора — не храним и не показываем.

    Направление не узнано (набран не номер клиента с префиксом линии и не внутренний номер), не
    было ни очереди, ни звонка чьему-то телефону, ни набора с линии, ни ответа, и набран он не
    отсюда. Так выглядит перебор номеров с подобранного внутреннего: 12–13.12.2026 с одного
    внутреннего на облачной АТС шло до 500 попыток в минуту (международные префиксы к одному
    номеру, всего ~118 тыс.), станция отбивала каждую сразу — а коннектор честно присылал их сюда,
    и каждая ложилась строкой в pbx_calls и тычком в «Сейчас на линии», где 300 мест: настоящие
    звонки вытеснялись.

    Ничего не теряется: такой звонок не во что считать и нечего показать. Набор с префиксом,
    внутренний, входящий, автообзвон, звонок из портала (в т.ч. подключение СВ) и всё, что
    дошло до звона или ответа, сюда не попадает — у них есть направление или признак."""
    return not (call.get('direction') or call.get('origin') == 'portal' or call.get('command_id')
                or call.get('phone') or call.get('queue') or call.get('dial_prefix')
                or call.get('ringing') or call.get('ringing_at') or call.get('answered_at')
                or call.get('queued_at') or call.get('peer_ext'))


def row_to_call(row):
    """Строка `SELECT READ_FIELDS` → словарь звонка; время строками, `ringing` списком."""
    call = dict(zip(READ_FIELDS, row))
    ringing = call.get('ringing')
    if isinstance(ringing, str):
        ringing = json.loads(ringing or '[]')
    call['ringing'] = list(ringing or [])
    for field in _TIME_FIELDS:
        call[field] = _stamp(call.get(field))
    call['rev'] = int(call.get('rev') or 0)
    return call


_SELECT_CALLS = 'SELECT ' + ', '.join(READ_FIELDS) + ' FROM pbx_calls'


# ── коннектор ────────────────────────────────────────────────────────────────

def connector_seen(cursor, *, hostname=None, version=None, agent_key=None, ami=None,
                   snapshot=False, stream=False):
    """Отметка «коннектор на связи». Возвращает прежнее ami_connected (None — строки не было):
    по нему ручка решает, сообщать ли зрителям, что коннектор потерял или нашёл станцию.

    `ami` = None — запрос пришёл по каналу команд, а не с пачкой событий: состояние станции
    он не несёт и затирать его нельзя."""
    has_ami = ami is not None
    ami = ami or {}
    cursor.execute("""
        WITH old AS (SELECT ami_connected FROM pbx_connector_state WHERE id = 1)
        INSERT INTO pbx_connector_state (id, last_seen_at, hostname, version, agent_key,
                                         ami_connected, ami_host, ami_error, events_total,
                                         snapshot_at, stream_at)
        VALUES (1, NOW(), %(host)s, %(version)s, %(key)s, %(ami_ok)s, %(ami_host)s, %(ami_error)s,
                %(events)s, CASE WHEN %(snapshot)s THEN NOW() ELSE NULL END,
                CASE WHEN %(stream)s THEN NOW() ELSE NULL END)
        ON CONFLICT (id) DO UPDATE SET
            last_seen_at  = NOW(),
            hostname      = COALESCE(EXCLUDED.hostname, pbx_connector_state.hostname),
            version       = COALESCE(EXCLUDED.version, pbx_connector_state.version),
            agent_key     = COALESCE(EXCLUDED.agent_key, pbx_connector_state.agent_key),
            ami_connected = CASE WHEN %(has_ami)s THEN EXCLUDED.ami_connected
                                 ELSE pbx_connector_state.ami_connected END,
            ami_host      = COALESCE(EXCLUDED.ami_host, pbx_connector_state.ami_host),
            ami_error     = CASE WHEN %(has_ami)s THEN EXCLUDED.ami_error
                                 ELSE pbx_connector_state.ami_error END,
            events_total  = GREATEST(EXCLUDED.events_total, pbx_connector_state.events_total),
            snapshot_at   = CASE WHEN %(snapshot)s THEN NOW() ELSE pbx_connector_state.snapshot_at END,
            stream_at     = CASE WHEN %(stream)s THEN NOW() ELSE pbx_connector_state.stream_at END
        RETURNING (SELECT ami_connected FROM old)
    """, {'host': (str(hostname)[:120] if hostname else None),
          'version': (str(version)[:40] if version else None),
          'key': (str(agent_key)[:32] if agent_key else None),
          'has_ami': has_ami,
          'ami_ok': bool(ami.get('connected')),
          'ami_host': (str(ami.get('host'))[:120] if ami.get('host') else None),
          'ami_error': (str(ami.get('error'))[:500] if ami.get('error') else None),
          'events': int(ami.get('events_total') or 0),
          'snapshot': bool(snapshot),
          'stream': bool(stream)})
    row = cursor.fetchone()
    return row[0] if row else None


def save_lines(cursor, lines):
    cursor.execute("""
        INSERT INTO pbx_connector_state (id, lines, lines_at) VALUES (1, %s, NOW())
        ON CONFLICT (id) DO UPDATE SET lines = EXCLUDED.lines, lines_at = NOW()
    """, (Json(lines),))


def connector_state(cursor):
    cursor.execute("""
        SELECT last_seen_at, hostname, version, agent_key, ami_connected, ami_host, ami_error,
               events_total, snapshot_at, lines, lines_at, stream_at
          FROM pbx_connector_state WHERE id = 1
    """)
    row = cursor.fetchone()
    if not row:
        return {'last_seen_at': None, 'ami_connected': False, 'lines': {}, 'stream_at': None}
    lines = row[9] if isinstance(row[9], dict) else json.loads(row[9] or '{}')
    return {
        'last_seen_at': row[0].isoformat() if row[0] else None,
        'hostname': row[1], 'version': row[2], 'agent_key': row[3],
        'ami_connected': bool(row[4]), 'ami_host': row[5], 'ami_error': row[6],
        'events_total': row[7],
        'snapshot_at': row[8].isoformat() if row[8] else None,
        'lines': lines or {},
        'lines_at': row[10].isoformat() if row[10] else None,
        'stream_at': row[11].isoformat() if row[11] else None,
    }


# ── звонки ───────────────────────────────────────────────────────────────────

# Слияние «частичного» звонка (восстановлен из списка каналов при входе коннектора в AMI) с тем,
# что уже лежит в базе. Список каналов не знает моментов: вход в очередь, звон, ответ коннектор
# в нём ставит «сейчас», а набор исходящего — по CallerIDNum транка. Поэтому:
#   текст — новое, если оно не пустое, иначе прежнее (направление, номер, линия, канал…);
#   моменты, начало и ожидание — прежние, если известны (они точные), иначе новые;
#   состояние, кто звонит, конец и причина — новые (это «сейчас»).
_MERGE_TEXT = ('direction', 'phone', 'did', 'queue', 'ext', 'peer_ext', 'hangup_side', 'dial_prefix',
               'dial_status', 'channel', 'agent_channel', 'recording_file', 'origin')
_MERGE_KEEP_KNOWN = ('queued_at', 'ringing_at', 'answered_at', 'wait_seconds', 'command_id')


def _merge_expression(field):
    if field in _MERGE_TEXT:
        return "COALESCE(NULLIF(EXCLUDED.%s, ''), pbx_calls.%s)" % (field, field)
    if field in _MERGE_KEEP_KNOWN:
        return 'COALESCE(pbx_calls.%s, EXCLUDED.%s)' % (field, field)
    if field == 'started_at':
        # Известное начало точное (Newchannel), а из списка — «сейчас минус Duration» с
        # округлением до секунды: у существующей строки остаётся известное.
        return 'pbx_calls.started_at'
    if field == 'hangup_cause':
        return 'COALESCE(EXCLUDED.hangup_cause, pbx_calls.hangup_cause)'
    return 'EXCLUDED.%s' % field


def _upsert(cursor, calls, merge):
    rows = [tuple(Json(call['ringing']) if field == 'ringing' else call[field] for field in CALL_FIELDS)
            for call in calls]
    columns = ', '.join(CALL_FIELDS) + ', rev'
    template = '(' + ', '.join(['%s'] * len(CALL_FIELDS)) + ", nextval('pbx_calls_rev_seq'))"
    value = _merge_expression if merge else (lambda field: 'EXCLUDED.%s' % field)
    updates = ', '.join('%s = %s' % (f, value(f)) for f in CALL_FIELDS if f != 'linkedid')
    changed = ' OR '.join('pbx_calls.%s IS DISTINCT FROM %s' % (f, value(f)) for f in _COMPARED_FIELDS)
    result = execute_values(cursor, """
        INSERT INTO pbx_calls (%s) VALUES %%s
        ON CONFLICT (linkedid) DO UPDATE SET %s, rev = EXCLUDED.rev, updated_at = NOW()
        WHERE (pbx_calls.state <> 'ended' OR EXCLUDED.state = 'ended')
          AND (%s)
        RETURNING linkedid
    """ % (columns, updates, changed), rows, template=template, fetch=True, page_size=500)
    return [row[0] for row in result or []]


def upsert_calls(cursor, calls):
    """Пачка состояний от коннектора → список linkedid строк, которые действительно изменились
    (им выдана новая ревизия). Законченный звонок не оживает: строка с state='ended' принимает
    только state='ended' (у второго прихода старой пачки после обрыва). «Частичные» звонки
    (восстановлены из списка каналов) сливаются с известным, а не затирают его."""
    if not calls:
        return []
    full = [call for call in calls if not call.get('partial')]
    partial = [call for call in calls if call.get('partial')]
    out = []
    if full:
        out += _upsert(cursor, full, merge=False)
    if partial:
        out += _upsert(cursor, partial, merge=True)
    return out


def close_missing(cursor, known_linkedids, now=None):
    """После полного снимка: незаконченные у нас звонки, которых в снимке нет, закрываются —
    событие отбоя потерялось. Только свежие (сутки): старее — уже уборка. Возвращает их число."""
    moment = (now or now_almaty()).replace(tzinfo=None)
    cursor.execute("""
        UPDATE pbx_calls
           SET state = 'ended', ended_at = COALESCE(ended_at, %s), ringing = '[]',
               rev = nextval('pbx_calls_rev_seq'), updated_at = NOW()
         WHERE state <> 'ended' AND started_at >= %s
           AND NOT (linkedid = ANY(%s))
    """, (moment, moment - LIVE_WINDOW, list(known_linkedids or [])))
    return cursor.rowcount or 0


def calls_since(cursor, rev, limit=1000):
    """Изменения новее ревизии `rev` — то, что слушатель реалтайма раздаёт зрителям."""
    cursor.execute(_SELECT_CALLS + " WHERE rev > %s ORDER BY rev LIMIT %s", (int(rev or 0), int(limit)))
    return [row_to_call(row) for row in cursor.fetchall()]


def max_rev(cursor):
    cursor.execute("SELECT COALESCE(MAX(rev), 0) FROM pbx_calls")
    row = cursor.fetchone()
    return int(row[0] or 0) if row else 0


def live_calls(cursor, ended_within_seconds=90, now=None):
    """Идущие звонки и законченные не раньше стольких секунд назад — свежие первыми."""
    moment = (now or now_almaty()).replace(tzinfo=None)
    cursor.execute(_SELECT_CALLS + """
         WHERE (state <> 'ended' AND started_at >= %s)
            OR (state = 'ended' AND ended_at >= %s)
         ORDER BY started_at DESC
         LIMIT 300
    """, (moment - LIVE_WINDOW, moment - timedelta(seconds=int(ended_within_seconds))))
    return [row_to_call(row) for row in cursor.fetchall()]


def active_calls(cursor, now=None):
    """Только идущие звонки (не законченные), начатые за последние сутки, — для табло: кто в
    очереди, у кого соединение, кто говорит. Законченные здесь не нужны: их итог — в касаниях."""
    moment = (now or now_almaty()).replace(tzinfo=None)
    cursor.execute(_SELECT_CALLS + """
         WHERE state <> 'ended' AND started_at >= %s
         ORDER BY started_at
         LIMIT 500
    """, (moment - LIVE_WINDOW,))
    return [row_to_call(row) for row in cursor.fetchall()]


def call_by_linkedid(cursor, linkedid):
    cursor.execute(_SELECT_CALLS + " WHERE linkedid = %s", (str(linkedid or '')[:64],))
    row = cursor.fetchone()
    return row_to_call(row) if row else None


def last_prefix_for_ext(cursor, ext, days=PBX_CALLS_RETENTION_DAYS):
    """Последний исходящий маршрут, которым набирал этот номер: с него и перезванивать, если
    линию не выбрали."""
    cursor.execute("""
        SELECT dial_prefix FROM pbx_calls
         WHERE ext = %s AND direction IN ('out', 'autodial') AND dial_prefix <> '' AND started_at >= %s
         ORDER BY started_at DESC LIMIT 1
    """, (str(ext or '')[:8], now_almaty().replace(tzinfo=None) - timedelta(days=int(days))))
    row = cursor.fetchone()
    return row[0] if row else ''


def user_ext(cursor, user_id):
    """Внутренний номер станции у сотрудника: карточка сотрудника, иначе профиль оператора —
    тот же источник, что у справочника «Касаний»."""
    cursor.execute("""
        SELECT COALESCE(NULLIF(TRIM(u.sip_number), ''), NULLIF(TRIM(op.sip_number), ''))
          FROM users u LEFT JOIN operator_profiles op ON op.user_id = u.id
         WHERE u.id = %s
    """, (int(user_id),))
    row = cursor.fetchone()
    value = str(row[0] or '').strip() if row else ''
    return value if pbx_calls.EXT_RE.match(value) else ''


# ── команды ──────────────────────────────────────────────────────────────────

def enqueue_command(cursor, kind, params, requested_by=None, linkedid=None):
    cursor.execute("""
        INSERT INTO pbx_commands (kind, params, requested_by, linkedid)
        VALUES (%s, %s, %s, %s) RETURNING id
    """, (str(kind)[:16], Json(dict(params or {})), requested_by,
          (str(linkedid)[:64] if linkedid else None)))
    return int(cursor.fetchone()[0])


def claim_commands(cursor, limit=10):
    """Команды коннектору: queued → sent. Протухшие (коннектор не приходил дольше
    COMMAND_TTL_SECONDS) — expired, и на станцию они не уходят.

    Отправленная, но не подтверждённая дольше SENT_ACK_SECONDS — тоже expired: она ушла в канал,
    который оборвался, и коннектор её не получил. Повторно не отдаётся намеренно: лучше «не
    прошло, нажмите ещё раз», чем два звонка клиенту, если подтверждение просто задержалось."""
    cursor.execute("""
        UPDATE pbx_commands SET status = 'expired', finished_at = NOW(),
               message = 'коннектор не забрал команду вовремя'
         WHERE status = 'queued' AND created_at < NOW() - make_interval(secs => %s)
    """, (int(COMMAND_TTL_SECONDS),))
    cursor.execute("""
        UPDATE pbx_commands SET status = 'expired', finished_at = NOW(),
               message = 'коннектор не подтвердил команду — связь оборвалась, попробуйте ещё раз'
         WHERE status = 'sent' AND sent_at < NOW() - make_interval(secs => %s)
    """, (int(SENT_ACK_SECONDS),))
    cursor.execute("""
        UPDATE pbx_commands SET status = 'sent', sent_at = NOW()
         WHERE id IN (SELECT id FROM pbx_commands WHERE status = 'queued'
                       ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED)
        RETURNING id, kind, params
    """, (int(limit),))
    out = []
    for command_id, kind, params in cursor.fetchall():
        if isinstance(params, str):
            params = json.loads(params or '{}')
        item = {'id': int(command_id), 'kind': kind}
        item.update(params or {})
        out.append(item)
    out.sort(key=lambda item: item['id'])
    return out


def finish_command(cursor, command_id, status, message='', linkedid=None):
    """Итог от коннектора. accepted — промежуточный (телефон звонит); done/failed — конечный.
    Конечный итог не перезаписывается промежуточным, пришедшим позже из-за порядка пачек."""
    status = str(status or '')
    if status not in ('accepted', 'done', 'failed'):
        return False
    cursor.execute("""
        UPDATE pbx_commands
           SET status = %(status)s,
               message = COALESCE(NULLIF(%(message)s, ''), message),
               linkedid = COALESCE(%(linkedid)s, linkedid),
               finished_at = CASE WHEN %(status)s IN ('done', 'failed') THEN NOW() ELSE finished_at END
         WHERE id = %(id)s
           AND (status IN ('queued', 'sent', 'accepted') OR %(status)s IN ('done', 'failed'))
           AND NOT (status IN ('done', 'failed') AND %(status)s = 'accepted')
    """, {'status': status, 'message': str(message or '')[:500],
          'linkedid': (str(linkedid)[:64] if linkedid else None), 'id': int(command_id)})
    return bool(cursor.rowcount)


def command(cursor, command_id):
    cursor.execute("""
        SELECT id, kind, params, requested_by, status, message, linkedid, created_at, finished_at
          FROM pbx_commands WHERE id = %s
    """, (int(command_id),))
    row = cursor.fetchone()
    if not row:
        return None
    params = row[2] if isinstance(row[2], dict) else json.loads(row[2] or '{}')
    return {'id': int(row[0]), 'kind': row[1], 'params': params, 'requested_by': row[3],
            'status': row[4], 'message': row[5], 'linkedid': row[6],
            'created_at': row[7].isoformat() if row[7] else None,
            'finished_at': row[8].isoformat() if row[8] else None}


# ── сторож очередей ──────────────────────────────────────────────────────────

QUEUE_GUARD_MODES = ('auto', 'report', 'off')
# Режим по умолчанию — убирать: так просил владелец 06.12.2026 («код, который будет убирать их»).
DEFAULT_QUEUE_GUARD_MODE = 'auto'
# paused / unpaused — пауза по статусу iCORE (коннектор 2.2, cdr_bridge/queue_guard.py).
QUEUE_LOG_ACTIONS = ('removed', 'failed', 'static', 'found', 'blocked', 'manual', 'paused', 'unpaused')
MAX_QUEUE_MEMBERS = 5000
_QUEUE_RE = re.compile(r'^[0-9A-Za-z_\-]{1,32}$')
_INTERFACE_RE = re.compile(r'^[0-9A-Za-z_@/.:#*+\-]{1,120}$')
_ALMATY_OFFSET = timedelta(hours=5)


def _bool_or_none(value):
    if value is None:
        return None
    return bool(value)


def clean_queue_member(item):
    """Участник очереди из отчёта коннектора → строка pbx_queue_members; мусор → None."""
    if not isinstance(item, dict):
        return None
    queue = str(item.get('queue') or '').strip()
    interface = str(item.get('interface') or '').strip()
    if not _QUEUE_RE.match(queue) or not _INTERFACE_RE.match(interface):
        return None
    ext = str(item.get('ext') or '').strip()
    last_call = _int_or_none(item.get('last_call'))
    # LastCall у станции — секунды эпохи (0 — звонков не было); на экран — местное время станции.
    last_call_at = (datetime.fromtimestamp(last_call, timezone.utc).replace(tzinfo=None) + _ALMATY_OFFSET
                    if last_call and 0 < last_call < 4102444800 else None)
    status = _int_or_none(item.get('status'))
    return {
        'queue': queue,
        'interface': interface,
        'ext': ext if pbx_calls.EXT_RE.match(ext) else '',
        'name': str(item.get('name') or '')[:80],
        'membership': str(item.get('membership') or '')[:12],
        'status': status if status is not None and 0 <= status <= 99 else None,
        'paused': bool(item.get('paused')),
        'paused_reason': str(item.get('paused_reason') or '')[:60],
        'calls_taken': max(0, _int_or_none(item.get('calls_taken')) or 0),
        'last_call_at': last_call_at,
        'in_call': bool(item.get('in_call')),
        'on_station': _bool_or_none(item.get('on_station')),
    }


def clean_queue_params(params):
    out = {}
    if not isinstance(params, dict):
        return out
    for queue, value in list(params.items())[:500]:
        queue = str(queue or '').strip()
        if not _QUEUE_RE.match(queue) or not isinstance(value, dict):
            continue
        out[queue] = {
            'strategy': str(value.get('strategy') or '')[:24],
            'calls': max(0, _int_or_none(value.get('calls')) or 0),
            'completed': max(0, _int_or_none(value.get('completed')) or 0),
            'abandoned': max(0, _int_or_none(value.get('abandoned')) or 0),
            'holdtime': max(0, _int_or_none(value.get('holdtime')) or 0),
            'talktime': max(0, _int_or_none(value.get('talktime')) or 0),
        }
    return out


def clean_queue_event(item):
    """Событие сторожа из отчёта коннектора → строка pbx_queue_log; мусор → None."""
    if not isinstance(item, dict):
        return None
    action = str(item.get('action') or '')
    if action not in QUEUE_LOG_ACTIONS:
        return None
    queue = str(item.get('queue') or '').strip()
    interface = str(item.get('interface') or '').strip()
    ext = str(item.get('ext') or '').strip()
    by = _int_or_none(item.get('by'))
    return {
        'at': _ts(item.get('at')) or now_almaty().replace(tzinfo=None),
        'action': action,
        'queue': queue if _QUEUE_RE.match(queue) else '',
        'interface': interface if _INTERFACE_RE.match(interface) else '',
        'ext': ext if pbx_calls.EXT_RE.match(ext) else '',
        'name': str(item.get('name') or '')[:80],
        'membership': str(item.get('membership') or '')[:12],
        'message': str(item.get('message') or '')[:500],
        'requested_by': by if by and by > 0 else None,
    }


def save_queue_report(cursor, report):
    """Отчёт коннектора о составе очередей. Есть `members` — состав целиком: строки обновляются
    (first_seen_at сохраняется), не попавшие в отчёт удаляются. Нет — проверка не прошла
    (`error`): прежний состав остаётся, на экране — ошибка и время последнего удачного отчёта."""
    members = report.get('members')
    error = str(report.get('error') or '')[:300] or None
    if members is None:
        cursor.execute("""
            INSERT INTO pbx_connector_state (id, queues_error) VALUES (1, %s)
            ON CONFLICT (id) DO UPDATE SET queues_error = EXCLUDED.queues_error
        """, (error,))
        return 0
    if not isinstance(members, list) or len(members) > MAX_QUEUE_MEMBERS:
        raise ValueError('Поле queues.members — список не длиннее %d' % MAX_QUEUE_MEMBERS)
    rows = {}
    for item in members:
        member = clean_queue_member(item)
        if member is not None:
            rows[(member['queue'], member['interface'])] = member
    fields = ('queue', 'interface', 'ext', 'name', 'membership', 'status', 'paused', 'paused_reason',
              'calls_taken', 'last_call_at', 'in_call', 'on_station')
    if rows:
        execute_values(cursor, """
            INSERT INTO pbx_queue_members (%s, seen_at) VALUES %%s
            ON CONFLICT (queue, interface) DO UPDATE SET %s, seen_at = EXCLUDED.seen_at
        """ % (', '.join(fields), ', '.join('%s = EXCLUDED.%s' % (f, f) for f in fields[2:])),
            [tuple(row[f] for f in fields) for row in rows.values()],
            template='(' + ', '.join(['%s'] * len(fields)) + ', NOW())', page_size=500)
    # NOW() — время начала транзакции: у всех строк этого отчёта seen_at одинаковый, всё старее —
    # участники, которых в отчёте нет.
    cursor.execute("DELETE FROM pbx_queue_members WHERE seen_at < NOW()")
    directory = _int_or_none(report.get('directory'))
    cursor.execute("""
        INSERT INTO pbx_connector_state (id, queues_at, queue_params, queues_error, queues_directory,
                                         queues_directory_error)
        VALUES (1, NOW(), %s, NULL, %s, %s)
        ON CONFLICT (id) DO UPDATE SET queues_at = NOW(), queue_params = EXCLUDED.queue_params,
            queues_error = NULL, queues_directory = EXCLUDED.queues_directory,
            queues_directory_error = EXCLUDED.queues_directory_error
    """, (Json(clean_queue_params(report.get('params'))), directory,
          str(report.get('directory_error') or '')[:300] or None))
    return len(rows)


def add_queue_events(cursor, events):
    rows = [event for event in (clean_queue_event(item) for item in events or []) if event]
    if not rows:
        return 0
    fields = ('at', 'action', 'queue', 'interface', 'ext', 'name', 'membership', 'message', 'requested_by')
    execute_values(cursor, "INSERT INTO pbx_queue_log (%s) VALUES %%s" % ', '.join(fields),
                   [tuple(row[f] for f in fields) for row in rows], page_size=200)
    return len(rows)


# Статусы телефонов для паузы по iCORE: последнее событие телефона не старше этого (как у табло —
# Database.OPERATOR_LIVE_STATUS_LOOKBACK_HOURS); старше — телефон умер молча, судить по нему нельзя.
ICORE_STATUS_LOOKBACK_HOURS = 16


def icore_statuses(cursor, now=None):
    """{внутренний номер: [статус телефона, секунд в нём]} — для сторожа очередей (пауза по iCORE).

    Только события самого телефона (client_event_id), только сотрудники отделов на локальной АТС
    (провайдер asterisk): у Binotel очередей станции нет. Один номер у двоих (номер передали, а
    прежний ещё числится) — берётся самое свежее событие. Время событий — местное без пояса.

    У СЗоВ — только номера его диапазона (cdr/zones.py): логин Oktell, оставшийся в карточке, на
    станции — номер продавца, и чужой «перерыв» поставил бы на паузу его."""
    now = now or now_almaty().replace(tzinfo=None)
    cursor.execute("""
        SELECT DISTINCT ON (e.operator_id) u.sip_number, LOWER(e.status_key), e.event_at,
               (SELECT LOWER(TRIM(d.code)) FROM departments d WHERE d.id = u.department_id)
          FROM operator_status_events e
          JOIN users u ON u.id = e.operator_id
         WHERE e.event_at >= %s AND e.event_at <= %s
           AND e.client_event_id IS NOT NULL
           AND COALESCE(u.sip_number, '') <> ''
           AND u.department_id IN (SELECT department_id FROM sip_department_config
                                    WHERE COALESCE(provider, 'asterisk') = 'asterisk')
         ORDER BY e.operator_id, e.event_at DESC, e.id DESC
    """, (now - timedelta(hours=ICORE_STATUS_LOOKBACK_HOURS), now + timedelta(minutes=5)))
    out = {}
    for sip_number, status, event_at, department_code in cursor.fetchall():
        ext = str(sip_number or '').strip()
        if not pbx_calls.EXT_RE.match(ext) or not status or event_at is None:
            continue
        if department_code == zones.DEPARTMENT_SZOV and not zones.is_szov_ext(ext):
            continue
        age = max(0, int((now - event_at).total_seconds()))
        if ext not in out or age < out[ext][1]:
            out[ext] = [str(status)[:24], age]
    return out


# Состав очередей для табло ОП свежий, если отчёт сторожа моложе этого: коннектор шлёт его при каждой
# смене состава и не реже раза в 5 минут (cdr_bridge/pbx_connector.py QUEUES_REPORT_SECONDS).
QUEUE_PRESENCE_MAX_AGE_SECONDS = 480


def queue_presence(cursor, max_age_seconds=QUEUE_PRESENCE_MAX_AGE_SECONDS):
    """Внутренние номера, которые стоят хотя бы в одной очереди станции, по последнему отчёту
    сторожа очередей. None — отчёта нет или он старше max_age_seconds (коннектор молчит): сказать,
    кого в очередях нет, нельзя."""
    cursor.execute("""
        SELECT queues_at IS NOT NULL AND queues_at >= NOW() - make_interval(secs => %s)
          FROM pbx_connector_state WHERE id = 1
    """, (int(max_age_seconds),))
    row = cursor.fetchone()
    if not row or not row[0]:
        return None
    cursor.execute("SELECT DISTINCT ext FROM pbx_queue_members WHERE ext <> ''")
    return {str(r[0]) for r in cursor.fetchall()}


# Входящие очереди ОП для сторожа («только разрешённым»): куда за столько дней приходили входящие.
INBOUND_QUEUES_DAYS = 14


def inbound_queues(cursor, days=INBOUND_QUEUES_DAYS):
    """Очереди станции, в которые за `days` дней приходили входящие (касания моста): их сторож и
    держит «только для разрешённых». Неработающие очереди (7001 и подобные) сюда не попадают."""
    cursor.execute("""
        SELECT DISTINCT split_part(queue, ',', 1)
          FROM cdr_touches
         WHERE call_day >= %s AND call_type LIKE %s AND queue <> ''
    """, ((now_almaty() - timedelta(days=int(days))).date(), 'Входящий%'))
    return sorted(str(row[0]) for row in cursor.fetchall() if row[0] and _QUEUE_RE.match(str(row[0])))


def queue_guard_mode(cursor):
    """Режим сторожа: выбранный человеком, иначе по умолчанию. → (режим, кто выбрал, когда)."""
    cursor.execute("""
        SELECT queue_guard_mode, queue_guard_mode_by, queue_guard_mode_at FROM pbx_connector_state WHERE id = 1
    """)
    row = cursor.fetchone()
    mode = row[0] if row and row[0] in QUEUE_GUARD_MODES else DEFAULT_QUEUE_GUARD_MODE
    return mode, (row[1] if row else None), (row[2].isoformat() if row and row[2] else None)


def set_queue_guard_mode(cursor, mode, user_id):
    if mode not in QUEUE_GUARD_MODES:
        raise ValueError('Режим сторожа: auto, report или off')
    cursor.execute("""
        INSERT INTO pbx_connector_state (id, queue_guard_mode, queue_guard_mode_by, queue_guard_mode_at)
        VALUES (1, %s, %s, NOW())
        ON CONFLICT (id) DO UPDATE SET queue_guard_mode = EXCLUDED.queue_guard_mode,
            queue_guard_mode_by = EXCLUDED.queue_guard_mode_by, queue_guard_mode_at = NOW()
    """, (mode, user_id))


def queue_state(cursor):
    cursor.execute("""
        SELECT queues_at, queue_params, queues_error, queues_directory, queues_directory_error
          FROM pbx_connector_state WHERE id = 1
    """)
    row = cursor.fetchone()
    if not row:
        return {'at': None, 'params': {}, 'error': None, 'directory': None, 'directory_error': None}
    params = row[1] if isinstance(row[1], dict) else json.loads(row[1] or '{}')
    return {'at': row[0].isoformat() if row[0] else None, 'params': params or {}, 'error': row[2],
            'directory': row[3], 'directory_error': row[4]}


def queue_members(cursor):
    cursor.execute("""
        SELECT queue, interface, ext, name, membership, status, paused, paused_reason, calls_taken,
               last_call_at, in_call, on_station, first_seen_at
          FROM pbx_queue_members ORDER BY queue, ext, interface
    """)
    out = []
    for row in cursor.fetchall():
        out.append({'queue': row[0], 'interface': row[1], 'ext': row[2], 'name': row[3],
                    'membership': row[4], 'status': row[5], 'paused': bool(row[6]),
                    'paused_reason': row[7], 'calls_taken': int(row[8] or 0),
                    'last_call_at': _stamp(row[9]) or None, 'in_call': bool(row[10]),
                    'on_station': row[11], 'first_seen_at': row[12].isoformat() if row[12] else None})
    return out


def queue_member(cursor, queue, interface):
    cursor.execute("SELECT 1 FROM pbx_queue_members WHERE queue = %s AND interface = %s",
                   (str(queue or '')[:32], str(interface or '')[:120]))
    return cursor.fetchone() is not None


def queue_log(cursor, limit=100, days=30):
    cursor.execute("""
        SELECT id, at, action, queue, interface, ext, name, membership, message, requested_by
          FROM pbx_queue_log WHERE at >= %s ORDER BY at DESC, id DESC LIMIT %s
    """, (now_almaty().replace(tzinfo=None) - timedelta(days=int(days)), int(limit)))
    return [{'id': int(row[0]), 'at': _stamp(row[1]), 'action': row[2], 'queue': row[3],
             'interface': row[4], 'ext': row[5], 'name': row[6], 'membership': row[7],
             'message': row[8], 'requested_by': row[9]} for row in cursor.fetchall()]


# ── уборка ───────────────────────────────────────────────────────────────────

def cleanup_due(cursor, hours=12):
    cursor.execute("SELECT cleaned_at FROM pbx_connector_state WHERE id = 1")
    row = cursor.fetchone()
    if row and row[0] and row[0] > datetime.now(row[0].tzinfo) - timedelta(hours=hours):
        return False
    cursor.execute("""
        INSERT INTO pbx_connector_state (id, cleaned_at) VALUES (1, NOW())
        ON CONFLICT (id) DO UPDATE SET cleaned_at = NOW()
    """)
    return True


def drop_expired(cursor):
    cursor.execute("DELETE FROM pbx_calls WHERE started_at < %s",
                   (now_almaty().replace(tzinfo=None) - timedelta(days=PBX_CALLS_RETENTION_DAYS),))
    calls = cursor.rowcount or 0
    cursor.execute("DELETE FROM pbx_commands WHERE created_at < NOW() - make_interval(days => %s)",
                   (PBX_COMMANDS_RETENTION_DAYS,))
    commands = cursor.rowcount or 0
    log_rows = 0
    cursor.execute("SELECT to_regclass('public.pbx_queue_log') IS NOT NULL")
    row = cursor.fetchone()
    if row and row[0]:
        cursor.execute("DELETE FROM pbx_queue_log WHERE created_at < NOW() - make_interval(days => %s)",
                       (PBX_QUEUE_LOG_RETENTION_DAYS,))
        log_rows = cursor.rowcount or 0
    return calls + commands + log_rows
