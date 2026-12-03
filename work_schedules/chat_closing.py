"""«Закрытие чатов» дольше 10 минут — на подтверждение супервайзеру (решение владельца 30.11.2026).

Чатник ставит «Занят» Syntony (у нас — «Закрытие чатов», у Chat2Desk — holiday), чтобы закрыть
чаты. С 27.11.2026 это время шло в часы целиком (внутри смены). С 01.12.2026 правило другое:

* интервал до 10 минут включительно — в часы сразу;
* интервал дольше 10 минут — ВЕСЬ уходит супервайзеру на подтверждение, как интервал
  «Тренинга» в «Графиках работы»: в часы он идёт только после «Подтвердить», а пока ждёт
  решения или отклонён — не идёт.

Правило — только для часов сотрудника («Учёт часов», daily_hours.work_time). Биллинг чата
считает загрузку по статусам как есть и его не знает (решение владельца 30.11.2026). Опоздание
и ранний уход тоже не меняются: «Закрытие чатов» — присутствие на работе, вопрос только в том,
оплачивать ли долгое. Дни раньше 01.12.2026 при пересчёте считаются по-старому.

Интервал — непрерывное «Закрытие чатов» целиком, а не кусок суток: статус через полночь
записан двумя отрезками (по суткам), и 23:55–00:08 — это 13 минут, а не 5 и 8.

Решение СВ хранится с границами интервала (таблица chat_closing_reviews) и действует, пока
накрывает интервал целиком — с допуском на пересинк статусов. Если интервал после решения
вырос (статус ещё шёл, когда СВ нажал), он снова ждёт решения: подтверждали меньшее.
"""

from datetime import date, datetime, time, timedelta

CLOSING_STATUS_KEYS = frozenset({'holiday', 'закрытие чатов'})
# «Более 10 минут»: ровно 10:00 — ещё сразу в часы.
THRESHOLD_SECONDS = 600
REVIEW_START_DATE = date(2026, 12, 1)
# Отрезки встык: Syntony пишет статус по суткам и роняет куски короче секунды, так что между
# двумя кусками одного «Занят» бывает доля секунды. Больше — это уже другой статус между ними.
JOIN_GAP_SECONDS = 2
# Решение накрывает интервал, если его границы не дальше минуты от границ интервала: столько
# дают пересинк и округления; интервал, выросший сильнее, снова ждёт решения.
COVER_TOLERANCE_SECONDS = 60
# Сколько суток назад от считаемых читать отрезки «Закрытия чатов»: забытый на ночь (и на
# сутки) статус должен сложиться в один интервал с настоящим началом, а не с полуночью окна.
LOOKBACK_DAYS = 7

PENDING = 'pending'
CONFIRMED = 'confirmed'
REJECTED = 'rejected'
DECISIONS = (CONFIRMED, REJECTED)

ACTION_DECISIONS = {
    'confirm': CONFIRMED,
    'confirmed': CONFIRMED,
    'reject': REJECTED,
    'rejected': REJECTED,
    'reset': None,
    'pending': None,
}


def normalize_key(status_key):
    return ' '.join(str(status_key or '').strip().lower().split())


def is_closing_key(status_key):
    return normalize_key(status_key) in CLOSING_STATUS_KEYS


def applies_on(day):
    """Правило действует для суток day (date)."""
    return isinstance(day, date) and day >= REVIEW_START_DATE


def merge_closing(segments, *, join_gap=JOIN_GAP_SECONDS):
    """[(начало, конец)] отрезков «Закрытия чатов» → непрерывные интервалы [(начало, конец)]."""
    items = sorted((start, end) for start, end in (segments or []) if start is not None
                   and end is not None and end > start)
    merged = []
    gap = timedelta(seconds=join_gap)
    for start, end in items:
        if merged and start <= merged[-1][1] + gap:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def duration_seconds(start, end):
    return max(0.0, (end - start).total_seconds())


def is_long(start, end, *, threshold=THRESHOLD_SECONDS):
    return duration_seconds(start, end) > threshold


def long_intervals(segments, *, threshold=THRESHOLD_SECONDS, join_gap=JOIN_GAP_SECONDS):
    return [(start, end) for start, end in merge_closing(segments, join_gap=join_gap)
            if is_long(start, end, threshold=threshold)]


