# -*- coding: utf-8 -*-
"""Выгрузки «Активации водителей» в xlsx (владелец, 30.11.2026: «нету выгрузки в excel, тоже нужно добавить»; на
вопрос «какая» — «обе»: звонки за период и водители базы).

Детализация звонков — та же кнопка «Детализация» и та же ручка calls/export, что у «Удаленного КЦ», но книга своя
(DialListService.calls_export выбирает её по профилю отдела): у «Активации» у звонка три цели — вкладки итогов
«Поездки», «Провайдер ЭДО», «Акции» (главная — первая, её итог лежит в самой попытке, остальные — в
dial_list_attempt_outcomes), успешки две (добрал поездки и перешёл на Sapar), ID водителя — из файла базы, есть парк.
Листы «Звонки» / «Операторы» / «Контекст». «Операторы» — по правилам вкладки «Аналитика» «Активации»: звонки без
отменённых до ответа, «Поговорили» — водители с разговором от DIAL_MIN_SEC с, конверсия — успешки за поездки ÷
поговорившие.

Водители базы месяца — кнопка во вкладке «База»: строка на водителя (DialListService.activation_base_export берёт
строки запросом журнала — этап и всё остальное теми же правилами, что экран руководителя) — поездки, провайдер,
последний звонок, последний выбранный итог каждой вкладки (звонок без итога, например недозвон, его не стирает),
последний комментарий, срок перезвона или дожима, успешки.

Соглашения — как у calls_export.py: номер водителя — только маской, ИИН и ID водителя — полностью; звонки и водители
«Реестра тестовых номеров» не входят; книга пишется потоково (write_only); зелёный уголок «Число сохранено как текст»
у ID, ИИН и линии гасит функция монолита (text_warning_patch).
"""
from datetime import datetime
from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.utils import get_column_letter

from test_numbers import keys as test_keys

from . import activation, calls_export, service

DIAL_MIN_SEC = calls_export.DIAL_MIN_SEC
MAX_DAYS = calls_export.MAX_DAYS
FETCH_CHUNK = calls_export.FETCH_CHUNK
# Предохранитель выгрузки базы: база месяца «Активации» — полторы-две тысячи водителей.
BASE_EXPORT_MAX_ROWS = 50000

# Шапка книги — раздел; обзвон (05.12.2026: «Активация», «Провайдер»…) — строкой «Обзвон» ниже.
SECTION_TITLE = "Обзвон СЗоК"
NOT_ACTIVATION = "Выгрузка водителей базы есть только в разделе «Обзвон СЗоК»"
BASE_EMPTY = "В базе этого месяца водителей нет"

MODE_AUTO = "автообзвон"
MODE_MANUAL = "вручную"
# У «Активации» короткий разговор не мешает дозвону, но успешку не даёт: она — оператору, который последним говорил с
# водителем не меньше DIAL_MIN_SEC секунд (signing.SUCCESS_MIN_BILLSEC).
SHORT_TALK_NOTE = f"разговор короче {DIAL_MIN_SEC} с — успешку не даёт"
NO_GROUPS_TITLE = "Итог оператора"
MOMENT_FORMAT = "DD.MM.YYYY HH:MM"
DUE_LABELS = {service.DUE_CALLBACK: "перезвон", service.DUE_ONLINE: "дожать"}

SHEET_CALLS = calls_export.SHEET_CALLS
SHEET_OPERATORS = calls_export.SHEET_OPERATORS
SHEET_CONTEXT = calls_export.SHEET_CONTEXT
SHEET_DRIVERS = "Водители"


# ── имена файлов ────────────────────────────────────────────────────────────

def calls_filename(day_from, day_to):
    """«Активация — детализация звонков 01.11.2026 — 30.11.2026.xlsx». Имя скачанного ставит сайт (callsExport.js:
    exportFileName с тем же заголовком) — Content-Disposition через CORS ему не виден."""
    return f"Активация — детализация звонков {calls_export.period_label(day_from, day_to)}.xlsx"


MONTHS = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь",
          "Декабрь")


def month_label(period):
    """date первого дня → «Ноябрь 2026» (как monthLabel сайта)."""
    return f"{MONTHS[period.month - 1]} {period.year}"


def base_filename(period):
    """«Активация — водители базы Ноябрь 2026.xlsx» (двойник — baseExportFileName в callsExport.js)."""
    return f"Активация — водители базы {month_label(period)}.xlsx"


# ── общее ───────────────────────────────────────────────────────────────────

def outcome_text(name, subtype=None):
    """Итог с типом — одной строкой, как бейдж журнала: «Отказ · Дорого»."""
    return " · ".join(part for part in (name, subtype) if part)


