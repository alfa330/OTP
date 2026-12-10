"""HTTP-эндпоинты зон доступа (Flask Blueprint /api/qr-geo).

Blueprint собирается фабрикой и получает зависимости аргументами — bot_schedule2 сам подключает
этот модуль, обратный импорт был бы циклом (как у parcels/ и thermoboxes/).

Ручки:
    GET    /zones          экран «Зоны»: зоны с адресатами и счётчиками, «Без проверки места»,
                           справочник для выбора (суперадмин — владелец 10.12.2026)
    POST   /zones          новая зона с составом
    PUT    /zones/<id>     правка зоны и её состава
    DELETE /zones/<id>     удалить зону
    PUT    /free           состав «Без проверки места»
    POST   /resolve-map    ссылка 2ГИС → координаты (как у офисов вики)
    GET    /journal        журнал: правки зон и закрытия доступа при выходе
    POST   /fix            точка от телефона сотрудника с QR (любой, у кого открыт доступ)

ВАЖНО ПРО КОДЫ ОТВЕТОВ. `db._get_cursor()` коммитит всё, что записано до `return …, 4xx` (откат —
только по исключению). Поэтому обработчики сначала проверяют ВСЁ, и только потом пишут.
"""
import logging
from functools import wraps

from flask import Blueprint, jsonify, request

from . import gate, geometry, queries, schema

_MAX_MEMBERS = 500
_SUBJECT_TYPES = ('department', 'group', 'user')
_SUBJECT_WORD = {'department': 'отдел', 'group': 'группа', 'user': ''}


def _bad(message, code, status=400, **extra):
    payload = {"error": message, "code": code}
    payload.update(extra)
    return jsonify(payload), status


def _iso(value):
    return value.isoformat() if value is not None else None


def subject_label(kind, label):
    """«отдел «СЗоВ»», «группа «Линия 1»», «Иванов Иван» — для журнала."""
    word = _SUBJECT_WORD.get(kind, '')
    label = label or 'удалён'
    return f'{word} «{label}»' if word else label


def parse_members(raw):
    """[{type, id}] → список (вид, id) без повторов или (None, ошибка)."""
    if raw is None:
        return [], None
    if not isinstance(raw, list):
        return None, 'Состав зоны — список'
    seen, result = set(), []
    for item in raw:
        if not isinstance(item, dict):
            return None, 'Неверный адресат'
        kind = str(item.get('type') or '').strip()
        try:
            ident = int(item.get('id'))
        except (TypeError, ValueError):
            return None, 'Неверный адресат'
        if kind not in _SUBJECT_TYPES or ident <= 0:
            return None, 'Неверный адресат'
        key = (kind, ident)
        if key not in seen:
            seen.add(key)
            result.append(key)
    if len(result) > _MAX_MEMBERS:
        return None, f'В одной зоне — не больше {_MAX_MEMBERS} адресатов'
    return result, None


def parse_zone(body):
    """Поля зоны → (поля, ошибки по полям)."""
    errors = {}
    name = ' '.join(str(body.get('name') or '').split())
    city = ' '.join(str(body.get('city') or '').split())
    if not name:
        errors['name'] = 'Назовите зону — например, «Офис на Абая»'
    elif len(name) > 120:
        errors['name'] = 'Не длиннее 120 знаков'
    if not city:
        errors['city'] = 'Выберите город'
    elif len(city) > 80:
        errors['city'] = 'Не длиннее 80 знаков'
    point = geometry.parse_point(body.get('lat'), body.get('lng'))
    if point is None:
        errors['center'] = 'Поставьте центр зоны на карте'
    radius = geometry.parse_radius(body.get('radius_m'))
    if radius is None:
        errors['radius_m'] = f'Радиус — от {geometry.RADIUS_MIN_M} до {geometry.RADIUS_MAX_M} м'
    fields = {'name': name, 'city': city, 'lat': point[0] if point else None,
              'lng': point[1] if point else None, 'radius_m': radius}
    return fields, errors


