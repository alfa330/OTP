"""Где человек относительно зон: расстояние и вердикт с учётом точности точки.

Зона — круг: центр и радиус. Так задают места в iPhone (напоминания по месту, «Локатор»), и так же
круг ведёт себя с погрешностью GPS: у точки есть свой круг точности, и вердикт честно учитывает оба.

Три вердикта, а не два. Телефон в помещении ошибается на десятки метров, компьютер без Wi-Fi — на
километры (место по IP). Поэтому:
    inside    — центр точки в зоне, и точность не хуже радиуса зоны (но не строже 100 м);
    outside   — даже ближайшая к зоне точка круга точности лежит вне зоны, и сама точность в пределах
                километра (место по IP за «вне зоны» не принимаем: оно бывает в другом городе);
    uncertain — всё остальное: у границы или слишком неточно. Данные при этом закрыты, но QR не
                сбрасывается — человек, скорее всего, на месте, просто телефон плохо его видит.
"""
import math

EARTH_RADIUS_M = 6371008.8

# Радиус зоны. Меньше 50 м — граница уже внутри погрешности телефона в здании; больше 3 км — это уже
# не офис, а полгорода.
RADIUS_MIN_M = 50
RADIUS_MAX_M = 3000
RADIUS_DEFAULT_M = 150

# Точность, с которой точка подтверждает «в зоне»: не хуже радиуса зоны, но допускаем до 100 м и у
# маленькой зоны — иначе зону в 50 м не открыл бы ни один телефон в здании.
INSIDE_ACCURACY_FLOOR_M = 100
# Хуже этого точка не подтверждает и «вне зоны»: так определяется место по IP.
OUTSIDE_ACCURACY_MAX_M = 1000

# Сколько живёт подтверждённое «в зоне»: телефон присылает точку раз в минуту, три минуты — запас на
# пропущенную. Свернул приложение дольше — данные закрыты, пока не придёт новая точка.
FRESH_SECONDS = 180
# Сколько человек должен пробыть вне зоны, чтобы QR сбросился: одна точка «вне зоны» — это ещё и
# скачок GPS у окна. Данные закрываются сразу, сам доступ — после подтверждения.
LEAVE_CONFIRM_SECONDS = 30

VERDICTS = ('inside', 'outside', 'uncertain')


def distance_m(lat1, lng1, lat2, lng2):
    """Расстояние по поверхности Земли в метрах (гаверсинус: на масштабе города ошибка — сантиметры)."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = math.radians(lng2 - lng1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def inside_accuracy_limit(radius_m):
    return max(float(radius_m), float(INSIDE_ACCURACY_FLOOR_M))


def zone_verdict(zone, lat, lng, accuracy_m):
    """(вердикт, расстояние от центра) для одной зоны."""
    distance = distance_m(zone['lat'], zone['lng'], lat, lng)
    radius = float(zone['radius_m'])
    if distance <= radius and accuracy_m <= inside_accuracy_limit(radius):
        return 'inside', distance
    if accuracy_m <= OUTSIDE_ACCURACY_MAX_M and distance - accuracy_m > radius:
        return 'outside', distance
    return 'uncertain', distance


def verdict_for(zones, lat, lng, accuracy_m):
    """Вердикт по всем зонам человека: подходит любая.

    В зоне — если хоть одна говорит «в зоне» (берём ту, к центру которой ближе всего в долях радиуса);
    вне зоны — только если ВСЕ говорят «вне зоны»; иначе не ясно. zone — зона, о которой речь в
    ответе: в которой он есть, а если нет ни одной — ближайшая по границе. edge_m — сколько метров до
    границы этой зоны (0 — внутри).
    """
    if not zones:
        return {'verdict': 'uncertain', 'zone': None, 'edge_m': None, 'distance_m': None}
    rows = []
    for zone in zones:
        verdict, distance = zone_verdict(zone, lat, lng, accuracy_m)
        rows.append((verdict, distance, zone))
    inside = [row for row in rows if row[0] == 'inside']
    if inside:
        verdict, distance, zone = min(inside, key=lambda row: row[1] / max(float(row[2]['radius_m']), 1.0))
        return {'verdict': 'inside', 'zone': zone, 'edge_m': 0, 'distance_m': int(round(distance))}
    nearest = min(rows, key=lambda row: row[1] - float(row[2]['radius_m']))
    edge = max(0, int(round(nearest[1] - float(nearest[2]['radius_m']))))
    overall = 'outside' if all(row[0] == 'outside' for row in rows) else 'uncertain'
    return {'verdict': overall, 'zone': nearest[2], 'edge_m': edge, 'distance_m': int(round(nearest[1]))}


def _finite(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def parse_point(lat, lng):
    """(lat, lng) или None: координаты в допустимых пределах."""
    lat, lng = _finite(lat), _finite(lng)
    if lat is None or lng is None or not -90 <= lat <= 90 or not -180 <= lng <= 180:
        return None
    # (0, 0) — не место, а несработавший датчик или пустая форма.
    if abs(lat) < 1e-9 and abs(lng) < 1e-9:
        return None
    return lat, lng


def parse_fix(payload):
    """Точка от телефона: (lat, lng, accuracy) или (None, текст ошибки)."""
    payload = payload if isinstance(payload, dict) else {}
    point = parse_point(payload.get('lat'), payload.get('lng'))
    if point is None:
        return None, 'Нет координат'
    accuracy = _finite(payload.get('accuracy'))
    if accuracy is None or accuracy <= 0:
        return None, 'Нет точности координат'
    # Больше 100 км — это не координаты, а «где-то в стране»; такая точка ничего не говорит.
    accuracy = min(accuracy, 100000.0)
    return (point[0], point[1], accuracy), None


def parse_radius(value):
    number = _finite(value)
    if number is None:
        return None
    radius = int(round(number))
    return radius if RADIUS_MIN_M <= radius <= RADIUS_MAX_M else None
