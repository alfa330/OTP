# -*- coding: utf-8 -*-
"""«Звонки» «Учёта часов» звонковых групп отдела продаж — из «Касаний» (15.12.2026).

Владелец 15.12.2026: «в учете часов ОП именно по их группам сделать такие же статы по типу на
скриншоте; так как у них этого нет» — на скриншоте «Работа / Показатели / Активности / Деньги»
операторов СЗоВ. Звонки ОП идут через свою АТС, и ни Oktell, ни iCORE Phone их не знают: они есть
только в «Касаниях» (cdr_touches, мост станции, с 01.10.2026) — оттуда же их берут «Итоги года»
(year_review/queries.py: load_touch_table).

* **Звонок** — касание с разговором, как «Разговоры» разреза «Операторы» «Касаний»
  (queries.operator_stats: без не дошедших до очереди, коротких сбросов и тестовых номеров). Тот
  же смысл, что у «Звонков» СЗоВ: Oktell считает звонки, где оператор был в разговоре.
* **Чей** — номер на сутки звонка называет справочник раздела (cdr_operators: периоды владения
  номером — номер уволившегося отдают новому сотруднику), его ФИО сверяется с составом звонковых
  групп ОП на эти сутки (directory.names_match: порядок слов, казахские буквы, транслит станции).
  Совпали двое — решает номер в карточке; справочник номера не знает — номер в карточке, если он
  у одного человека из состава. Иначе звонок ничей: лучше недописать, чем записать чужие.
* **Кому** — только дни, когда человек в группе звонковой модели ОП (CALL_MODELS — тот же набор,
  что db/core.CALCULATION_MODEL_OP_CALL_CODES): у переведённого дни в другой группе не пишутся.
* **Какие сутки** — только те, где в «Касаниях» есть хоть одно касание: сутки, которые мост ещё
  не принёс (или которые срезал срок хранения), не обнуляют уже записанное.
* **Куда** — своя часть daily_hours.calls (extra_metrics.pbx_calls, Database.upsert_daily_pbx_calls):
  звонки Oktell и iCORE Phone того же дня и ручная правка остаются.

Модуль: чтение базы поверх готового курсора (load_*, collect) и чистое сопоставление (attribute,
runs). Запись и расписание — bot_schedule2.py (op_hours_calls_job).
"""

import os
from datetime import date, timedelta

from . import directory as directory_mod
from . import queries

# Звонковые модели ОП: «Яндекс Регистрация», «Основа ОП», «Поток». Верификатор — чаты Syntony.
CALL_MODELS = ('op_yandex_reg', 'op_osnova', 'op_potok')

# С каких суток звонки ОП идут в «Учёт часов»: «Касания» лежат в базе с 01.10.2026.
ENV_FROM = 'OP_HOURS_CALLS_FROM'
FROM_DEFAULT = date(2026, 10, 1)

# Сколько суток назад сверять в обычном прогоне: сегодня, вчера и позавчера — мост досылает
# вчерашние сутки ночным проходом. Весь период с первого дня — первым прогоном процесса.
LOOKBACK_DAYS = 2


def first_day(environ=None):
    """С каких суток звонки ОП из «Касаний» идут в «Учёт часов» (OP_HOURS_CALLS_FROM, ГГГГ-ММ-ДД)."""
    environ = os.environ if environ is None else environ
    raw = str(environ.get(ENV_FROM) or '').strip()
    if not raw:
        return FROM_DEFAULT
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return FROM_DEFAULT


def window(today, *, first, full):
    """(первые, последние сутки) прогона или None: весь период с first — при full, иначе последние
    LOOKBACK_DAYS суток и сегодня."""
    start = first if full else max(first, today - timedelta(days=LOOKBACK_DAYS))
    if today < start:
        return None
    return start, today


# Состав на каждые сутки: группа дня — членство, начатое последним (как у табло ОП «Чат»,
# op_wallboard.routes.load_chat_verifier_days), и только звонковой модели ОП.
_MEMBERS_SQL = """
    SELECT DISTINCT ON (m.operator_id, d.day) m.operator_id, d.day::date,
           LOWER(COALESCE(g.calculation_model_code, ''))
      FROM generate_series(%s::date, %s::date, interval '1 day') AS d(day)
      JOIN group_operator_memberships m
        ON m.start_date <= d.day::date AND (m.end_date IS NULL OR m.end_date >= d.day::date)
      JOIN groups g ON g.id = m.group_id
     ORDER BY m.operator_id, d.day, m.start_date DESC, m.id DESC
"""