def build_board(cursor, qr_roles):
    """Экран «Зоны» целиком: зоны с адресатами, «Без проверки места», справочник для выбора.

    people у зоны — сколько людей с QR проверяются В НЕЙ по правилу «самое точное побеждает», а не
    сумма адресатов: отдел из 40 человек, троих из которых добавили в другую зону поимённо, даёт 37.
    """
    zones = queries.list_zones(cursor)
    rules = queries.list_rules(cursor, qr_roles)
    effective = queries.effective_map(cursor, qr_roles)
    items = queries.catalog(cursor, qr_roles)
    links = queries.staff_links(cursor, qr_roles)

    def here(zone_id, kind, ident):
        """Сколько людей адресата проверяются именно здесь: у отдела в 9 человек троих могли добавить
        в другую зону поимённо — экран говорит «9 сотрудников, здесь 6», а не молчит о разнице."""
        count = 0
        for user_id, zone_ids in effective.items():
            if zone_id not in zone_ids:
                continue
            department_id, groups = links.get(user_id, (None, set()))
            if ((kind == 'user' and user_id == ident) or (kind == 'group' and ident in groups)
                    or (kind == 'department' and department_id == ident)):
                count += 1
        return count

    counts = {}
    for zone_ids in effective.values():
        for zone_id in zone_ids:
            counts[zone_id] = counts.get(zone_id, 0) + 1

    members = {}
    direct = {}
    for rule in rules:
        members.setdefault(rule['zone_id'], []).append({
            'type': rule['subject_type'], 'id': rule['subject_id'], 'label': rule['label'],
            'detail': rule['detail'] or '', 'role': rule['role'],
            'people': None if rule['people'] is None else int(rule['people']), 'active': bool(rule['active']),
            'here': here(rule['zone_id'], rule['subject_type'], rule['subject_id']),
        })
        direct.setdefault((rule['subject_type'], rule['subject_id']), []).append(rule['zone_id'])

    for kind, rows in items.items():
        for row in rows:
            row['zones'] = [zone_id for zone_id in direct.get((kind, row['id']), []) if zone_id is not None]
            row['free'] = None in direct.get((kind, row['id']), [])
            if kind == 'user':
                row['effective'] = effective.get(row['id'], [])

    pilot = None
    if gate.PILOT_USER_IDS is not None:
        ids = sorted(gate.PILOT_USER_IDS)
        cursor.execute("SELECT id, name FROM users WHERE id = ANY(%(ids)s::int[])", {'ids': ids})
        names = dict(cursor.fetchall())
        pilot = [{'id': ident, 'name': names.get(ident) or f'учётка №{ident}'} for ident in ids]

    pilot_roles = sorted(gate.PILOT_ROLES) if gate.PILOT_USER_IDS is not None else []
    return {
        # Пилот: место проверяется только у этих людей (gate.PILOT_USER_IDS) и ролей (gate.PILOT_ROLES);
        # None — у всех, кого касаются зоны.
        'pilot': pilot,
        'pilot_roles': pilot_roles,
        'zones': [{
            'id': zone['id'], 'name': zone['name'], 'city': zone['city'],
            'lat': float(zone['lat']), 'lng': float(zone['lng']), 'radius_m': int(zone['radius_m']),
            'updated_at': _iso(zone['updated_at']), 'updated_by_name': zone['updated_by_name'],
            'people': counts.get(zone['id'], 0), 'members': members.get(zone['id'], []),
        } for zone in zones],
        'free': {'people': counts.get(None, 0), 'members': members.get(None, [])},
        'catalog': items,
        'limits': {'radius_min': geometry.RADIUS_MIN_M, 'radius_max': geometry.RADIUS_MAX_M,
                   'radius_default': geometry.RADIUS_DEFAULT_M,
                   'fresh_seconds': geometry.FRESH_SECONDS, 'leave_seconds': geometry.LEAVE_CONFIRM_SECONDS},
    }


