"""SQL-слой «Тайного Санты».

Функции принимают ГОТОВЫЙ курсор (из Database._get_cursor) и не управляют ни
пулом, ни транзакцией — их держит вызывающий (service.py). Жеребьёвка читает
отдел, чистит устаревшие пары и пишет новую одним курсором под замком отдела:
иначе два человека, нажавшие «Вытянуть имя» в одну секунду, могли бы
вытянуть одного и того же коллегу.
"""

import json
import re
from datetime import date, datetime, timedelta

from . import rules

# Пространство ключей pg_advisory_xact_lock(int, int): 'SANT' в ASCII. Второй
# ключ — отдел; сезон в ключ не входит — играет всегда текущий.
DRAW_LOCK_NAMESPACE = 0x53414E54

_ALMATY_OFFSET = timedelta(hours=5)


def now_almaty():
    """Время Алматы без пояса — как его пишет база (created_at, accepted_at).

    Сдвигом, а не ZoneInfo: у Казахстана с 01.03.2024 одна зона без перевода
    часов, а tzdata на контейнере может и не быть (как в parcels/queries.py).
    """
    return datetime.utcnow() + _ALMATY_OFFSET


def today_almaty():
    return now_almaty().date()


def _iso(value):
    return value.isoformat() if isinstance(value, (datetime, date)) else value


# Вступил в игру: принял условия и написал пожелание в этом сезоне. Обе строки
# пишет одна транзакция (service.join), но условие проверяет обе — так и
# пожелание, записанное до соглашений (стенды), участия не даёт.
_JOINED = """
EXISTS (SELECT 1 FROM secret_santa_agreements a
         WHERE a.season = %(season)s AND a.user_id = {user})
AND EXISTS (SELECT 1 FROM secret_santa_wishes w
             WHERE w.season = %(season)s AND w.user_id = {user})
"""


def _joined(user_sql):
    return '(' + _JOINED.format(user=user_sql) + ')'


# ─────────────────────────────────────────────────────────────────────────────
# Состав игры: кто в каком отделе играет
# ─────────────────────────────────────────────────────────────────────────────

def _text_array(values):
    """Константы rules.py литералом SQL: строка состава встраивается и в запрос
    колокола, у которого свои параметры (next_draw_day_sql)."""
    for value in values:
        if not re.fullmatch(r'[a-z_]+', value):
            raise ValueError('not an SQL-safe constant: %r' % (value,))
    return 'ARRAY[%s]::text[]' % ', '.join("'%s'" % value for value in values)


def _extra_members_sql():
    """rules.ROSTER_EXTRA_MEMBERS литералом SQL: (VALUES ('szov', 543), …) — код отдела и учётка."""
    rows = []
    for code, user_id in rules.ROSTER_EXTRA_MEMBERS:
        if not re.fullmatch(r'[a-z_]+', code) or not isinstance(user_id, int) or isinstance(user_id, bool):
            raise ValueError('not an SQL-safe roster member: %r' % ((code, user_id),))
        rows.append("('%s', %d)" % (code, user_id))
    return '(VALUES %s)' % ', '.join(rows) if rows else None


def _roster_code_sql(alias):
    """Отдел играет составом (rules.ROSTER_DEPARTMENT_CODES — СЗоВ), а не целиком."""
    return "lower(btrim(COALESCE(%s.code, ''))) = ANY(%s)" % (alias, _text_array(rules.ROSTER_DEPARTMENT_CODES))


def roster_sql(season='%(season)s', user=None, removed=False):
    """Кто в игре: строка (user_id, department_id, enabled) на человека со
    статусом из PLAYING_STATUSES, в действующем отделе.

    Отдел играет целиком — каждый, у кого он в карточке. Отдел из
    rules.ROSTER_DEPARTMENT_CODES (СЗоВ, владелец 07.12.2026) — составом:
    руководитель, СВ отдела, их операторы и стажёры.

    Человек может попасть в два отдела (глава СЗоВ из другого отдела, оператор
    другого отдела у СВ СЗоВ) — играет он в одном, иначе одна пара сезона на
    дарящего (PRIMARY KEY пар) досталась бы любому из них. Порядок выбора: отдел в
    игре этого сезона, затем отдел, куда его добавили поимённо
    (rules.ROSTER_EXTRA_MEMBERS, владелец 08.12.2026), затем отдел из его карточки,
    затем меньший id. Выключенный отдел считает своими только тех, кого не забрал
    отдел в игре.

    Убранных из игры этого сезона (secret_santa_exclusions, владелец 08.12.2026) в
    составе нет — ни в каком отделе: отсюда и всё остальное (не вступают, не тянут,
    их имя не выпадает, учёт и рассылки их не видят). removed=True — наоборот,
    только убранные, каждый в том отделе, где играл бы: список «Убраны» учёта.

    season — SQL сезона (параметр запроса), user — SQL id человека, чтобы
    собрать состав одного человека, а не всей компании. СВ оператора берётся
    независимо от статуса самого СВ: СВ в «Б/С» — его группа всё равно в игре.
    """
    def only(column):
        return ' AND %s = %s' % (column, user) if user else ''

    return """
    SELECT DISTINCT ON (c.user_id) c.user_id, c.department_id, (s.department_id IS NOT NULL) AS enabled
      FROM (SELECT wu.id AS user_id, wu.department_id, 0 AS kind
              FROM users wu
              JOIN departments wd ON wd.id = wu.department_id
             WHERE NOT ({whole_code}){whole}
            UNION ALL
            SELECT hd.head_user_id, hd.id, 1
              FROM departments hd
             WHERE hd.head_user_id IS NOT NULL AND {head_code}{head}
            UNION ALL
            SELECT sv.id, sv.department_id, 2
              FROM users sv
              JOIN departments sd ON sd.id = sv.department_id
             WHERE lower(sv.role) = ANY({sv_roles}) AND {sv_code}{sv}
            UNION ALL
            SELECT op.id, sv.department_id, 3
              FROM users op
              JOIN users sv ON sv.id = op.supervisor_id
              JOIN departments sd ON sd.id = sv.department_id
             WHERE lower(op.role) = ANY({team_roles})
               AND lower(sv.role) = ANY({sv_roles}) AND {sv_code}{op}{extra}) c
      JOIN departments d ON d.id = c.department_id AND d.is_active
      JOIN users u ON u.id = c.user_id AND u.status = ANY({statuses})
                  AND lower(COALESCE(u.role, '')) <> ALL({not_playing})
      LEFT JOIN secret_santa_departments s ON s.season = {season} AND s.department_id = c.department_id
     WHERE {removed}EXISTS (SELECT 1 FROM secret_santa_exclusions x
                             WHERE x.season = {season} AND x.user_id = c.user_id)
     ORDER BY c.user_id, (s.department_id IS NOT NULL) DESC, (c.kind = 4) DESC, (c.department_id = u.department_id) DESC,
              c.department_id, c.kind
    """.format(whole=only('wu.id'), head=only('hd.head_user_id'), sv=only('sv.id'), op=only('op.id'),
               extra=('''
            UNION ALL
            SELECT xm.user_id, xd.id, 4
              FROM %s AS xm(code, user_id)
              JOIN departments xd ON lower(btrim(COALESCE(xd.code, ''))) = xm.code
             WHERE TRUE%s''' % (_extra_members_sql(), only('xm.user_id'))) if _extra_members_sql() else '',
               whole_code=_roster_code_sql('wd'), head_code=_roster_code_sql('hd'), sv_code=_roster_code_sql('sd'),
               season=season, sv_roles=_text_array(rules.SUPERVISOR_ROLES), team_roles=_text_array(rules.TEAM_ROLES),
               statuses=_text_array(rules.PLAYING_STATUSES), not_playing=_text_array(rules.NOT_PLAYING_ROLES),
               removed='' if removed else 'NOT ')