def tab_columns(groups):
    """Колонки итогов: по одной на вкладку отдела в её порядке; вкладок нет — одна «Итог оператора»."""
    if not groups:
        return [("tab:", NO_GROUPS_TITLE, 30)]
    return [(f"tab:{g['key']}", f"Итог «{g['name']}»", 30) for g in groups]


def main_tab_key(groups):
    return f"tab:{groups[0]['key']}" if groups else "tab:"


def _moment(sheet, value, number_format=MOMENT_FORMAT):
    if value is None:
        return None
    cell = WriteOnlyCell(sheet, value=value)
    cell.number_format = number_format
    return cell


def _number(sheet, value):
    return None if value is None else WriteOnlyCell(sheet, value=int(value))


def _yes(sheet, flag):
    return calls_export._text(sheet, "да" if flag else "")


def _context(sheet, lines):
    """Лист «Контекст»: заголовок, строки «что — значение», разделы «Как читать»."""
    sheet.column_dimensions["A"].width = 26
    sheet.column_dimensions["B"].width = 96
    for index, (label, value) in enumerate(lines, start=1):
        left = WriteOnlyCell(sheet, value=label)
        if value is None:
            if label:
                left.font = calls_export.TITLE_FONT if index == 1 else calls_export.SECTION_FONT
            sheet.append([left])
            continue
        right = (calls_export._text(sheet, value) if isinstance(value, str) else None) or WriteOnlyCell(sheet,
                                                                                                         value=value)
        right.alignment = calls_export.WRAP_TOP
        sheet.append([left, right])


def _patched(stream, written, text_warning_patch, columns, keys, rows_sheet="xl/worksheets/sheet1.xml"):
    """Зелёный уголок «Число сохранено как текст» у текстовых колонок первого листа — функцией монолита."""
    if not callable(text_warning_patch) or not written:
        return stream
    index = {key: i for i, (key, _title, _width) in enumerate(columns, start=1)}
    sqref = " ".join("{0}2:{0}{1}".format(get_column_letter(index[key]), written + 1) for key in keys if key in index)
    try:
        return text_warning_patch(stream, sqref, sheet_path=rows_sheet)
    except Exception:  # noqa: BLE001 — значок в углу ячейки не повод не отдать файл
        stream.seek(0)
        return stream


# ── детализация звонков ─────────────────────────────────────────────────────
# Звонки базы отдела за дни [date_from; date_to] по Алматы (отдел — базы, которую обзванивали, как у calls_export).
# Итоги неглавных вкладок — одной строкой JSON на попытку ({ключ вкладки: [итог, тип]}).
CALLS_SQL = """
    SELECT t.requested_at, t.operator_id, COALESCE(u.name, ''), t.internal_number, t.state,
           t.disposition, t.billsec, t.cancelled, t.auto_hangup, t.talk_detected, t.ring_timeout_at,
           t.api_error, t.auto, l.full_name, l.phone_norm, l.driver_id, l.iin, l.park_name,
           o.name, os.name, COALESCE(o.due_kind, ''), t.due_at, COALESCE(t.operator_comment, ''),
           COALESCE(l.success_attempt_id = t.id, FALSE), COALESCE(l.sapar_attempt_id = t.id, FALSE),
           g.outcomes, a.lead_id
    FROM dial_list_attempts t
    JOIN dial_list_assignments a ON a.id = t.assignment_id
    JOIN dial_list_leads l ON l.id = a.lead_id
    LEFT JOIN users u ON u.id = t.operator_id
    LEFT JOIN dial_list_outcomes o ON o.id = t.outcome_id
    LEFT JOIN dial_list_outcome_subtypes os ON os.id = t.outcome_subtype_id
    LEFT JOIN LATERAL (
        SELECT jsonb_object_agg(ao.group_key, jsonb_build_array(go.name, gs.name)) AS outcomes
        FROM dial_list_attempt_outcomes ao
        JOIN dial_list_outcomes go ON go.id = ao.outcome_id
        LEFT JOIN dial_list_outcome_subtypes gs ON gs.id = ao.outcome_subtype_id
        WHERE ao.attempt_id = t.id
    ) g ON TRUE
    WHERE l.department_id = %(department_id)s
      AND t.requested_at >= (%(date_from)s::date)::timestamp AT TIME ZONE 'Asia/Almaty'
      AND t.requested_at < (%(date_to)s::date + 1)::timestamp AT TIME ZONE 'Asia/Almaty'
      AND """ + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL + """
    ORDER BY t.requested_at, t.id
"""

CALLS_TEXT_COLUMNS = ("line", "driver_id", "iin")