def build_qr_geo_blueprint(*, db, require_api_key, build_cors_preflight_response, resolve_requester,
                           current_session_id, can_manage, qr_roles, client_ip,
                           resolve_map_link=None):
    """Собирает Blueprint.

    current_session_id() — сессия запроса (из access-токена); can_manage(role, user_id) — кто правит
    зоны (суперадмин); qr_roles — роли, которых держит замок QR (SENSITIVE_QR_GATED_ROLES);
    client_ip() — адрес для журнала сессии; resolve_map_link(url) — разворот ссылки 2ГИС.
    """
    bp = Blueprint('qr_geo', __name__, url_prefix='/api/qr-geo')
    roles = tuple(sorted(qr_roles))

    def route(rule, methods=('GET',), manage=True):
        """Каркас: preflight, авторизация, права. manage — только тот, кто правит зоны (суперадмин)."""
        all_methods = tuple(methods) + ('OPTIONS',)

        def decorator(handler):
            @bp.route(rule, methods=list(all_methods), endpoint=handler.__name__)
            @require_api_key
            @wraps(handler)
            def wrapper(*args, **kwargs):
                if request.method == 'OPTIONS':
                    return build_cors_preflight_response()
                try:
                    requester_id, requester, error = resolve_requester()
                    if error:
                        message, status = error
                        return jsonify({"error": message}), status
                    role = str(requester[3] or '').strip().lower()
                    if manage and not can_manage(role, requester_id):
                        return _bad('Зоны доступа настраивает суперадмин', 'QR_GEO_FORBIDDEN', 403)
                    actor = {'id': requester_id, 'name': requester[2], 'role': role}
                    return handler(*args, actor=actor, **kwargs)
                except Exception as exc:  # noqa: BLE001
                    logging.exception('qr_geo: ошибка в %s', rule)
                    return jsonify({"error": "Внутренняя ошибка зон доступа", "detail": str(exc)[:200]}), 500
            return wrapper
        return decorator

    def not_ready():
        return _bad('Зоны доступа ещё не развернулись на сервере — обновите страницу через минуту',
                    'QR_GEO_NOT_READY', 503)

    @route('/zones')
    def qr_geo_board(actor):
        with db._get_cursor() as cursor:
            if not schema.schema_is_ready(cursor):
                return not_ready()
            return jsonify(build_board(cursor, roles))

    def save_zone(actor, zone_id=None):
        body = request.get_json(silent=True) or {}
        fields, errors = parse_zone(body)
        subjects, members_error = parse_members(body.get('members'))
        if members_error:
            errors['members'] = members_error
        with db._get_cursor() as cursor:
            if not schema.schema_is_ready(cursor):
                return not_ready()
            queries.lock_rules(cursor)
            current = None
            if zone_id is not None:
                current = queries.get_zone(cursor, zone_id, lock=True)
                if current is None:
                    return _bad('Зону уже удалили', 'QR_GEO_ZONE_GONE', 404)
            if not errors:
                cursor.execute("""
                    SELECT 1 FROM qr_geo_zones
                     WHERE lower(city) = lower(%(city)s) AND lower(name) = lower(%(name)s)
                       AND id IS DISTINCT FROM %(id)s
                """, {'city': fields['city'], 'name': fields['name'], 'id': zone_id})
                if cursor.fetchone():
                    errors['name'] = 'В этом городе зона с таким названием уже есть'
            before = queries.rule_labels(cursor, zone_id) if zone_id is not None else {}
            if subjects and not errors:
                alive = queries.find_subjects(cursor, subjects)
                # Ушедшего адресата, который уже стоит в зоне, правка не выкидывает: его видно в
                # списке, снимают его отдельно. Нового — уволенного, архивного — не добавляем.
                gone = [key for key in subjects if key not in alive and key not in before]
                if gone:
                    errors['members'] = 'Кого-то из выбранных уже нет: уволен, группа в архиве или отдел закрыт'
            if errors:
                return _bad(next(iter(errors.values())), 'QR_GEO_INVALID', 400, fields=errors)

            if zone_id is None:
                zone_id = queries.insert_zone(cursor, fields, actor['id'])
            else:
                changed = any(current[key] != fields[key] for key in ('lat', 'lng', 'radius_m'))
                renamed = any(current[key] != fields[key] for key in ('name', 'city'))
                if changed or renamed:
                    queries.update_zone(cursor, zone_id, fields, actor['id'])
                else:
                    queries.touch_zone(cursor, zone_id, actor['id'])
            added, removed = queries.replace_rules(cursor, zone_id, subjects, actor['id'])
            from_free = queries.take_out_of_free(cursor, added)
            labels = queries.rule_labels(cursor, zone_id)

            details = {'city': fields['city'], 'radius_m': fields['radius_m'],
                       'added': [subject_label(kind, labels.get((kind, ident))) for kind, ident in sorted(added)],
                       'removed': [subject_label(kind, before.get((kind, ident))) for kind, ident in sorted(removed)],
                       'from_free': [subject_label(kind, labels.get((kind, ident))) for kind, ident in sorted(from_free)]}
            if current is None:
                kind = 'zone_created'
            else:
                kind = 'zone_updated'
                changes = []
                if current['name'] != fields['name']:
                    changes.append(f'название: «{current["name"]}» → «{fields["name"]}»')
                if current['city'] != fields['city']:
                    changes.append(f'город: {current["city"]} → {fields["city"]}')
                if (current['lat'], current['lng']) != (fields['lat'], fields['lng']):
                    moved = int(round(geometry.distance_m(current['lat'], current['lng'],
                                                          fields['lat'], fields['lng'])))
                    changes.append(f'центр сдвинут на {moved} м')
                if current['radius_m'] != fields['radius_m']:
                    changes.append(f'радиус: {current["radius_m"]} → {fields["radius_m"]} м')
                details['changes'] = changes
            if kind == 'zone_created' or details.get('changes') or added or removed:
                queries.log_event(cursor, kind, actor_id=actor['id'], actor_name=actor['name'],
                                  zone_id=zone_id, zone_name=fields['name'], details=details)
            board = build_board(cursor, roles)
        board['saved_id'] = zone_id
        board['moved_from_free'] = details['from_free']
        return jsonify(board)

    @route('/zones', methods=('POST',))
    def qr_geo_create_zone(actor):
        return save_zone(actor)

    @route('/zones/<int:zone_id>', methods=('PUT',))
    def qr_geo_update_zone(zone_id, actor):
        return save_zone(actor, zone_id)

    @route('/zones/<int:zone_id>', methods=('DELETE',))
    def qr_geo_delete_zone(zone_id, actor):
        with db._get_cursor() as cursor:
            if not schema.schema_is_ready(cursor):
                return not_ready()
            queries.lock_rules(cursor)
            current = queries.get_zone(cursor, zone_id, lock=True)
            if current is None:
                return _bad('Зону уже удалили', 'QR_GEO_ZONE_GONE', 404)
            members = queries.rule_labels(cursor, zone_id)
            queries.delete_zone(cursor, zone_id)
            queries.log_event(cursor, 'zone_deleted', actor_id=actor['id'], actor_name=actor['name'],
                              zone_id=zone_id, zone_name=current['name'],
                              details={'city': current['city'],
                                       'removed': [subject_label(kind, label) for (kind, _), label in sorted(members.items())]})
            return jsonify(build_board(cursor, roles))

    @route('/free', methods=('PUT',))
    def qr_geo_save_free(actor):
        body = request.get_json(silent=True) or {}
        subjects, members_error = parse_members(body.get('members'))
        if members_error:
            return _bad(members_error, 'QR_GEO_INVALID', 400, fields={'members': members_error})
        with db._get_cursor() as cursor:
            if not schema.schema_is_ready(cursor):
                return not_ready()
            queries.lock_rules(cursor)
            before = queries.rule_labels(cursor, None)
            if subjects:
                alive = queries.find_subjects(cursor, subjects)
                if [key for key in subjects if key not in alive and key not in before]:
                    message = 'Кого-то из выбранных уже нет: уволен, группа в архиве или отдел закрыт'
                    return _bad(message, 'QR_GEO_INVALID', 400, fields={'members': message})
            added, removed = queries.replace_rules(cursor, None, subjects, actor['id'])
            from_zones = queries.take_out_of_zones(cursor, added)
            labels = queries.rule_labels(cursor, None)
            details = {
                'added': [subject_label(kind, labels.get((kind, ident))) for kind, ident in sorted(added)],
                'removed': [subject_label(kind, before.get((kind, ident))) for kind, ident in sorted(removed)],
                'from_zones': [f'{subject_label(kind, labels.get((kind, ident)))} — из «{zone}»'
                               for kind, ident, zone in from_zones],
            }
            if added or removed:
                queries.log_event(cursor, 'free_updated', actor_id=actor['id'], actor_name=actor['name'],
                                  details=details)
            board = build_board(cursor, roles)
        board['moved_from_zones'] = details['from_zones']
        return jsonify(board)

    @route('/resolve-map', methods=('POST',))
    def qr_geo_resolve_map(actor):
        if resolve_map_link is None:
            return _bad('Разбор ссылок 2ГИС недоступен', 'QR_GEO_NO_RESOLVER', 503)
        body = request.get_json(silent=True) or {}
        url = str(body.get('url') or '').strip()[:1000]
        result = resolve_map_link(url)
        if 'error' in result:
            # Сбой на стороне 2ГИС — не 400: ссылка может быть верной.
            return jsonify(result), 502 if result.pop('upstream', False) else 400
        return jsonify({'lat': result['lat'], 'lng': result['lon']})

    @route('/journal')
    def qr_geo_journal(actor):
        with db._get_cursor() as cursor:
            if not schema.schema_is_ready(cursor):
                return not_ready()
            events = queries.list_events(cursor)
        return jsonify({'events': [{**event, 'created_at': _iso(event['created_at']),
                                    'details': event['details'] or {}} for event in events]})

    @route('/fix', methods=('POST',), manage=False)
    def qr_geo_fix(actor):
        if actor['role'] not in roles:
            return jsonify({'status': 'success', 'qr_granted': None, 'geo': {'required': False}})
        payload, status = gate.process_fix(
            db, user_id=actor['id'], user_name=actor['name'], session_id=current_session_id(),
            payload=request.get_json(silent=True) or {}, client_ip=client_ip(),
            user_agent=request.headers.get('User-Agent'))
        return jsonify(payload), status

    return bp