# ─────────────────────────────────────────────────────────────────────────────
# Контекст человека
# ─────────────────────────────────────────────────────────────────────────────

_CONTEXT_SQL = """
SELECT u.name, u.role, u.status, u.department_id, d.name,
       r.department_id, rd.name, COALESCE(r.enabled, FALSE),
       COALESCE((SELECT array_agg(h.id ORDER BY h.id) FROM departments h
                  WHERE h.head_user_id = u.id AND h.is_active), '{}'),
       COALESCE((SELECT array_agg(h.id ORDER BY h.id) FROM departments h
                  JOIN secret_santa_departments s ON s.department_id = h.id AND s.season = %(season)s
                  WHERE h.head_user_id = u.id AND h.is_active), '{}'),
       COALESCE((SELECT array_agg(p.id ORDER BY p.id) FROM departments p
                  JOIN secret_santa_departments s ON s.department_id = p.id AND s.season = %(season)s
                  WHERE p.is_active), '{}')
  FROM users u
  LEFT JOIN departments d ON d.id = u.department_id
  LEFT JOIN (""" + roster_sql(user='%(user_id)s') + """) r ON TRUE
  LEFT JOIN departments rd ON rd.id = r.department_id
 WHERE u.id = %(user_id)s
"""


def load_context(cursor, user_id, season):
    """Профиль, отдел игры и возглавляемые отделы одним запросом; None — учётки нет.

    department_id — отдел, в составе которого человек играет (roster_sql), а
    если он ни в чьём составе — отдел из карточки: экрану ведущего нужно имя
    отдела. department_enabled — играет ли человек: он в составе и отдел в игре
    (выключенный в «Отделах» отдел состава не даёт). in_roster — в составе ли он
    хоть какого-то отдела: отдел ещё не включили, но включат — он будет играть.
    """
    cursor.execute(_CONTEXT_SQL, {'user_id': int(user_id), 'season': int(season)})
    row = cursor.fetchone()
    if not row:
        return None
    (name, role, status, own_department_id, own_department_name, roster_department_id, roster_department_name,
     roster_enabled, headed, headed_enabled, enabled_departments) = row
    in_roster = roster_department_id is not None
    headed_enabled = [int(x) for x in (headed_enabled or [])]
    return {
        'user_id': int(user_id),
        'name': name,
        'role': role,
        'status': status,
        'department_id': roster_department_id if in_roster else own_department_id,
        'department_name': roster_department_name if in_roster else own_department_name,
        'department_enabled': in_roster and bool(roster_enabled),
        'in_roster': in_roster,
        'headed_department_ids': [int(x) for x in (headed or [])],
        # Отделы, которые человек возглавляет и которые в игре: в них он
        # выставляет сроки и видит учёт сотрудников.
        'headed_enabled_ids': headed_enabled,
        # Отделы в игре в этом сезоне: пары задают только в них (access.can_preset).
        'enabled_department_ids': [int(x) for x in (enabled_departments or [])],
    }


# ─────────────────────────────────────────────────────────────────────────────
# Сроки отдела
# ─────────────────────────────────────────────────────────────────────────────

def _schedule_row(row):
    if not row:
        return None
    return {
        'wish_deadline': row[0],
        'draw_from': row[1],
        'gift_day': row[2],
        'set_at': row[3],
        'set_by_name': row[4],
        'gift_limit': row[5],
        # Точное время начала жеребьёвки и вручения подарков (08.12.2026); None — с начала дня.
        'draw_time': row[6],
        'gift_time': row[7],
        # Игра без жеребьёвки (09.12.2026): пар нет, участники видят список вступивших.
        'no_draw': bool(row[8]),
    }


def get_schedule(cursor, season, department_id):
    """Даты отдела в сезоне (date) или None — глава их ещё не выставил."""
    if department_id is None:
        return None
    cursor.execute(
        """
        SELECT s.wish_deadline, s.draw_from, s.gift_day, s.set_at, u.name, s.gift_limit, s.draw_time, s.gift_time,
               s.no_draw
          FROM secret_santa_schedules s
          LEFT JOIN users u ON u.id = s.set_by
         WHERE s.season = %s AND s.department_id = %s
        """,
        (int(season), int(department_id)))
    return _schedule_row(cursor.fetchone())


def save_schedule(cursor, season, department_id, days, actor_id):
    """Записать даты главы и сумму подарка. Сдвинули день жеребьёвки — сообщение
    «жеребьёвка открыта» уйдёт заново в новый день (draw_notified_at
    сбрасывается). Сумма, раз записанная, не перезаписывается и здесь, в самом
    запросе: «изменить не получится» не держится на одной проверке сервиса."""
    cursor.execute(
        """
        INSERT INTO secret_santa_schedules
               (season, department_id, wish_deadline, draw_from, gift_day, gift_limit, set_by, draw_time, gift_time)
        VALUES (%(season)s, %(department_id)s, %(wish_deadline)s, %(draw_from)s, %(gift_day)s, %(gift_limit)s,
                %(actor)s, %(draw_time)s, %(gift_time)s)
        ON CONFLICT (season, department_id) DO UPDATE
           SET wish_deadline = EXCLUDED.wish_deadline,
               draw_from = EXCLUDED.draw_from,
               gift_day = EXCLUDED.gift_day,
               draw_time = EXCLUDED.draw_time,
               gift_time = EXCLUDED.gift_time,
               gift_limit = COALESCE(secret_santa_schedules.gift_limit, EXCLUDED.gift_limit),
               set_by = EXCLUDED.set_by,
               set_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'),
               draw_notified_at = CASE
                   WHEN secret_santa_schedules.draw_from IS DISTINCT FROM EXCLUDED.draw_from
                     OR secret_santa_schedules.draw_time IS DISTINCT FROM EXCLUDED.draw_time THEN NULL
                   ELSE secret_santa_schedules.draw_notified_at END
        """,
        {'season': int(season), 'department_id': int(department_id), 'actor': actor_id,
         'wish_deadline': days['wish_deadline'], 'draw_from': days['draw_from'], 'gift_day': days['gift_day'],
         'gift_limit': days.get('gift_limit'), 'draw_time': days.get('draw_time'), 'gift_time': days.get('gift_time')})


def department_has_pairs(cursor, season, department_id):
    cursor.execute(
        "SELECT EXISTS (SELECT 1 FROM secret_santa_pairs WHERE season = %s AND department_id = %s)",
        (int(season), int(department_id)))
    row = cursor.fetchone()
    return bool(row and row[0])


# ─────────────────────────────────────────────────────────────────────────────
# Отдел: кто в игре и кто кому дарит
# ─────────────────────────────────────────────────────────────────────────────

_MEMBERS_SQL = """
SELECT u.id, u.name, u.avatar_bucket, u.avatar_blob_path, """ + _joined('u.id') + """ AS joined, u.gender
  FROM (""" + roster_sql() + """) r
  JOIN users u ON u.id = r.user_id
 WHERE r.department_id = %(department_id)s
 ORDER BY u.id
"""


