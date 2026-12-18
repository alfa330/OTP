# -*- coding: utf-8 -*-
"""SQL-слой раздела «Касания».

Функции принимают ГОТОВЫЙ курсор (из Database._get_cursor) и не управляют ни
пулом, ни транзакцией — их держит вызывающий. Так же устроены wiki, crm,
parcels и call_qa.

Здесь это важно вдвойне: перезапись суток — это DELETE и INSERT по одной и той
же дате. Возьми каждая функция своё соединение, и посреди синхронизации сутки
на секунду оказались бы пустыми — ровно в тот момент, когда кто-то читает
таблицу.
"""

import json
import os
from datetime import date, datetime, timedelta

from psycopg2.extras import Json, execute_values

from common import marketing_access
from test_numbers import keys as test_keys

from . import access, queue_facts, sync, touches as touches_mod, zones
from .schema import RETENTION_DAYS

# Смещение Алматы от UTC. Render живёт в UTC, и «сегодня» у него до 06:00 по
# Алматы ещё вчерашнее. Считаем сдвигом, а не ZoneInfo: у Казахстана с
# 01.03.2024 одна зона без перевода часов, а tzdata на контейнере может и не
# оказаться (тот же приём в parcels/queries.py).
_ALMATY_OFFSET = timedelta(hours=5)


def now_almaty():
    return datetime.utcnow() + _ALMATY_OFFSET


def today_almaty():
    return now_almaty().date()


# ─────────────────────────────────────────────────────────────────────────────
# Контекст доступа
# ─────────────────────────────────────────────────────────────────────────────

_ACCESS_CONTEXT_SQL = """
WITH me AS (
    SELECT id, name, role, department_id, job_title, status FROM users WHERE id = %(user_id)s
),
headed AS (
    SELECT d.id, d.code FROM departments d
     WHERE d.head_user_id = %(user_id)s AND d.is_active
)
SELECT
    (SELECT name          FROM me),
    (SELECT role          FROM me),
    (SELECT department_id FROM me),
    (SELECT d.code FROM departments d WHERE d.id = (SELECT department_id FROM me)),
    COALESCE((SELECT array_agg(id)   FROM headed), '{}'),
    COALESCE((SELECT array_agg(code) FROM headed), '{}'),
    (SELECT job_title     FROM me),
    (SELECT status        FROM me)
"""


