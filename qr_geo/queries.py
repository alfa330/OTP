"""SQL зон доступа по месту.

Кто где проверяется — правило «самое точное побеждает»: у человека берутся правила САМОГО ТОЧНОГО
уровня, на котором они есть (сотрудник → группа → отдел). На этом уровне зон может быть несколько —
подходит любая. «Без проверки места» (zone_id IS NULL) на том же уровне уступает зоне: замок
безопаснее открыть меньшему числу людей, чем большему.

Одно и то же правило записано здесь ДВАЖДЫ — для одного человека (замок QR, каждый запрос к
закрытому разделу) и для всех сразу (счётчики экрана «Зоны»). Расходиться им нельзя: тест
tests/test_qr_geo_postgres.py сверяет оба на одних и тех же людях.

Состав группы — как во всём портале (вики, «Списки Байги»): действующее членство в действующей
группе, операторы и супервайзеры.
"""
import json

from . import schema

# Кому вообще нужен QR, а значит и место: роли, которые замок QR держит (bot_schedule2
# SENSITIVE_QR_GATED_ROLES). Передаются вызывающим — здесь только запасное значение для тестов.
DEFAULT_QR_ROLES = ('operator', 'trainee', 'accounting_manager', 'marketing_manager')

_STAFF = "u.status NOT IN ('fired', 'dismissal')"
_CURRENT = "m.start_date <= CURRENT_DATE AND (m.end_date IS NULL OR m.end_date >= CURRENT_DATE)"
_MEMBERSHIPS = """
    SELECT group_id, operator_id AS user_id, start_date, end_date FROM group_operator_memberships
    UNION ALL
    SELECT group_id, supervisor_id, start_date, end_date FROM group_supervisor_memberships
"""
_LEVEL = "CASE r.subject_type WHEN 'user' THEN 3 WHEN 'group' THEN 2 ELSE 1 END"

# ── Правила одного человека ─────────────────────────────────────────────────

_PERSON_RULES = """
WITH me AS (
    SELECT u.id, u.department_id FROM users u WHERE u.id = %(user_id)s
),
my_groups AS (
    SELECT m.group_id
      FROM (""" + _MEMBERSHIPS + """) m
      JOIN groups g ON g.id = m.group_id AND g.status = 'active'
     WHERE m.user_id = %(user_id)s AND """ + _CURRENT + """
),
matched AS (
    SELECT r.zone_id, 3 AS level FROM qr_geo_rules r
     WHERE r.subject_type = 'user' AND r.subject_id = %(user_id)s
    UNION ALL
    SELECT r.zone_id, 2 FROM qr_geo_rules r
     WHERE r.subject_type = 'group' AND r.subject_id IN (SELECT group_id FROM my_groups)
    UNION ALL
    SELECT r.zone_id, 1 FROM qr_geo_rules r
      JOIN departments d ON d.id = r.subject_id AND d.is_active
     WHERE r.subject_type = 'department' AND r.subject_id = (SELECT department_id FROM me)
),
top AS (SELECT MAX(level) AS level FROM matched),
eff AS (SELECT m.zone_id FROM matched m JOIN top ON m.level = top.level)
"""

# Сессия iCORE Phone: телефон входит своим HTTP-клиентом с подписью «iCORE Phone» (WinHttpOpen в
# iCoreAuth.cpp), и она остаётся у сессии навсегда — по ней и отличаем. Владелец 10.12.2026: «на данный
# момент по айкорфону такое наложение делать не нужно, только по сайту» — место у таких сессий не проверяется.
PHONE_UA_PATTERN = 'iCORE Phone%'

_GATE_SQL = _PERSON_RULES + """
SELECT EXISTS (SELECT 1 FROM eff WHERE zone_id IS NOT NULL)
       AND NOT EXISTS (
           SELECT 1 FROM user_sessions us
            WHERE us.session_id = %(session_id)s AND us.user_agent ILIKE %(phone_ua)s
       ),
       EXISTS (
           SELECT 1
             FROM qr_geo_session_state s
             JOIN eff ON eff.zone_id = s.zone_id
             JOIN qr_geo_zones z ON z.id = s.zone_id
            WHERE s.session_id = %(session_id)s
              AND s.verdict = 'inside'
              AND s.checked_at > now() - make_interval(secs => %(fresh)s)
              -- Зону подвинули или сузили после точки — точка ничего не подтверждает.
              AND s.checked_at >= z.updated_at
       )
"""


