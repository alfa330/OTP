"""Место в замке QR: проверка на каждом запросе и приём точки от телефона.

Замок QR (bot_schedule2._is_sensitive_access_unlocked) спрашивает session_geo_ok ПОСЛЕ флага сессии:
флаг открыт QR-кодом, место его не открывает, а только держит закрытым, пока нет свежего «в зоне».
Так место закрывает ВСЕ разделы за QR сразу — «Вики», «Обращения», «Посылки», оценки, разделы
стажёра, — ни один раздел об этом не знает.

Сломалась сама проверка места (схема не развернулась, сбой запроса) — замок работает как до зон,
по одному QR: запереть из-за поломки всех, кому зоны не заданы вовсе, хуже, чем на время забыть
про место.
"""
import logging
import uuid

from . import device as device_mod
from . import geometry, queries, schema

GEO_ACTOR_ROLE = 'geo_zone'

# ПИЛОТ (владелец 10.12.2026, после отката: «сделай так чтобы данный функционал сейчас работал у суперадминов и для
# тестирования аккаунт Абдуганиева Бекзата, именно ограничение для сайта а не для айкорфона»). Зоны настраивает
# суперадмин, а место на сайте проверяется ТОЛЬКО у этих учёток; остальным, даже в зоне, хватает одного QR, как до
# зон. iCORE Phone — без проверки у всех (queries.PHONE_UA_PATTERN). Конец пилота — PILOT_USER_IDS = None.
PILOT_USER_IDS = frozenset({56})   # 56 — Абдуганиев Бекзат Бахрамұлы (bekzzat), оператор СЗоК
# И все стажёрские учётки (владелец 10.12.2026: «так же данное гео включить для стажерских аккаунтов») — если они
# в зоне (своим отделом, группой или поимённо). Конец пилота — PILOT_USER_IDS = None (тогда и роли не важны).
PILOT_ROLES = frozenset({'trainee'})

# Роль человека для пилота — на минуту в памяти процесса: замок спрашивает её на каждом запросе к закрытому разделу,
# а должность меняется редко.
_ROLE_CACHE = {}
_ROLE_TTL_SECONDS = 60


def _role_of(cursor, user_id):
    import time

    now = time.monotonic()
    cached = _ROLE_CACHE.get(user_id)
    if cached and cached[1] > now:
        return cached[0]
    cursor.execute("SELECT lower(trim(role)) FROM users WHERE id = %(id)s", {'id': user_id})
    row = cursor.fetchone()
    role = row[0] if row else ''
    if len(_ROLE_CACHE) > 5000:
        _ROLE_CACHE.clear()
    _ROLE_CACHE[user_id] = (role, now + _ROLE_TTL_SECONDS)
    return role


def _known_outside_pilot(user_id):
    """Человек точно вне пилота — по id и по роли из памяти процесса: замку незачем идти в базу."""
    import time

    if PILOT_USER_IDS is None:
        return False
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return True
    if user_id in PILOT_USER_IDS:
        return False
    if not PILOT_ROLES:
        return True
    cached = _ROLE_CACHE.get(user_id)
    return bool(cached and cached[1] > time.monotonic() and cached[0] not in PILOT_ROLES)


def geo_applies(user_id, cursor=None):
    """Проверяется ли место у этого человека вообще (пилот): учётки PILOT_USER_IDS и роли PILOT_ROLES. None в
    PILOT_USER_IDS — у всех, кого касаются зоны. Роль читается курсором вызывающего (без курсора — только по id)."""
    if PILOT_USER_IDS is None:
        return True
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return False
    if user_id in PILOT_USER_IDS:
        return True
    if not PILOT_ROLES or cursor is None:
        return False
    return _role_of(cursor, user_id) in PILOT_ROLES


def _valid_session(session_id):
    try:
        return str(uuid.UUID(str(session_id)))
    except (TypeError, ValueError, AttributeError):
        return None


def _gate_on(cursor, user_id, session_id):
    if not schema.schema_is_ready(cursor) or not geo_applies(user_id, cursor):
        return True
    zoned, inside = queries.gate(cursor, user_id, session_id, geometry.FRESH_SECONDS)
    return (not zoned) or inside