def load_access_context(cursor, user_id):
    cursor.execute(_ACCESS_CONTEXT_SQL, {'user_id': int(user_id)})
    row = cursor.fetchone()
    if not row or row[1] is None:
        return None
    name, role, department_id, department_code, headed_ids, headed_codes, job_title, status = row
    return {
        'user_id': int(user_id),
        'name': name,
        'role': access.normalize_role(role),
        'department_id': department_id,
        'department_code': department_code,
        'headed_department_ids': list(headed_ids or []),
        'headed_department_codes': list(headed_codes or []),
        # Должность в «Маркетинге» (таблица владельца 08.12.2026): по ней раздел открыт
        # главе, таргетологу и контекстологу (access.can_open_section).
        'marketing_position': marketing_access.position_of(
            role=role, department_code=department_code, headed_department_codes=headed_codes,
            job_title=job_title, status=status),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Справочник внутренних номеров
# ─────────────────────────────────────────────────────────────────────────────

# Номер берётся из карточки сотрудника, а если там пусто — из профиля оператора.
# Один человек может встретиться дважды, и один номер — за двумя людьми: это не
# ошибка выборки, а живое состояние базы (номер уволившегося отдают новому).
_DB_OPERATORS_SQL = """
SELECT COALESCE(NULLIF(TRIM(u.sip_number), ''), NULLIF(TRIM(op.sip_number), '')) AS ext,
       u.name, u.hire_date, d.name AS direction, dp.code AS department
  FROM users u
  LEFT JOIN operator_profiles op ON op.user_id = u.id
  LEFT JOIN directions d  ON d.id  = COALESCE(u.direction_id, op.direction_id)
  LEFT JOIN departments dp ON dp.id = COALESCE(u.department_id, d.department_id)
 WHERE COALESCE(NULLIF(TRIM(u.sip_number), ''), NULLIF(TRIM(op.sip_number), '')) IS NOT NULL
"""


def db_operator_rows(cursor):
    cursor.execute(_DB_OPERATORS_SQL)
    return [{'ext': row[0], 'name': row[1], 'hire_date': row[2],
             'direction': row[3], 'department': row[4]} for row in cursor.fetchall()]


def save_directory(cursor, directory):
    """Перезаписывает справочник целиком.

    Именно перезаписывает, а не доливает: пропавший из обоих источников номер
    должен исчезнуть и отсюда, иначе он останется подписан человеком, которого
    там уже нет. Касания на него не ссылаются внешним ключом — на них лежит
    только сам номер, — так что удалять безопасно.
    """
    cursor.execute("DELETE FROM cdr_operators")
    if not directory:
        return 0
    payload = [(ext, Json(record['periods']), record.get('station') or '',
                record.get('source') or '') for ext, record in directory.items()]
    execute_values(cursor, """
        INSERT INTO cdr_operators (ext, periods, station, source)
        VALUES %s
    """, payload)
    return len(payload)


def load_directory(cursor):
    cursor.execute("SELECT ext, periods, station, source FROM cdr_operators")
    out = {}
    for ext, periods, station, source in cursor.fetchall():
        if isinstance(periods, str):
            periods = json.loads(periods)
        out[str(ext)] = {'periods': periods or [], 'station': station, 'source': source}
    return out


def directory_updated_at(cursor):
    cursor.execute("SELECT MAX(updated_at) FROM cdr_operators")
    row = cursor.fetchone()
    return row[0] if row else None


# ─────────────────────────────────────────────────────────────────────────────
# Состояние выкачки по суткам
# ─────────────────────────────────────────────────────────────────────────────

def day_states(cursor, day_from, day_to):
    cursor.execute("""
        SELECT day, status, rows_fetched, touches, complete, claimed_at,
               finished_at, attempts, error
          FROM cdr_sync_days
         WHERE day BETWEEN %s AND %s
         ORDER BY day
    """, (day_from, day_to))
    return [{
        'day': row[0].isoformat(), 'status': row[1], 'rows_fetched': row[2],
        'touches': row[3], 'complete': row[4],
        'claimed_at': row[5].isoformat() if row[5] else None,
        'finished_at': row[6].isoformat() if row[6] else None,
        'attempts': row[7], 'error': row[8],
    } for row in cursor.fetchall()]


def enqueue_days(cursor, days, requested_by=None):
    """Ставит сутки в очередь мосту.

    Уже стоящие в очереди не трогаются: повторный вход в раздел не должен
    сбрасывать счётчик попыток и не должен отбирать задание у моста, который
    прямо сейчас его выполняет.
    """
    if not days:
        return 0
    cursor.execute("""
        INSERT INTO cdr_sync_days (day, status, requested_at, requested_by)
        SELECT d, 'pending', NOW(), %(by)s
          FROM unnest(%(days)s::date[]) AS d
        ON CONFLICT (day) DO UPDATE
           SET status = 'pending', requested_at = NOW(), error = NULL,
               claimed_at = NULL, claimed_by = NULL
         WHERE cdr_sync_days.status <> 'running'
            OR cdr_sync_days.claimed_at IS NULL
            OR cdr_sync_days.claimed_at < NOW() - make_interval(mins => %(stale)s)
    """, {'days': list(days), 'by': requested_by, 'stale': sync.STALE_MINUTES})
    return cursor.rowcount or 0


def claim_days(cursor, agent_id, limit=1):
    """Мост забирает следующие сутки в работу.

    `FOR UPDATE SKIP LOCKED` — чтобы два экземпляра моста (например, старый не
    добили, а новый уже поставили) не взяли одни и те же сутки. Свежие идут
    первыми: человек, который прямо сейчас смотрит на прогресс, ждёт последние
    дни, а не позапрошлый месяц.
    """
    cursor.execute("""
        WITH next AS (
            SELECT day FROM cdr_sync_days
             WHERE attempts < %(max_attempts)s
               AND (status = 'pending'
                    OR (status = 'running'
                        AND claimed_at < NOW() - make_interval(mins => %(stale)s)))
             ORDER BY day DESC
             LIMIT %(limit)s
             FOR UPDATE SKIP LOCKED
        )
        UPDATE cdr_sync_days d
           SET status = 'running', claimed_at = NOW(), claimed_by = %(agent)s,
               attempts = d.attempts + 1, error = NULL
          FROM next
         WHERE d.day = next.day
     RETURNING d.day, d.attempts
    """, {'stale': sync.STALE_MINUTES, 'limit': int(limit),
          'max_attempts': sync.MAX_ATTEMPTS, 'agent': str(agent_id or '')[:120]})
    return [{'day': row[0].isoformat(), 'attempts': row[1]} for row in cursor.fetchall()]


def mark_day_done(cursor, day, rows_fetched, touches, complete):
    cursor.execute("""
        INSERT INTO cdr_sync_days (day, status, rows_fetched, touches, complete,
                                   finished_at, attempts)
        VALUES (%s, 'done', %s, %s, %s, NOW(), 1)
        ON CONFLICT (day) DO UPDATE
           SET status = 'done', rows_fetched = EXCLUDED.rows_fetched,
               touches = EXCLUDED.touches, complete = EXCLUDED.complete,
               finished_at = NOW(), error = NULL,
               -- Счётчик обнуляем: он считает попытки ПОДРЯД. Иначе сутки,
               -- которые каждый день дочитываются штатно (сегодняшние), за
               -- неделю упрутся в потолок и перестанут обновляться совсем.
               attempts = 0
    """, (day, int(rows_fetched), int(touches), bool(complete)))


def mark_day_error(cursor, day, error):
    cursor.execute("""
        INSERT INTO cdr_sync_days (day, status, finished_at, error, attempts)
        VALUES (%s, 'error', NOW(), %s, 1)
        ON CONFLICT (day) DO UPDATE
           SET status = 'error', finished_at = NOW(), error = EXCLUDED.error,
               attempts = cdr_sync_days.attempts + 1
         -- Закрытые сутки отказом не портим: мост мог не справиться с ПОВТОРНЫМ
         -- чтением уже собранных суток, и терять из-за этого готовые данные
         -- (а вместе с ними и строку статуса, которую видит человек) незачем.
         WHERE cdr_sync_days.status <> 'done' OR NOT cdr_sync_days.complete
    """, (day, str(error)[:500]))


# Сутки, посреди которых сменилась станция: дата → момент смены (местное время, как started_at).
# Полный проход по таким суткам читает уже новую станцию, а в её базе нет звонков, которые
# старая успела принять после того, как с неё сняли копию. Их касания привёз мост со старой
# станции, пока та работала, и прежний DELETE суток стёр бы их без замены. Поэтому касания,
# начатые до смены, проход не сносит: присланные заново обновит INSERT … ON CONFLICT, а те,
# что знала только старая станция, остаются.
#
# 11.12.2026 АТС ОП переехала в облако: копию базы сняли около 00:54, старая станция принимала
# звонки до 03:53, новая — с 04:20 (телефоны переключили на неё в 04:19). 44 касания 00:56–03:46
# есть только у старой.
STATION_SWITCHES = {
    date(2026, 12, 11): datetime(2026, 12, 11, 4, 19),
}


def _insert_sql(table):
    """Вставка в таблицу отдела: имя — только из zones.TABLES, из запроса сюда не приходит."""
    if table not in zones.TABLES.values():
        raise ValueError('Неизвестная таблица касаний: %r' % (table,))
    return _TOUCH_INSERT_SQL.replace('cdr_touches', table)


def store_day(cursor, day, touches):
    """Сутки от моста — по отделам: звонки ОП в cdr_touches, СЗоВ в cdr_touches_szov. Обе
    таблицы в одной транзакции вызывающего: звонок, сменивший отдел при перечитке (появилась
    очередь), из прежней уходит вместе с её сутками."""
    parts = zones.split(touches)
    parts[zones.SZOV] = [szov_touch(touch) for touch in parts[zones.SZOV]]
    for zone, table in zones.TABLES.items():
        replace_day_touches(cursor, day, parts[zone], table=table)
    return {zone: len(rows) for zone, rows in parts.items()}


def store_live(cursor, day, touches):
    """Живое приращение — по отделам. Звонок, который раньше лежал у другого отдела (очередь
    станция назвала позже), оттуда убирается."""
    parts = zones.split(touches)
    parts[zones.SZOV] = [szov_touch(touch) for touch in parts[zones.SZOV]]
    for zone, table in zones.TABLES.items():
        if not parts[zone]:
            continue
        upsert_touches(cursor, day, parts[zone], table=table)
        for other, other_table in zones.TABLES.items():
            if other != zone:
                delete_touches(cursor, day, parts[zone], table=other_table)
    return sum(len(rows) for rows in parts.values())


def szov_touch(touch):
    """Касание СЗоВ как его хранить. У очередей СЗоВ приветствие — часть самой очереди
    («Join Announcement»), поэтому звонок, брошенный на приветствии, приходит уже с номером
    очереди и выглядит непринятым. Вход в очередь станция пишет после приветствия: нет ни входа,
    ни ожидания — клиент до очереди не дошёл, и потерянным звонок не считается (как «Бросили
    трубку на приветствии» у Oktell). За 12–17.12.2026 у всех 821 непринятых ОП вход был."""
    if (touch.get('call_type') == touches_mod.TYPE_IN_MISSED and not touch.get('queued_at')
            and touch.get('wait_seconds') in (None, '')):
        return dict(touch, call_type=touches_mod.TYPE_IN_BEFORE_QUEUE,
                    result=touches_mod.RESULT_BEFORE_QUEUE)
    return touch


def replace_day_touches(cursor, day, touches, table='cdr_touches'):
    """Кладёт касания суток, снеся прежние.

    DELETE + INSERT, а не UPSERT: у звонка мог поменяться linkedid-состав
    (станция дописала плечи), и прежняя строка осталась бы сиротой. Обе операции
    в одной транзакции вызывающего, так что пустых суток снаружи не видно.

    Сутки смены станции (`STATION_SWITCHES`) сносятся только с момента смены.
    """
    insert_sql = _insert_sql(table)
    switched_at = STATION_SWITCHES.get(day)
    if switched_at is None:
        cursor.execute("DELETE FROM " + table + " WHERE call_day = %s", (day,))
    else:
        cursor.execute("DELETE FROM " + table + " WHERE call_day = %s AND started_at >= %s",
                       (day, switched_at))
    if not touches:
        return 0
    payload = _touch_values(day, touches)
    execute_values(cursor, insert_sql + """
        ON CONFLICT (linkedid, phone) DO UPDATE SET
            call_day = EXCLUDED.call_day, started_at = EXCLUDED.started_at,
            answered_at = EXCLUDED.answered_at, ext = EXCLUDED.ext,
            call_type = EXCLUDED.call_type, result = EXCLUDED.result,
            talk_seconds = EXCLUDED.talk_seconds, dial_seconds = EXCLUDED.dial_seconds,
            queue = EXCLUDED.queue, recording_url = EXCLUDED.recording_url,
            legs = EXCLUDED.legs, queued_at = EXCLUDED.queued_at,
            wait_seconds = EXCLUDED.wait_seconds,
            talk_measured_seconds = EXCLUDED.talk_measured_seconds,
            hangup_side = EXCLUDED.hangup_side,
            line_number = EXCLUDED.line_number,
            ring_ms = EXCLUDED.ring_ms
    """, payload, page_size=1000)
    return len(payload)


# ─────────────────────────────────────────────────────────────────────────────
# Состояние моста
# ─────────────────────────────────────────────────────────────────────────────

_TOUCH_INSERT_SQL = """
        INSERT INTO cdr_touches (
            linkedid, phone, call_day, started_at, answered_at, ext, call_type,
            result, talk_seconds, dial_seconds, queue, recording_url, legs,
            queued_at, wait_seconds, talk_measured_seconds, hangup_side, line_number, ring_ms)
        VALUES %s
"""

# Приращение не стирает точные факты очереди: COALESCE оставляет прежнее значение,
# когда мост прислал пусто. Иначе цикл, в котором журнал очередей станции не
# ответил, обнулял бы уже известное ожидание — и табло теряло бы SL до конца суток.
# Полный проход по суткам (`replace_day_touches`) кладёт своё поверх: он истина.
_TOUCH_UPSERT_SQL = _TOUCH_INSERT_SQL + """
        ON CONFLICT (linkedid, phone) DO UPDATE SET
            call_day = EXCLUDED.call_day, started_at = EXCLUDED.started_at,
            answered_at = COALESCE(EXCLUDED.answered_at, cdr_touches.answered_at),
            ext = EXCLUDED.ext,
            call_type = EXCLUDED.call_type, result = EXCLUDED.result,
            talk_seconds = EXCLUDED.talk_seconds, dial_seconds = EXCLUDED.dial_seconds,
            queue = EXCLUDED.queue, recording_url = EXCLUDED.recording_url,
            legs = EXCLUDED.legs,
            queued_at = COALESCE(EXCLUDED.queued_at, cdr_touches.queued_at),
            wait_seconds = COALESCE(EXCLUDED.wait_seconds, cdr_touches.wait_seconds),
            talk_measured_seconds = COALESCE(EXCLUDED.talk_measured_seconds,
                                             cdr_touches.talk_measured_seconds),
            hangup_side = CASE WHEN EXCLUDED.hangup_side <> '' THEN EXCLUDED.hangup_side
                               ELSE cdr_touches.hangup_side END,
            line_number = CASE WHEN EXCLUDED.line_number <> '' THEN EXCLUDED.line_number
                               ELSE cdr_touches.line_number END,
            -- Звон идёт вместе с итогом «Клиент сбросил», а итог приращение пишет всегда:
            -- оставить старый звон при новом итоге значило бы показать его не тому звонку.
            ring_ms = EXCLUDED.ring_ms
"""


def _int_or_none(value):
    """Секунды из тела моста: None означает «станция не сказала», и ноль его не заменяет."""
    if value is None or value == '':
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _touch_values(day, touches):
    return [(
        str(touch['linkedid'])[:64], touch['phone'][:16], day,
        touch['started_at'], touch['answered_at'] or None,
        (touch['ext'] or '')[:8], touch['call_type'][:32], touch['result'][:32],
        int(touch['talk_seconds']), int(touch['dial_seconds']),
        (touch['queue'] or '')[:64], touch['recording_url'] or None,
        min(int(touch['legs']), 32000),
        touch.get('queued_at') or None,
        _int_or_none(touch.get('wait_seconds')),
        _int_or_none(touch.get('talk_measured_seconds')),
        (touch.get('hangup_side') or '')[:16],
        (touch.get('line_number') or '')[:16],
        _int_or_none(touch.get('ring_ms')),
    ) for touch in touches]


def upsert_touches(cursor, day, touches, table='cdr_touches'):
    """Живое приращение сегодняшних суток: только присланные касания, без сноса
    остальных. Так мост каждые двадцать секунд досылает то, что изменилось, а
    ночной полный проход по суткам (`replace_day_touches`) потом кладёт
    окончательную версию поверх — он остаётся истиной, приращение — черновиком."""
    if not touches:
        return 0
    if table not in zones.TABLES.values():
        raise ValueError('Неизвестная таблица касаний: %r' % (table,))
    execute_values(cursor, _TOUCH_UPSERT_SQL.replace('cdr_touches', table), _touch_values(day, touches))
    return len(touches)


def delete_everywhere(cursor, day, keys):
    """Убрать касания у обоих отделов: мост отдела не знает и присылает только ключи."""
    return sum(delete_touches(cursor, day, keys, table=table) for table in zones.TABLES.values())


def delete_touches(cursor, day, keys, table='cdr_touches'):
    """Убрать касания, которых в живом снимке моста больше нет (станция переписала
    плечи, и звонок сменил linkedid). Единицы в сутки, поэтому построчно."""
    if table not in zones.TABLES.values():
        raise ValueError('Неизвестная таблица касаний: %r' % (table,))
    removed = 0
    for key in keys or ():
        cursor.execute(
            "DELETE FROM " + table + " WHERE call_day = %s AND linkedid = %s AND phone = %s",
            (day, str(key.get('linkedid') or '')[:64], str(key.get('phone') or '')[:16]))
        removed += cursor.rowcount or 0
    return removed


def agent_seen(cursor, *, hostname=None, version=None, station_url=None,
               error=None, days_sent=0, rows_read=0, agent_key=None, live=False):
    """Отметка «мост на связи». Зовётся на каждом его запросе.

    Счётчики накопительные: по ним видно, работает мост или просто здоровается.
    Ошибка НЕ затирается пустой при следующем удачном заходе — рядом лежит её
    время, и «последняя ошибка вчера в 3 ночи» это другой разговор, чем
    «последняя ошибка минуту назад».

    agent_key — идентификатор ключа подписи. По нему при ротации видно, что
    мост уже говорит новым ключом и старый можно убирать. live — отметка
    живого приращения сегодняшних суток, отдельная от общего «на связи».
    """
    cursor.execute("""
        INSERT INTO cdr_agent_state (id, last_seen_at, hostname, version,
                                     station_url, last_error, last_error_at,
                                     days_sent, rows_read, agent_key, live_at)
        VALUES (1, NOW(), %(host)s, %(version)s, %(station)s, %(error)s,
                CASE WHEN %(error)s IS NULL THEN NULL ELSE NOW() END,
                %(days)s, %(rows)s, %(key)s,
                CASE WHEN %(live)s THEN NOW() ELSE NULL END)
        ON CONFLICT (id) DO UPDATE SET
            last_seen_at  = NOW(),
            hostname      = COALESCE(EXCLUDED.hostname, cdr_agent_state.hostname),
            version       = COALESCE(EXCLUDED.version, cdr_agent_state.version),
            station_url   = COALESCE(EXCLUDED.station_url, cdr_agent_state.station_url),
            last_error    = COALESCE(EXCLUDED.last_error, cdr_agent_state.last_error),
            last_error_at = CASE WHEN %(error)s IS NULL
                                 THEN cdr_agent_state.last_error_at ELSE NOW() END,
            days_sent     = cdr_agent_state.days_sent + %(days)s,
            rows_read     = cdr_agent_state.rows_read + %(rows)s,
            agent_key     = COALESCE(EXCLUDED.agent_key, cdr_agent_state.agent_key),
            live_at       = CASE WHEN %(live)s THEN NOW() ELSE cdr_agent_state.live_at END
    """, {'host': hostname, 'version': version, 'station': station_url,
          'error': (str(error)[:500] if error else None),
          'days': int(days_sent), 'rows': int(rows_read),
          'key': (str(agent_key)[:32] if agent_key else None),
          'live': bool(live)})


def agent_state(cursor):
    cursor.execute("""
        SELECT last_seen_at, hostname, version, station_url, last_error,
               last_error_at, days_sent, rows_read, agents_at, agent_key, live_at
          FROM cdr_agent_state WHERE id = 1
    """)
    row = cursor.fetchone()
    if not row:
        return {'connected': False, 'last_seen_at': None}
    return {
        'connected': bool(row[0]),
        'last_seen_at': row[0].isoformat() if row[0] else None,
        'hostname': row[1], 'version': row[2], 'station_url': row[3],
        'last_error': row[4],
        'last_error_at': row[5].isoformat() if row[5] else None,
        'days_sent': row[6], 'rows_read': row[7],
        'agents_at': row[8].isoformat() if row[8] else None,
        'agent_key': row[9],
        'live_at': row[10].isoformat() if len(row) > 10 and row[10] else None,
    }


def save_queue_calls(cursor, calls):
    """Звонки из журнала очередей, которых ещё нет в CDR (мост 1.4.0). Список заменяется
    целиком: это снимок «кто сейчас в очереди или на разговоре», а не журнал."""
    cursor.execute("""
        UPDATE cdr_agent_state SET queue_calls = %s, queue_calls_at = NOW() WHERE id = 1
    """, (Json(list(calls or [])),))


def load_queue_calls(cursor):
    """(список, когда снят) — или (None, None), если мост его ни разу не присылал.

    Отдельно от agent_state: в списке номера клиентов, а состояние моста уходит в
    интерфейс раздела целиком."""
    cursor.execute("SELECT queue_calls, queue_calls_at FROM cdr_agent_state WHERE id = 1")
    row = cursor.fetchone()
    if not row or row[0] is None:
        return None, None
    calls = row[0] if isinstance(row[0], list) else json.loads(row[0] or '[]')
    return calls, row[1]


def save_station_agents(cursor, agents):
    """Справочник агентов станции, присланный мостом.

    Лежит сырым: справочник номеров пересобирается и тогда, когда мост молчит,
    а второй раз просить его об этом было бы не у кого.
    """
    cursor.execute("""
        INSERT INTO cdr_agent_state (id, station_agents, agents_at)
        VALUES (1, %s, NOW())
        ON CONFLICT (id) DO UPDATE
           SET station_agents = EXCLUDED.station_agents, agents_at = NOW()
    """, (Json(agents or {}),))


def load_station_agents(cursor):
    cursor.execute("SELECT station_agents FROM cdr_agent_state WHERE id = 1")
    row = cursor.fetchone()
    value = row[0] if row else None
    if isinstance(value, str):
        value = json.loads(value)
    return {str(k): str(v or '') for k, v in (value or {}).items()}


def drop_expired(cursor, retention_days=RETENTION_DAYS):
    """Убирает кэш старше срока хранения. Это кэш: понадобится — мост принесёт
    заново. Зовётся не чаще раза в сутки (см. `cleanup_due`)."""
    edge = today_almaty() - timedelta(days=int(retention_days))
    removed = 0
    for table in zones.TABLES.values():
        cursor.execute("DELETE FROM " + table + " WHERE call_day < %s", (edge,))
        removed += cursor.rowcount or 0
    cursor.execute("DELETE FROM cdr_sync_days WHERE day < %s", (edge,))
    cursor.execute("""
        INSERT INTO cdr_agent_state (id, cleaned_at) VALUES (1, NOW())
        ON CONFLICT (id) DO UPDATE SET cleaned_at = NOW()
    """)
    return removed


def cleanup_due(cursor, hours=24):
    """Пора ли убираться. Отдельным запросом, а не по расписанию: своего
    планировщика у раздела нет, а мост стучится и так — уборку вешаем на его
    холостой заход, когда работы всё равно нет."""
    cursor.execute("""
        SELECT cleaned_at IS NULL
            OR cleaned_at < NOW() - make_interval(hours => %s)
          FROM cdr_agent_state WHERE id = 1
    """, (int(hours),))
    row = cursor.fetchone()
    return True if row is None else bool(row[0])


# ─────────────────────────────────────────────────────────────────────────────
# Чтение касаний
# ─────────────────────────────────────────────────────────────────────────────

# Короткий сброс (IC-377) — SQL-двойник touches.is_short_drop: входящий без разговора,
# прождавший в очереди меньше touches.SHORT_DROP_SECONDS. В базе такого типа нет — касание
# лежит, как его прислал мост, а признак выводится при чтении из ожидания по журналу очередей
# (поэтому он действует и на прошлые сутки). Параметры — SHORT_DROP_PARAMS (их берёт и _params).
SHORT_DROP_SQL = (
    "(t.call_type IN (%(in_type)s, %(in_missed_type)s)"
    " AND NOT (t.call_type = %(in_type)s AND COALESCE(t.talk_seconds, 0) > 0)"
    " AND t.wait_seconds IS NOT NULL AND t.wait_seconds < %(short_drop_seconds)s)")
SHORT_DROP_PARAMS = {
    'in_type': touches_mod.TYPE_IN,
    'in_missed_type': touches_mod.TYPE_IN_MISSED,
    'short_drop_seconds': touches_mod.SHORT_DROP_SECONDS,
}


def _sql_text(value):
    return "'" + str(value).replace("'", "''") + "'"


# То же правило с подставленными значениями — для запросов с позиционными параметрами
# («Расчёт ресурсов · Основа ОП» и ночной прогноз ОП в resource_fte): значения — постоянные
# кода, а не ввод, поэтому их можно вписать в текст запроса.
SHORT_DROP_LITERAL_SQL = SHORT_DROP_SQL % {
    'in_type': _sql_text(touches_mod.TYPE_IN),
    'in_missed_type': _sql_text(touches_mod.TYPE_IN_MISSED),
    'short_drop_seconds': int(touches_mod.SHORT_DROP_SECONDS),
}

# Тип касания, как его показывает раздел: короткий сброс — своим типом (сегмент фильтра,
# колонка «Тип» в таблице и в файле), остальное — как в базе. По нему же фильтр по типу:
# «Не приняли» коротких сбросов не показывает — непринятыми они не считаются.
CALL_TYPE_SQL = ("(CASE WHEN " + SHORT_DROP_SQL + " THEN %(short_drop_type)s"
                 " ELSE t.call_type END)")

_FILTER_SQL = """
  FROM cdr_touches t
  LEFT JOIN cdr_missed_leads ml ON ml.linkedid = t.linkedid AND ml.phone = t.phone
 WHERE t.call_day BETWEEN %(day_from)s AND %(day_to)s
   AND (%(call_type)s IS NULL OR """ + CALL_TYPE_SQL + """ = %(call_type)s)
   AND (%(result)s    IS NULL OR t.result    = %(result)s)
   AND (%(ext)s       IS NULL OR t.ext       = %(ext)s)
   AND (%(queue)s     IS NULL OR t.queue LIKE '%%' || %(queue)s || '%%')
   AND (%(phone)s     IS NULL OR t.phone LIKE '%%' || %(phone)s || '%%')
   AND (NOT %(talked_only)s OR t.talk_seconds > 0)
   AND (NOT %(amo_only)s OR ml.amo_lead_id IS NOT NULL OR ml.syntony_sent_at IS NOT NULL)
   AND (NOT %(park_on)s OR CASE
          WHEN t.line_number = ANY(%(park_known)s)
               AND (t.call_type = 'Исходящий' OR t.queue = '')
          THEN t.line_number = ANY(%(park_lines)s)
          ELSE split_part(t.queue, ',', 1) = ANY(%(park_queues)s) END)
""" + "   AND " + test_keys.sql_not_test('t.phone', digits=True) + "\n"
# Номера «Реестра тестовых номеров» (test_numbers) не входят в раздел вовсе: ни в
# итоги, ни в таблицу, ни в выгрузку. Тесты видны в самом реестре. Номер касания —
# ровно десять цифр, поэтому сравнение без регулярного выражения.
# Условие по парку — то же правило, что cdr/lines.py:park_queue: входящий называется
# по своей очереди, исходящий и бесочередный — по очереди своего номера. Списки
# готовит lines.park_filter; пустой список — `= ANY('{}')`, то есть «ни одного».
#
# Журнал робота пропущенных (`cdr_missed_leads`, задача #291) присоединён по ключу
# касания. Ключ у журнала первичный, поэтому LEFT JOIN строк не множит, и счётчики
# итогов, операторов и дней остаются ровно теми же, что без него. «Передан в amoCRM» —
# это amo_lead_id: сделка есть, заведена ли по этому звонку или раньше по тому же клиенту;
# «передан в Syntony» (SALES-4) — syntony_sent_at: номера заявки Syntony не отдаёт.


def _params(day_from, day_to, filters):
    filters = filters or {}
    park = filters.get('park_filter')
    return {
        'day_from': day_from, 'day_to': day_to,
        'call_type': filters.get('call_type') or None,
        'result': filters.get('result') or None,
        'ext': filters.get('ext') or None,
        'queue': filters.get('queue') or None,
        'phone': filters.get('phone') or None,
        'talked_only': bool(filters.get('talked_only')),
        'amo_only': bool(filters.get('amo_only')),
        'park_on': park is not None,
        'park_queues': list(park[0]) if park else [],
        'park_lines': list(park[1]) if park else [],
        'park_known': list(park[2]) if park else [],
        'before_queue_type': touches_mod.TYPE_IN_BEFORE_QUEUE,
        **SHORT_DROP_PARAMS,
        'short_drop_type': touches_mod.TYPE_IN_SHORT_DROP,
    }


# Звонки, не дошедшие до очереди, и короткие сбросы (IC-377) видны строками таблицы и в
# файле, но ни в один итог не входят: оператору они не поступали или клиент положил трубку
# раньше, чем его могли взять. «Касаний», «Операторы», «По дням» и разрезы их не видят.
# Условие дописывается к _FILTER_SQL в каждом итоге.
COUNTED_SQL = " AND t.call_type <> %(before_queue_type)s AND NOT " + SHORT_DROP_SQL


# Разговор: точное значение со станции (плечо агента), а без него — billsec строки,
# которую отдала надстройка. У входящего эта строка идёт от ПРИХОДА звонка, поэтому
# включает и приветствие, и ожидание: у звонка 16.09 01:02:14 там 49 секунд против
# 31 секунды настоящего разговора — ровно столько же, сколько длится файл записи.
TALK_SQL = "COALESCE(t.talk_measured_seconds, t.talk_seconds)"


# Тип — CALL_TYPE_SQL: у короткого сброса строка таблицы и файла называет его сама.
_COLUMNS = ("t.started_at, t.answered_at, t.phone, t.ext, " + CALL_TYPE_SQL + ", t.result, "
            + TALK_SQL + ", t.dial_seconds, t.queue, t.recording_url, "
            "t.linkedid, t.legs, t.queued_at, t.wait_seconds, t.talk_measured_seconds, "
            "t.hangup_side, t.line_number, t.ring_ms")

# Что робот пропущенных решил по звонку. Отдельным хвостом, а не внутри _COLUMNS: те же
# восемнадцать колонок читают сверки и тесты, и хвост в них не нужен.
_MISSED_COLUMNS = ", ml.status, ml.amo_lead_id, ml.reason, ml.error, ml.crm, ml.syntony_sent_at"
_TOUCH_WIDTH = 18
_MISSED_WIDTH = 6

# Адрес сделки в интерфейсе amoCRM. Домен — тот же, которым ходит клиент amoCRM
# (amocrm/leads.py, переменная AMO_DOMAIN); здесь без импорта клиента: он тянет requests.
AMO_LEAD_URL = 'https://%s/leads/detail/%%s' % (
    (os.getenv('AMO_DOMAIN') or 'igroupkz.amocrm.ru').strip())


def _missed_view(status, lead_id, reason, error, crm=None, syntony_sent_at=None):
    """Хвост строки → поля касания для метки «в amoCRM» / «в Syntony».

    amo_state: 'sent' — сделка есть (заведена или была) или заявку приняла Syntony;
    'error' — повторы кончились, и это видно, чтобы перезвонили руками; 'answered' — клиент
    дозвонился, передавать было нечего; '' — робот этот звонок не разбирал, ещё идёт минута
    или робот повторяет передачу (`error` до исчерпания попыток — не повод звать человека:
    через пару минут сделка может появиться сама).

    missed_crm: 'syntony' | 'amo' — о какой CRM речь. Сделка amoCRM у строки — значит,
    amoCRM; иначе — куда робот передавал (пусто у строк до переезда — тоже amoCRM)."""
    if lead_id or syntony_sent_at:
        state = 'sent'
    elif status == 'failed':
        state = 'error'
    elif status == 'answered':
        state = 'answered'
    else:
        state = ''
    syntony = not lead_id and (syntony_sent_at is not None or crm == 'syntony')
    return {
        'amo_state': state,
        'missed_crm': 'syntony' if syntony else 'amo',
        'amo_lead_id': int(lead_id) if lead_id else None,
        'amo_url': (AMO_LEAD_URL % int(lead_id)) if lead_id else '',
        'amo_note': (reason or '') if state != 'error' else (error or reason or ''),
    }


def _row_to_touch(row):
    queued_at = row[12]
    # Ожидание: сказанное станцией сильнее расчёта. Нет его — разность «ответили» и
    # «вошёл в очередь», а без входа считать не из чего: `started_at` у входящего это
    # строка, которую выбрала надстройка станции, и началом ожидания она не является.
    wait = row[13]
    if wait is None and queued_at and row[1]:
        wait = max(0, int((row[1] - queued_at).total_seconds()))
    return {
        'started_at': row[0].strftime('%Y-%m-%d %H:%M:%S') if row[0] else '',
        'answered_at': row[1].strftime('%Y-%m-%d %H:%M:%S') if row[1] else '',
        'phone': row[2], 'ext': row[3] or '', 'call_type': row[4], 'result': row[5],
        'talk_seconds': row[6], 'dial_seconds': row[7], 'queue': row[8] or '',
        'recording_url': row[9] or '',
        'has_recording': touches_mod.has_recording({'recording_url': row[9], 'talk_seconds': row[6]}),
        'linkedid': row[10], 'legs': row[11],
        # Приветствие (или меню) до очереди и ожидание в самой очереди — две разные
        # величины, которые прежняя колонка «Вызов всего» смешивала в одну.
        'queued_at': queued_at.strftime('%Y-%m-%d %H:%M:%S') if queued_at else '',
        # У не дошедшего до очереди весь звонок и есть приветствие: столько человек его
        # слушал, прежде чем положить трубку.
        'ivr_seconds': (int(row[7] or 0) if row[4] == touches_mod.TYPE_IN_BEFORE_QUEUE
                        else queue_facts.ivr_seconds(row[10], queued_at)),
        'wait_seconds': None if wait is None else int(wait),
        # Разговор без ожидания — им станция называет плечо агента. Пока его нет,
        # раздел показывает прежний talk_seconds (billsec строки очереди).
        'talk_measured_seconds': None if row[14] is None else int(row[14]),
        'hangup_side': row[15] or '',
        'line_number': row[16] or '',
        # Сколько звонил телефон, когда клиент положил трубку — только у «Клиент сбросил».
        # Строка в семнадцать колонок (сверки, собранные до колонки) звона не знает.
        'ring_ms': None if len(row) < _TOUCH_WIDTH or row[17] is None else int(row[17]),
    } | _missed_view(*(tuple(row[_TOUCH_WIDTH:_TOUCH_WIDTH + _MISSED_WIDTH])
                       + (None,) * _MISSED_WIDTH)[:_MISSED_WIDTH])


def count_touches(cursor, day_from, day_to, filters=None):
    cursor.execute("SELECT COUNT(*) " + _FILTER_SQL, _params(day_from, day_to, filters))
    return int(cursor.fetchone()[0])


def select_touches(cursor, day_from, day_to, filters=None, limit=100, offset=0):
    params = _params(day_from, day_to, filters)
    params['limit'] = int(limit)
    params['offset'] = int(offset)
    cursor.execute(
        "SELECT " + _COLUMNS + _MISSED_COLUMNS + _FILTER_SQL +
        " ORDER BY t.started_at, t.phone LIMIT %(limit)s OFFSET %(offset)s", params)
    return [_row_to_touch(row) for row in cursor.fetchall()]


def iter_touches(cursor, day_from, day_to, filters=None, chunk=5000):
    """Все касания периода порциями — для выгрузки.

    ОДИН запрос и `fetchmany`, а не страницы LIMIT/OFFSET. Причина не в скорости:
    соединение работает в READ COMMITTED, и каждая новая страница видела бы свой
    снимок. Мост в это время может перезаписать сутки периода (сегодняшние он
    дочитывает постоянно) — строки сдвинутся, и файл получит одни касания дважды,
    а другие потеряет. Один SELECT читается из одного снимка целиком.

    Порциями — чтобы не держать месяц в памяти дважды: здесь списком и в openpyxl.
    """
    cursor.execute(
        "SELECT " + _COLUMNS + _MISSED_COLUMNS + _FILTER_SQL
        + " ORDER BY t.started_at, t.linkedid, t.phone",
        _params(day_from, day_to, filters))
    while True:
        rows = cursor.fetchmany(int(chunk))
        if not rows:
            return
        for row in rows:
            yield _row_to_touch(row)


def summary(cursor, day_from, day_to, filters=None):
    """Сводка периода одним запросом — карточки над таблицей.

    Не дошедшие до очереди и короткие сбросы (IC-377) в «Касаний», «Входящих», «не
    приняли», «Клиентов» и внутренние номера не входят — их числа отдельно, `before_queue` и
    `short_drops`. Разговора и записи у них нет, так что остальные счётчики их не видят и
    так. Переданные роботом пропущенных считаются со всеми: короткий сброс робот передаёт
    на перезвон, как и раньше. Двойник на Python — touches.summarize."""
    counted = "t.call_type <> %(before_queue_type)s AND NOT " + SHORT_DROP_SQL
    cursor.execute("""
        SELECT COUNT(*) FILTER (WHERE """ + counted + """),
               COUNT(*) FILTER (WHERE t.talk_seconds > 0),
               COUNT(*) FILTER (WHERE t.call_type = 'Исходящий'),
               COUNT(*) FILTER (WHERE t.call_type = 'Входящий' AND NOT """ + SHORT_DROP_SQL + """),
               COUNT(*) FILTER (WHERE t.call_type = 'Входящий (не приняли)' AND NOT """ + SHORT_DROP_SQL + """),
               COALESCE(SUM(""" + TALK_SQL + """), 0),
               COUNT(DISTINCT t.ext) FILTER (WHERE t.ext <> '' AND NOT """ + SHORT_DROP_SQL + """),
               COUNT(DISTINCT t.phone) FILTER (WHERE """ + counted + """),
               COUNT(*) FILTER (WHERE t.recording_url IS NOT NULL AND """ + TALK_SQL + """ > 0),
               COUNT(*) FILTER (WHERE t.call_type = %(before_queue_type)s),
               COUNT(*) FILTER (WHERE ml.amo_lead_id IS NOT NULL),
               COUNT(*) FILTER (WHERE ml.amo_lead_id IS NULL AND ml.syntony_sent_at IS NOT NULL),
               COUNT(*) FILTER (WHERE """ + SHORT_DROP_SQL + """)
    """ + _FILTER_SQL, _params(day_from, day_to, filters))
    row = tuple(cursor.fetchone() or ()) + (0,) * 13
    return {
        'total': int(row[0]), 'talks': int(row[1]), 'outgoing': int(row[2]),
        'incoming': int(row[3]), 'incoming_missed': int(row[4]),
        'talk_seconds': int(row[5]), 'operators': int(row[6]),
        'phones': int(row[7]), 'with_recording': int(row[8]),
        'before_queue': int(row[9]),
        # Переданы роботом пропущенных — подпись у «не приняли»: в amoCRM (задача #291) и
        # в Syntony (SALES-4). В периоде, захватившем переезд, бывают обе.
        'amo_transferred': int(row[10] or 0),
        'syntony_transferred': int(row[11] or 0),
        'short_drops': int(row[12] or 0),
    }


def operator_stats(cursor, day_from, day_to, filters=None):
    """Разрез по внутренним номерам, с точностью ДО СУТОК.

    ФИО подставляется выше по справочнику: на касании его нет намеренно (см.
    schema.py). Группируем по (номер, сутки), а не по одному номеру на весь
    период, именно из-за справочника: номер уволившегося отдают новому
    сотруднику, и если период захватывает день передачи, весь номер записался бы
    на одного человека. Суток в периоде максимум 92, номеров — десятки, так что
    строк тут тысячи, а не миллионы.
    """
    cursor.execute("""
        SELECT t.ext,
               t.call_day,
               COUNT(*),
               COUNT(*) FILTER (WHERE t.talk_seconds > 0),
               COALESCE(SUM(""" + TALK_SQL + """), 0),
               COUNT(DISTINCT t.phone)
    """ + _FILTER_SQL + COUNTED_SQL + """
         GROUP BY t.ext, t.call_day
         ORDER BY t.ext, t.call_day
    """, _params(day_from, day_to, filters))
    return [{
        'ext': row[0] or '', 'day': row[1].isoformat(),
        'touches': int(row[2]), 'talks': int(row[3]),
        'talk_seconds': int(row[4]), 'phones': int(row[5]),
    } for row in cursor.fetchall()]


def breakdown(cursor, day_from, day_to, column, filters=None):
    """Разрезы «по типу» и «по результату» — считаются базой, а не при обходе
    строк: выгрузка стримит касания генератором и второго прохода по ним нет.

    column приходит не от пользователя, а из фиксированного набора — иначе это
    была бы подстановка в SQL.
    """
    if column not in ('call_type', 'result'):
        raise ValueError('breakdown: неизвестный разрез %r' % column)
    cursor.execute("SELECT t.%s, COUNT(*) " % column + _FILTER_SQL + COUNTED_SQL +
                   " GROUP BY t.%s ORDER BY COUNT(*) DESC" % column,
                   _params(day_from, day_to, filters))
    return [(row[0], int(row[1])) for row in cursor.fetchall()]


def daily_stats(cursor, day_from, day_to, filters=None):
    cursor.execute("""
        SELECT t.call_day,
               COUNT(*),
               COUNT(*) FILTER (WHERE t.talk_seconds > 0),
               COALESCE(SUM(""" + TALK_SQL + """), 0)
    """ + _FILTER_SQL + COUNTED_SQL + """
         GROUP BY t.call_day
         ORDER BY t.call_day
    """, _params(day_from, day_to, filters))
    return [{'day': row[0].isoformat(), 'touches': int(row[1]),
             'talks': int(row[2]), 'talk_seconds': int(row[3])}
            for row in cursor.fetchall()]


_COMPACT_COLUMNS = ("started_at, answered_at, ext, call_type, result, talk_seconds, "
                    "dial_seconds, queue, linkedid, "
                    "queued_at, wait_seconds, talk_measured_seconds, hangup_side")


def _compact_touch(row):
    """Строка `_COMPACT_COLUMNS` → касание в том виде, в каком его считает табло."""
    return {
        'started_at': row[0].strftime('%Y-%m-%d %H:%M:%S') if row[0] else '',
        'answered_at': row[1].strftime('%Y-%m-%d %H:%M:%S') if row[1] else '',
        'ext': row[2] or '', 'call_type': row[3] or '', 'result': row[4] or '',
        'talk_seconds': int(row[5] or 0), 'dial_seconds': int(row[6] or 0),
        'queue': row[7] or '',
        # Целая часть linkedid — секунда, когда звонок пришёл на станцию; табло по ней
        # находит вход в очередь после автоинформатора (op_wallboard.snapshot).
        'linkedid': row[8] or '',
        # Точные факты станции. Пусто — их нет, и табло считает по-старому; ноль
        # в ожидании значит «ответили в ту же секунду» и подменять его нечем.
        'queued_at': row[9].strftime('%Y-%m-%d %H:%M:%S') if row[9] else '',
        'wait_seconds': None if row[10] is None else int(row[10]),
        'talk_measured_seconds': None if row[11] is None else int(row[11]),
        'hangup_side': row[12] or '',
    }


def day_touches_compact(cursor, day, table='cdr_touches'):
    """Касания одних суток без телефона и ссылки на запись — ровно то, что нужно
    табло для итогов, разрезов по линиям, часам и операторам. Один SELECT по
    индексу call_day, тысячи строк, считается в памяти за миллисекунды.

    Не дошедших до очереди табло не видит вовсе: входящие у него — только дошедшие до
    очереди (решение владельца 21.09.2026), и строки без оператора ему не нужны."""
    cursor.execute("""
        SELECT """ + _COMPACT_COLUMNS + """
          FROM """ + table + """
         WHERE call_day = %s AND call_type <> %s
           AND """ + test_keys.sql_not_test(table + '.phone', digits=True) + """
    """, (day, touches_mod.TYPE_IN_BEFORE_QUEUE))
    return [_compact_touch(row) for row in cursor.fetchall()]


def incoming_touches_compact(cursor, day_from, day_to):
    """Входящие периода, дошедшие до очереди, — в том же виде, что касания табло, плюс
    сутки звонка (`call_day`). Сырьё «Отчёта по входу» (cdr/inbound_report.py): он
    считает их тем же правилом, что «Табло ОП», поэтому и форма строки та же.

    Только входящие с очередью: бросивших трубку на приветствии отчёт не видит, как и
    табло, а исходящие ему не нужны вовсе — это десятая часть касаний периода."""
    cursor.execute("""
        SELECT call_day, """ + _COMPACT_COLUMNS + """
          FROM cdr_touches
         WHERE call_day BETWEEN %s AND %s
           AND call_type IN (%s, %s) AND queue <> ''
           AND """ + test_keys.sql_not_test('cdr_touches.phone', digits=True) + """
    """, (day_from, day_to, touches_mod.TYPE_IN, touches_mod.TYPE_IN_MISSED))
    return [dict(_compact_touch(row[1:]), call_day=row[0].isoformat())
            for row in cursor.fetchall()]


def filter_values(cursor, day_from, day_to):
    """Что реально встречается в периоде — для выпадающих списков. Показывать в
    фильтре значение, которого в данных нет, значит обещать пустой результат."""
    cursor.execute("""
        SELECT DISTINCT result FROM cdr_touches
         WHERE call_day BETWEEN %s AND %s ORDER BY 1
    """, (day_from, day_to))
    results = [row[0] for row in cursor.fetchall() if row[0]]
    cursor.execute("""
        SELECT DISTINCT queue FROM cdr_touches
         WHERE call_day BETWEEN %s AND %s AND queue <> '' ORDER BY 1
    """, (day_from, day_to))
    queues = sorted({part for row in cursor.fetchall()
                     for part in str(row[0]).split(',') if part})
    return {'results': results, 'queues': queues}


def park_keys(cursor, day_from, day_to):
    """Что определяет парк касаний периода — номер, первая очередь и тип. Из этих
    сочетаний (их сотни, а не тысячи касаний) раздел собирает список парков для
    фильтра тем же правилом, что подписывает строки (cdr/lines.py:park)."""
    cursor.execute("""
        SELECT DISTINCT line_number, split_part(queue, ',', 1), call_type
          FROM cdr_touches
         WHERE call_day BETWEEN %s AND %s
    """, (day_from, day_to))
    return [{'line_number': row[0] or '', 'queue': row[1] or '', 'call_type': row[2] or ''}
            for row in cursor.fetchall()]


def line_queue_rows(cursor, since_day):
    """Куда уходили входящие на каждый наш номер: (номер, очередь, сколько звонков).

    Сырьё для lines.line_queues — по нему исходящему касанию достаётся парк номера,
    с которого звонили. Только входящие: у исходящего очередь — это очередь кампании
    автообзвона, а не парка номера. Не дошедшие до очереди — строкой с пустой очередью:
    парка они не дают (line_queues их пропускает), а no_operator.dead_lines по ним
    находит линии, с которых до очереди не доходит никто (владелец 09.12.2026)."""
    cursor.execute("""
        SELECT line_number, split_part(queue, ',', 1), COUNT(*)
          FROM cdr_touches
         WHERE call_day >= %s AND call_type <> 'Исходящий'
           AND line_number <> ''
         GROUP BY 1, 2
    """, (since_day,))
    return [(row[0], row[1] or '', int(row[2])) for row in cursor.fetchall()]


def station_line_names(cursor):
    """{наш номер: имя исходящего маршрута станции} — из последнего отчёта коннектора АТС
    (`pbx_connector_state.lines`: префикс набора → номер и имя, cdr_bridge/pbx_connector.py).

    По имени маршрута номеру без своей очереди достаётся парк соседа (lines.borrow_route_parks).
    Коннектора нет (таблицы нет, отчёта не было) — пусто: парк такого номера просто останется
    неназванным, как было."""
    cursor.execute("SELECT to_regclass('public.pbx_connector_state') IS NOT NULL")
    row = cursor.fetchone()
    if not row or not row[0]:
        return {}
    cursor.execute("SELECT lines FROM pbx_connector_state WHERE id = 1")
    row = cursor.fetchone()
    raw = row[0] if row else None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    out = {}
    for item in (raw.values() if isinstance(raw, dict) else []):
        if not isinstance(item, dict):
            continue
        number = touches_mod.norm_phone(item.get('number'))
        name = str(item.get('name') or '').strip()
        if number and name:
            out[number] = name[:60]
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Звонки на оценку: кандидаты и заказы записей мосту
# ─────────────────────────────────────────────────────────────────────────────

# Заказ записи: после стольких попыток остаётся в error; «в работе» дольше
# STALE_MINUTES считается брошенным (мост умер) и выдаётся снова; повтор после
# отказа — не раньше RETRY_MINUTES.
AUDIO_MAX_ATTEMPTS = 3
AUDIO_STALE_MINUTES = 15
AUDIO_RETRY_MINUTES = 5
# Кого мост везёт первым. AT_SCREEN — запись открыли и ждут её у экрана; ORDERED — человек
# взял звонок в журнал (бывает и двадцать разом) и вот-вот откроет; BATCH — ночные партии.
AUDIO_BATCH, AUDIO_ORDERED, AUDIO_AT_SCREEN = 0, 1, 2
# Заказ человека брошенным считается раньше ночного: его ждут, а перезапуск моста посреди
# длинного опроса может унести выданный заказ с собой (cdr/routes.py, audio_poll).
AUDIO_HUMAN_STALE_MINUTES = 2
# Свежий отказ сам в очередь не возвращается: экран переспрашивает о записи раз в секунды, и
# без этой паузы «файла нет» превращалось бы в бесконечное «забираем» — каждый опрос ставил бы
# тот же заказ заново.
AUDIO_FAILED_REST_MINUTES = 2


def sample_operator_calls(cursor, ext, day_from, day_to, call_types, min_talk=0, max_talk=0,
                          limit=500, phone_suffix=None, zone=zones.OP):
    """Кандидаты «Случайного звонка»: звонки оператора (по внутреннему номеру) за
    период, с разговором и со ссылкой на запись, в случайном порядке.

    `phone_suffix` — хвост номера клиента (цифры): точечный подбор «найти звонок
    по телефону» в «ИИ-оценке». Сравниваем хвост, потому что в касаниях номер
    лежит десятью цифрами без кода страны, а человек вводит его как привык.

    `zone` — чьи касания (cdr/zones.py): у СЗоВ на станции своя таблица.

    Принадлежность записи здесь не проверяется — это правило склейки
    (cdr.touches.recording_belongs_to), и вызывающий применяет его к выборке."""
    if not call_types:
        return []
    table = zones.TABLES[zone]
    params = {'ext': str(ext), 'day_from': day_from, 'day_to': day_to,
              'types': list(call_types), 'min_talk': int(min_talk or 0), 'limit': int(limit)}
    sql = """
        SELECT linkedid, phone, started_at, call_type, talk_seconds, recording_url,
               hangup_side
          FROM """ + table + """
         WHERE ext = %(ext)s
           AND call_day BETWEEN %(day_from)s AND %(day_to)s
           AND call_type = ANY(%(types)s)
           AND talk_seconds > 0
           AND talk_seconds >= %(min_talk)s
           AND coalesce(recording_url, '') <> ''
    """ + "       AND " + test_keys.sql_not_test(table + '.phone', digits=True)
    if max_talk:
        params['max_talk'] = int(max_talk)
        sql += " AND talk_seconds <= %(max_talk)s"
    digits = ''.join(ch for ch in str(phone_suffix or '') if ch.isdigit())[-10:]
    if digits:
        params['phone_suffix'] = '%' + digits
        sql += " AND phone LIKE %(phone_suffix)s"
    sql += " ORDER BY random() LIMIT %(limit)s"
    cursor.execute(sql, params)
    return [{'linkedid': row[0], 'phone': row[1], 'started_at': row[2], 'call_type': row[3],
             'talk_seconds': int(row[4] or 0), 'recording_url': row[5] or '',
             'hangup_side': row[6] or ''}
            for row in cursor.fetchall()]


def sample_day_calls(cursor, exts, day, call_types, min_talk=0, max_talk=0, limit=5000, zone=zones.OP):
    """Звонки дня у набора внутренних номеров, с разговором и ссылкой на запись, в
    случайном порядке — кандидаты ежедневной выборки «ИИ-оценки»
    (call_qa.daily_sample). Одним запросом на отдел, а не по запросу на оператора,
    как у sample_operator_calls: выборке нужен день всего направления.

    Принадлежность записи, как и там, проверяет вызывающий
    (cdr.touches.recording_belongs_to): это правило склейки, а не отбора.

    hangup_side — кто положил трубку (входящему — журнал очереди, исходящему — CEL
    станции, cdr/hangups.py): его видит модель оценки (call_qa.call_end).

    Разговор — точный, из журнала очередей (talk_measured_seconds), когда станция его
    назвала. У входящего, чьё плечо оператора CDR не выделил, talk_seconds — это
    billsec плеча очереди вместе с автоинформатором и ожиданием: звонок 7528 от
    06.10.2026 значился на 28 с при разговоре в одну секунду и прошёл окно «от 5 с».
    Под ключом talk_seconds уходит тот же точный разговор — им подписывается звонок.

    `zone` — чьи касания, как у sample_operator_calls."""
    exts = sorted({str(ext).strip() for ext in (exts or []) if str(ext or '').strip()})
    if not exts or not call_types:
        return []
    table = zones.TABLES[zone]
    params = {'exts': exts, 'day': day, 'types': list(call_types),
              'min_talk': int(min_talk or 0), 'limit': int(limit)}
    sql = """
        SELECT linkedid, ext, phone, started_at, call_type,
               coalesce(talk_measured_seconds, talk_seconds), recording_url, hangup_side
          FROM """ + table + """
         WHERE ext = ANY(%(exts)s)
           AND call_day = %(day)s
           AND call_type = ANY(%(types)s)
           AND coalesce(talk_measured_seconds, talk_seconds) > 0
           AND coalesce(talk_measured_seconds, talk_seconds) >= %(min_talk)s
           AND coalesce(recording_url, '') <> ''
    """ + "       AND " + test_keys.sql_not_test(table + '.phone', digits=True)
    if max_talk:
        params['max_talk'] = int(max_talk)
        sql += " AND coalesce(talk_measured_seconds, talk_seconds) <= %(max_talk)s"
    sql += " ORDER BY random() LIMIT %(limit)s"
    cursor.execute(sql, params)
    return [{'linkedid': row[0], 'ext': row[1], 'phone': row[2], 'started_at': row[3],
             'call_type': row[4], 'talk_seconds': int(row[5] or 0), 'recording_url': row[6] or '',
             'hangup_side': row[7] or ''}
            for row in cursor.fetchall()]


def touch_by_linkedid(cursor, linkedid):
    """Одно касание по идентификатору звонка станции — для точечной подтяжки
    выбранного звонка в «ИИ-оценке». У одного linkedid бывает несколько строк
    (по телефонам участников); берём ту, где есть разговор и запись."""
    cursor.execute("""
        SELECT linkedid, phone, ext, started_at, call_type, talk_seconds, recording_url,
               hangup_side
          FROM cdr_touches
         WHERE linkedid = %s
         ORDER BY (coalesce(recording_url, '') <> '') DESC, talk_seconds DESC, phone
         LIMIT 1
    """, (str(linkedid),))
    row = cursor.fetchone()
    if not row:
        return None
    return {'linkedid': row[0], 'phone': row[1], 'ext': row[2], 'started_at': row[3],
            'call_type': row[4], 'talk_seconds': int(row[5] or 0), 'recording_url': row[6] or '',
            'hangup_side': row[7] or ''}


def operator_sip_and_model(cursor, operator_ids):
    """{id: {sip, model}} — внутренний номер и модель направления операторов; «Деление
    звонков» ОП берёт по ним, кто участвует (звонковые модели) и по какому номеру искать."""
    ids = sorted({int(v) for v in (operator_ids or []) if v is not None})
    if not ids:
        return {}
    cursor.execute("""
        SELECT u.id, u.sip_number, d.calculation_model_code
          FROM users u
          LEFT JOIN directions d ON d.id = u.direction_id
         WHERE u.id = ANY(%s)
    """, (ids,))
    return {int(row[0]): {'sip': str(row[1] or '').strip() or None,
                          'model': str(row[2] or '').strip().lower() or None}
            for row in cursor.fetchall()}


def enqueue_audio_job(cursor, linkedid, recording_url, imported_call_id=None, requested_by=None,
                      priority=AUDIO_BATCH):
    """Заказ мосту на запись разговора. На одну строку пула — один заказ: повторный
    клик по тому же звонку заказ не дублирует. Возвращает id заказа или None.

    priority — AUDIO_ORDERED, если звонок взял человек, а не ночная партия («Деление звонков»,
    выборка ИИ)."""
    cursor.execute("""
        INSERT INTO cdr_audio_jobs (linkedid, recording_url, imported_call_id, requested_by, priority)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (imported_call_id) WHERE imported_call_id IS NOT NULL DO NOTHING
        RETURNING id
    """, (str(linkedid)[:64], str(recording_url)[:1000], imported_call_id, requested_by,
          int(priority)))
    row = cursor.fetchone()
    return int(row[0]) if row else None


_AUDIO_JOB_COLUMNS = ('id', 'linkedid', 'recording_url', 'imported_call_id', 'status', 'attempts',
                      'audio_path', 'error', 'requested_by')


def _audio_job_row(row):
    job = dict(zip(_AUDIO_JOB_COLUMNS, row))
    job['id'] = int(job['id'])
    job['attempts'] = int(job['attempts'] or 0)
    return job


def order_recording(cursor, linkedid, recording_url, requested_by, again=False):
    """Запись звонка для человека, нажавшего «запись» в «Касаниях». → строка заказа.

    Сначала — что уже есть по этому звонку, чей бы заказ ни был (у звонка станции одна
    запись, и в облако она ложится под одним именем): готовая отдаётся сразу, едущая —
    выводится вперёд очереди. Нет ни той, ни другой — свой заказ, сразу первым в очереди.

    again — человек просит ещё раз: запись не открылась (файл из облака удалили вместе со
    строкой журнала) или заказ сгорел. Тогда готовое не в счёт, и свой заказ начинается
    заново. Чужие заказы (журнал, разбор «Маркетинга») не трогаем: по их состоянию работают
    их хозяева."""
    linkedid = str(linkedid)[:64]
    cursor.execute("SELECT " + ', '.join(_AUDIO_JOB_COLUMNS) +
                   " FROM cdr_audio_jobs WHERE linkedid = %s ORDER BY id DESC", (linkedid,))
    jobs = [_audio_job_row(row) for row in cursor.fetchall()]
    if not again:
        for job in jobs:
            if job['status'] == 'done' and job['audio_path']:
                return job
        for job in jobs:
            # «Ждёт» с ошибкой — отказ, который повторится через минуты: человеку это не
            # «едет», ниже для него начнётся свой заказ.
            if job['status'] == 'running' or (job['status'] == 'pending' and not job['error']):
                cursor.execute("UPDATE cdr_audio_jobs SET priority = %s WHERE id = %s AND priority < %s",
                               (AUDIO_AT_SCREEN, job['id'], AUDIO_AT_SCREEN))
                return job
    own = next((job for job in jobs
                if job['imported_call_id'] is None and job['requested_by'] is not None), None)
    if own:
        cursor.execute("""
            UPDATE cdr_audio_jobs
               SET status = 'pending', attempts = 0, priority = %s, error = NULL,
                   recording_url = %s, requested_by = %s, requested_at = NOW(),
                   claimed_at = NULL, claimed_by = NULL, finished_at = NULL
             WHERE id = %s
        """, (AUDIO_AT_SCREEN, str(recording_url)[:1000], requested_by, own['id']))
        return dict(own, recording_url=recording_url, status='pending', attempts=0, error=None,
                    requested_by=requested_by)
    job_id = enqueue_audio_job(cursor, linkedid, recording_url, requested_by=requested_by,
                               priority=AUDIO_AT_SCREEN)
    return {'id': job_id, 'linkedid': linkedid, 'recording_url': recording_url,
            'imported_call_id': None, 'status': 'pending', 'attempts': 0, 'audio_path': None,
            'error': None, 'requested_by': requested_by}


def claim_audio_jobs(cursor, agent_id, limit=3):
    """Мост забирает заказы записей — тем же приёмом, что сутки (FOR UPDATE SKIP
    LOCKED, брошенные «в работе» подхватываются по возрасту claimed_at). Первыми — те, кого
    ждут (priority), внутри ступени — по времени заказа."""
    cursor.execute("""
        WITH next AS (
            SELECT id FROM cdr_audio_jobs
             WHERE attempts < %(max_attempts)s
               AND ((status = 'pending'
                     -- Повтор после отказа — не раньше чем через несколько минут: мост после
                     -- заказа сразу идёт за следующим, и без паузы три попытки сгорали за
                     -- секунды на одной и той же причине (16.09.2026: 403 прокси записей).
                     AND (attempts = 0 OR claimed_at IS NULL
                          OR claimed_at < NOW() - make_interval(mins => %(retry)s)))
                    OR (status = 'running'
                        AND claimed_at < NOW() - make_interval(
                            mins => CASE WHEN priority > 0 THEN %(human_stale)s ELSE %(stale)s END)))
             ORDER BY priority DESC, requested_at
             LIMIT %(limit)s
             FOR UPDATE SKIP LOCKED
        )
        UPDATE cdr_audio_jobs j
           SET status = 'running', claimed_at = NOW(), claimed_by = %(agent)s,
               attempts = j.attempts + 1, error = NULL
          FROM next
         WHERE j.id = next.id
     RETURNING j.id, j.linkedid, j.recording_url, j.attempts
    """, {'max_attempts': AUDIO_MAX_ATTEMPTS, 'stale': AUDIO_STALE_MINUTES,
          'human_stale': AUDIO_HUMAN_STALE_MINUTES, 'retry': AUDIO_RETRY_MINUTES,
          'limit': int(limit), 'agent': str(agent_id or '')[:120]})
    return [{'id': int(row[0]), 'linkedid': row[1], 'recording_url': row[2], 'attempts': row[3]}
            for row in cursor.fetchall()]


def retry_audio_job(cursor, imported_call_id, force=False):
    """Вернуть заказ записи строки пула в очередь с чистым счётчиком попыток.

    Зовётся, когда человек открыл запись, а её нет: причина отказа (прокси, сервер записей)
    могла быть уже устранена, и три сгоревшие попытки не должны хоронить запись навсегда.
    Свежий отказ (AUDIO_FAILED_REST_MINUTES) не трогаем: экран ждёт запись опросом, и каждый
    опрос приходит сюда же. force — человек нажал «Повторить»: возвращаем и свежий, и тот, что
    ждёт своего повтора после первой неудачи.
    Возвращает True, если заказ был в отказе и снова поставлен."""
    cursor.execute("""
        UPDATE cdr_audio_jobs
           SET status = 'pending', attempts = 0, claimed_at = NULL, claimed_by = NULL,
               finished_at = NULL, error = NULL, priority = %(at_screen)s
         WHERE imported_call_id = %(id)s
           AND ((status IN ('error', 'missing')
                 AND (%(force)s OR finished_at IS NULL
                      OR finished_at < NOW() - make_interval(mins => %(rest)s)))
                OR (%(force)s AND status = 'pending' AND error IS NOT NULL))
    """, {'id': int(imported_call_id), 'force': bool(force), 'rest': AUDIO_FAILED_REST_MINUTES,
          'at_screen': AUDIO_AT_SCREEN})
    return bool(cursor.rowcount)


def hurry_audio_job(cursor, imported_call_id):
    """Человек открыл запись, которая ещё ждёт моста, — она едет первой: раньше ночной партии
    и раньше остальных звонков, взятых в журнал вместе с ней."""
    cursor.execute("UPDATE cdr_audio_jobs SET priority = %s "
                   "WHERE imported_call_id = %s AND status = 'pending' AND priority < %s",
                   (AUDIO_AT_SCREEN, int(imported_call_id), AUDIO_AT_SCREEN))
    return bool(cursor.rowcount)


def audio_job(cursor, job_id):
    cursor.execute("SELECT " + ', '.join(_AUDIO_JOB_COLUMNS) +
                   " FROM cdr_audio_jobs WHERE id = %s", (int(job_id),))
    row = cursor.fetchone()
    return _audio_job_row(row) if row else None


def audio_job_for_imported(cursor, imported_call_id):
    """Заказ записи строки пула целиком (как audio_job) или None: журналу нужно не только его
    состояние, но и сам заказ — записи до переезда АТС портал закрывает сам (cdr/before_move.py)."""
    cursor.execute("SELECT " + ', '.join(_AUDIO_JOB_COLUMNS) +
                   " FROM cdr_audio_jobs WHERE imported_call_id = %s", (int(imported_call_id),))
    row = cursor.fetchone()
    return _audio_job_row(row) if row else None


def mark_audio_done(cursor, job_id, audio_path, audio_bytes):
    cursor.execute("""
        UPDATE cdr_audio_jobs
           SET status = 'done', finished_at = NOW(), error = NULL,
               audio_path = %s, audio_bytes = %s
         WHERE id = %s
    """, (str(audio_path)[:500], int(audio_bytes or 0), int(job_id)))


def mark_audio_failed(cursor, job_id, error, missing=False):
    """Файла нет на сервере записей — финал сразу (повторами он не появится).
    Прочие отказы: заказ возвращается в очередь до потолка попыток."""
    cursor.execute("""
        UPDATE cdr_audio_jobs
           SET status = CASE WHEN %(missing)s THEN 'missing'
                             WHEN attempts >= %(max_attempts)s THEN 'error'
                             ELSE 'pending' END,
               finished_at = CASE WHEN %(missing)s OR attempts >= %(max_attempts)s
                                  THEN NOW() ELSE NULL END,
               error = %(error)s
         WHERE id = %(id)s
    """, {'missing': bool(missing), 'max_attempts': AUDIO_MAX_ATTEMPTS,
          'error': str(error)[:500], 'id': int(job_id)})


def audio_job_status_for_imported(cursor, imported_call_id):
    """Состояние заказа записи для строки пула: {status, error, recording_url, attempts,
    audio_path} или None. По ссылке на файл видно, когда звонок записан, — запись до переезда
    АТС объясняется иначе, чем пропавшая (cdr/recordings.py)."""
    cursor.execute("""
        SELECT status, error, recording_url, attempts, audio_path
          FROM cdr_audio_jobs WHERE imported_call_id = %s
    """, (int(imported_call_id),))
    row = cursor.fetchone()
    return {'status': row[0], 'error': row[1], 'recording_url': row[2],
            'attempts': int(row[3] or 0), 'audio_path': row[4]} if row else None