def gate(cursor, user_id, session_id, fresh_seconds):
    """(проверяется ли место, есть ли свежее «в зоне» по одной из его зон) — одним запросом.

    Это горячий путь: замок QR зовёт его на каждом запросе к закрытому разделу. Сессия iCORE Phone место
    не проверяет (PHONE_UA_PATTERN) — для неё первое значение всегда False.
    """
    cursor.execute(_GATE_SQL, {'user_id': int(user_id), 'session_id': str(session_id),
                               'fresh': int(fresh_seconds), 'phone_ua': PHONE_UA_PATTERN})
    zoned, inside = cursor.fetchone()
    return bool(zoned), bool(inside)


def person_zones(cursor, user_id):
    """Зоны, по которым проверяется человек: [{id, name, city, lat, lng, radius_m}]; [] — не проверяется."""
    cursor.execute(_PERSON_RULES + """
        SELECT z.id, z.name, z.city, z.lat, z.lng, z.radius_m
          FROM eff JOIN qr_geo_zones z ON z.id = eff.zone_id
         ORDER BY z.city, z.name, z.id
    """, {'user_id': int(user_id)})
    return [{'id': row[0], 'name': row[1], 'city': row[2], 'lat': float(row[3]), 'lng': float(row[4]),
             'radius_m': int(row[5])} for row in cursor.fetchall()]


# ── Правила всех сразу ──────────────────────────────────────────────────────

def _everyone_sql(tail):
    return """
WITH staff AS (
    SELECT u.id, u.name, lower(trim(u.role)) AS role, u.department_id
      FROM users u
     WHERE lower(trim(u.role)) = ANY(%(qr_roles)s) AND """ + _STAFF + """
),
memb AS (
    SELECT DISTINCT m.user_id, m.group_id
      FROM (""" + _MEMBERSHIPS + """) m
      JOIN groups g ON g.id = m.group_id AND g.status = 'active'
     WHERE """ + _CURRENT + """
),
matched AS (
    SELECT s.id AS user_id, r.zone_id, 3 AS level
      FROM staff s JOIN qr_geo_rules r ON r.subject_type = 'user' AND r.subject_id = s.id
    UNION ALL
    SELECT s.id, r.zone_id, 2
      FROM staff s
      JOIN memb m ON m.user_id = s.id
      JOIN qr_geo_rules r ON r.subject_type = 'group' AND r.subject_id = m.group_id
    UNION ALL
    SELECT s.id, r.zone_id, 1
      FROM staff s
      JOIN departments d ON d.id = s.department_id AND d.is_active
      JOIN qr_geo_rules r ON r.subject_type = 'department' AND r.subject_id = s.department_id
),
top AS (SELECT user_id, MAX(level) AS level FROM matched GROUP BY user_id),
eff_all AS (
    SELECT m.user_id, m.zone_id FROM matched m JOIN top t ON t.user_id = m.user_id AND t.level = m.level
),
zoned AS (SELECT DISTINCT user_id FROM eff_all WHERE zone_id IS NOT NULL),
eff AS (
    SELECT DISTINCT user_id, zone_id FROM eff_all WHERE zone_id IS NOT NULL
    UNION
    SELECT DISTINCT e.user_id, NULL::integer FROM eff_all e
     WHERE NOT EXISTS (SELECT 1 FROM zoned z WHERE z.user_id = e.user_id)
)
""" + tail


def _roles(qr_roles):
    return list(qr_roles or DEFAULT_QR_ROLES)