def load_members(cursor, season, department_id):
    """Состав игры отдела (roster_sql): {id: {...}}.

    `joined` — вступил ли в игру (принял условия и написал пожелание): только
    такие имена выпадают и только такие тянут. Остальные — в составе, но в игре
    этого сезона не участвуют. `gender` — для жеребьёвки «парень — девушка»
    (08.12.2026): из карточки, а если там пусто — по ФИО (rules.gender_of).
    """
    cursor.execute(_MEMBERS_SQL, {
        'season': int(season),
        'department_id': int(department_id),
    })
    members = {}
    for user_id, name, bucket, blob, joined, gender in cursor.fetchall():
        members[int(user_id)] = {
            'id': int(user_id),
            'name': name,
            'key': rules.person_key(name),
            'avatar_bucket': bucket,
            'avatar_blob_path': blob,
            'joined': bool(joined),
            'gender': rules.gender_of(gender, name),
        }
    return members


_PARTICIPANTS_SQL = """
SELECT u.id, u.name, u.avatar_bucket, u.avatar_blob_path, w.wish
  FROM (""" + roster_sql() + """) r
  JOIN users u ON u.id = r.user_id
  JOIN secret_santa_wishes w ON w.season = %(season)s AND w.user_id = u.id
 WHERE r.department_id = %(department_id)s
   AND EXISTS (SELECT 1 FROM secret_santa_agreements a
                WHERE a.season = %(season)s AND a.user_id = u.id)
 ORDER BY u.name, u.id
"""


def participants(cursor, season, department_id):
    """Вступившие в игру отдела и их пожелания — список участника в игре без
    жеребьёвки (владелец 09.12.2026: «сотрудник будет видеть весь список
    участвующих и их пожелания»): [{id, name, avatar_bucket, avatar_blob_path,
    wish}] по ФИО. Состав — roster_sql: убранных из игры, уволенных и ушедших в
    «Б/С» здесь нет."""
    cursor.execute(_PARTICIPANTS_SQL, {'season': int(season), 'department_id': int(department_id)})
    return [{'id': int(user_id), 'name': name or '', 'avatar_bucket': bucket, 'avatar_blob_path': blob,
             'wish': wish}
            for user_id, name, bucket, blob, wish in cursor.fetchall()]


def load_pairs(cursor, season, department_id):
    """Пары отдела в сезоне: [(дарит, получает)]."""
    cursor.execute(
        "SELECT giver_id, receiver_id FROM secret_santa_pairs "
        "WHERE season = %s AND department_id = %s ORDER BY drawn_at, giver_id",
        (int(season), int(department_id)))
    return [(int(giver), int(receiver)) for giver, receiver in cursor.fetchall()]


def lock_department(cursor, department_id):
    """Жеребьёвки одного отдела идут по одной; замок отпускает конец транзакции."""
    cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", (DRAW_LOCK_NAMESPACE, int(department_id)))


def delete_pairs_of_givers(cursor, season, department_id, giver_ids):
    """Стереть пары дарящих — только в этом отделе. Возвращает стёртые пары
    [(дарит, получает)] — для журнала.

    Отдел обязателен: чистка идёт под замком ОДНОГО отдела, а человек, которого
    перевели, в ту же секунду может тянуть в новом отделе под другим замком.
    Без отдела в условии чистка старого отдела стёрла бы его свежую пару в новом
    (воспроизведено на Postgres разбором 24.11.2026)."""
    ids = sorted({int(x) for x in giver_ids})
    if not ids:
        return []
    cursor.execute(
        "DELETE FROM secret_santa_pairs WHERE season = %s AND department_id = %s AND giver_id = ANY(%s) "
        "RETURNING giver_id, receiver_id",
        (int(season), int(department_id), ids))
    return sorted((int(giver), int(receiver)) for giver, receiver in cursor.fetchall())


def delete_foreign_pair(cursor, season, giver_id, department_id):
    """Пара человека, вытянутая в ПРЕЖНЕМ отделе (его перевели): в новом отделе
    он тянет заново, а его прежний подопечный освобождается для коллег.
    Возвращает стёртое [(прежний отдел, подопечный)] — для журнала."""
    cursor.execute(
        "DELETE FROM secret_santa_pairs WHERE season = %s AND giver_id = %s AND department_id <> %s "
        "RETURNING department_id, receiver_id",
        (int(season), int(giver_id), int(department_id)))
    return [(int(department), int(receiver)) for department, receiver in cursor.fetchall()]


def insert_pair(cursor, season, department_id, giver_id, receiver_id):
    cursor.execute(
        "INSERT INTO secret_santa_pairs (season, department_id, giver_id, receiver_id) "
        "VALUES (%s, %s, %s, %s) RETURNING drawn_at",
        (int(season), int(department_id), int(giver_id), int(receiver_id)))
    row = cursor.fetchone()
    return _iso(row[0]) if row else None


def rewrite_pairs(cursor, season, department_id, changes):
    """Поменять подопечных у вытянувших: {дарящий: новый подопечный} (владелец 08.12.2026:
    «даже после жеребьёвки можно было поменять людей»). Когда человек вытянул имя —
    остаётся прежним; отметка «Принёс подарок» снимается: пара новая. Строки стираются
    и пишутся заново: «одно имя — один Санта» (UNIQUE) не дал бы поменять подопечных
    местами построчным UPDATE. Возвращает {дарящий: была ли отметка на прежней паре}."""
    givers = sorted({int(g) for g in changes})
    if not givers:
        return {}
    cursor.execute(
        "DELETE FROM secret_santa_pairs WHERE season = %s AND department_id = %s AND giver_id = ANY(%s) "
        "RETURNING giver_id, drawn_at, gift_marked_at IS NOT NULL",
        (int(season), int(department_id), givers))
    old = {int(giver): (drawn_at, bool(marked)) for giver, drawn_at, marked in cursor.fetchall()}
    for giver in givers:
        drawn_at = old.get(giver, (None, False))[0]
        cursor.execute(
            "INSERT INTO secret_santa_pairs (season, department_id, giver_id, receiver_id, drawn_at) "
            "VALUES (%s, %s, %s, %s, COALESCE(%s, CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'))",
            (int(season), int(department_id), giver, int(changes[giver]), drawn_at))
    return {giver: old.get(giver, (None, False))[1] for giver in givers}


# ─────────────────────────────────────────────────────────────────────────────
# «Принёс подарок» — отметка на паре (владелец 07.12.2026)
# ─────────────────────────────────────────────────────────────────────────────