# ── проверка обзвона (05.12.2026) ─────────────────────────────────────────────────────────────────────
# Обзвон «провайдер» (activation.CheckSpec): главная успешка — переход на целевого провайдера, а не поездки. Подписи
# колонок и строк листа «Контекст» про цель — по проверке; у обзвона «поездки» всё как было.

def check_titles(check):
    """{подпись «поездочной» колонки или строки: (новая подпись, новое пояснение | None)} для обзвона «провайдер»;
    у «поездок» (и без проверки) — пусто."""
    if check is None or not getattr(check, "provider", False):
        return {}
    target = check.target
    return {
        "Успешка за поездки": (f"Успешка за переход на {target}",
                               f"«да» — водитель перешёл на провайдера ЭДО {target}, и успешка засчитана за этот звонок: "
                               f"это последний разговор с ним не короче {DIAL_MIN_SEC} с до перехода."),
        "Добрал цель": (f"Перешёл на {target}", f"Когда проверка карточкой Fleet увидела у водителя провайдера {target}."),
        "Цель по поездкам": ("Проверка", f"Провайдер ЭДО · {target}"),
        "Успешки": ("Успешки", f"Оператор, которому засчитана успешка: последний разговор от {DIAL_MIN_SEC} с до того, "
                               f"как водитель перешёл на {target}."),
    }


def retitle_columns(columns, check):
    """Колонки с подписями проверки обзвона (check_titles)."""
    titles = check_titles(check)
    return [(key, titles[title][0] if title in titles else title, width) for key, title, width in columns]


def retitle_context(lines, check):
    """Строки листа «Контекст» с подписями и пояснениями проверки обзвона (check_titles)."""
    titles = check_titles(check)
    out = []
    for label, text in lines:
        if label in titles:
            new_label, new_text = titles[label]
            out.append((new_label, text if new_text is None else new_text))
        else:
            out.append((label, text))
    return out


def calls_columns(groups):
    """(ключ, заголовок, ширина): когда и кто, кому, чем кончилось, итоги вкладок, срок, успешки; служебное — в конце."""
    return ([("at", "Дата и время", 19), ("operator", "Оператор", 28), ("line", "Линия", 9),
             ("mode", "Как звонили", 12), ("driver", "Водитель", 30), ("driver_id", "ID водителя", 36),
             ("iin", "ИИН", 15), ("phone", "Номер", 17), ("park", "Парк", 26), ("result", "Результат", 19),
             ("talk_sec", "Разговор", 10)]
            + tab_columns(groups)
            + [("due_at", "Срок", 17), ("comment", "Комментарий оператора", 44),
               ("success", "Успешка за поездки", 12), ("sapar", "Успешка за Sapar", 12), ("note", "Подробности", 46)])


def call_tabs(groups, main_name, main_subtype, extra):
    """{колонка: «итог · тип»}: главная вкладка — итог самой попытки, остальные — из dial_list_attempt_outcomes
    (extra: {ключ вкладки: [итог, тип]}). Вкладка, которой у отдела больше нет, в файл не идёт."""
    main = main_tab_key(groups)
    tabs = {main: outcome_text(main_name, main_subtype)}
    known = {f"tab:{g['key']}" for g in groups}
    for key, pair in (extra or {}).items():
        column = f"tab:{key}"
        if column == main or column not in known:
            continue
        name, subtype = (list(pair) + [None, None])[:2] if isinstance(pair, (list, tuple)) else (pair, None)
        tabs[column] = outcome_text(name, subtype)
    return tabs


def call_note(result, auto_hangup="", ring_timeout_at=None, api_error="", talk_sec=0):
    """«Подробности» звонка: короткий разговор — что успешки он не даёт; остальное — как в детализации удалённого КЦ
    (автосброс, отмена, почему звонок не начался)."""
    if result == "answered" and int(talk_sec or 0) < DIAL_MIN_SEC:
        return SHORT_TALK_NOTE
    return calls_export.call_note(result, auto_hangup, ring_timeout_at, api_error)