def effective_map(cursor, qr_roles):
    """{user_id: [zone_id…]} для всех, кого правило касается; [None] — «Без проверки места»."""
    cursor.execute(_everyone_sql("SELECT user_id, zone_id FROM eff ORDER BY user_id, zone_id"),
                   {'qr_roles': _roles(qr_roles)})
    result = {}
    for user_id, zone_id in cursor.fetchall():
        result.setdefault(int(user_id), []).append(zone_id)
    return result


def staff_links(cursor, qr_roles):
    """{user_id: (отдел, {группы})} людей с QR — тем же определением группы, что у правила: по нему
    экран считает, сколько людей адресата проверяются именно в этой зоне."""
    cursor.execute(_everyone_sql("""
        SELECT s.id, s.department_id, COALESCE(array_agg(m.group_id) FILTER (WHERE m.group_id IS NOT NULL), '{}')
          FROM staff s
          LEFT JOIN memb m ON m.user_id = s.id
         GROUP BY s.id, s.department_id
    """), {'qr_roles': _roles(qr_roles)})
    return {int(user_id): (department_id, set(groups or [])) for user_id, department_id, groups in cursor.fetchall()}


# ── Экран «Зоны»: зоны, их адресаты и справочник для выбора ─────────────────

ZONE_FIELDS = ('id', 'name', 'city', 'lat', 'lng', 'radius_m', 'updated_at', 'updated_by_name')


def list_zones(cursor):
    cursor.execute("""
        SELECT z.id, z.name, z.city, z.lat, z.lng, z.radius_m, z.updated_at, u.name
          FROM qr_geo_zones z
          LEFT JOIN users u ON u.id = z.updated_by
         ORDER BY z.city, z.name, z.id
    """)
    return [dict(zip(ZONE_FIELDS, row)) for row in cursor.fetchall()]


def get_zone(cursor, zone_id, lock=False):
    cursor.execute("""
        SELECT z.id, z.name, z.city, z.lat, z.lng, z.radius_m, z.updated_at, NULL
          FROM qr_geo_zones z WHERE z.id = %(id)s
    """ + (" FOR UPDATE" if lock else ""), {'id': int(zone_id)})
    row = cursor.fetchone()
    return dict(zip(ZONE_FIELDS, row)) if row else None


RULE_FIELDS = ('zone_id', 'subject_type', 'subject_id', 'label', 'detail', 'role', 'people', 'active')


def list_rules(cursor, qr_roles):
    """Адресаты всех зон и «Без проверки места» с подписями.

    label — как адресат зовётся сейчас (None — его больше нет); detail — отдел группы или человека
    (тёзок и одноимённые группы иначе не различить); people — сколько людей с QR под адресатом;
    active — жив ли адресат: уволенному, архивной группе и закрытому отделу правило ничего не делает.
    """
    cursor.execute("""
        WITH staff AS (
            SELECT u.id, u.department_id FROM users u
             WHERE lower(trim(u.role)) = ANY(%(qr_roles)s) AND """ + _STAFF + """
        ),
        group_people AS (
            SELECT m.group_id, COUNT(DISTINCT s.id) AS people
              FROM (""" + _MEMBERSHIPS + """) m
              JOIN staff s ON s.id = m.user_id
             WHERE """ + _CURRENT + """
             GROUP BY m.group_id
        )
        SELECT r.zone_id, r.subject_type, r.subject_id,
               COALESCE(u.name, g.name, d.name),
               COALESCE(ud.name, gd.name),
               lower(trim(u.role)),
               CASE r.subject_type
                    WHEN 'group' THEN COALESCE(gp.people, 0)
                    WHEN 'department' THEN (SELECT COUNT(*) FROM staff s WHERE s.department_id = d.id)
               END,
               CASE r.subject_type
                    WHEN 'user' THEN COALESCE(u.status NOT IN ('fired', 'dismissal'), FALSE)
                    WHEN 'group' THEN COALESCE(g.status = 'active', FALSE)
                    ELSE COALESCE(d.is_active, FALSE)
               END
          FROM qr_geo_rules r
          LEFT JOIN users u ON r.subject_type = 'user' AND u.id = r.subject_id
          LEFT JOIN departments ud ON ud.id = u.department_id
          LEFT JOIN groups g ON r.subject_type = 'group' AND g.id = r.subject_id
          LEFT JOIN departments gd ON gd.id = g.department_id
          LEFT JOIN group_people gp ON gp.group_id = g.id
          LEFT JOIN departments d ON r.subject_type = 'department' AND d.id = r.subject_id
         ORDER BY r.zone_id NULLS LAST,
                  CASE r.subject_type WHEN 'department' THEN 1 WHEN 'group' THEN 2 ELSE 3 END,
                  4 NULLS LAST, r.id
    """, {'qr_roles': _roles(qr_roles)})
    return [dict(zip(RULE_FIELDS, row)) for row in cursor.fetchall()]