def covers(review, start, end, *, tolerance=COVER_TOLERANCE_SECONDS):
    slack = timedelta(seconds=tolerance)
    review_start = review.get('start_at')
    review_end = review.get('end_at')
    if review_start is None or review_end is None:
        return False
    return review_start <= start + slack and review_end >= end - slack


def _review_order(review):
    return (review.get('decided_at') or datetime.min, int(review.get('id') or 0))


def decision_for(start, end, reviews, *, tolerance=COVER_TOLERANCE_SECONDS):
    """(статус, решение или None) интервала: последнее решение, накрывающее его целиком."""
    best = None
    for review in reviews or ():
        if review.get('decision') not in DECISIONS:
            continue
        if not covers(review, start, end, tolerance=tolerance):
            continue
        if best is None or _review_order(review) > _review_order(best):
            best = review
    if best is None:
        return PENDING, None
    return best['decision'], best


def pick_run(items, start, end):
    """Нынешний интервал, в котором лежит присланный экраном [start, end): с наибольшим
    пересечением (интервалы одного человека друг на друга не ложатся), или None."""
    best, best_overlap = None, 0.0
    for item in items or ():
        overlap = (min(item['end'], end) - max(item['start'], start)).total_seconds()
        if overlap > best_overlap:
            best, best_overlap = item, overlap
    return best


def review_bounds(item, start, end):
    """Границы, с которыми пишется решение по интервалу item, показанному экраном как [start, end).

    Начало — самое раннее из известных: экран мог показать интервал, обрезанный окном пересчёта
    (забытый на сутки статус), а решение должно накрыть и полный. Конец — не дальше показанного:
    если статус после показа вырос (ещё шёл, когда СВ нажал), выросший интервал решением не
    накрыт и снова ждёт решения — подтверждали меньшее."""
    return min(item['start'], start), min(item['end'], end)


def day_status(statuses):
    """Флаг дня по интервалам, задевшим смену: хоть один ждёт → pending; иначе есть
    подтверждённый → confirmed; иначе все отклонены → rejected; интервалов нет → None."""
    values = [value for value in (statuses or ()) if value]
    if not values:
        return None
    if PENDING in values:
        return PENDING
    if CONFIRMED in values:
        return CONFIRMED
    return REJECTED


def day_chunk(start, end, day):
    """Часть интервала в сутках day — секунды от полуночи (начало, конец) или None.

    Округление как у отрезков статусов дня (_schedule_auto_split_status_segment_by_day):
    начало вниз, конец вверх — иначе вычитание оставило бы от интервала секундные хвосты."""
    day_start = datetime.combine(day, time.min)
    day_end = day_start + timedelta(days=1)
    left = max(start, day_start)
    right = min(end, day_end)
    if right <= left:
        return None
    start_delta = (left - day_start).total_seconds()
    end_delta = (right - day_start).total_seconds()
    start_sec = int(start_delta)
    end_sec = int(end_delta)
    if end_delta > float(end_sec):
        end_sec += 1
    start_sec = max(0, min(86399, start_sec))
    end_sec = max(1, min(86400, end_sec))
    if end_sec <= start_sec:
        return None
    return start_sec, end_sec


def _iso(value):
    if value is None:
        return None
    return value.replace(microsecond=0).isoformat()


def interval_payload(item, shift_seconds):
    """Интервал для экрана и для daily_hours.chat_closing_intervals."""
    review = item.get('review') or {}
    return {
        'start': _iso(item['start']),
        'end': _iso(item['end']),
        'seconds': round(duration_seconds(item['start'], item['end'])),
        'shift_seconds': round(shift_seconds),
        'status': item['status'],
        'decided_by': review.get('decided_by'),
        'decided_by_name': review.get('decided_by_name'),
        'decided_at': _iso(review.get('decided_at')),
    }


