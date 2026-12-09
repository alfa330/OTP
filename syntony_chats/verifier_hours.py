"""Часы верификаторов ОП по статусам Syntony: «Учёт часов» и «Графики работы» (с 08.12.2026).

Владелец 09.12.2026: «сделать чтобы у верификаторов подтягивались часы из синтони по их статусам в
учете часов и графике работы». Решения того же дня: с 08.12 («давай с вчерашнего дня») — сутки
раньше не трогаются; в часы работы идёт только «Онлайн».

Раньше отрезки статусов дня верификаторам давала только кнопка смены раздела «Чаты ОП» (с 04.12 —
«Архивные чаты», wazzup/shift.py). Переписка у них в Syntony с 17.11, статусы Syntony — со 02.12, с
04.12 — у каждого, кто работал; табло ОП «Чат» стоит на них с 07.12 (verifiers.py).

Путь тот же, что у чатников СЗоВ (employees.py): интервалы /operator-statuses — их кладёт в базу
сторож (statuses.pull) — переносятся готовыми отрезками (segments_authoritative) в
operator_status_segments закрытых суток, которые статусы покрывают целиком, а часы, перерывы,
тренинг, опоздание и ранний уход считает общий пересчёт по профилю модели — у верификатора
операторскому (db/salary.py). Отрезки суток и есть лента статусов человека в «Графиках работы».

Ключи отрезков (KEY_MAP):
* «Онлайн» → «онлайн» — работа (ключ в общем наборе SCHEDULE_AUTO_WORK_STATUS_KEYS, db/core.py);
* «Перерыв» → «перерыв», «Тренинг» → «тренинг», «Техническая причина» → «тех причина» — те же
  слова, что у кнопки смены: тренинг и тех. причина оправдывают опоздание, в часы работы не идут;
* «Занят» → «занят в syntony», «Офлайн работа» → «офлайн работа» — видны в ленте, в часы не идут
  (решение владельца). «Занят» операторского профиля — разговор по телефону, то есть работа, поэтому
  у Syntony свой ключ (подпись в ленте — «Занят»);
* промежуток без статуса — «не в сети», как его называет Syntony: «на смене» по часам он не
  считается (_HOURLY_NOT_ON_SHIFT_STATUS_KEYS, PLANNER_IMPORTED_NOT_ON_SHIFT_STATUS_KEYS).

Кто и какие сутки:
* верификатор на дату — участник группы модели op_verificator (состав табло ОП «Чат»); человек в
  интервале — наш id в partnerUserIds, без него — ФИО среди верификаторов (verifiers.status_matcher);
* у кого за сутки есть хоть один статус Syntony, сутки целиком по Syntony — даже если он жал кнопку
  смены или работал в телефоне. События кнопки и телефона остаются (кнопку читает «Отчёт по сменам ·
  Чат»), но в часы не идут: сутки размечены готовыми отрезками до полуночи, а пересборка отрезков
  по событиям (нажатие кнопки, телефон, выгрузка соседних суток) день под готовыми отрезками не
  дорисовывает (db/resource_fte._clip_part_after_authoritative защищает сутки до их конца). Ночная
  выгрузка Oktell этих людей в эти сутки не пишет (owned_days) — иначе заменяла бы их своими
  событиями;
* у кого за сутки статусов нет (не выходил в Syntony), сутки остаются как были — по кнопке смены;
* сутки раньше дня перехода (OP_VERIFIER_HOURS_SYNTONY_FROM, по умолчанию 08.12.2026) не трогаются.

Сутки сверяются с базой каждым прогоном и переписываются только при расхождении. Сегодняшние часы
появляются после закрытия суток, как у чатников: в незакрытом дне пересчёт счёл бы ранним уходом всё
время до конца смены.
"""

import logging
import os
from datetime import date, timedelta

from . import employees, statuses, szov, verifiers

logger = logging.getLogger(__name__)

SOURCE = 'syntony_verifiers'
ENV_FROM = 'OP_VERIFIER_HOURS_SYNTONY_FROM'
FROM_DEFAULT = date(2026, 12, 8)

# Ключ Syntony → ключ отрезка iCORE (см. начало модуля). Незнакомый ключ — подписью Syntony
# строчными буквами (employees.status_key): виден в ленте, в часы не идёт.
KEY_MAP = {
    'available': 'онлайн',
    'break': 'перерыв',
    'training': 'тренинг',
    'technical': 'тех причина',
    'busy': 'занят в syntony',
    'offline_work': 'офлайн работа',
}
# Промежуток суток без статуса Syntony. Тот же ключ, что у опоры чатников (employees.OFFLINE_KEY).
GAP_KEY = employees.OFFLINE_KEY