def catalog(cursor, qr_roles):
    """Кого можно добавить: действующие отделы и группы, сотрудники с QR в штате — одним запросом.

    {вид: [{id, name, detail, role, people}]}. Людей без QR (админы, СВ, тренеры) в выборе нет:
    место проверяется только вместе с QR, и правило для них ничего бы не делало.
    """
    cursor.execute("""
        WITH staff AS (
            SELECT u.id, u.name, lower(trim(u.role)) AS role, u.department_id FROM users u
             WHERE lower(trim(u.role)) = ANY(%(qr_roles)s) AND """ + _STAFF + """
        ),
        current_memb AS (
            SELECT m.group_id, m.user_id
              FROM (""" + _MEMBERSHIPS + """) m
              JOIN groups g ON g.id = m.group_id AND g.status = 'active'
             WHERE """ + _CURRENT + """
        ),
        group_people AS (
            SELECT cm.group_id, COUNT(DISTINCT s.id) AS people
              FROM current_memb cm JOIN staff s ON s.id = cm.user_id
             GROUP BY cm.group_id
        ),
        person_group AS (
            SELECT cm.user_id, string_agg(DISTINCT g.name, ', ') AS names
              FROM current_memb cm JOIN groups g ON g.id = cm.group_id
             GROUP BY cm.user_id
        )
        SELECT 'department', d.id, d.name::text, NULL::text, NULL::text,
               (SELECT COUNT(*) FROM staff s WHERE s.department_id = d.id)
          FROM departments d
         WHERE d.is_active
        UNION ALL
        SELECT 'group', g.id, g.name::text, gd.name::text, NULL::text, COALESCE(gp.people, 0)
          FROM groups g
          LEFT JOIN departments gd ON gd.id = g.department_id
          LEFT JOIN group_people gp ON gp.group_id = g.id
         WHERE g.status = 'active'
        UNION ALL
        SELECT 'user', s.id, s.name::text,
               concat_ws(' · ', sd.name, pg.names)::text, s.role, NULL::bigint
          FROM staff s
          LEFT JOIN departments sd ON sd.id = s.department_id
          LEFT JOIN person_group pg ON pg.user_id = s.id
         ORDER BY 1, 3, 2
    """, {'qr_roles': _roles(qr_roles)})
    result = {'department': [], 'group': [], 'user': []}
    for kind, ident, name, detail, role, people in cursor.fetchall():
        result[kind].append({'id': ident, 'name': name, 'detail': detail or '', 'role': role,
                             'people': None if people is None else int(people)})
    return result


def find_subjects(cursor, subjects):
    """Живые адресаты из списка (вид, id): {(вид, id): подпись}. Кого нет в ответе — уволен, в
    архиве, закрыт или не существует: такого в зону не добавляют. Одна проверка на всю пачку."""
    ids = {'user': [], 'group': [], 'department': []}
    for kind, ident in subjects:
        ids[kind].append(int(ident))
    cursor.execute("""
        SELECT 'user', u.id, u.name FROM users u
         WHERE u.id = ANY(%(user)s::int[]) AND """ + _STAFF + """
        UNION ALL
        SELECT 'group', g.id, g.name FROM groups g
         WHERE g.id = ANY(%(group)s::int[]) AND g.status = 'active'
        UNION ALL
        SELECT 'department', d.id, d.name FROM departments d
         WHERE d.id = ANY(%(department)s::int[]) AND d.is_active
    """, ids)
    return {(kind, int(ident)): name for kind, ident, name in cursor.fetchall()}