def mark_gift(cursor, season, department_id, giver_id, brought, actor_id):
    """Отметить у пары дарящего в отделе, что подарок принесён (brought=True), или
    снять отметку. Повторная отметка не сдвигает ни время, ни того, кто отметил.
    Возвращает {'gift': отметка после записи ({'at', 'by_name'} или None),
    'changed': поменялась ли она, 'receiver_id': кому подарок} — или False, если у
    человека нет пары в этом отделе (ещё не тянул или тянул в другом)."""
    params = {'season': int(season), 'department_id': int(department_id), 'giver_id': int(giver_id),
              'actor_id': int(actor_id)}
    pair = "p.season = %(season)s AND p.department_id = %(department_id)s AND p.giver_id = %(giver_id)s"
    if brought:
        cursor.execute(
            "UPDATE secret_santa_pairs p SET gift_marked_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'), "
            "gift_marked_by = %(actor_id)s WHERE " + pair + " AND p.gift_marked_at IS NULL", params)
    else:
        cursor.execute(
            "UPDATE secret_santa_pairs p SET gift_marked_at = NULL, gift_marked_by = NULL WHERE " + pair
            + " AND p.gift_marked_at IS NOT NULL", params)
    changed = cursor.rowcount == 1
    cursor.execute(
        "SELECT p.gift_marked_at, u.name, p.receiver_id FROM secret_santa_pairs p "
        "LEFT JOIN users u ON u.id = p.gift_marked_by WHERE " + pair, params)
    row = cursor.fetchone()
    if not row:
        return False
    return {'gift': _gift_view(row[0], row[1]), 'changed': changed, 'receiver_id': int(row[2])}


def _gift_view(marked_at, marker_name):
    """Отметка «Принёс подарок» для учёта: когда и кто отметил, или None."""
    if marked_at is None:
        return None
    return {'at': _iso(marked_at), 'by_name': marker_name or ''}


def mark_wish_gift(cursor, season, user_id, brought, actor_id):
    """«Принёс подарок» в игре без жеребьёвки (09.12.2026): пар нет — отметка у
    пожелания участника. Как mark_gift: повторная отметка не сдвигает ни время, ни
    того, кто отметил. Возвращает {'gift', 'changed'} — или False, если пожелания
    нет (человек не вступал)."""
    params = {'season': int(season), 'user_id': int(user_id), 'actor_id': int(actor_id)}
    wish = "w.season = %(season)s AND w.user_id = %(user_id)s"
    if brought:
        cursor.execute(
            "UPDATE secret_santa_wishes w SET gift_marked_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'), "
            "gift_marked_by = %(actor_id)s WHERE " + wish + " AND w.gift_marked_at IS NULL", params)
    else:
        cursor.execute(
            "UPDATE secret_santa_wishes w SET gift_marked_at = NULL, gift_marked_by = NULL WHERE " + wish
            + " AND w.gift_marked_at IS NOT NULL", params)
    changed = cursor.rowcount == 1
    cursor.execute(
        "SELECT w.gift_marked_at, u.name FROM secret_santa_wishes w "
        "LEFT JOIN users u ON u.id = w.gift_marked_by WHERE " + wish, params)
    row = cursor.fetchone()
    if not row:
        return False
    return {'gift': _gift_view(row[0], row[1]), 'changed': changed}


def stop_draw(cursor, season, department_id):
    """Игра отдела без жеребьёвки (владелец 09.12.2026, СЗоВ: «сделай так чтобы сейчас
    у всех сбросились выборы тайной санты»): отметки «Принёс подарок» переходят с пар
    на пожелания дарящих, пары и заданные пары отдела стираются, у сроков — no_draw.

    Сроки должны быть (отметка живёт у них). Возвращает, что стёрто и перенесено:
    {'pairs': [(дарит, получает)], 'presets': [(дарит, получает)], 'gifts': число
    перенесённых отметок, 'changed': поставлена ли отметка сейчас} — или None, если
    сроков у отдела нет. Под замком отдела (его берёт вызывающий): в ту же секунду
    никто не вытянет имя."""
    params = {'season': int(season), 'department_id': int(department_id)}
    cursor.execute(
        "UPDATE secret_santa_schedules SET no_draw = TRUE "
        "WHERE season = %(season)s AND department_id = %(department_id)s AND NOT no_draw", params)
    changed = cursor.rowcount == 1
    cursor.execute(
        "SELECT EXISTS (SELECT 1 FROM secret_santa_schedules "
        "WHERE season = %(season)s AND department_id = %(department_id)s)", params)
    if not cursor.fetchone()[0]:
        return None
    cursor.execute(
        """
        UPDATE secret_santa_wishes w
           SET gift_marked_at = p.gift_marked_at, gift_marked_by = p.gift_marked_by
          FROM secret_santa_pairs p
         WHERE p.season = %(season)s AND p.department_id = %(department_id)s
           AND p.gift_marked_at IS NOT NULL
           AND w.season = p.season AND w.user_id = p.giver_id AND w.gift_marked_at IS NULL
        """, params)
    gifts = cursor.rowcount
    cursor.execute(
        "DELETE FROM secret_santa_pairs WHERE season = %(season)s AND department_id = %(department_id)s "
        "RETURNING giver_id, receiver_id", params)
    pairs = sorted((int(giver), int(receiver)) for giver, receiver in cursor.fetchall())
    cursor.execute(
        "DELETE FROM secret_santa_presets WHERE season = %(season)s AND department_id = %(department_id)s "
        "RETURNING giver_id, receiver_id", params)
    presets = sorted((int(giver), int(receiver)) for giver, receiver in cursor.fetchall())
    return {'pairs': pairs, 'presets': presets, 'gifts': gifts, 'changed': changed}


# ─────────────────────────────────────────────────────────────────────────────
# Пары, заданные главой (владелец 04.12.2026)
# ─────────────────────────────────────────────────────────────────────────────

def load_presets(cursor, season, department_id):
    """Заданные главой пары отдела: [(дарящий, подопечный)] в порядке задания —
    раньше заданная важнее (rules.effective_presets)."""
    cursor.execute(
        "SELECT giver_id, receiver_id FROM secret_santa_presets "
        "WHERE season = %s AND department_id = %s ORDER BY set_at, giver_id",
        (int(season), int(department_id)))
    return [(int(giver), int(receiver)) for giver, receiver in cursor.fetchall()]


def save_preset(cursor, season, department_id, giver_id, receiver_id, actor_id):
    """Задать дарящему подопечного (или заменить заданного). Время задания
    обновляется: поменянная пара становится самой поздней."""
    cursor.execute(
        """
        INSERT INTO secret_santa_presets (season, department_id, giver_id, receiver_id, set_by)
        VALUES (%(season)s, %(department_id)s, %(giver)s, %(receiver)s, %(actor)s)
        ON CONFLICT (season, department_id, giver_id) DO UPDATE
           SET receiver_id = EXCLUDED.receiver_id,
               set_by = EXCLUDED.set_by,
               set_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
        """,
        {'season': int(season), 'department_id': int(department_id), 'giver': int(giver_id),
         'receiver': int(receiver_id), 'actor': actor_id})


def delete_preset(cursor, season, department_id, giver_id):
    """Вернуть дарящему «Случайно»."""
    cursor.execute(
        "DELETE FROM secret_santa_presets WHERE season = %s AND department_id = %s AND giver_id = %s",
        (int(season), int(department_id), int(giver_id)))
    return cursor.rowcount


# ─────────────────────────────────────────────────────────────────────────────
# Вступление после срока (владелец 07.12.2026)
# ─────────────────────────────────────────────────────────────────────────────

def get_late_join(cursor, season, user_id):
    """Разрешение вступить после срока: {'department_id', 'opened_at'} или None."""
    cursor.execute(
        "SELECT department_id, opened_at FROM secret_santa_late_joins WHERE season = %s AND user_id = %s",
        (int(season), int(user_id)))
    row = cursor.fetchone()
    if not row:
        return None
    return {'department_id': int(row[0]), 'opened_at': _iso(row[1])}