# Сколько суток назад сверять — как у чатников: интервалы Syntony хранятся 30 дней.
LOOKBACK_DAYS = employees.STATUSES_LOOKBACK_DAYS
CLOSED_GRACE = employees.CLOSED_GRACE
MIN_PIECE = employees.MIN_PIECE


def first_day(environ=None):
    """С каких суток часы верификаторов — по Syntony (решение владельца 09.12.2026: с 08.12)."""
    environ = os.environ if environ is None else environ
    raw = str(environ.get(ENV_FROM) or '').strip()
    if not raw:
        return FROM_DEFAULT
    try:
        return date.fromisoformat(raw)
    except ValueError:
        logger.warning('%s=%r не дата ГГГГ-ММ-ДД — беру %s', ENV_FROM, raw, FROM_DEFAULT.isoformat())
        return FROM_DEFAULT


def status_key(interval):
    """Ключ отрезка iCORE для интервала Syntony у верификатора."""
    key = str(interval.key or '').strip().lower()
    if key in KEY_MAP:
        return KEY_MAP[key]
    return employees.status_key(interval)


def day_pieces(intervals, day):
    """Интервалы одного человека → отрезки суток day стенным временем Алматы: его статусы Syntony
    (employees.flatten с ключами верификатора) и «не в сети» на промежутках — от полуночи до
    полуночи. Нет ни одного статуса за сутки — [] (сутки не по Syntony)."""
    start, end = szov.local_day_bounds(day)
    pieces = employees.flatten(intervals, start, end, key_of=status_key)
    if not pieces:
        return []
    out = []
    moment = start
    for left, right, key in pieces + [(end, end, None)]:
        if left - moment >= MIN_PIECE:
            out.append((moment, left, GAP_KEY))
        if key is not None:
            if out and out[-1][2] == key and out[-1][1] == left:
                out[-1] = (out[-1][0], right, key)
            else:
                out.append((left, right, key))
        moment = max(moment, right)
    return [(employees._wall(left), employees._wall(right), key) for left, right, key in out]


def import_rows(day, segments_by_person):
    """(события, отрезки) для save_operator_status_import. Отрезки — все куски суток; события —
    начала статусов (без «не в сети» промежутков) и опора «не в сети» (обычное, не готовое событие)
    в конце последнего статуса, если он кончился до полуночи: пересборка следующих суток по
    событиям берёт её последним событием дня, а не давний статус другого источника
    (employees.import_rows)."""
    day_end = employees._wall(szov.local_day_bounds(day)[1])
    events, segments = [], []
    for operator_id in sorted(segments_by_person):
        pieces = segments_by_person[operator_id]
        last_end = None
        for left, right, key in pieces:
            segments.append({'operator_id': operator_id, 'status_date': day.isoformat(),
                             'start_at': left, 'end_at': right,
                             'duration_sec': int((right - left).total_seconds()),
                             'status_key': key, 'state_note': ''})
            if key == GAP_KEY:
                continue
            events.append({'operator_id': operator_id, 'event_at': left, 'status_key': key,
                           'state_note': '', 'event_kind': 'status'})
            last_end = right if last_end is None else max(last_end, right)
        if last_end is not None and last_end < day_end:
            events.append(employees._anchor(operator_id, last_end))
    return events, segments


def day_changes(target, actual, written):
    """Кого переписать за сутки → (заменить отрезками Syntony, вернуть к событиям).

    target — отрезки Syntony; actual — отрезки в базе; written — у кого в базе готовые отрезки.
    Заменяются все, у кого отрезки в базе не те, — и при кнопке смены или телефоне (в отличие от
    чатников, employees.status_day_changes): сутки верификатора со статусами Syntony — по Syntony.
    Возвращаются к событиям те, кому раньше писали Syntony, а теперь она за сутки ничего не отдаёт.
    """
    replace = sorted(operator_id for operator_id, pieces in target.items()
                     if actual.get(operator_id) != pieces)
    restore = sorted(set(written) - set(target))
    return replace, restore


def _matcher(names, name_matcher):
    return verifiers.status_matcher(names, name_matcher(names))


def day_targets(intervals, names, name_matcher, day):
    """{id верификатора: отрезки суток} — у кого за сутки есть хоть один статус Syntony."""
    roster = {int(operator_id) for operator_id in names}
    if not roster:
        return {}
    return employees.day_segments(intervals, _matcher(names, name_matcher), day, roster,
                                  pieces_of=day_pieces)