# Номер — из карточки, а если там пусто — из профиля оператора: так же, как справочник раздела
# (queries._DB_OPERATORS_SQL).
_PEOPLE_SQL = """
    SELECT u.id, u.name, COALESCE(NULLIF(TRIM(u.sip_number), ''), NULLIF(TRIM(op.sip_number), ''))
      FROM users u
      LEFT JOIN operator_profiles op ON op.user_id = u.id
     WHERE u.id = ANY(%s)
"""

_COVERED_SQL = """
    SELECT DISTINCT call_day FROM cdr_touches WHERE call_day BETWEEN %s AND %s
"""


def tables_ready(cursor):
    """Есть ли таблицы «Касаний»: на стенде без раздела прогон просто ничего не делает."""
    cursor.execute("SELECT to_regclass('cdr_touches') IS NOT NULL AND to_regclass('cdr_operators') IS NOT NULL")
    row = cursor.fetchone()
    return bool(row and row[0])


def load_members(cursor, day_from, day_to, models=CALL_MODELS):
    """({id: {'name', 'ext'}}, {дата: множество id}) — состав звонковых групп ОП по суткам."""
    wanted = {str(model).lower() for model in models}
    cursor.execute(_MEMBERS_SQL, (day_from, day_to))
    by_day = {}
    for operator_id, day, model in cursor.fetchall():
        if model in wanted:
            by_day.setdefault(day, set()).add(int(operator_id))
    ids = sorted({operator_id for members in by_day.values() for operator_id in members})
    people = {}
    if ids:
        cursor.execute(_PEOPLE_SQL, (ids,))
        for operator_id, name, ext in cursor.fetchall():
            people[int(operator_id)] = {'name': name or '', 'ext': str(ext or '').strip()}
    return people, by_day


def load_covered_days(cursor, day_from, day_to):
    """Сутки периода, где в «Касаниях» есть хоть одно касание."""
    cursor.execute(_COVERED_SQL, (day_from, day_to))
    return sorted(row[0] for row in cursor.fetchall())


def _same_person(card_name, station_name):
    if not card_name or not station_name:
        return False
    if card_name.strip().lower() == station_name.strip().lower():
        return True
    return directory_mod.names_match(card_name, station_name)


def owner(ext, day_iso, members, people, resolve, known_exts):
    """Чей звонок с номера ext в сутки day_iso среди состава members, или None (см. начало модуля)."""
    by_ext = [operator_id for operator_id in members
              if (people.get(operator_id) or {}).get('ext') == ext]
    if ext not in known_exts:
        return by_ext[0] if len(by_ext) == 1 else None
    name, _direction = resolve(ext, day_iso)
    named = [operator_id for operator_id in members
             if _same_person((people.get(operator_id) or {}).get('name'), name)]
    if len(named) == 1:
        return named[0]
    if len(named) > 1:
        both = [operator_id for operator_id in named if operator_id in by_ext]
        return both[0] if len(both) == 1 else None
    return None


def attribute(stats, members_by_day, people, resolve, known_exts):
    """Строки разреза «Операторы» ({'ext', 'day', 'talks'}) → {(id, 'ГГГГ-ММ-ДД'): звонков}."""
    out = {}
    for row in stats or ():
        talks = int(row.get('talks') or 0)
        ext = str(row.get('ext') or '').strip()
        day_iso = str(row.get('day') or '')[:10]
        if talks <= 0 or not ext or not day_iso:
            continue
        members = sorted(members_by_day.get(date.fromisoformat(day_iso)) or ())
        if not members:
            continue
        operator_id = owner(ext, day_iso, members, people, resolve, known_exts)
        if operator_id is None:
            continue
        key = (operator_id, day_iso)
        out[key] = out.get(key, 0) + talks
    return out


def collect(cursor, day_from, day_to):
    """(сутки с касаниями, {(id, 'ГГГГ-ММ-ДД'): звонков}) за [day_from, day_to]."""
    if not tables_ready(cursor):
        return [], {}
    days = load_covered_days(cursor, day_from, day_to)
    if not days:
        return [], {}
    people, members_by_day = load_members(cursor, days[0], days[-1])
    if not members_by_day:
        return days, {}
    stats = queries.operator_stats(cursor, days[0], days[-1])
    directory = queries.load_directory(cursor)
    resolve = directory_mod.resolver(directory)
    return days, attribute(stats, members_by_day, people, resolve, set(directory))


def runs(days):
    """Сутки → непрерывные отрезки [(с, по)]: запись обнуляет свою часть только внутри отрезка, и
    сутки без касаний между ними не трогаются."""
    out = []
    for day in sorted(set(days or ())):
        if out and day == out[-1][1] + timedelta(days=1):
            out[-1] = (out[-1][0], day)
        else:
            out.append((day, day))
    return out
