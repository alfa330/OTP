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

from . import access, rules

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


def _roster_code_sql(alias):
    """Отдел играет составом (rules.ROSTER_DEPARTMENT_CODES — СЗоВ), а не целиком."""
    return "lower(btrim(COALESCE(%s.code, ''))) = ANY(%s)" % (alias, _text_array(rules.ROSTER_DEPARTMENT_CODES))


def roster_sql(season='%(season)s', user=None):
    """Кто в игре: строка (user_id, department_id, enabled) на человека со
    статусом из PLAYING_STATUSES, в действующем отделе.

    Отдел играет целиком — каждый, у кого он в карточке. Отдел из
    rules.ROSTER_DEPARTMENT_CODES (СЗоВ, владелец 07.12.2026) — составом:
    руководитель, СВ отдела, их операторы и стажёры.

    Человек может попасть в два отдела (глава СЗоВ из другого отдела, оператор
    другого отдела у СВ СЗоВ) — играет он в одном, иначе одна пара сезона на
    дарящего (PRIMARY KEY пар) досталась бы любому из них. Порядок выбора: отдел в
    игре этого сезона, затем отдел из его карточки, затем меньший id. Выключенный
    отдел считает своими только тех, кого не забрал отдел в игре.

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
               AND lower(sv.role) = ANY({sv_roles}) AND {sv_code}{op}) c
      JOIN departments d ON d.id = c.department_id AND d.is_active
      JOIN users u ON u.id = c.user_id AND u.status = ANY({statuses})
      LEFT JOIN secret_santa_departments s ON s.season = {season} AND s.department_id = c.department_id
     ORDER BY c.user_id, (s.department_id IS NOT NULL) DESC, (c.department_id = u.department_id) DESC,
              c.department_id, c.kind
    """.format(whole=only('wu.id'), head=only('hd.head_user_id'), sv=only('sv.id'), op=only('op.id'),
               whole_code=_roster_code_sql('wd'), head_code=_roster_code_sql('hd'), sv_code=_roster_code_sql('sd'),
               season=season, sv_roles=_text_array(rules.SUPERVISOR_ROLES), team_roles=_text_array(rules.TEAM_ROLES),
               statuses=_text_array(rules.PLAYING_STATUSES))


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
                  WHERE p.is_active AND lower(btrim(COALESCE(p.code, ''))) = ANY(%(preset_codes)s)), '{}')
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
    cursor.execute(_CONTEXT_SQL, {'user_id': int(user_id), 'season': int(season),
                                  'preset_codes': list(access.PRESET_DEPARTMENT_CODES)})
    row = cursor.fetchone()
    if not row:
        return None
    (name, role, status, own_department_id, own_department_name, roster_department_id, roster_department_name,
     roster_enabled, headed, headed_enabled, preset_departments) = row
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
        # Отделы в игре, где задают пары (access.PRESET_DEPARTMENT_CODES — СЗоВ):
        # их глава, владелец портала и Руслан (access.can_preset).
        'preset_department_ids': [int(x) for x in (preset_departments or [])],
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
    }