def rule_labels(cursor, zone_id):
    """{(вид, id): подпись} адресатов зоны (zone_id None — «Без проверки места»), включая ушедших."""
    cursor.execute("""
        SELECT r.subject_type, r.subject_id, COALESCE(u.name, g.name, d.name)
          FROM qr_geo_rules r
          LEFT JOIN users u ON r.subject_type = 'user' AND u.id = r.subject_id
          LEFT JOIN groups g ON r.subject_type = 'group' AND g.id = r.subject_id
          LEFT JOIN departments d ON r.subject_type = 'department' AND d.id = r.subject_id
         WHERE r.zone_id IS NOT DISTINCT FROM %(zone)s
    """, {'zone': zone_id})
    return {(kind, int(ident)): label for kind, ident, label in cursor.fetchall()}


def lock_rules(cursor):
    """Правки зон идут по очереди: «было → стало» в журнале считаются по прочитанному."""
    cursor.execute("SELECT pg_advisory_xact_lock(hashtext('qr_geo:rules'))")


def insert_zone(cursor, fields, actor_id):
    cursor.execute("""
        INSERT INTO qr_geo_zones (name, city, lat, lng, radius_m, created_by, updated_by)
        VALUES (%(name)s, %(city)s, %(lat)s, %(lng)s, %(radius_m)s, %(actor)s, %(actor)s)
        RETURNING id
    """, {**fields, 'actor': actor_id})
    return cursor.fetchone()[0]


def update_zone(cursor, zone_id, fields, actor_id):
    cursor.execute("""
        UPDATE qr_geo_zones
           SET name = %(name)s, city = %(city)s, lat = %(lat)s, lng = %(lng)s, radius_m = %(radius_m)s,
               updated_by = %(actor)s, updated_at = now()
         WHERE id = %(id)s
    """, {**fields, 'actor': actor_id, 'id': int(zone_id)})


def touch_zone(cursor, zone_id, actor_id):
    """Сменился только состав — время правки зоны не трогаем (по нему сверяется точка в замке),
    но кто правил последним — запоминаем."""
    cursor.execute("UPDATE qr_geo_zones SET updated_by = %(actor)s WHERE id = %(id)s",
                   {'actor': actor_id, 'id': int(zone_id)})


def delete_zone(cursor, zone_id):
    cursor.execute("DELETE FROM qr_geo_zones WHERE id = %(id)s", {'id': int(zone_id)})


def replace_rules(cursor, zone_id, subjects, actor_id):
    """Состав зоны (или «Без проверки места») — ровно этот список. Возвращает (добавлены, убраны)
    как множества (вид, id)."""
    before = set(rule_labels(cursor, zone_id))
    wanted = {(kind, int(ident)) for kind, ident in subjects}
    added, removed = wanted - before, before - wanted
    if removed:
        cursor.execute("""
            DELETE FROM qr_geo_rules
             WHERE zone_id IS NOT DISTINCT FROM %(zone)s
               AND (subject_type, subject_id) IN %(pairs)s
        """, {'zone': zone_id, 'pairs': tuple(removed)})
    for kind, ident in sorted(added):
        cursor.execute("""
            INSERT INTO qr_geo_rules (zone_id, subject_type, subject_id, added_by)
            VALUES (%(zone)s, %(kind)s, %(id)s, %(actor)s)
        """, {'zone': zone_id, 'kind': kind, 'id': ident, 'actor': actor_id})
    return added, removed


def take_out_of_free(cursor, subjects):
    """Адресатов, которых добавили в зону, убираем из «Без проверки места»: правило у адресата
    одно — либо зоны, либо без проверки. Возвращает убранных (вид, id)."""
    pairs = tuple((kind, int(ident)) for kind, ident in subjects)
    if not pairs:
        return set()
    cursor.execute("""
        DELETE FROM qr_geo_rules
         WHERE zone_id IS NULL AND (subject_type, subject_id) IN %(pairs)s
        RETURNING subject_type, subject_id
    """, {'pairs': pairs})
    return {(kind, int(ident)) for kind, ident in cursor.fetchall()}


