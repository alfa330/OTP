"""«Чаты» «Учёта часов» верификаторов ОП — из Syntony (15.12.2026).

Владелец 15.12.2026: «в учете часов ОП именно по их группам сделать такие же статы по типу на
скриншоте; так как у них этого нет» — «Работа / Показатели / Активности / Деньги» операторов СЗоВ.
У звонковых групп ОП «Показатели» — звонки и эффективность (cdr/hours_calls.py), у верификаторов
вместо звонков — чаты: переписка у них в Syntony с 17.11 (verifiers.first_day()).

* **Чат** — «диалог» «Аналитики» «Чатов Syntony» (op_analytics, IC-3): чат (собеседник на номере
  ОП) × сутки Алматы, где сотрудник писал клиенту. Расчёт тот же (op_analytics.compute), поэтому
  сумма за период сходится с «Диалогами» «Аналитики».
* **Чей** — ФИО автора в Syntony сопоставлением табло среди операторов ОП (op_analytics.make_resolver:
  сначала работающие, потом уволенные). В «Учёт часов» идут только сутки, когда человек — верификатор
  (состав табло ОП «Чат»): ответ сотрудника «Основы» в чате верификатора — его, а не верификатора.
* **Какие сутки** — с первых полных суток Syntony в базе (op_analytics.data_start: переписка хранится
  30 дней), не раньше перехода ОП в Syntony. Сутки старше хранения не трогаются — записанное
  остаётся. Сегодняшние — по ходу дня.
* **Куда** — daily_hours.extra_metrics.chats (Database.upsert_daily_syntony_chats).

Модуль: чтение базы поверх готового курсора (collect) и чистый счёт (window, dialogs_by_day).
Запись и расписание — bot_schedule2.py (op_verifier_chats_job).
"""

from datetime import timedelta

from . import op_analytics

# Обычный прогон сверяет вчера и сегодня (вчерашний вечер дописывается и после полуночи);
# весь период хранения — первым прогоном процесса.
LOOKBACK_DAYS = 1


def window(today, *, earliest, not_before, full):
    """(первые, последние сутки) прогона или None — данных Syntony нет вовсе."""
    covered = op_analytics.data_start(earliest, not_before)
    if covered is None:
        return None
    start = covered if full else max(covered, today - timedelta(days=LOOKBACK_DAYS))
    if today < start:
        return None
    return start, today


def dialogs_by_day(people):
    """{ключ: Person} расчёта op_analytics.compute → {(id сотрудника, сутки): диалогов}.

    Несопоставленные авторы (ключ ('a', ФИО)) ничьи и в «Учёт часов» не идут."""
    out = {}
    for key, person in (people or {}).items():
        if key[0] != 'u':
            continue
        for _chat, day in person.dialogs:
            pair = (int(key[1]), day)
            out[pair] = out.get(pair, 0) + 1
    return out


def collect(cursor, *, day_from, day_to, channels, department_id, matcher, roster_by_day,
            is_test_sql=None):
    """(rows, scope) за сутки [day_from, day_to]: rows — [(id, сутки, чатов)] верификаторов,
    scope — пары (id, сутки), когда человек был верификатором (за них rows полны).

    roster_by_day(cursor, с, по) → ({id: ФИО}, {сутки: id верификаторов}) — состав табло ОП «Чат»;
    matcher({id: ФИО}) → resolve(ФИО Syntony) → id или None."""
    _names, by_day = roster_by_day(cursor, day_from, day_to)
    scope = sorted((int(operator_id), day) for day, ids in (by_day or {}).items()
                   if day_from <= day <= day_to for operator_id in ids)
    if not scope:
        return [], []
    events = op_analytics.load_events(
        cursor, start=op_analytics.day_start(day_from),
        end=op_analytics.day_start(day_to + timedelta(days=1)),
        channels=channels, is_test_sql=is_test_sql)
    people = op_analytics.load_people(cursor, department_id)
    resolve = op_analytics.make_resolver(people, matcher)
    counts = dialogs_by_day(op_analytics.compute(events, resolve))
    wanted = set(scope)
    rows = sorted((operator_id, day, count) for (operator_id, day), count in counts.items()
                  if (operator_id, day) in wanted)
    return rows, scope