def call_from_row(r, groups):
    """Строка CALLS_SQL → звонок словарём (одно место, где колонки запроса знают по номерам)."""
    (requested_at, operator_id, operator_name, internal_number, state, disposition, billsec, cancelled, auto_hangup,
     talk_detected, ring_timeout_at, api_error, auto, full_name, phone_norm, driver_id, iin, park_name,
     outcome_name, subtype_name, due_kind, due_at, comment, is_success, is_sapar, extra, lead_id) = r
    auto_hangup = auto_hangup or ""
    result = service.attempt_outcome(state or "", disposition or "", billsec, auto_hangup, talk_detected,
                                     cancelled=bool(cancelled))
    talk_sec = int(billsec or 0) if result == "answered" else 0
    return {
        "at": calls_export._local(requested_at),
        "operator_id": operator_id,
        "operator": operator_name or "",
        "line": internal_number or "",
        "auto": bool(auto),
        "mode": MODE_AUTO if auto else MODE_MANUAL,
        "lead_id": str(lead_id),
        "driver": full_name or "",
        "driver_id": driver_id or "",
        "iin": iin or "",
        "phone": service.mask_phone(phone_norm),
        "park": park_name or "",
        "result": result,
        "talk_sec": talk_sec,
        # «Поговорили» — разговор не короче DIAL_MIN_SEC: только он может принести успешку.
        "talked": calls_export.counted_dial(result, talk_sec),
        "tabs": call_tabs(groups, outcome_name, subtype_name, extra),
        "due_kind": due_kind or "",
        "due_at": calls_export._local(due_at) if due_kind else None,
        "comment": comment or "",
        "success": bool(is_success),
        "sapar": bool(is_sapar),
        "note": call_note(result, auto_hangup, ring_timeout_at, api_error, talk_sec),
    }


def iter_calls(cursor, department_id, day_from, day_to, groups, chunk=FETCH_CHUNK):
    """Звонки периода по времени — порциями ОДНОГО запроса (один снимок базы, как calls_export.iter_calls)."""
    cursor.execute(CALLS_SQL, {"department_id": int(department_id), "date_from": day_from.isoformat(),
                               "date_to": day_to.isoformat()})
    while True:
        rows = cursor.fetchmany(int(chunk))
        if not rows:
            return
        for row in rows:
            yield call_from_row(row, groups)


def _call_cells(sheet, call, columns):
    cells = []
    for key, _title, _width in columns:
        if key == "at":
            cell = _moment(sheet, call["at"], calls_export.DATETIME_FORMAT)
        elif key == "due_at":
            cell = _moment(sheet, call["due_at"])
        elif key == "talk_sec":
            cell = calls_export._duration(sheet, call["talk_sec"])
        elif key in CALLS_TEXT_COLUMNS:
            cell = calls_export._text(sheet, call[key], keep_format=True)
        elif key == "result":
            cell = calls_export._text(sheet, calls_export.RESULT_LABELS.get(call["result"], call["result"]))
        elif key in ("success", "sapar"):
            cell = _yes(sheet, call[key])
        elif key.startswith("tab:"):
            cell = calls_export._text(sheet, call["tabs"].get(key, ""))
        else:
            cell = calls_export._text(sheet, call[key])
        cells.append(cell)
    return cells


OPERATOR_COLUMNS = (
    ("Оператор", 30),
    ("Звонков", 10),
    ("Авто", 9),
    ("Водителей", 11),
    (f"Поговорили (водителей, от {DIAL_MIN_SEC} с)", 15),
    ("Разговор", 12),
    ("Согласия", 10),
    ("Перезвоны", 11),
    ("Успешки за поездки", 12),
    ("Успешки за Sapar", 12),
    ("Конверсия", 11),
    ("Отменено до ответа", 13),
    ("Ошибки АТС", 11),
)


def empty_totals(name):
    return {"name": name, "calls": 0, "auto": 0, "leads": set(), "talked": set(), "talk_sec": 0, "agreements": 0,
            "callbacks": 0, "successes": 0, "sapar": 0, "cancelled": 0, "failed": 0}


def count_call(totals, call):
    """Итоги оператора по правилам «Аналитики» «Активации»: звонок — без отменённых до ответа, «Согласия» — итог с
    датой выхода, «Перезвоны» — итог с датой перезвона, водители — разные."""
    if call["result"] == "cancelled":
        totals["cancelled"] += 1
        return
    totals["calls"] += 1
    totals["auto"] += int(call["auto"])
    totals["leads"].add(call["lead_id"])
    if call["talked"]:
        totals["talked"].add(call["lead_id"])
    totals["talk_sec"] += call["talk_sec"]
    totals["agreements"] += int(call["due_kind"] == service.DUE_ONLINE)
    totals["callbacks"] += int(call["due_kind"] == service.DUE_CALLBACK)
    totals["successes"] += int(call["success"])
    totals["sapar"] += int(call["sapar"])
    totals["failed"] += int(call["result"] == "failed")


def merge_totals(into, totals):
    for key, value in totals.items():
        if key == "name":
            continue
        if isinstance(value, set):
            into[key] |= value
        else:
            into[key] += value