def session_geo_ok(db, user_id, session_id, cursor=None):
    """Не мешает ли место: True — человек не проверяется по месту или у сессии свежая точка в одной
    из его зон.

    cursor — курсор вызывающего (вики и «Обращения» проверяют замок внутри своего запроса). Свой
    запрос на нём идёт под SAVEPOINT: сбой проверки места не должен обрывать чужую транзакцию.
    """
    session_id = _valid_session(session_id)
    if not user_id or not session_id or _known_outside_pilot(user_id):
        return True
    try:
        if cursor is None:
            with db._get_cursor() as own:
                return _gate_on(own, user_id, session_id)
        cursor.execute("SAVEPOINT qr_geo_gate")
        try:
            result = _gate_on(cursor, user_id, session_id)
        except Exception:
            cursor.execute("ROLLBACK TO SAVEPOINT qr_geo_gate")
            raise
        cursor.execute("RELEASE SAVEPOINT qr_geo_gate")
        return result
    except Exception:  # noqa: BLE001 — см. шапку: поломка места не запирает всех
        logging.exception("qr_geo: проверка места не удалась — замок работает по одному QR")
        return True


def _iso(value):
    return value.isoformat() if value is not None else None


def status_on(cursor, user_id, session_id, qr_granted):
    """Что сказать экрану о месте: проверяется ли, по каким зонам, что с последней точкой.

    ok — то же решение, что у замка (queries.gate), а не своё: экран и сервер обязаны видеть одно.
    closed — когда и из какой зоны доступ этой сессии закрылся из-за выхода (пока он закрыт).
    """
    session_id = _valid_session(session_id)
    if not session_id or not schema.schema_is_ready(cursor) or not geo_applies(user_id, cursor):
        return {'required': False}
    # Не проверяется — нет зон, или это сессия iCORE Phone (queries.PHONE_UA_PATTERN).
    zoned, inside = queries.gate(cursor, user_id, session_id, geometry.FRESH_SECONDS)
    zones = queries.person_zones(cursor, user_id) if zoned else []
    if not zones:
        return {'required': False}
    state = queries.session_state(cursor, session_id, geometry.FRESH_SECONDS)
    payload = {
        'required': True,
        'ok': bool(inside),
        'zones': [{'id': zone['id'], 'name': zone['name'], 'city': zone['city'], 'radius_m': zone['radius_m']}
                  for zone in zones],
        'state': None,
        'closed': None,
        'fresh_seconds': geometry.FRESH_SECONDS,
        'leave_seconds': geometry.LEAVE_CONFIRM_SECONDS,
    }
    if state:
        payload['state'] = {
            'verdict': state['verdict'],
            'zone_name': state['zone_name'],
            'edge_m': state['edge_m'],
            'accuracy_m': None if state['accuracy_m'] is None else int(round(state['accuracy_m'])),
            'checked_at': _iso(state['checked_at']),
            'fresh': bool(state['fresh']),
        }
        if state['closed_at'] is not None and not qr_granted:
            payload['closed'] = {'at': _iso(state['closed_at']), 'zone_name': state['closed_zone_name']}
    return payload


def status(db, user_id, session_id, qr_granted):
    try:
        with db._get_cursor() as cursor:
            return status_on(cursor, user_id, session_id, qr_granted)
    except Exception:  # noqa: BLE001
        logging.exception("qr_geo: не удалось собрать состояние места")
        return {'required': False}


def save_device(db, session_id, payload):
    """Что браузер сказал о своём устройстве — к сессии. Ошибка не мешает выдать QR."""
    session_id = _valid_session(session_id)
    info = device_mod.sanitize(payload)
    if not session_id or not info:
        return
    try:
        with db._get_cursor() as cursor:
            if schema.schema_is_ready(cursor):
                queries.save_device(cursor, session_id, info)
    except Exception:  # noqa: BLE001
        logging.exception("qr_geo: не удалось записать устройство сессии")


def device_label(db, session_id):
    """Подпись устройства сессии для экрана подтверждения QR («Samsung SM-A546E · Android 14 · Chrome»)."""
    session_id = _valid_session(session_id)
    if not session_id:
        return ''
    try:
        with db._get_cursor() as cursor:
            if not schema.schema_is_ready(cursor):
                return ''
            info, user_agent = queries.session_device(cursor, session_id)
    except Exception:  # noqa: BLE001
        logging.exception("qr_geo: не удалось прочитать устройство сессии")
        return ''
    return device_mod.describe(info, user_agent)