def take_out_of_zones(cursor, subjects):
    """Обратное: адресатов «Без проверки места» убираем из всех зон. Возвращает [(вид, id, зона)]."""
    pairs = tuple((kind, int(ident)) for kind, ident in subjects)
    if not pairs:
        return []
    cursor.execute("""
        DELETE FROM qr_geo_rules r
         USING qr_geo_zones z
         WHERE z.id = r.zone_id AND (r.subject_type, r.subject_id) IN %(pairs)s
        RETURNING r.subject_type, r.subject_id, z.name
    """, {'pairs': pairs})
    return [(kind, int(ident), zone) for kind, ident, zone in cursor.fetchall()]


# ── Точка сессии ─────────────────────────────────────────────────────────────

def session_unlocked(cursor, session_id, user_id):
    """Открыта ли сессия QR-кодом (сам флаг сессии, без места)."""
    cursor.execute("""
        SELECT sensitive_data_unlocked FROM user_sessions
         WHERE session_id = %(sid)s AND user_id = %(uid)s AND revoked_at IS NULL
           AND expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
    """, {'sid': str(session_id), 'uid': int(user_id)})
    row = cursor.fetchone()
    return bool(row and row[0])


def save_fix(cursor, *, session_id, user_id, lat, lng, accuracy_m, verdict, zone_id, edge_m, confirm_seconds):
    """Пишет точку сессии (одну, последнюю) и отвечает, подтверждён ли выход из зоны.

    «Вне зоны с …» начинается с первой точки «вне зоны», сбрасывается точкой «в зоне», а точка «не
    ясно» его не трогает. Выход подтверждён, когда «вне зоны» длится не меньше confirm_seconds.
    """
    cursor.execute("""
        INSERT INTO qr_geo_session_state AS s
               (session_id, user_id, lat, lng, accuracy_m, verdict, zone_id, edge_m, checked_at, outside_since)
        VALUES (%(sid)s, %(uid)s, %(lat)s, %(lng)s, %(acc)s, %(verdict)s, %(zone)s, %(edge)s, now(),
                CASE WHEN %(verdict)s = 'outside' THEN now() END)
        ON CONFLICT (session_id) DO UPDATE SET
            user_id = EXCLUDED.user_id, lat = EXCLUDED.lat, lng = EXCLUDED.lng,
            accuracy_m = EXCLUDED.accuracy_m, verdict = EXCLUDED.verdict, zone_id = EXCLUDED.zone_id,
            edge_m = EXCLUDED.edge_m, checked_at = now(),
            outside_since = CASE
                WHEN EXCLUDED.verdict = 'inside' THEN NULL
                WHEN EXCLUDED.verdict = 'outside' THEN COALESCE(s.outside_since, now())
                ELSE s.outside_since
            END
        RETURNING outside_since IS NOT NULL
                  AND now() - outside_since >= make_interval(secs => %(confirm)s)
    """, {'sid': str(session_id), 'uid': int(user_id), 'lat': lat, 'lng': lng, 'acc': accuracy_m,
          'verdict': verdict, 'zone': zone_id, 'edge': edge_m, 'confirm': int(confirm_seconds)})
    return bool(cursor.fetchone()[0])


def mark_closed(cursor, session_id, zone_name):
    cursor.execute("""
        UPDATE qr_geo_session_state
           SET closed_at = now(), closed_zone_name = %(zone)s, outside_since = NULL
         WHERE session_id = %(sid)s
    """, {'sid': str(session_id), 'zone': zone_name})


def reset_session(cursor, session_id):
    """QR подтвердили заново — прошлая точка и прошлое закрытие этой сессии больше ничего не значат."""
    cursor.execute("DELETE FROM qr_geo_session_state WHERE session_id = %(sid)s", {'sid': str(session_id)})