def _operator_cells(sheet, totals, total_row=False):
    style = (calls_export.TOTAL_FONT, calls_export.TOTAL_FILL) if total_row else None

    def plain(value, number_format=None):
        cell = WriteOnlyCell(sheet, value=value)
        if number_format:
            cell.number_format = number_format
        if style:
            cell.font, cell.fill = style
        return cell

    name = plain(calls_export._clean(totals["name"]) or "—")
    name.data_type = "s"
    talked = len(totals["talked"])
    return [
        name,
        plain(totals["calls"]),
        plain(totals["auto"]),
        plain(len(totals["leads"])),
        plain(talked),
        calls_export._duration(sheet, totals["talk_sec"], calls_export.TALK_TOTAL_FORMAT, style),
        plain(totals["agreements"]),
        plain(totals["callbacks"]),
        plain(totals["successes"]),
        plain(totals["sapar"]),
        # Конверсия — как в «Аналитике»: успешки за поездки ÷ водители, с которыми поговорили от DIAL_MIN_SEC с.
        plain(totals["successes"] / talked if talked else None, calls_export.CONVERSION_FORMAT),
        plain(totals["cancelled"]),
        plain(totals["failed"]),
    ]


def _calls_context(department, day_from, day_to, generated_at, generated_by, written, groups):
    tabs = ", ".join(f"«{g['name']}»" for g in groups) if groups else ""
    return [
        (f"{SECTION_TITLE} — детализация звонков", None),
        ("", None),
        ("Обзвон", department or "—"),
        ("Период", calls_export.period_label(day_from, day_to)),
        ("Собрано", generated_at.strftime("%d.%m.%Y %H:%M") + " (Алматы)"),
        ("Собрал", generated_by or "—"),
        ("Звонков", written),
        ("", None),
        ("Как читать", None),
        ("Дата и время", "Когда начался звонок. Время — Алматы."),
        ("Как звонили", "«автообзвон» — телефон позвонил сам в статусе «Активный»; «вручную» — оператор сам."),
        ("Результат", "Чем кончился звонок по данным Binotel. «Дозвонились» — водитель ответил и был разговор; сообщение "
                      "сети «абонент недоступен» и ответ без единой реплики — недозвон."),
        ("Итоги", (f"Что оператор выбрал в окне итога на вкладках {tabs}. " if tabs else "Итог, который поставил "
                   "оператор. ") + "Тип итога — через точку: «Итог · тип». Пусто — итога у звонка нет (недозвон) или "
                                   "звонок сделан со старого телефона без вкладок."),
        ("Срок", "Дата, выбранная с итогом: когда перезвонить или когда водитель обещал начать ездить."),
        ("Успешка за поездки", f"«да» — водитель добрал цель по поездкам, и успешка засчитана за этот звонок: это "
                               f"последний разговор с ним не короче {DIAL_MIN_SEC} с до того, как он добрал."),
        ("Успешка за Sapar", f"«да» — водитель перешёл на провайдера ЭДО Sapar, и успешка засчитана за этот звонок: это "
                             f"последний разговор с ним не короче {DIAL_MIN_SEC} с до перехода."),
        ("ID водителя", "Из файла базы — тот же, что в кабинете Fleet и в CRM."),
        ("ИИН", "Полностью, из файла базы."),
        ("Номер", "Только последние четыре цифры, как в журнале раздела."),
        ("Операторы", "Итоги по тем же звонкам, что на листе «Звонки», по правилам вкладки «Аналитика»: «Звонков» — "
                      "без отменённых до ответа (их — отдельной колонкой); «Водителей» — разные водители; "
                      f"«Поговорили» — водители с разговором от {DIAL_MIN_SEC} с; «Согласия» и «Перезвоны» — звонки с "
                      "итогом с датой выхода и с датой перезвона; «Конверсия» — успешки за поездки ÷ «Поговорили»."),
        ("Тестовые номера", "Звонки на номера из «Реестра тестовых номеров» в файл не входят."),
    ]