def device_labels(db, sessions):
    """{session_id: подпись} — карточке раздела «Сессии»: у сессий, чей браузер сообщил устройство
    (модель телефона на Android), подпись с моделью; остальным карточка подписывает по User-Agent сама.
    Одним запросом на все сессии карточки."""
    agents = {}
    for item in sessions or []:
        session_id = _valid_session(item.get('session_id'))
        if session_id:
            agents[session_id] = item.get('user_agent') or ''
    if not agents:
        return {}
    try:
        with db._get_cursor() as cursor:
            if not schema.schema_is_ready(cursor):
                return {}
            cursor.execute("""
                SELECT session_id::text, model, platform, platform_version, mobile
                  FROM qr_geo_session_device
                 WHERE session_id = ANY(%(ids)s::uuid[])
            """, {'ids': list(agents)})
            rows = cursor.fetchall()
    except Exception:  # noqa: BLE001
        logging.exception("qr_geo: не удалось прочитать устройства сессий")
        return {}
    labels = {}
    for session_id, model, platform, version, mobile in rows:
        info = {'model': model or '', 'platform': platform or '', 'platform_version': version or '', 'mobile': mobile}
        label = device_mod.describe(info, agents.get(session_id, ''))
        if label:
            labels[session_id] = label
    return labels


def _point_iso(value):
    return value.isoformat() if value is not None else None


def session_geo_states(db, user_id, sessions):
    """{session_id: где устройство и пускает ли место} — карточке «Сессий» (владелец 10.12.2026: «в сессиях нужно
    сделать отслеживание данного устройства, чтобы можно было видеть где он и открыт ли доступ»). Отдаёт ручка
    только суперадмину.

    checked — проверяется ли место у ЭТОЙ сессии (у iCORE Phone и вне пилота — нет); ok — есть свежая точка в зоне
    (то же решение, что у замка); point — последняя точка с вердиктом; closed — когда и из какой зоны доступ этой
    сессии закрылся при выходе; zones — зоны человека, для круга на карте. Пустой ответ — место человека не
    касается вовсе. Одна сессия — одна строка состояния, одним запросом на всю карточку.
    """
    agents = {}
    for item in sessions or []:
        session_id = _valid_session(item.get('session_id'))
        if session_id:
            agents[session_id] = item.get('user_agent') or ''
    if not agents:
        return {}
    try:
        with db._get_cursor() as cursor:
            if not schema.schema_is_ready(cursor) or not geo_applies(user_id, cursor):
                return {}
            zones = queries.person_zones(cursor, user_id)
            if not zones:
                return {}
            cursor.execute("""
                SELECT s.session_id::text, s.lat, s.lng, s.accuracy_m, s.verdict, z.name, s.edge_m, s.checked_at,
                       s.checked_at > now() - make_interval(secs => %(fresh)s), s.closed_at, s.closed_zone_name,
                       s.zone_id
                  FROM qr_geo_session_state s
                  LEFT JOIN qr_geo_zones z ON z.id = s.zone_id
                 WHERE s.session_id = ANY(%(ids)s::uuid[])
            """, {'ids': list(agents), 'fresh': geometry.FRESH_SECONDS})
            points = {row[0]: row for row in cursor.fetchall()}
            result = {}
            for session_id in agents:
                zoned, inside = queries.gate(cursor, user_id, session_id, geometry.FRESH_SECONDS)
                row = points.get(session_id)
                point = None
                closed = None
                if row is not None:
                    (_sid, lat, lng, accuracy, verdict, zone_name, edge_m, checked_at, fresh,
                     closed_at, closed_zone_name, zone_id) = row
                    if lat is not None and lng is not None:
                        point = {'lat': float(lat), 'lng': float(lng),
                                 'accuracy_m': None if accuracy is None else int(round(accuracy)),
                                 'verdict': verdict, 'zone_id': zone_id, 'zone_name': zone_name, 'edge_m': edge_m,
                                 'checked_at': _point_iso(checked_at), 'fresh': bool(fresh)}
                    if closed_at is not None:
                        closed = {'at': _point_iso(closed_at), 'zone_name': closed_zone_name}
                result[session_id] = {
                    'checked': bool(zoned), 'ok': bool(inside), 'point': point, 'closed': closed,
                    'zones': [{'id': zone['id'], 'name': zone['name'], 'city': zone['city'], 'lat': zone['lat'],
                               'lng': zone['lng'], 'radius_m': zone['radius_m']} for zone in zones],
                    'fresh_seconds': geometry.FRESH_SECONDS,
                }
            return result
    except Exception:  # noqa: BLE001
        logging.exception("qr_geo: не удалось собрать место сессий для карточки")
        return {}