def save_late_join(cursor, season, user_id, department_id, actor_id):
    """Открыть вступление после срока. Повторно — переоткрыть (новый отдел, новое время)."""
    cursor.execute(
        """
        INSERT INTO secret_santa_late_joins (season, user_id, department_id, opened_by)
        VALUES (%(season)s, %(user_id)s, %(department_id)s, %(actor)s)
        ON CONFLICT (season, user_id) DO UPDATE
           SET department_id = EXCLUDED.department_id,
               opened_by = EXCLUDED.opened_by,
               opened_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
        """,
        {'season': int(season), 'user_id': int(user_id), 'department_id': int(department_id), 'actor': actor_id})


def delete_late_join(cursor, season, user_id):
    cursor.execute("DELETE FROM secret_santa_late_joins WHERE season = %s AND user_id = %s",
                   (int(season), int(user_id)))
    return cursor.rowcount


def late_join_ids(cursor, season, department_id):
    """Кому в отделе открыто вступление после срока — для учёта отдела."""
    cursor.execute(
        "SELECT user_id FROM secret_santa_late_joins WHERE season = %s AND department_id = %s",
        (int(season), int(department_id)))
    return {int(row[0]) for row in cursor.fetchall()}


def user_names(cursor, user_ids):
    """{id: ФИО} — для заданных пар с человеком, которого уже нет в учёте отдела,
    и для журнала."""
    ids = sorted({int(x) for x in user_ids})
    if not ids:
        return {}
    cursor.execute("SELECT id, name FROM users WHERE id = ANY(%s)", (ids,))
    return {int(uid): name or '' for uid, name in cursor.fetchall()}


# ─────────────────────────────────────────────────────────────────────────────
# Убраны из игры (владелец 08.12.2026: «чтобы я и Руслан могли удалять некоторых
# сотрудников, чтобы в будущем они не участвовали в жеребьёвке»)
# ─────────────────────────────────────────────────────────────────────────────

def exclude_user(cursor, season, user_id, department_id, actor_id):
    """Убрать человека из игры сезона. True — убран сейчас, False — уже был убран."""
    cursor.execute(
        "INSERT INTO secret_santa_exclusions (season, user_id, department_id, excluded_by) "
        "VALUES (%s, %s, %s, %s) ON CONFLICT (season, user_id) DO NOTHING",
        (int(season), int(user_id), int(department_id), actor_id))
    return cursor.rowcount == 1


def restore_user(cursor, season, user_id):
    """Вернуть убранного в игру сезона. True — вернули, False — он не был убран."""
    cursor.execute("DELETE FROM secret_santa_exclusions WHERE season = %s AND user_id = %s",
                   (int(season), int(user_id)))
    return cursor.rowcount == 1


def removed_from_department(cursor, season, user_id, department_id):
    """Убран ли человек из игры именно этого отдела — там ли он играл бы
    (roster_sql убранных), а не просто есть ли строка."""
    cursor.execute(
        "SELECT EXISTS (SELECT 1 FROM (" + roster_sql(user='%(user_id)s', removed=True) + ") r "
        "WHERE r.department_id = %(department_id)s)",
        {'season': int(season), 'user_id': int(user_id), 'department_id': int(department_id)})
    row = cursor.fetchone()
    return bool(row and row[0])


_REMOVED_SQL = """
SELECT u.id, u.name, u.status, x.excluded_at, eb.name
  FROM (""" + roster_sql(removed=True) + """) r
  JOIN users u ON u.id = r.user_id
  JOIN secret_santa_exclusions x ON x.season = %(season)s AND x.user_id = r.user_id
  LEFT JOIN users eb ON eb.id = x.excluded_by
 WHERE r.department_id = %(department_id)s
 ORDER BY u.name, u.id
"""


def removed_people(cursor, season, department_id):
    """Убранные из игры отдела — для списка «Убраны» учёта: каждый в том отделе,
    где играл бы, кто и когда его убрал. Уволенных и ушедших в «Б/С» здесь нет:
    в игре их не было бы и так."""
    cursor.execute(_REMOVED_SQL, {'season': int(season), 'department_id': int(department_id)})
    return [{'id': int(user_id), 'name': name or '', 'status': status,
             'removed': {'at': _iso(at), 'by_name': by_name or ''}}
            for user_id, name, status, at, by_name in cursor.fetchall()]


# ─────────────────────────────────────────────────────────────────────────────
# Журнал изменений (владелец 08.12.2026: «журнал изменений, что я и Руслан, так
# же Ару могли всё видеть»)
# ─────────────────────────────────────────────────────────────────────────────

# Действия участников; остальное в журнале — действия ведущих игры.
LOG_PLAYER_ACTIONS = ('join', 'draw', 'pair_cleared')
# Заданные пары — тайна даже от остальных супер-админов (04.12.2026): их строки
# журнала видят только те, кто сам задаёт пары в этом отделе.
LOG_PRESET_ACTIONS = ('preset_set', 'preset_clear')


