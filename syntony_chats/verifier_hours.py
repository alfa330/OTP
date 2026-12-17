"""Часы верификаторов ОП — только по статусам Syntony: «Учёт часов» и «Графики работы» (с 08.12.2026).

Владелец 09.12.2026: «сделать чтобы у верификаторов подтягивались часы из синтони по их статусам в
учете часов и графике работы». Решения того же дня: с 08.12 («давай с вчерашнего дня») — сутки
раньше не трогаются; в часы работы идёт только «Онлайн».

Владелец 17.12.2026: «сделай так, чтобы часы считались только по смене статуса в синтони, архивные
чаты не нужны». Решения того же дня: кнопка «Начать смену» в «Архивных чатах» остаётся для входа в
раздел, но в часы не идёт ни в какой день; с 08.12, прошлые сутки пересчитать. До этого у кого за
сутки статусов Syntony не было, сутки оставались по кнопке смены — теперь такие сутки пустые (0 ч).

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
* у кого за сутки есть хоть один статус Syntony, сутки целиком по Syntony;
* у кого статусов нет, а в сутках лежат отрезки другого источника (кнопка смены до 17.12, телефон,
  выгрузка Oktell, Syntony отозвала статусы) — сутки целиком «не в сети» готовым отрезком (gap_pieces):
  часов нет. У кого в сутках ничего нет, сутки не трогаются;
* события кнопки и телефона остаются (кнопку читает «Отчёт по сменам · Чат»), но отрезков не дают:
  пересборка по событиям не берёт живые события верификатора с дня перехода (syntony_only_from,
  db/operator_status._syntony_only_live_ranges_tx), а закрытые сутки защищены готовыми отрезками до
  полуночи (db/resource_fte._clip_part_after_authoritative). Ночная выгрузка Oktell верификаторов с
  дня перехода не пишет вовсе (owned_days);
* сутки раньше дня перехода (OP_VERIFIER_HOURS_SYNTONY_FROM, по умолчанию 08.12.2026) не трогаются.

Сутки сверяются с базой каждым прогоном и переписываются только при расхождении.

Незакрытые сутки (сегодня, а до конца отсрочки после полуночи — и вчера) переносятся тем же путём до
отметки сторожа (live_days): часы растут по ходу смены, как раньше по нажатиям кнопки — владелец
17.12.2026: «чтобы прогресс подтягивался не в конце смены, а как было до этого». Открытый статус
опоры «не в сети» не получает: пересборка тянет его до своего момента, как тянула нажатие кнопки.
Ранний уход в идущей смене пересчёт считает до последнего отрезка и снимает к её концу — так же было
с кнопкой. Обнуляются только закрытые сутки; закрытие переписывает сутки целиком до полуночи.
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


def syntony_only_from(environ=None):
    """С каких суток живые события верификатора (кнопка смены «Архивных чатов», телефон) не дают ему
    отрезков статусов — их не берёт пересборка (db/operator_status._syntony_only_live_ranges_tx).

    None — статусы Syntony в базу не идут (szov.data_enabled: ни сторожа, ни вебхука), и прогон
    переноса не работает (bot_schedule2 его не запускает): тогда часы верификаторов по-прежнему из
    событий, иначе у них не осталось бы никаких часов."""
    if not szov.data_enabled(environ):
        return None
    return first_day(environ)


def status_key(interval):
    """Ключ отрезка iCORE для интервала Syntony у верификатора."""
    key = str(interval.key or '').strip().lower()
    if key in KEY_MAP:
        return KEY_MAP[key]
    return employees.status_key(interval)


def day_pieces(intervals, day, until=None):
    """Интервалы одного человека → отрезки суток day стенным временем Алматы: его статусы Syntony
    (employees.flatten с ключами верификатора) и «не в сети» на промежутках — от полуночи до
    полуночи, у незакрытых суток — до until (открытый статус тянется до него). Нет ни одного
    статуса за сутки — [] (сутки не по Syntony)."""
    start, end = szov.local_day_bounds(day)
    if until is not None:
        end = min(end, until)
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


def import_rows(day, segments_by_person, until=None):
    """(события, отрезки) для save_operator_status_import. Отрезки — все куски суток; события —
    начала статусов (без «не в сети» промежутков) и опора «не в сети» (обычное, не готовое событие)
    в конце последнего статуса, если он кончился до полуночи: пересборка следующих суток по
    событиям берёт её последним событием дня, а не давний статус другого источника
    (employees.import_rows). У незакрытых суток граница — until: статус, открытый на ней, опоры не
    получает — человек ещё в нём."""
    day_end = szov.local_day_bounds(day)[1]
    day_end = employees._wall(min(day_end, until) if until is not None else day_end)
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


def gap_pieces(day):
    """Сутки без статусов Syntony — целиком «не в сети», от полуночи до полуночи стенным временем."""
    start, end = szov.local_day_bounds(day)
    return [(employees._wall(start), employees._wall(end), GAP_KEY)]


def day_changes(target, actual, day, until=None):
    """Кого переписать за сутки → (заменить отрезками Syntony, обнулить — сутки «не в сети»).

    target — отрезки Syntony у тех, у кого за сутки есть статусы; actual — отрезки в базе у состава
    суток. Заменяются все, у кого отрезки в базе не те, — и при кнопке смены или телефоне (в
    отличие от чатников, employees.status_day_changes): сутки верификатора — только по Syntony.
    Обнуляются те, у кого статусов Syntony нет, а в сутках лежат отрезки другого источника (кнопка
    смены, телефон, выгрузка Oktell) или прежние отрезки Syntony, которые она отозвала: владелец
    17.12.2026 — «часы считались только по смене статуса в синтони». У кого в сутках ничего нет или
    уже целиком «не в сети», сутки не трогаются.

    Незакрытые сутки (until) только переносят статусы: обнулять там нечего — живые события
    верификатора отрезков уже не дают (db/operator_status._syntony_only_live_ranges_tx), а остальное
    обнулит закрытие суток. actual у них — только готовые отрезки (_day_written): хвост, который
    пересборка тянет за until, сравнение не ломает.
    """
    replace = sorted(operator_id for operator_id, pieces in target.items()
                     if actual.get(operator_id) != pieces)
    if until is not None:
        return replace, []
    empty = gap_pieces(day)
    clear = sorted(operator_id for operator_id, pieces in actual.items()
                   if operator_id not in target and pieces and pieces != empty)
    return replace, clear


def _matcher(names, name_matcher):
    return verifiers.status_matcher(names, name_matcher(names))


def day_targets(intervals, names, name_matcher, day, until=None):
    """{id верификатора: отрезки суток} — у кого за сутки (до until) есть хоть один статус Syntony."""
    roster = {int(operator_id) for operator_id in names}
    if not roster:
        return {}
    return employees.day_segments(intervals, _matcher(names, name_matcher), day, roster,
                                  pieces_of=lambda items, item_day: day_pieces(items, item_day, until))


def _day_written(cursor, day, roster):
    """{id: готовые отрезки суток} — только is_authoritative, без хвоста пересборки за until."""
    cursor.execute("""
        SELECT operator_id, start_at, end_at, status_key
          FROM operator_status_segments
         WHERE status_date = %s AND operator_id = ANY(%s) AND COALESCE(is_authoritative, FALSE)
         ORDER BY operator_id, start_at, end_at, id
    """, (day, sorted(roster)))
    out = {}
    for operator_id, left, right, key in cursor.fetchall():
        out.setdefault(int(operator_id), []).append(
            (left, right, ' '.join(str(key or '').strip().lower().split())))
    return out


def _status_day(db, day, names, name_matcher, until=None):
    """Сутки day: перенос статусов Syntony и обнуление (закрытые) или перенос до until (незакрытые)."""
    start, end = szov.local_day_bounds(day)
    roster = {int(operator_id) for operator_id in names}
    with db._get_cursor() as cursor:
        intervals = statuses.load_window(cursor, start, end if until is None else min(end, until))
        if until is None:
            actual, _written = employees._day_actual(cursor, day, roster)
        else:
            actual = _day_written(cursor, day, roster)
    target = day_targets(intervals, names, name_matcher, day, until)
    replace, clear = day_changes(target, actual, day, until)
    if not replace and not clear:
        return None
    pieces = {operator_id: target[operator_id] for operator_id in replace}
    pieces.update({operator_id: gap_pieces(day) for operator_id in clear})
    events, segments = import_rows(day, pieces, until)
    meta = {'api': 'syntony_statuses', 'source': SOURCE, 'day': day.isoformat(),
            'segments_authoritative': True, 'cleared': len(clear)}
    if until is not None:
        meta['until'] = until.isoformat()
    db.save_operator_status_import(
        events=events,
        segments=segments,
        imported_by=None,
        summary={'source_rows': len(intervals), 'valid_events': len(events),
                 # Готовые начало и конец, как у Binotel и у чатников: пересборка по точкам
                 # переключения растянула бы разрывы между интервалами. Обнулённые сутки —
                 # тоже готовым отрезком до полуночи: так их не дорисует пересборка по событиям.
                 'meta': meta},
        # События кнопки смены и телефона остаются: кнопку читает «Отчёт по сменам · Чат».
        keep_live_events=True,
        # У обнулённых событий в импорте нет — их прежние события выгрузки (Oktell) за сутки
        # снимаются этим списком, как у чатников без статусов Syntony (SZOV-11).
        clear_operator_days=[(operator_id, day) for operator_id in clear],
    )
    result = {'day': day.isoformat(), 'replaced': len(replace), 'cleared': len(clear)}
    if until is not None:
        result['live'] = True
    return result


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


def live_days(state, *, first_day, now):
    """[(сутки, докуда)] — незакрытые сутки с first_day, которые уже начались: сегодня, а до конца
    отсрочки закрытия (CLOSED_GRACE) и вчера. Докуда — меньшее из «сейчас» и отметки сторожа
    (статусы позже неё ещё не забраны); статусы должны покрывать сутки с полуночи до этой точки."""
    since = state.get('since')
    if since is None or state.get('from') is None:
        return []
    bound = min(now, since[0])
    today = now.astimezone(szov.LOCAL_TZ).date()
    out = []
    for day in (today - timedelta(days=1), today):
        if day < first_day:
            continue
        start, end = szov.local_day_bounds(day)
        if now >= end + CLOSED_GRACE:
            continue                      # закрыты — их ведёт closed_days
        until = min(bound, end)
        if until - start < MIN_PIECE or not szov.statuses_cover(state, start, until):
            continue
        out.append((day, until))
    return out


def _names_by_day(roster_by_day, cursor, days):
    """{сутки: {id: ФИО}} — верификаторы на каждые сутки (roster_by_day — состав табло ОП «Чат»)."""
    names, by_day = roster_by_day(cursor, days[0], days[-1])
    return {day: {int(operator_id): names.get(int(operator_id)) or ''
                  for operator_id in (by_day.get(day) or ())}
            for day in days}


def refresh(db, *, roster_by_day, name_matcher, first_day, now):
    """Статусы Syntony → отрезки суток верификаторов: закрытые покрытые сутки целиком (с обнулением),
    незакрытые — до отметки сторожа → [итог по суткам с записью; у незакрытых 'live': True].

    roster_by_day(cursor, с, по) → ({id: ФИО}, {дата: id верификаторов}); name_matcher({id: ФИО})
    → resolve(ФИО Syntony) → id или None; now — момент с поясом."""
    with db._get_cursor() as cursor:
        state = statuses.state(cursor)
    if state.get('since') is None or state.get('from') is None:
        return []
    days = [(day, None) for day in closed_days(state, first_day=first_day, now=now)]
    days += live_days(state, first_day=first_day, now=now)
    if not days:
        return []
    with db._get_cursor() as cursor:
        names_by_day = _names_by_day(roster_by_day, cursor, sorted({day for day, _until in days}))
    results = []
    for day, until in days:
        names = names_by_day.get(day) or {}
        if not names:
            continue
        try:
            result = _status_day(db, day, names, name_matcher, until)
        except Exception:  # noqa: BLE001 — одни сутки не держат остальные
            logger.exception('Часы верификаторов по Syntony: сутки %s не перенеслись', day)
            result = {'day': day.isoformat(), 'error': True}
            if until is not None:
                result['live'] = True
        if result:
            results.append(result)
    return results


def owned_days(db, days, *, roster_by_day, first_day, name_matcher=None):
    """{сутки: id верификаторов} из days не раньше first_day — для ночной выгрузки Oktell: этих
    людей в эти сутки она не пишет. С дня перехода часы верификатора — только по Syntony (владелец
    17.12.2026), поэтому и в сутки без статусов Syntony выгрузка их не трогает: иначе её события
    дали бы часы, которых в Syntony нет. name_matcher не нужен — принимается для общей проводки
    с refresh (bot_schedule2._syntony_verifier_hours_args)."""
    days = sorted({day for day in days or () if day >= first_day})
    if not days:
        return {}
    with db._get_cursor() as cursor:
        names_by_day = _names_by_day(roster_by_day, cursor, days)
    return {day: set(names) for day, names in names_by_day.items() if names}