def zone_names(db, user_id):
    """Зоны, по которым проверяется человек, — подписью для экрана подтверждения QR (вне пилота — ничего)."""
    try:
        with db._get_cursor() as cursor:
            if not schema.schema_is_ready(cursor) or not geo_applies(user_id, cursor):
                return []
            return [zone['name'] for zone in queries.person_zones(cursor, user_id)]
    except Exception:  # noqa: BLE001
        logging.exception("qr_geo: не удалось прочитать зоны человека")
        return []


def reset_session(db, session_id):
    """QR подтвердили заново: прошлая точка и прошлое закрытие сессии больше ничего не значат."""
    session_id = _valid_session(session_id)
    if not session_id:
        return
    try:
        with db._get_cursor() as cursor:
            if schema.schema_is_ready(cursor):
                queries.reset_session(cursor, session_id)
    except Exception:  # noqa: BLE001
        logging.exception("qr_geo: не удалось сбросить точку сессии")


def process_fix(db, *, user_id, user_name, session_id, payload, client_ip=None, user_agent=None):
    """Точка от телефона → вердикт, запись, при подтверждённом выходе — закрытие QR этой сессии.

    Возвращает (ответ, код). Точку пишем, только пока сессия открыта QR: место нужно ровно для того,
    чтобы держать открытое закрытым вне зоны; следить за тем, у кого ничего не открыто, незачем.
    Закрытие — в той же транзакции, что и точка: флаг сессии, журнал сессии и журнал зон меняются
    вместе или не меняются вовсе.
    """
    session_id = _valid_session(session_id)
    if not session_id:
        return {'error': 'Сессия не найдена', 'code': 'NO_SESSION'}, 401
    fix, error = geometry.parse_fix(payload)
    if fix is None:
        return {'error': error, 'code': 'BAD_FIX'}, 400
    lat, lng, accuracy = fix
    info = device_mod.sanitize((payload or {}).get('device'))

    closed = False
    with db._get_cursor() as cursor:
        if not schema.schema_is_ready(cursor):
            return {'status': 'success', 'qr_granted': None, 'geo': {'required': False}}, 200
        if info:
            queries.save_device(cursor, session_id, info)
        # Сессия iCORE Phone и человек вне пилота место не проверяют — их точки не пишем и доступ по ним не закрываем.
        zoned = geo_applies(user_id, cursor) and queries.gate(cursor, user_id, session_id, geometry.FRESH_SECONDS)[0]
        zones = queries.person_zones(cursor, user_id) if zoned else []
        unlocked = queries.session_unlocked(cursor, session_id, user_id)
        if zones and unlocked:
            result = geometry.verdict_for(zones, lat, lng, accuracy)
            zone = result['zone'] or {}
            confirmed = queries.save_fix(
                cursor, session_id=session_id, user_id=user_id, lat=lat, lng=lng, accuracy_m=accuracy,
                verdict=result['verdict'], zone_id=zone.get('id'), edge_m=result['edge_m'],
                confirm_seconds=geometry.LEAVE_CONFIRM_SECONDS,
            )
            if confirmed and result['verdict'] == 'outside':
                db.set_session_sensitive_access(
                    session_id=session_id, user_id=user_id, unlocked=False, actor_id=None,
                    actor_role=GEO_ACTOR_ROLE, ip_address=client_ip, user_agent=user_agent, cursor=cursor,
                )
                queries.mark_closed(cursor, session_id, zone.get('name'))
                queries.log_event(cursor, 'left_zone', zone_id=zone.get('id'), zone_name=zone.get('name'),
                                  user_id=user_id, user_name=user_name,
                                  details={'edge_m': result['edge_m'], 'accuracy_m': int(round(accuracy))})
                closed = True
                unlocked = False
        geo = status_on(cursor, user_id, session_id, unlocked)
    return {'status': 'success', 'qr_granted': unlocked, 'granted': bool(unlocked and (geo.get('ok') or not geo.get('required'))),
            'closed_now': closed, 'geo': geo}, 200