def parse_moment(value):
    """ISO-время от экрана (без пояса, стенное время Алматы, как отрезки статусов)."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value or '').strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment.replace(tzinfo=None)


# ── База ──────────────────────────────────────────────────────────────────────────────────

def load_segments(cursor, operator_ids, first_day, last_day):
    """{id: [(начало, конец)]} отрезков «Закрытия чатов» с датой статуса first_day..last_day —
    тем же окном дат, каким пересчёт часов читает статусы (индекс по operator_id, status_date)."""
    ids = sorted({int(value) for value in (operator_ids or ()) if value is not None})
    if not ids:
        return {}
    cursor.execute("""
        SELECT operator_id, start_at, end_at
          FROM operator_status_segments
         WHERE operator_id = ANY(%s)
           AND status_date >= %s
           AND status_date <= %s
           AND lower(btrim(status_key)) = ANY(%s)
         ORDER BY operator_id, start_at
    """, (ids, first_day, last_day, sorted(CLOSING_STATUS_KEYS)))
    out = {}
    for operator_id, start_at, end_at in cursor.fetchall() or []:
        if not isinstance(start_at, datetime) or not isinstance(end_at, datetime):
            continue
        out.setdefault(int(operator_id), []).append((start_at, end_at))
    return out


def load_reviews(cursor, operator_ids, window_start, window_end):
    """{id: [решение]} решений СВ, задевших окно."""
    ids = sorted({int(value) for value in (operator_ids or ()) if value is not None})
    if not ids:
        return {}
    cursor.execute("""
        SELECT r.id, r.operator_id, r.start_at, r.end_at, r.decision, r.decided_by,
               u.name, r.decided_at
          FROM chat_closing_reviews r
          LEFT JOIN users u ON u.id = r.decided_by
         WHERE r.operator_id = ANY(%s)
           AND r.start_at < %s
           AND r.end_at > %s
    """, (ids, window_end, window_start))
    out = {}
    for row in cursor.fetchall() or []:
        out.setdefault(int(row[1]), []).append({
            'id': int(row[0]),
            'start_at': row[2],
            'end_at': row[3],
            'decision': row[4],
            'decided_by': int(row[5]) if row[5] is not None else None,
            'decided_by_name': row[6],
            'decided_at': row[7],
        })
    return out


def long_intervals_with_decisions(cursor, operator_ids, first_day, last_day):
    """{id: [{'start', 'end', 'status', 'review'}]} — долгие интервалы с решениями СВ по
    отрезкам с датой статуса first_day..last_day.

    Окно дат — с запасом в сутки по краям от считаемых суток (как у пересчёта часов): интервал,
    задевший считаемые сутки и вышедший за окно, закрывает целые соседние сутки, а значит,
    долгий и по своей части внутри окна."""
    segments = load_segments(cursor, operator_ids, first_day, last_day)
    if not segments:
        return {}
    window_start = datetime.combine(first_day, time.min)
    window_end = datetime.combine(last_day + timedelta(days=1), time.min)
    reviews = load_reviews(cursor, list(segments), window_start, window_end)
    out = {}
    for operator_id, items in segments.items():
        person_reviews = reviews.get(operator_id) or []
        for start, end in long_intervals(items):
            status, review = decision_for(start, end, person_reviews)
            out.setdefault(operator_id, []).append({
                'start': start, 'end': end, 'status': status, 'review': review,
            })
    return out


def save_decision(cursor, *, operator_id, start, end, decision, decided_by):
    """Записать решение СВ по интервалу (decision=None — вернуть интервал на решение: снять все
    решения, задевшие его, — после этого он снова ждёт)."""
    if decision is None:
        cursor.execute("""
            DELETE FROM chat_closing_reviews
             WHERE operator_id = %s
               AND start_at < %s AND end_at > %s
        """, (int(operator_id), end, start))
        return
    # Одно решение на интервал: прежние, задевшие его (до роста статуса, с другим началом),
    # заменяются новым, а не копятся рядом.
    cursor.execute("""
        DELETE FROM chat_closing_reviews
         WHERE operator_id = %s
           AND start_at < %s AND end_at > %s
    """, (int(operator_id), end, start))
    # Время решения — стенное время Алматы, как границы интервала: экран показывает его как есть.
    cursor.execute("""
        INSERT INTO chat_closing_reviews (operator_id, start_at, end_at, decision, decided_by,
                                          decided_at)
        VALUES (%s, %s, %s, %s, %s, (now() AT TIME ZONE 'Asia/Almaty'))
        ON CONFLICT (operator_id, start_at) DO UPDATE SET
            end_at = EXCLUDED.end_at,
            decision = EXCLUDED.decision,
            decided_by = EXCLUDED.decided_by,
            decided_at = EXCLUDED.decided_at
    """, (int(operator_id), start, end, decision, decided_by))