def get_schedule(cursor, season, department_id):
    """Даты отдела в сезоне (date) или None — глава их ещё не выставил."""
    if department_id is None:
        return None
    cursor.execute(
        """
        SELECT s.wish_deadline, s.draw_from, s.gift_day, s.set_at, u.name, s.gift_limit, s.draw_time, s.gift_time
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
SELECT u.id, u.name, u.avatar_bucket, u.avatar_blob_path, """ + _joined('u.id') + """ AS joined
  FROM (""" + roster_sql() + """) r
  JOIN users u ON u.id = r.user_id
 WHERE r.department_id = %(department_id)s
 ORDER BY u.id
"""


def load_members(cursor, season, department_id):
    """Состав игры отдела (roster_sql): {id: {...}}.

    `joined` — вступил ли в игру (принял условия и написал пожелание): только
    такие имена выпадают и только такие тянут. Остальные — в составе, но в игре
    этого сезона не участвуют.
    """
    cursor.execute(_MEMBERS_SQL, {
        'season': int(season),
        'department_id': int(department_id),
    })
    members = {}
    for user_id, name, bucket, blob, joined in cursor.fetchall():
        members[int(user_id)] = {
            'id': int(user_id),
            'name': name,
            'key': rules.person_key(name),
            'avatar_bucket': bucket,
            'avatar_blob_path': blob,
            'joined': bool(joined),
        }
    return members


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
    """Стереть пары дарящих — только в этом отделе.

    Отдел обязателен: чистка идёт под замком ОДНОГО отдела, а человек, которого
    перевели, в ту же секунду может тянуть в новом отделе под другим замком.
    Без отдела в условии чистка старого отдела стёрла бы его свежую пару в новом
    (воспроизведено на Postgres разбором 24.11.2026)."""
    ids = sorted({int(x) for x in giver_ids})
    if not ids:
        return 0
    cursor.execute(
        "DELETE FROM secret_santa_pairs WHERE season = %s AND department_id = %s AND giver_id = ANY(%s)",
        (int(season), int(department_id), ids))
    return cursor.rowcount


def delete_foreign_pair(cursor, season, giver_id, department_id):
    """Пара человека, вытянутая в ПРЕЖНЕМ отделе (его перевели): в новом отделе
    он тянет заново, а его прежний подопечный освобождается для коллег."""
    cursor.execute(
        "DELETE FROM secret_santa_pairs WHERE season = %s AND giver_id = %s AND department_id <> %s",
        (int(season), int(giver_id), int(department_id)))
    return cursor.rowcount


def insert_pair(cursor, season, department_id, giver_id, receiver_id):
    cursor.execute(
        "INSERT INTO secret_santa_pairs (season, department_id, giver_id, receiver_id) "
        "VALUES (%s, %s, %s, %s) RETURNING drawn_at",
        (int(season), int(department_id), int(giver_id), int(receiver_id)))
    row = cursor.fetchone()
    return _iso(row[0]) if row else None


# ─────────────────────────────────────────────────────────────────────────────
# «Принёс подарок» — отметка на паре (владелец 07.12.2026)
# ─────────────────────────────────────────────────────────────────────────────

def mark_gift(cursor, season, department_id, giver_id, brought, actor_id):
    """Отметить у пары дарящего в отделе, что подарок принесён (brought=True), или
    снять отметку. Повторная отметка не сдвигает ни время, ни того, кто отметил.
    Возвращает отметку после записи ({'at', 'by_name'} или None) — или False,
    если у человека нет пары в этом отделе (ещё не тянул или тянул в другом)."""
    params = {'season': int(season), 'department_id': int(department_id), 'giver_id': int(giver_id),
              'actor_id': int(actor_id)}
    pair = "p.season = %(season)s AND p.department_id = %(department_id)s AND p.giver_id = %(giver_id)s"
    if brought:
        cursor.execute(
            "UPDATE secret_santa_pairs p SET gift_marked_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'), "
            "gift_marked_by = %(actor_id)s WHERE " + pair + " AND p.gift_marked_at IS NULL", params)
    else:
        cursor.execute(
            "UPDATE secret_santa_pairs p SET gift_marked_at = NULL, gift_marked_by = NULL WHERE " + pair, params)
    cursor.execute(
        "SELECT p.gift_marked_at, u.name FROM secret_santa_pairs p "
        "LEFT JOIN users u ON u.id = p.gift_marked_by WHERE " + pair, params)
    row = cursor.fetchone()
    if not row:
        return False
    return _gift_view(row[0], row[1])


def _gift_view(marked_at, marker_name):
    """Отметка «Принёс подарок» для учёта: когда и кто отметил, или None."""
    if marked_at is None:
        return None
    return {'at': _iso(marked_at), 'by_name': marker_name or ''}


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
    """{id: ФИО} — для заданных пар с человеком, которого уже нет в учёте отдела."""
    ids = sorted({int(x) for x in user_ids})
    if not ids:
        return {}
    cursor.execute("SELECT id, name FROM users WHERE id = ANY(%s)", (ids,))
    return {int(uid): name or '' for uid, name in cursor.fetchall()}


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
       """ + _roster_code_sql('d') + """ AS composition, sc.draw_time, sc.gift_time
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
                        'draw_time': row[14], 'gift_time': row[15]}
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
       p.gift_marked_at, gm.name AS gift_marker_name
  FROM roster m
  JOIN users u ON u.id = m.user_id
  LEFT JOIN secret_santa_agreements a ON a.season = %(season)s AND a.user_id = u.id
  LEFT JOIN secret_santa_wishes w ON w.season = %(season)s AND w.user_id = u.id
  LEFT JOIN users we ON we.id = w.updated_by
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


def department_people(cursor, season, department_id, details=False):
    """Состав игры отдела для учёта (roster_sql): как у каждого идёт игра.

    Всем, кому учёт открыт (глава и супер-админ), — только отметки: вступил ли
    (принял условия и написал пожелание), вытянул ли имя (и не ушёл ли его
    подопечный), есть ли у него самого Санта. details — для тех, кто ведёт игру
    группы (супер-админ, глава отдела; владелец 03.12.2026): ещё текст
    пожелания, кого человек вытянул и кто его Санта. Санта засчитывается, только если дарящий ещё в игре — пару
    ушедшего следующая жеребьёвка всё равно сотрёт. wish_edited — пожелание
    поменял не сам участник (владелец портала, Руслан или Ару): кто и когда.
    gift — отметка «Принёс подарок» на его паре (07.12.2026): когда и кто отметил.
    """
    cursor.execute(_PEOPLE_SQL, {
        'season': int(season),
        'department_id': int(department_id),
    })
    people = []
    for row in cursor.fetchall():
        (user_id, name, status, accepted_at, wish_at, drawn_at, receiver_in_game, has_santa,
         wish, receiver_id, receiver_name, santa_id, santa_name, santa_drawn_at,
         wish_editor_id, wish_updated_at, wish_editor_name, gift_marked_at, gift_marker_name) = row
        pair = 'none'
        if drawn_at is not None:
            pair = 'active' if receiver_in_game else 'gone'
        person = {
            'id': int(user_id),
            'name': name or '',
            'status': status,
            'joined': accepted_at is not None and wish_at is not None,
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
            # «Принёс подарок» — отметка на его паре (07.12.2026): показывает её учёт СЗоВ.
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
    """Отдел: имя, действует ли и код из «Отделов» (по коду — колонка «Принёс
    подарок» и выгрузка учёта, access.GIFT_DEPARTMENT_CODES)."""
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
           AND """ + _DRAW_START_SQL + """ > %(now)s
           AND EXISTS (SELECT 1 FROM secret_santa_agreements a
                        WHERE a.season = %(santa_season)s AND a.user_id = r.user_id)
           AND EXISTS (SELECT 1 FROM secret_santa_wishes w
                        WHERE w.season = %(santa_season)s AND w.user_id = r.user_id)
           AND NOT EXISTS (SELECT 1 FROM secret_santa_pairs p
                            WHERE p.season = %(santa_season)s AND p.giver_id = r.user_id)"""