def build_calls_workbook(calls, *, groups, department, day_from, day_to, generated_by="", generated_at=None,
                         text_warning_patch=None, check=None):
    """calls — итерируемое звонков (call_from_row; можно генератор). → (BytesIO, звонков). check — проверка обзвона
    (подписи цели, check_titles)."""
    generated_at = generated_at or datetime.now(service.PERIOD_TZ)
    groups = list(groups or [])
    columns = retitle_columns(calls_columns(groups), check)
    workbook = Workbook(write_only=True)
    # Порядок создания = порядок листов: «Звонки» — sheet1.xml (по нему гасится уголок).
    calls_sheet = workbook.create_sheet(SHEET_CALLS)
    operators_sheet = workbook.create_sheet(SHEET_OPERATORS)
    context_sheet = workbook.create_sheet(SHEET_CONTEXT)

    calls_export._header(calls_sheet, [title for _k, title, _w in columns], [width for _k, _t, width in columns])
    totals = {}
    written = 0
    for call in calls:
        calls_sheet.append(_call_cells(calls_sheet, call, columns))
        written += 1
        person = totals.get(call["operator_id"])
        if person is None:
            person = totals[call["operator_id"]] = empty_totals(call["operator"])
        count_call(person, call)
    if written:
        calls_sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{written + 1}"

    calls_export._header(operators_sheet, [title for title, _w in OPERATOR_COLUMNS],
                         [width for _t, width in OPERATOR_COLUMNS])
    overall = empty_totals("Итого")
    for person in sorted(totals.values(), key=lambda t: (-t["calls"], t["name"].lower())):
        operators_sheet.append(_operator_cells(operators_sheet, person))
        merge_totals(overall, person)
    if len(totals) > 1:
        operators_sheet.append(_operator_cells(operators_sheet, overall, total_row=True))

    _context(context_sheet, retitle_context(
        _calls_context(department, day_from, day_to, generated_at, generated_by, written, groups), check))
    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)
    return _patched(stream, written, text_warning_patch, columns, CALLS_TEXT_COLUMNS), written


# ── водители базы ───────────────────────────────────────────────────────────
# По водителям базы (строки журнала уже выбраны): сколько звонков и разговоров, последний выбранный итог каждой
# вкладки и последний комментарий. «Разговор» — по тому же правилу, что «Поговорили» «Аналитики» (analytics._TEZ_CTE).
LEAD_CALLS_SQL = """
    SELECT a.lead_id,
           COUNT(*) FILTER (WHERE NOT t.cancelled),
           COUNT(*) FILTER (WHERE t.state = 'finished' AND UPPER(t.disposition) IN %(answered)s
                              AND t.auto_hangup <> 'announcement' AND t.billsec >= %(min_sec)s)
    FROM dial_list_assignments a
    JOIN dial_list_attempts t ON t.assignment_id = a.id
    WHERE a.lead_id = ANY(%(lead_ids)s::uuid[])
    GROUP BY a.lead_id
"""
LEAD_LAST_MAIN_SQL = """
    SELECT DISTINCT ON (a.lead_id) a.lead_id, o.name, s.name
    FROM dial_list_assignments a
    JOIN dial_list_attempts t ON t.assignment_id = a.id
    JOIN dial_list_outcomes o ON o.id = t.outcome_id
    LEFT JOIN dial_list_outcome_subtypes s ON s.id = t.outcome_subtype_id
    WHERE a.lead_id = ANY(%(lead_ids)s::uuid[])
    ORDER BY a.lead_id, t.requested_at DESC, t.id DESC
"""
LEAD_LAST_TABS_SQL = """
    SELECT DISTINCT ON (a.lead_id, ao.group_key) a.lead_id, ao.group_key, o.name, s.name
    FROM dial_list_attempt_outcomes ao
    JOIN dial_list_attempts t ON t.id = ao.attempt_id
    JOIN dial_list_assignments a ON a.id = t.assignment_id
    JOIN dial_list_outcomes o ON o.id = ao.outcome_id
    LEFT JOIN dial_list_outcome_subtypes s ON s.id = ao.outcome_subtype_id
    WHERE a.lead_id = ANY(%(lead_ids)s::uuid[])
    ORDER BY a.lead_id, ao.group_key, t.requested_at DESC, t.id DESC
"""
LEAD_LAST_COMMENT_SQL = """
    SELECT DISTINCT ON (a.lead_id) a.lead_id, t.operator_comment
    FROM dial_list_assignments a
    JOIN dial_list_attempts t ON t.assignment_id = a.id
    WHERE a.lead_id = ANY(%(lead_ids)s::uuid[]) AND COALESCE(t.operator_comment, '') <> ''
    ORDER BY a.lead_id, t.requested_at DESC, t.id DESC
"""