def _status_day(db, day, names, name_matcher):
    start, end = szov.local_day_bounds(day)
    roster = {int(operator_id) for operator_id in names}
    with db._get_cursor() as cursor:
        intervals = statuses.load_window(cursor, start, end)
        actual, written = employees._day_actual(cursor, day, roster)
    target = day_targets(intervals, names, name_matcher, day)
    replace, restore = day_changes(target, actual, written)
    if not replace and not restore:
        return None
    meta = {'api': 'syntony_statuses', 'source': SOURCE, 'day': day.isoformat()}
    if replace:
        events, segments = import_rows(day, {operator_id: target[operator_id] for operator_id in replace})
        db.save_operator_status_import(
            events=events,
            segments=segments,
            imported_by=None,
            summary={'source_rows': len(intervals), 'valid_events': len(events),
                     # Готовые начало и конец, как у Binotel и у чатников: пересборка по точкам
                     # переключения растянула бы разрывы между интервалами.
                     'meta': dict(meta, segments_authoritative=True)},
            # События кнопки смены и телефона остаются: кнопку читает «Отчёт по сменам · Чат».
            keep_live_events=True,
        )
    if restore:
        # Сутки возвращаются к событиям (кнопка смены, телефон): отрезки Syntony и её события
        # снимаются, отрезки пересобираются из оставшихся событий — без готовых отрезков.
        day_start = employees._wall(start)
        db.save_operator_status_import(
            events=[employees._anchor(operator_id, day_start) for operator_id in restore],
            segments=[],
            imported_by=None,
            summary={'source_rows': len(intervals), 'valid_events': len(restore),
                     'meta': dict(meta, restored=True)},
            keep_live_events=True,
            clear_operator_days=[(operator_id, day) for operator_id in restore],
        )
    return {'day': day.isoformat(), 'replaced': len(replace), 'restored': len(restore)}


def closed_days(state, *, first_day, now):
    """Закрытые сутки с first_day (не старше LOOKBACK_DAYS), которые статусы покрывают целиком."""
    today = now.astimezone(szov.LOCAL_TZ).date()
    floor = max(first_day, today - timedelta(days=LOOKBACK_DAYS))
    days = []
    day = floor
    while day < today:
        if now >= szov.local_day_bounds(day)[1] + CLOSED_GRACE:
            days.append(day)
        day += timedelta(days=1)
    return sorted(employees.covered_days(state, days, first_day=first_day))


def _names_by_day(roster_by_day, cursor, days):
    """{сутки: {id: ФИО}} — верификаторы на каждые сутки (roster_by_day — состав табло ОП «Чат»)."""
    names, by_day = roster_by_day(cursor, days[0], days[-1])
    return {day: {int(operator_id): names.get(int(operator_id)) or ''
                  for operator_id in (by_day.get(day) or ())}
            for day in days}


def refresh(db, *, roster_by_day, name_matcher, first_day, now):
    """Статусы Syntony → отрезки закрытых покрытых суток верификаторов → [итог по суткам с записью].

    roster_by_day(cursor, с, по) → ({id: ФИО}, {дата: id верификаторов}); name_matcher({id: ФИО})
    → resolve(ФИО Syntony) → id или None; now — момент с поясом."""
    with db._get_cursor() as cursor:
        state = statuses.state(cursor)
    if state.get('since') is None or state.get('from') is None:
        return []
    days = closed_days(state, first_day=first_day, now=now)
    if not days:
        return []
    with db._get_cursor() as cursor:
        names_by_day = _names_by_day(roster_by_day, cursor, days)
    results = []
    for day in days:
        names = names_by_day.get(day) or {}
        if not names:
            continue
        try:
            result = _status_day(db, day, names, name_matcher)
        except Exception:  # noqa: BLE001 — одни сутки не держат остальные
            logger.exception('Часы верификаторов по Syntony: сутки %s не перенеслись', day)
            result = {'day': day.isoformat(), 'error': True}
        if result:
            results.append(result)
    return results


def owned_days(db, days, *, roster_by_day, name_matcher, first_day):
    """{сутки: id верификаторов, чьи сутки пишет Syntony} из days — для ночной выгрузки Oktell: этих
    людей в эти сутки она не пишет. Правила те же, что у переноса: сутки не раньше first_day,
    статусы покрывают их целиком, у человека за сутки есть хоть один статус Syntony."""
    days = sorted({day for day in days or () if day >= first_day})
    if not days:
        return {}
    with db._get_cursor() as cursor:
        state = statuses.state(cursor)
        covered = sorted(employees.covered_days(state, days, first_day=first_day))
        if not covered:
            return {}
        names_by_day = _names_by_day(roster_by_day, cursor, covered)
        windows = {day: statuses.load_window(cursor, *szov.local_day_bounds(day))
                   for day in covered if names_by_day.get(day)}
    out = {}
    for day, intervals in windows.items():
        people = set(day_targets(intervals, names_by_day[day], name_matcher, day))
        if people:
            out[day] = people
    return out