STATE_FIELDS = ('verdict', 'zone_id', 'zone_name', 'edge_m', 'accuracy_m', 'checked_at', 'fresh',
                'closed_at', 'closed_zone_name')


def session_state(cursor, session_id, fresh_seconds):
    cursor.execute("""
        SELECT s.verdict, s.zone_id, z.name, s.edge_m, s.accuracy_m, s.checked_at,
               s.checked_at > now() - make_interval(secs => %(fresh)s), s.closed_at, s.closed_zone_name
          FROM qr_geo_session_state s
          LEFT JOIN qr_geo_zones z ON z.id = s.zone_id
         WHERE s.session_id = %(sid)s
    """, {'sid': str(session_id), 'fresh': int(fresh_seconds)})
    row = cursor.fetchone()
    return dict(zip(STATE_FIELDS, row)) if row else None


# ── Устройство сессии ────────────────────────────────────────────────────────

def save_device(cursor, session_id, info):
    cursor.execute("""
        INSERT INTO qr_geo_session_device AS d (session_id, model, platform, platform_version, mobile, updated_at)
        VALUES (%(sid)s, %(model)s, %(platform)s, %(version)s, %(mobile)s, now())
        ON CONFLICT (session_id) DO UPDATE SET
            model = COALESCE(NULLIF(EXCLUDED.model, ''), d.model),
            platform = COALESCE(NULLIF(EXCLUDED.platform, ''), d.platform),
            platform_version = COALESCE(NULLIF(EXCLUDED.platform_version, ''), d.platform_version),
            mobile = COALESCE(EXCLUDED.mobile, d.mobile),
            updated_at = now()
    """, {'sid': str(session_id), 'model': info.get('model') or '', 'platform': info.get('platform') or '',
          'version': info.get('platform_version') or '', 'mobile': info.get('mobile')})


def session_device(cursor, session_id):
    """(сведения от браузера или None, User-Agent сессии)."""
    cursor.execute("""
        SELECT d.model, d.platform, d.platform_version, d.mobile, us.user_agent
          FROM user_sessions us
          LEFT JOIN qr_geo_session_device d ON d.session_id = us.session_id
         WHERE us.session_id = %(sid)s
    """, {'sid': str(session_id)})
    row = cursor.fetchone()
    if not row:
        return None, ''
    model, platform, version, mobile, user_agent = row
    info = None
    if any((model, platform, version)) or mobile is not None:
        info = {'model': model or '', 'platform': platform or '', 'platform_version': version or '',
                'mobile': mobile}
    return info, user_agent or ''


# ── Журнал ───────────────────────────────────────────────────────────────────

def log_event(cursor, kind, *, actor_id=None, actor_name=None, zone_id=None, zone_name=None,
              user_id=None, user_name=None, details=None):
    cursor.execute("""
        INSERT INTO qr_geo_events (kind, actor_id, actor_name, zone_id, zone_name, user_id, user_name, details)
        VALUES (%(kind)s, %(actor_id)s, %(actor_name)s, %(zone_id)s, %(zone_name)s, %(user_id)s, %(user_name)s,
                %(details)s::jsonb)
    """, {'kind': kind, 'actor_id': actor_id, 'actor_name': actor_name, 'zone_id': zone_id,
          'zone_name': zone_name, 'user_id': user_id, 'user_name': user_name,
          'details': json.dumps(details or {}, ensure_ascii=False)})


EVENT_FIELDS = ('id', 'created_at', 'kind', 'actor_name', 'zone_id', 'zone_name', 'user_name', 'details')


def list_events(cursor, limit=200):
    cursor.execute("""
        SELECT id, created_at, kind, actor_name, zone_id, zone_name, user_name, details
          FROM qr_geo_events
         ORDER BY created_at DESC, id DESC
         LIMIT %(limit)s
    """, {'limit': int(limit)})
    return [dict(zip(EVENT_FIELDS, row)) for row in cursor.fetchall()]


def ready(cursor):
    return schema.schema_is_ready(cursor)