def lead_extras(cursor, lead_ids, groups):
    """{lead_id: {calls, talks, tabs: {колонка: «итог · тип»}, comment}} по водителям базы, в транзакции вызывающего."""
    ids = [str(i) for i in lead_ids]
    extras = {i: {"calls": 0, "talks": 0, "tabs": {}, "comment": ""} for i in ids}
    if not ids:
        return extras
    params = {"lead_ids": ids, "answered": service.ANSWERED_SQL, "min_sec": DIAL_MIN_SEC}
    cursor.execute(LEAD_CALLS_SQL, params)
    for lead_id, calls, talks in cursor.fetchall():
        extras[str(lead_id)].update(calls=int(calls or 0), talks=int(talks or 0))
    main = main_tab_key(groups)
    cursor.execute(LEAD_LAST_MAIN_SQL, params)
    for lead_id, name, subtype in cursor.fetchall():
        extras[str(lead_id)]["tabs"][main] = outcome_text(name, subtype)
    known = {f"tab:{g['key']}" for g in groups}
    cursor.execute(LEAD_LAST_TABS_SQL, params)
    for lead_id, key, name, subtype in cursor.fetchall():
        column = f"tab:{key}"
        if column != main and column in known:
            extras[str(lead_id)]["tabs"][column] = outcome_text(name, subtype)
    cursor.execute(LEAD_LAST_COMMENT_SQL, params)
    for lead_id, comment in cursor.fetchall():
        extras[str(lead_id)]["comment"] = comment or ""
    return extras


DRIVER_TEXT_COLUMNS = ("driver_id", "iin")


def driver_columns(groups):
    return ([("driver", "Водитель", 30), ("driver_id", "ID водителя", 36), ("iin", "ИИН", 15), ("phone", "Номер", 17),
             ("park", "Парк", 26), ("city", "Город", 14), ("file", "Файл базы", 30), ("stage", "Этап", 24),
             ("trips", "Поездок", 9), ("reached_at", "Добрал цель", 17), ("provider", "Провайдер ЭДО", 16),
             ("sapar_at", "Перешёл на Sapar", 17), ("calls", "Звонков", 9),
             ("talks", f"Разговоров от {DIAL_MIN_SEC} с", 12), ("last_call_at", "Последний звонок", 17),
             ("last_operator", "Кто звонил последним", 26), ("last_result", "Результат последнего звонка", 20)]
            + tab_columns(groups)
            + [("comment", "Последний комментарий", 44), ("due_at", "Срок", 17), ("due_kind", "Что по сроку", 11),
               ("due_owner", "Чей срок", 26), ("promised_at", "Обещал начать ездить", 17),
               ("success_operator", "Успешка за поездки", 26), ("sapar_operator", "Успешка за Sapar", 26),
               ("open_operator", "Сейчас в списке у", 26)])


def driver_from_raw(raw, extras, groups):
    """Водитель базы словарём. raw — колонки строки журнала по именам (service._JOURNAL_COLUMNS: этап — уже по правилам
    журнала), extras — lead_extras этого водителя."""
    extras = extras or {"calls": 0, "talks": 0, "tabs": {}, "comment": ""}
    stage = raw.get("stage") or ""
    last_result = ""
    if raw.get("last_call_at") is not None:
        last_result = service.attempt_outcome(raw.get("last_call_state") or "", raw.get("last_disposition") or "",
                                              raw.get("last_billsec"), raw.get("last_auto_hangup") or "",
                                              raw.get("last_talk_detected"), cancelled=bool(raw.get("last_cancelled")))
    provider = activation.provider_label(raw.get("edm_provider"), raw.get("edm_source"))
    if provider.startswith("ЭДО: "):
        provider = provider[len("ЭДО: "):]
    due_kind = raw.get("due_kind") or ""
    return {
        "driver": raw.get("full_name") or "",
        "driver_id": raw.get("driver_id") or "",
        "iin": raw.get("iin") or "",
        "phone": service.mask_phone(raw.get("phone_norm")),
        "park": raw.get("park_name") or "",
        "city": raw.get("city") or "",
        "file": raw.get("first_file") or "",
        "stage": service.ACTIVATION_LEAD_STAGES.get(stage, stage),
        "trips": raw.get("trips_total"),
        "reached_at": calls_export._local(raw.get("signed_at")),
        "provider": provider,
        "sapar_at": calls_export._local(raw.get("sapar_at")),
        "calls": extras["calls"],
        "talks": extras["talks"],
        "last_call_at": calls_export._local(raw.get("last_call_at")),
        "last_operator": raw.get("last_call_operator_name") or "",
        "last_result": calls_export.RESULT_LABELS.get(last_result, last_result) if raw.get("last_call_at") else "",
        "tabs": dict(extras["tabs"]),
        "comment": extras["comment"],
        # Срок — пока он ведёт водителя (перезвон или дожим к своему оператору).
        "due_at": calls_export._local(raw.get("owner_call_at")) if due_kind else None,
        "due_kind": DUE_LABELS.get(due_kind, ""),
        "due_owner": (raw.get("owner_operator_name") or "") if due_kind else "",
        "promised_at": calls_export._local(raw.get("promised_online_at")),
        "success_operator": (raw.get("success_operator_name") or "") if raw.get("success_attempt_id") else "",
        "sapar_operator": (raw.get("sapar_operator_name") or "") if raw.get("sapar_attempt_id") else "",
        "open_operator": raw.get("open_operator_name") or "",
    }