def _json_default(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _int_or_none(value):
    return None if value is None else int(value)


def log_event(cursor, season, department_id, action, *, actor_id=None, user_id=None, target_id=None, details=None):
    """Записать событие журнала — тем же курсором, что и само изменение: откатится
    изменение — откатится и строка."""
    cursor.execute(
        "INSERT INTO secret_santa_log (season, department_id, actor_id, action, user_id, target_id, details) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)",
        (int(season), _int_or_none(department_id), _int_or_none(actor_id), action, _int_or_none(user_id),
         _int_or_none(target_id),
         json.dumps(details, ensure_ascii=False, default=_json_default) if details else None))


def _log_scope(season, department_ids, preset_department_ids):
    where = ['l.season = %(season)s',
             '(NOT (l.action = ANY(%(preset_actions)s)) OR l.department_id = ANY(%(preset_ok)s))']
    params = {'season': int(season), 'preset_actions': list(LOG_PRESET_ACTIONS),
              'preset_ok': sorted({int(x) for x in preset_department_ids or ()})}
    if department_ids is not None:
        where.append('l.department_id = ANY(%(departments)s)')
        params['departments'] = sorted({int(x) for x in department_ids})
    return where, params


def read_log(cursor, season, *, department_ids=None, preset_department_ids=(), department_id=None, kind=None,
             before=None, limit=100):
    """Страница журнала от новых записей к старым: (строки, есть ли ещё).

    department_ids — отделы, которые человеку открыты (None — все); department_id —
    фильтр по одному отделу; kind — 'players' (вступил, вытянул, пара снята сама) или
    'leaders' (всё остальное); before — id, с которого продолжить. Строки заданных
    пар — только в отделах preset_department_ids."""
    where, params = _log_scope(season, department_ids, preset_department_ids)
    if department_id is not None:
        where.append('l.department_id = %(department_id)s')
        params['department_id'] = int(department_id)
    if kind in ('players', 'leaders'):
        where.append(('' if kind == 'players' else 'NOT ') + '(l.action = ANY(%(player_actions)s))')
        params['player_actions'] = list(LOG_PLAYER_ACTIONS)
    if before is not None:
        where.append('l.id < %(before)s')
        params['before'] = int(before)
    params['limit'] = int(limit) + 1
    cursor.execute(
        "SELECT l.id, l.at, l.department_id, l.actor_id, l.action, l.user_id, l.target_id, l.details, l.restored "
        "FROM secret_santa_log l WHERE " + ' AND '.join(where) + " ORDER BY l.id DESC LIMIT %(limit)s",
        params)
    rows = cursor.fetchall()
    entries = []
    for entry_id, at, department, actor, action, user, target, details, restored in rows[:int(limit)]:
        if isinstance(details, str):
            try:
                details = json.loads(details)
            except ValueError:
                details = None
        entries.append({
            'id': int(entry_id), 'at': _iso(at), 'department_id': _int_or_none(department),
            'actor_id': _int_or_none(actor), 'action': action, 'user_id': _int_or_none(user),
            'target_id': _int_or_none(target), 'details': details if isinstance(details, dict) else {},
            'restored': bool(restored),
        })
    return entries, len(rows) > int(limit)


def log_overview(cursor, season, *, department_ids=None, preset_department_ids=()):
    """Для шапки журнала: отделы, по которым в нём есть записи ([{id, name}]), и до
    какого времени записи восстановлены по данным игры (None — таких нет)."""
    where, params = _log_scope(season, department_ids, preset_department_ids)
    scope = ' AND '.join(where)
    cursor.execute(
        "SELECT d.id, d.name FROM departments d WHERE d.id IN "
        "(SELECT DISTINCT l.department_id FROM secret_santa_log l WHERE " + scope + ") ORDER BY d.name, d.id",
        params)
    departments = [{'id': int(department), 'name': name or ''} for department, name in cursor.fetchall()]
    cursor.execute("SELECT max(l.at) FROM secret_santa_log l WHERE " + scope + " AND l.restored", params)
    row = cursor.fetchone()
    return {'departments': departments, 'restored_until': _iso(row[0]) if row and row[0] else None}


def own_pair(cursor, season, giver_id):
    """Пара человека в сезоне: (отдел, подопечный, когда вытянут) или None."""
    cursor.execute(
        "SELECT department_id, receiver_id, drawn_at FROM secret_santa_pairs "
        "WHERE season = %s AND giver_id = %s",
        (int(season), int(giver_id)))
    row = cursor.fetchone()
    if not row:
        return None
    return {'department_id': int(row[0]), 'receiver_id': int(row[1]), 'drawn_at': _iso(row[2])}


# ─────────────────────────────────────────────────────────────────────────────
# Соглашение и пожелание
# ─────────────────────────────────────────────────────────────────────────────

def get_agreement(cursor, season, user_id):
    cursor.execute(
        "SELECT accepted_at, signature, department_id FROM secret_santa_agreements "
        "WHERE season = %s AND user_id = %s",
        (int(season), int(user_id)))
    row = cursor.fetchone()
    if not row:
        return None
    try:
        strokes = json.loads(row[1])
    except (TypeError, ValueError):
        strokes = []
    return {'accepted_at': _iso(row[0]), 'signature': strokes, 'department_id': row[2]}


def insert_agreement(cursor, season, user_id, department_id, signature_json):
    """Принять условия. Повторно — ничего не меняет: подпись ставится один раз."""
    cursor.execute(
        """
        INSERT INTO secret_santa_agreements (season, user_id, department_id, signature)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (season, user_id) DO NOTHING
        """,
        (int(season), int(user_id), department_id, signature_json))
    return cursor.rowcount == 1


def get_wish(cursor, season, user_id):
    cursor.execute(
        "SELECT wish, created_at FROM secret_santa_wishes WHERE season = %s AND user_id = %s",
        (int(season), int(user_id)))
    row = cursor.fetchone()
    if not row:
        return None
    return {'text': row[0], 'created_at': _iso(row[1])}


def insert_wish(cursor, season, user_id, text):
    """Записать пожелание — один раз. True — записано, False — оно уже было
    (и осталось прежним: 02.12.2026 «пожелание потом не меняется»)."""
    cursor.execute(
        """
        INSERT INTO secret_santa_wishes (season, user_id, wish)
        VALUES (%s, %s, %s)
        ON CONFLICT (season, user_id) DO NOTHING
        """,
        (int(season), int(user_id), text))
    return cursor.rowcount == 1


def update_wish(cursor, season, user_id, text, actor_id):
    """Поменять пожелание участника (владелец портала, Руслан, Ару). Когда
    оно написано (created_at — от него считается, когда человек вступил), не
    меняется; кто и когда поменял — updated_by и updated_at. True — поменяно,
    False — пожелания нет."""
    cursor.execute(
        """
        UPDATE secret_santa_wishes
           SET wish = %s, updated_by = %s, updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
         WHERE season = %s AND user_id = %s
        """,
        (text, int(actor_id), int(season), int(user_id)))
    return cursor.rowcount == 1


def in_department_roster(cursor, season, user_id, department_id):
    """В составе ли игры отдела человек (roster_sql одного человека, а не всего отдела)."""
    cursor.execute(
        "SELECT EXISTS (SELECT 1 FROM (" + roster_sql(user='%(user_id)s') + ") r "
        "WHERE r.department_id = %(department_id)s)",
        {'season': int(season), 'user_id': int(user_id), 'department_id': int(department_id)})
    row = cursor.fetchone()
    return bool(row and row[0])


def load_receiver(cursor, season, receiver_id):
    """Подопечный для карточки дарящего: имя, фото, пожелание, на месте ли он.

    department_id — отдел, в составе которого подопечный играет сейчас
    (roster_sql), или None — он больше ни в чьём составе (уволен, «Б/С»,
    перевели к СВ другого отдела, стал тренером)."""
    cursor.execute(
        """
        SELECT u.name, u.status, r.department_id, u.avatar_bucket, u.avatar_blob_path,
               w.wish, w.created_at
          FROM users u
          LEFT JOIN (""" + roster_sql(user='%(user_id)s') + """) r ON TRUE
          LEFT JOIN secret_santa_wishes w ON w.user_id = u.id AND w.season = %(season)s
         WHERE u.id = %(user_id)s
        """,
        {'season': int(season), 'user_id': int(receiver_id)})
    row = cursor.fetchone()
    if not row:
        return None
    name, status, department_id, bucket, blob, wish, wish_at = row
    return {
        'id': int(receiver_id),
        'name': name,
        'status': status,
        'department_id': department_id,
        'avatar_bucket': bucket,
        'avatar_blob_path': blob,
        'wish': wish,
        'wish_created_at': _iso(wish_at),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Настройки игры
# ─────────────────────────────────────────────────────────────────────────────

_OVERVIEW_SQL = """
WITH members AS (
    SELECT r.user_id AS id, r.department_id, """ + _joined('r.user_id') + """ AS joined
      FROM (""" + roster_sql() + """) r
)
SELECT d.id, d.name, h.name AS head_name,
       EXISTS (SELECT 1 FROM secret_santa_departments s
                WHERE s.season = %(season)s AND s.department_id = d.id) AS enabled,
       (SELECT count(*) FROM members m WHERE m.department_id = d.id) AS people,
       (SELECT count(*) FROM members m WHERE m.department_id = d.id AND m.joined) AS joined,
       (SELECT count(*) FROM secret_santa_pairs p JOIN members m ON m.id = p.giver_id
         WHERE p.season = %(season)s AND p.department_id = d.id AND m.department_id = d.id) AS drawn,
       sc.wish_deadline, sc.draw_from, sc.gift_day, sc.set_at, sb.name AS set_by_name, sc.gift_limit,
       """ + _roster_code_sql('d') + """ AS composition, sc.draw_time, sc.gift_time, sc.no_draw
  FROM departments d
  LEFT JOIN users h ON h.id = d.head_user_id
  LEFT JOIN secret_santa_schedules sc ON sc.season = %(season)s AND sc.department_id = d.id
  LEFT JOIN users sb ON sb.id = sc.set_by
 WHERE d.is_active
   AND (%(only)s::int[] IS NULL OR d.id = ANY(%(only)s::int[]))
 ORDER BY d.name, d.id
"""


def settings_overview(cursor, season, only_ids=None):
    """Отделы со счётчиками и сроками: сколько человек в игре отдела, вступили, вытянули.

    only_ids — только эти отделы (главе — его отделы в игре). Пар здесь нет:
    они — в учёте отдела (department_people). composition — отдел играет
    составом (СЗоВ: руководитель, СВ, их операторы и стажёры), а не целиком.
    """
    cursor.execute(_OVERVIEW_SQL, {
        'season': int(season),
        'only': [int(x) for x in only_ids] if only_ids is not None else None,
    })
    out = []
    for row in cursor.fetchall():
        schedule = None
        if row[7] is not None:
            schedule = {'wish_deadline': row[7], 'draw_from': row[8], 'gift_day': row[9],
                        'set_at': row[10], 'set_by_name': row[11], 'gift_limit': row[12],
                        'draw_time': row[14], 'gift_time': row[15], 'no_draw': bool(row[16])}
        out.append({
            'id': int(row[0]),
            'name': row[1],
            'head_name': row[2],
            'enabled': bool(row[3]),
            'people': int(row[4] or 0),
            'joined': int(row[5] or 0),
            'drawn': int(row[6] or 0),
            'schedule': schedule,
            'composition': bool(row[13]),
        })
    return out


_PEOPLE_SQL = """
WITH roster AS (""" + roster_sql() + """)
SELECT u.id, u.name, u.status,
       a.accepted_at,
       w.created_at AS wish_at,
       p.drawn_at,
       p.receiver_id IS NOT NULL AND EXISTS (
           SELECT 1 FROM roster rr
            WHERE rr.user_id = p.receiver_id AND rr.department_id = %(department_id)s) AS receiver_in_game,
       sp.giver_id IS NOT NULL AND EXISTS (
           SELECT 1 FROM roster gr
            WHERE gr.user_id = sp.giver_id AND gr.department_id = %(department_id)s) AS has_santa,
       w.wish,
       p.receiver_id, rp.name AS receiver_name,
       sp.giver_id AS santa_id, g.name AS santa_name, sp.drawn_at AS santa_drawn_at,
       w.updated_by, w.updated_at AS wish_updated_at, we.name AS wish_editor_name,
       p.gift_marked_at, gm.name AS gift_marker_name,
       w.gift_marked_at AS wish_gift_at, wg.name AS wish_gift_marker_name
  FROM roster m
  JOIN users u ON u.id = m.user_id
  LEFT JOIN secret_santa_agreements a ON a.season = %(season)s AND a.user_id = u.id
  LEFT JOIN secret_santa_wishes w ON w.season = %(season)s AND w.user_id = u.id
  LEFT JOIN users we ON we.id = w.updated_by
  LEFT JOIN users wg ON wg.id = w.gift_marked_by
  LEFT JOIN secret_santa_pairs p ON p.season = %(season)s AND p.giver_id = u.id
                                AND p.department_id = m.department_id
  LEFT JOIN users rp ON rp.id = p.receiver_id
  LEFT JOIN users gm ON gm.id = p.gift_marked_by
  LEFT JOIN secret_santa_pairs sp ON sp.season = %(season)s AND sp.receiver_id = u.id
                                 AND sp.department_id = m.department_id
  LEFT JOIN users g ON g.id = sp.giver_id
 WHERE m.department_id = %(department_id)s
 ORDER BY u.name, u.id
"""


def department_people(cursor, season, department_id, details=False, no_draw=False):
    """Состав игры отдела для учёта (roster_sql): как у каждого идёт игра.

    Всем, кому учёт открыт (глава и супер-админ), — только отметки: вступил ли
    (принял условия и написал пожелание), вытянул ли имя (и не ушёл ли его
    подопечный), есть ли у него самого Санта. details — для тех, кто ведёт игру
    группы (супер-админ, глава отдела; владелец 03.12.2026): ещё текст
    пожелания, кого человек вытянул и кто его Санта. Санта засчитывается, только если дарящий ещё в игре — пару
    ушедшего следующая жеребьёвка всё равно сотрёт. wish_edited — пожелание
    поменял не сам участник (владелец портала, Руслан или Ару): кто и когда.
    gift — отметка «Принёс подарок» на его паре (07.12.2026): когда и кто отметил.

    no_draw — игра отдела без жеребьёвки (09.12.2026): пар нет — ни «вытянул», ни
    «его Санта»; «Принёс подарок» — отметка у пожелания вступившего.
    """
    cursor.execute(_PEOPLE_SQL, {
        'season': int(season),
        'department_id': int(department_id),
    })
    people = []
    for row in cursor.fetchall():
        (user_id, name, status, accepted_at, wish_at, drawn_at, receiver_in_game, has_santa,
         wish, receiver_id, receiver_name, santa_id, santa_name, santa_drawn_at,
         wish_editor_id, wish_updated_at, wish_editor_name, gift_marked_at, gift_marker_name,
         wish_gift_at, wish_gift_marker_name) = row
        joined = accepted_at is not None and wish_at is not None
        if no_draw:
            # Без жеребьёвки пар нет: прежние стёрты тем же запросом, что выключил её.
            drawn_at = receiver_id = santa_id = None
            has_santa = receiver_in_game = False
        pair = 'none'
        if drawn_at is not None:
            pair = 'active' if receiver_in_game else 'gone'
        person = {
            'id': int(user_id),
            'name': name or '',
            'status': status,
            'joined': joined,
            'joined_at': _iso(max(accepted_at, wish_at)) if accepted_at and wish_at else None,
            'pair': pair,
            'drawn_at': _iso(drawn_at),
            'has_santa': bool(has_santa),
        }
        if details:
            person['accepted_at'] = _iso(accepted_at)
            person['wish'] = wish or None
            person['receiver'] = ({'id': int(receiver_id), 'name': receiver_name or '', 'in_game': bool(receiver_in_game)}
                                  if receiver_id is not None else None)
            person['santa'] = ({'id': int(santa_id), 'name': santa_name or '', 'in_game': bool(has_santa),
                                'drawn_at': _iso(santa_drawn_at)}
                               if santa_id is not None else None)
            person['wish_edited'] = ({'by_name': wish_editor_name or '', 'at': _iso(wish_updated_at)}
                                     if wish is not None and wish_editor_id is not None else None)
            # «Принёс подарок» — отметка на его паре (07.12.2026), в игре без жеребьёвки — у
            # пожелания вступившего (09.12.2026).
            if no_draw:
                person['gift'] = _gift_view(wish_gift_at, wish_gift_marker_name) if joined else None
            else:
                person['gift'] = _gift_view(gift_marked_at, gift_marker_name) if receiver_id is not None else None
        people.append(person)
    return people


def member_agreement(cursor, season, department_id, user_id):
    """Подписанные условия участника отдела (для ведущих игру группы): когда принял,
    подпись и пожелание — или None, если он не вступал или он не в составе игры отдела."""
    cursor.execute(
        """
        SELECT u.name, a.accepted_at, a.signature, w.wish
          FROM users u
          JOIN (""" + roster_sql(user='%(user_id)s') + """) r ON r.department_id = %(department_id)s
          JOIN secret_santa_agreements a ON a.season = %(season)s AND a.user_id = u.id
          LEFT JOIN secret_santa_wishes w ON w.season = %(season)s AND w.user_id = u.id
         WHERE u.id = %(user_id)s
        """,
        {'season': int(season), 'user_id': int(user_id), 'department_id': int(department_id)})
    row = cursor.fetchone()
    if not row:
        return None
    try:
        strokes = json.loads(row[2])
    except (TypeError, ValueError):
        strokes = []
    return {'name': row[0] or '', 'accepted_at': _iso(row[1]), 'signature': strokes, 'wish': row[3]}


def department_info(cursor, department_id):
    """Отдел: имя, действует ли и код из «Отделов»."""
    cursor.execute("SELECT name, is_active, code FROM departments WHERE id = %s", (int(department_id),))
    row = cursor.fetchone()
    if not row:
        return None
    return {'id': int(department_id), 'name': row[0] or '', 'active': bool(row[1]),
            'code': (row[2] or '').strip().lower()}


def department_enabled(cursor, season, department_id):
    cursor.execute(
        "SELECT EXISTS (SELECT 1 FROM secret_santa_departments WHERE season = %s AND department_id = %s)",
        (int(season), int(department_id)))
    row = cursor.fetchone()
    return bool(row and row[0])


def set_department_enabled(cursor, season, department_id, enabled, actor_id):
    """Включить отдел в игру или выключить. Пары, пожелания, соглашения и сроки
    при выключении не стираются: включили обратно — всё на месте."""
    if enabled:
        cursor.execute(
            "INSERT INTO secret_santa_departments (season, department_id, enabled_by) "
            "VALUES (%s, %s, %s) ON CONFLICT (season, department_id) DO NOTHING",
            (int(season), int(department_id), actor_id))
    else:
        cursor.execute(
            "DELETE FROM secret_santa_departments WHERE season = %s AND department_id = %s",
            (int(season), int(department_id)))
    return cursor.rowcount


# ─────────────────────────────────────────────────────────────────────────────
# Уведомления: колокол и Telegram в день жеребьёвки
# ─────────────────────────────────────────────────────────────────────────────

_REMINDER_SQL = """
SELECT sc.draw_from, sc.gift_day, d.name,
       EXISTS (SELECT 1 FROM secret_santa_pairs p
                WHERE p.season = %(season)s AND p.giver_id = r.user_id AND p.department_id = r.department_id) AS drawn,
       sc.gift_limit, sc.draw_time, sc.gift_time
  FROM (""" + roster_sql(user='%(user_id)s') + """) r
  JOIN departments d ON d.id = r.department_id
  JOIN secret_santa_schedules sc ON sc.season = %(season)s AND sc.department_id = r.department_id
 WHERE r.enabled
   AND NOT sc.no_draw
   AND """ + _joined('r.user_id') + """
"""


def draw_reminder_state(cursor, season, user_id):
    """Для колокола: (день жеребьёвки, день подарков, отдел, уже вытянул) у
    вступившего в игру — или None (не играет, не вступил, дат нет)."""
    cursor.execute(_REMINDER_SQL, {'season': int(season), 'user_id': int(user_id)})
    row = cursor.fetchone()
    if not row:
        return None
    return {'draw_from': row[0], 'gift_day': row[1], 'department_name': row[2] or '', 'drawn': bool(row[3]),
            'gift_limit': row[4], 'draw_time': row[5], 'gift_time': row[6]}


# Начало жеребьёвки в SQL: день и время (не задано — полночь дня).
_DRAW_START_SQL = "(sc.draw_from + COALESCE(sc.draw_time, TIME '00:00'))"


def claim_draw_announcements(cursor, season, now):
    """Отделы, у которых жеребьёвка уже открылась (день и время настали), а
    сообщения «жеребьёвка открыта» ещё не было, — помечаются отправленными тем
    же запросом (два процесса одно сообщение не отправят)."""
    cursor.execute(
        """
        UPDATE secret_santa_schedules sc
           SET draw_notified_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
          FROM secret_santa_departments s, departments d
         WHERE sc.season = %(season)s
           AND s.season = sc.season AND s.department_id = sc.department_id
           AND d.id = sc.department_id AND d.is_active
           AND NOT sc.no_draw
           AND """ + _DRAW_START_SQL + """ <= %(now)s
           AND sc.draw_notified_at IS NULL
        RETURNING sc.department_id, d.name, sc.gift_day, sc.gift_limit, sc.gift_time
        """,
        {'season': int(season), 'now': now})
    return [{'department_id': int(r[0]), 'department_name': r[1] or '', 'gift_day': r[2], 'gift_limit': r[3],
             'gift_time': r[4]}
            for r in cursor.fetchall()]


def draw_announcement_recipients(cursor, season, department_ids):
    """Кому писать в Telegram: вступившие из состава игры отделов, ещё не тянувшие, с привязанным ботом."""
    ids = sorted({int(x) for x in department_ids})
    if not ids:
        return []
    cursor.execute(
        """
        SELECT u.id, r.department_id, u.telegram_id
          FROM (""" + roster_sql() + """) r
          JOIN users u ON u.id = r.user_id
         WHERE r.department_id = ANY(%(ids)s)
           AND u.telegram_id IS NOT NULL
           AND """ + _joined('u.id') + """
           AND NOT EXISTS (SELECT 1 FROM secret_santa_pairs p
                            WHERE p.season = %(season)s AND p.giver_id = u.id)
         ORDER BY u.id
        """,
        {'ids': ids, 'season': int(season)})
    return [{'user_id': int(r[0]), 'department_id': int(r[1]), 'telegram_id': r[2]} for r in cursor.fetchall()]


def next_draw_day_sql():
    """Часть общего запроса колокола «когда сводка изменится сама»
    (notifications/sources.py::next_change_at): начало жеребьёвки — полночь её дня
    или заданное время — у вступившего, кто ещё не тянул. Параметры — %(user_id)s, %(now)s и
    %(santa_season)s; одной строкой в общем MIN, без своих запросов."""
    return """
        SELECT MIN(""" + _DRAW_START_SQL + """)
          FROM (""" + roster_sql(season='%(santa_season)s', user='%(user_id)s') + """) r
          JOIN secret_santa_schedules sc ON sc.season = %(santa_season)s AND sc.department_id = r.department_id
         WHERE r.enabled
           AND NOT sc.no_draw
           AND """ + _DRAW_START_SQL + """ > %(now)s
           AND EXISTS (SELECT 1 FROM secret_santa_agreements a
                        WHERE a.season = %(santa_season)s AND a.user_id = r.user_id)
           AND EXISTS (SELECT 1 FROM secret_santa_wishes w
                        WHERE w.season = %(santa_season)s AND w.user_id = r.user_id)
           AND NOT EXISTS (SELECT 1 FROM secret_santa_pairs p
                            WHERE p.season = %(santa_season)s AND p.giver_id = r.user_id)"""