def _driver_cells(sheet, driver, columns):
    cells = []
    for key, _title, _width in columns:
        if key in ("reached_at", "sapar_at", "last_call_at", "due_at", "promised_at"):
            cell = _moment(sheet, driver[key])
        elif key in ("trips", "calls", "talks"):
            cell = _number(sheet, driver[key])
        elif key in DRIVER_TEXT_COLUMNS:
            cell = calls_export._text(sheet, driver[key], keep_format=True)
        elif key.startswith("tab:"):
            cell = calls_export._text(sheet, driver["tabs"].get(key, ""))
        else:
            cell = calls_export._text(sheet, driver[key])
        cells.append(cell)
    return cells


def _base_context(department, period, goal, generated_at, generated_by, written, groups):
    tabs = ", ".join(f"«{g['name']}»" for g in groups) if groups else ""
    return [
        (f"{SECTION_TITLE} — водители базы", None),
        ("", None),
        ("Обзвон", department or "—"),
        ("Месяц базы", month_label(period)),
        ("Цель по поездкам", goal),
        ("Собрано", generated_at.strftime("%d.%m.%Y %H:%M") + " (Алматы)"),
        ("Собрал", generated_by or "—"),
        ("Водителей", written),
        ("", None),
        ("Как читать", None),
        ("Этап", "Где водитель сейчас — как в журнале раздела: в очереди, у оператора, ждёт повтора, перезвон назначен, "
                 "обещал ездить — дожать, дозвонились, не дозвонились, исключён, добрал поездки."),
        ("Поездок", "Завершённых поездок за всё время — по последней проверке CRM; пока CRM не проверяла — из файла."),
        ("Добрал цель", "Когда проверка увидела, что водитель добрал цель по поездкам."),
        ("Провайдер ЭДО", "По последнему, что известно: карточка кабинета Fleet или файл базы. «нет» — провайдера нет, "
                          "«не знаем» — ещё не проверяли."),
        ("Звонков", "Все звонки водителю, кроме отменённых до ответа."),
        (f"Разговоров от {DIAL_MIN_SEC} с", f"Разговоры не короче {DIAL_MIN_SEC} с — только они дают успешку."),
        ("Итоги", (f"Последний итог, выбранный на вкладке ({tabs}): " if tabs else "Последний итог оператора: ")
         + "звонок без итога (например недозвон) его не стирает. Тип итога — через точку."),
        ("Срок", "Когда водитель вернётся к своему оператору: «перезвон» — назначенный перезвон, «дожать» — после "
                 "обещанного времени, если поездок не прибавилось. «Чей срок» — у какого оператора."),
        ("Успешки", f"Оператор, которому засчитана успешка: за поездки — последний разговор от {DIAL_MIN_SEC} с до "
                    "того, как водитель добрал цель; за Sapar — последний такой разговор до перехода на Sapar."),
        ("Сейчас в списке у", "У кого водитель в открытом списке прямо сейчас."),
        ("Номер", "Только последние четыре цифры, как в журнале раздела. ИИН и ID водителя — полностью."),
        ("Тестовые номера", "Водители с номерами из «Реестра тестовых номеров» в файл не входят."),
    ]


def build_base_workbook(drivers, *, groups, department, period, goal, generated_by="", generated_at=None,
                        text_warning_patch=None, check=None):
    """drivers — итерируемое водителей (driver_from_raw). → (BytesIO, водителей). check — проверка обзвона (подписи цели,
    check_titles)."""
    generated_at = generated_at or datetime.now(service.PERIOD_TZ)
    groups = list(groups or [])
    columns = retitle_columns(driver_columns(groups), check)
    workbook = Workbook(write_only=True)
    drivers_sheet = workbook.create_sheet(SHEET_DRIVERS)
    context_sheet = workbook.create_sheet(SHEET_CONTEXT)
    calls_export._header(drivers_sheet, [title for _k, title, _w in columns], [width for _k, _t, width in columns])
    written = 0
    for driver in drivers:
        drivers_sheet.append(_driver_cells(drivers_sheet, driver, columns))
        written += 1
    if written:
        drivers_sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{written + 1}"
    _context(context_sheet, retitle_context(
        _base_context(department, period, goal, generated_at, generated_by, written, groups), check))
    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)
    return _patched(stream, written, text_warning_patch, columns, DRIVER_TEXT_COLUMNS), written
