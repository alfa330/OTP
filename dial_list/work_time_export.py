# -*- coding: utf-8 -*-
"""Время на обзвоне раздела «Удаленный КЦ» — книга Excel (владелец, 17.12.2026: «такой же отчет можно было выгрузить на
сайте с возможностью выбора отдела»). Правило счёта и запросы — work_time.py; здесь только листы:

    «Итоги»        отработано, из чего сложилось, что не вошло, звонки и средний разговор — по месяцам периода и всего;
                   выбраны все отделы — ещё и строка на отдел; внизу «Как считали»;
    «Операторы»    строка на человека (переведённый посреди периода — по строке в каждом отделе), больше часов — выше;
    «По дням»      сетка «человек × день», часы;
    «Детализация»  строка на человека и день: смена по графику, когда начал и закончил, куда ушло время.

Строка «Итого» стоит НАД шапкой и считается формулой SUBTOTAL: отфильтровали людей или отдел — итог их. Формулы пишутся
вместе со значением (xlsxwriter), поэтому числа видны и там, где книгу не пересчитывают: в защищённом просмотре
скачанного файла, в просмотре на телефоне и в Telegram. openpyxl значения формулы не пишет — там были бы пустые клетки.

Время — долей суток с форматом «часы:минуты»: складывается и умножается на ставку. Меньше минуты показывается пустой
клеткой, но в итог входит. Текст — только write_string: имя, которое начинается с «=», формулой не станет.
"""
from collections import Counter
from datetime import date
from io import BytesIO

import xlsxwriter

from . import calls_export, work_time

SHEET_TOTALS, SHEET_OPERATORS, SHEET_DAYS, SHEET_DETAILS = "Итоги", "Операторы", "По дням", "Детализация"
TITLE = "Время на обзвоне подписания"
ALL_DEPARTMENTS = "Все отделы"
MONTHS_RU = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь",
             "Декабрь")
# С этого дня телефон удалённого КЦ за 3 минуты без звонка уходит в «Офлайн» (service.IDLE_OFFLINE_ENV).
IDLE_RULE_SINCE = date(2026, 11, 16)

HEADER_COLOR, TOTAL_COLOR, LINE_COLOR = "#1F2937", "#F1F5F9", "#E2E8F0"
# Виды клеток: формат числа. hm — «1314:08», ms — «1:35», clock — время суток.
NUMBER_FORMATS = {"text": "General", "int": "#,##0;;", "dec": "0.0;;", "hm": '[<0.000694]"";[h]:mm', "ms": "[m]:ss;;",
                  "clock": "hh:mm", "day": "dd.mm.yyyy"}
TOTAL_ROW, HEADER_ROW, FIRST_ROW = 2, 3, 4  # с нуля: «Итого», шапка, первая строка данных


# ── имена ───────────────────────────────────────────────────────────────────

def short_department(name):
    """«СЗоВ — Служба заботы о водителях» → «СЗоВ»: в подписи и в имени файла хватает короткого."""
    text = " ".join(str(name or "").split())
    for dash in (" — ", " – ", " - "):
        text = text.split(dash)[0]
    return text.strip()


def report_filename(day_from, day_to, home=""):
    """«Время на обзвоне 01.11.2026 — 16.12.2026.xlsx», у отдела — «Время на обзвоне, СЗоВ 01.11.2026 — ….xlsx». Имя
    скачанного ставит сайт (Content-Disposition через CORS ему не виден) — то же правило в workTimeExport.js."""
    short = " ".join("".join(" " if ch in '\\/:*?"<>|' else ch for ch in short_department(home)).split())
    return f"Время на обзвоне{', ' + short if short else ''} {calls_export.period_label(day_from, day_to)}.xlsx"


def person_labels(people):
    """Подписи людей: СВ помечен; у полных тёзок — номер учётки, иначе две строки отчёта не различить."""
    names = Counter(name for name, _id in {(p.name, p.operator_id) for p in people})
    labels = {}
    for person in people:
        label = person.name or f"№{person.operator_id}"
        if names[person.name] > 1:
            label = f"{label} · №{person.operator_id}"
        labels[person.operator_id] = label + (" (СВ)" if person.role in work_time.SUPERVISOR_ROLES else "")
    return labels


def _months(rows):
    """Месяцы периода, в которых звонили, — [((год, месяц), подпись)]; год — только когда их в отчёте два."""
    keys = sorted({(r["day"].year, r["day"].month) for r in rows})
    many_years = len({year for year, _month in keys}) > 1
    return [((year, month), MONTHS_RU[month - 1] + (f" {year}" if many_years else "")) for year, month in keys]


def _sum(rows):
    """Сложить дни: время, штуки и сколько дней."""
    total = dict.fromkeys(work_time.SPENT + work_time.COUNTS, 0)
    for row in rows:
        for key in total:
            total[key] += row[key]
    total["days"] = len(rows)
    total["other_status"] = total["training"] + total["tech"] + total["offline"]
    return total


# ── клетки ──────────────────────────────────────────────────────────────────

class _Formats:
    def __init__(self, book):
        self.book, self.made = book, {}

    def __call__(self, kind="text", place="cell", **extra):
        key = (kind, place, tuple(sorted(extra.items())))
        if key not in self.made:
            look = {"num_format": NUMBER_FORMATS[kind], "valign": "top"}
            if place == "header":
                look = {"bold": True, "font_color": "#FFFFFF", "bg_color": HEADER_COLOR, "align": "center",
                        "valign": "vcenter", "text_wrap": True}
                if kind == "day":
                    look["num_format"] = "dd.mm"
            elif place == "total":
                look.update(bold=True, bg_color=TOTAL_COLOR)
            elif place == "cell":
                look.update(bottom=1, bottom_color=LINE_COLOR)
            look.update(extra)
            self.made[key] = self.book.add_format(look)
        return self.made[key]


def _value(kind, value):
    """Значение клетки: время — долей суток, остальное как есть."""
    return (value or 0) / work_time.DAY_SEC if kind in ("hm", "ms", "clock") else (value or 0)


def _ratio(top, bottom):
    return top / bottom if bottom else 0


class Column:
    """Колонка таблицы. value(строка) — секунды для времени, штуки для чисел. Итог: sum — складывается; ratio —
    (числитель, знаменатель, множитель) по ключам соседних колонок, и в строке, и в итоге."""

    def __init__(self, key, title, width, kind="hm", value=None, ratio=None, total=True, **look):
        self.key, self.title, self.width, self.kind = key, title, width, kind
        self.value = value or (lambda row: row[key])
        self.ratio, self.total, self.look = ratio, total and kind not in ("text", "clock", "day"), look

    def of(self, row, by_key):
        if self.ratio is None:
            return self.value(row)
        top, bottom, factor = self.ratio
        return _ratio(by_key[top].of(row, by_key), by_key[bottom].of(row, by_key)) * factor


def _write(sheet, row, col, kind, value, look):
    if kind == "text":
        if value:
            sheet.write_string(row, col, str(value), look)
        else:
            sheet.write_blank(row, col, None, look)
    elif kind == "day":
        sheet.write_datetime(row, col, value, look)
    else:
        sheet.write_number(row, col, _value(kind, value), look)


def _cell(row, col):
    return xlsxwriter.utility.xl_rowcol_to_cell(row, col)


def _table(book, name, columns, rows, formats, title, subtitle, frozen):
    """Лист-таблица: название, «Итого» над шапкой, шапка с фильтром, строки."""
    sheet = book.add_worksheet(name)
    sheet.hide_gridlines(2)
    sheet.write_string(0, 0, title, formats("text", "title", bold=True, font_size=14))
    sheet.write_string(1, 0, subtitle, formats("text", "note", font_color="#64748B"))
    by_key = {column.key: column for column in columns}
    place = {column.key: index for index, column in enumerate(columns)}
    last_row = FIRST_ROW + len(rows) - 1
    sheet.set_row(HEADER_ROW, 48)
    for col, column in enumerate(columns):
        sheet.set_column(col, col, column.width)
        if isinstance(column.title, date):  # «По дням»: шапка — настоящая дата
            sheet.write_datetime(HEADER_ROW, col, column.title, formats("day", "header"))
        else:
            sheet.write_string(HEADER_ROW, col, column.title, formats("text", "header"))
        look = formats(column.kind if column.total else "text", "total")
        if col == 0:
            sheet.write_string(TOTAL_ROW, col, "Итого", look)
        elif not column.total:
            sheet.write_blank(TOTAL_ROW, col, None, look)
        elif column.ratio is None:
            area = f"{_cell(FIRST_ROW, col)}:{_cell(last_row, col)}"
            total = sum(column.of(row, by_key) for row in rows)
            sheet.write_formula(TOTAL_ROW, col, f"=SUBTOTAL(109,{area})", look, _value(column.kind, total))
        else:
            top, bottom, factor = column.ratio
            total = _ratio(sum(by_key[top].of(row, by_key) for row in rows),
                           sum(by_key[bottom].of(row, by_key) for row in rows)) * factor
            # Время в клетках — доли суток, поэтому «в час» и «в часах» делятся ещё на сутки.
            scale = {("int", "hm"): "/24", ("hm", "int"): "", ("ms", "int"): ""}.get(
                (by_key[top].kind, by_key[bottom].kind), "")
            sheet.write_formula(TOTAL_ROW, col,
                                f"=IFERROR({_cell(TOTAL_ROW, place[top])}/{_cell(TOTAL_ROW, place[bottom])}{scale},0)",
                                look, _value(column.kind, total))
    for index, row in enumerate(rows, start=FIRST_ROW):
        for col, column in enumerate(columns):
            _write(sheet, index, col, column.kind, column.of(row, by_key), formats(column.kind, "cell", **column.look))
    sheet.autofilter(HEADER_ROW, 0, last_row, len(columns) - 1)
    sheet.freeze_panes(FIRST_ROW, frozen)
    sheet.set_landscape()
    sheet.set_paper(9)
    sheet.fit_to_pages(1, 0)
    sheet.repeat_rows(HEADER_ROW)
    return sheet


# ── листы ───────────────────────────────────────────────────────────────────

def _shift_text(shifts):
    def clock(sec):
        return f"{sec // 3600 % 24:02d}:{sec % 3600 // 60:02d}"
    return ", ".join(f"{clock(a)}–{clock(b)}" for a, b in shifts) or "нет в графике"


def _department_column(shown):
    return [Column("department", "Отдел", 16, "text", lambda r: r["department"])] if shown else []


def _details(rows, with_department):
    return [
        Column("day", "Дата", 11, "day"),
        Column("label", "Оператор", 34, "text"),
        *_department_column(with_department),
        Column("shift", "Смена по графику", 26, "text", lambda r: _shift_text(r["shifts"]), text_wrap=True),
        Column("start", "Начал", 8, "clock"),
        Column("end", "Закончил", 10, "clock"),
        Column("work", "Отработано", 12, bold=True),
        Column("in_calls", "В звонках", 10),
        Column("talk", "Из них разговор", 10),
        Column("pauses", "Паузы до 3 мин", 10, value=lambda r: r["work"] - r["in_calls"]),
        Column("idle", "Простой", 10),
        Column("break", "Перерыв", 10),
        Column("other", "Тренинг, тех. причина", 11, value=lambda r: r["training"] + r["tech"]),
        Column("offline", "Офлайн", 9),
        Column("away", "Не на обзвоне", 10),
        Column("outside_shift", "Вне смены", 9),
        Column("calls", "Звонков", 10, "int"),
        Column("answered", "Ответили", 10, "int"),
        Column("dials", "Дозвонов", 11, "int"),
        Column("average", "Средний разговор", 10, "ms", ratio=("talk", "answered", 1)),
    ]


def _operators(months, with_department):
    by_month = []
    if len(months) > 1:
        for key, label in months:
            by_month += [Column(("days", key), f"{label}, дней", 9, "int", lambda r, k=key: r["months"][k]["days"]),
                         Column(("work", key), f"{label}, отработано", 12, "hm",
                                lambda r, k=key: r["months"][k]["work"])]
    columns = [
        Column("label", "Оператор", 34, "text"),
        *_department_column(with_department),
        *by_month,
        Column("days", "Всего дней" if by_month else "Дней", 8, "int"),
        Column("work", "Всего отработано" if by_month else "Отработано", 12, bold=True),
        Column("hours", "То же в часах", 9, "dec", lambda r: r["work"] / 3600),
        Column("per_day", "В среднем за день", 10, ratio=("work", "days", 1)),
        Column("in_calls", "В звонках", 10),
        Column("talk", "Из них разговор", 10),
        Column("pauses", "Паузы до 3 мин", 10, value=lambda r: r["work"] - r["in_calls"]),
        Column("idle", "Простой", 10),
        Column("break", "Перерыв", 10),
        Column("calls", "Звонков", 10, "int"),
        Column("per_hour", "Звонков в час", 9, "dec", ratio=("calls", "work", 3600)),
        Column("dials", "Дозвонов", 10, "int"),
        Column("answered", "Ответили", 10, "int"),
        Column("average", "Средний разговор", 10, "ms", ratio=("talk", "answered", 1), bold=True),
    ]
    if by_month:
        for key, label in months:
            # Средний разговор месяца — ещё и сам по себе: итог считается по своим слагаемым, а не средним средних.
            columns += [Column(("average", key), f"Средний, {label.lower()}", 10, "ms",
                               lambda r, k=key: _ratio(r["months"][k]["talk"], r["months"][k]["answered"]), total=False)]
    return columns


def _days(rows, months, with_department):
    columns = [Column("label", "Оператор", 34, "text"), *_department_column(with_department)]
    for key, label in months:
        for day in sorted({r["day"] for r in rows if (r["day"].year, r["day"].month) == key}):
            columns.append(Column(day, day, 7.5, "hm", lambda r, d=day: r["by_day"].get(d, 0)))
        if len(months) > 1:
            columns.append(Column(("work", key), label, 10, "hm", lambda r, k=key: r["months"][k]["work"], bold=True,
                                  bg_color=TOTAL_COLOR))
    columns.append(Column("work", "Всего", 10, bold=True, bg_color=TOTAL_COLOR))
    return columns


SUMMARY_LINES = (
    # подпись, отступ, вид, что берём из _sum, жирная
    ("Отработано на обзвоне", 0, "hm", lambda t: t["work"], True),
    ("в звонках: набор и разговор", 1, "hm", lambda t: t["in_calls"], False),
    ("из них разговор с водителем", 2, "hm", lambda t: t["talk"], False),
    ("паузы между звонками до 3 минут", 1, "hm", lambda t: t["work"] - t["in_calls"], False),
    ("Не вошло: простой — дольше 3 минут без звонка", 0, "hm", lambda t: t["idle"], False),
    ("Не вошло: перерыв", 0, "hm", lambda t: t["break"], False),
    ("Не вошло: тренинг, тех. причина, «Офлайн»", 0, "hm", lambda t: t["other_status"], False),
    ("Из отработанного — вне смены по графику", 0, "hm", lambda t: t["outside_shift"], False),
    ("Операторов", 0, "int", lambda t: t["people"], False),
    ("Звонков", 0, "int", lambda t: t["calls"], False),
    ("Ответили, звонков", 0, "int", lambda t: t["answered"], False),
    ("Средний разговор на звонок, где ответили (мин:сек)", 0, "ms", lambda t: _ratio(t["talk"], t["answered"]), True),
    (f"Дозвонов (водителей, разговор от {work_time.DIAL_MIN_SEC} секунд)", 0, "int", lambda t: t["dials"], False),
)


def _people_sum(rows):
    return dict(_sum(rows), people=len({r["person"].operator_id for r in rows}))


def _notes(day_from, generated_at, generated_by):
    minutes = work_time.PAUSE_MAX_SEC // 60
    notes = [f"Отработано — от «Позвонить» до конца звонка плюс паузы в «Исходе» или «Активном» до {minutes} минут подряд. "
             f"Граница — как правило телефона: {minutes} минуты без звонка — «Офлайн»."]
    if day_from <= IDLE_RULE_SINCE:
        notes.append(f"До {IDLE_RULE_SINCE:%d.%m.%Y} телефон за простой не выбрасывал — простоя в те дни больше.")
    notes += [
        "Простой, перерыв, тренинг и «Офлайн» — между первым и последним звонком дня. «Не на обзвоне» — в это время "
        "человек работал в Oktell, звонил по другому обзвону или телефон был закрыт.",
        "«Вне смены» — звонили, когда смены в графике не было. В «Учёт часов» это время не попадает.",
        "Средний разговор — весь разговор ÷ звонки, где ответили. Дозвон — водитель один раз, как в «Детализации».",
        "Отдел — группа сотрудника в день звонка. Звонки «Обзвона СЗоК» сюда не входят.",
        f"Собрано {generated_at:%d.%m.%Y %H:%M} (Алматы){', ' + generated_by if generated_by else ''}.",
    ]
    return notes


def _summary(book, rows, months, formats, subtitle, notes, departments):
    sheet = book.add_worksheet(SHEET_TOTALS)
    sheet.hide_gridlines(2)
    sheet.write_string(0, 0, TITLE, formats("text", "title", bold=True, font_size=14))
    sheet.write_string(1, 0, subtitle, formats("text", "note", font_color="#64748B"))
    parts = [(label, _people_sum([r for r in rows if (r["day"].year, r["day"].month) == key]))
             for key, label in months] if len(months) > 1 else []
    parts.append(("Всего", _people_sum(rows)))
    last_col = max(len(parts), 5 if len(departments) > 1 else 3)
    sheet.set_column(0, 0, 58)
    sheet.set_column(1, last_col, 13)
    line = 3
    sheet.set_row(line, 24)
    for col, text in enumerate(["Показатель"] + [label for label, _total in parts]):
        sheet.write_string(line, col, text, formats("text", "header"))
    for label, indent, kind, take, strong in SUMMARY_LINES:
        line += 1
        place = "total" if strong else "cell"
        sheet.write_string(line, 0, label, formats("text", place, indent=indent) if indent else formats("text", place))
        for col, (_label, total) in enumerate(parts, start=1):
            _write(sheet, line, col, kind, take(total), formats(kind, place))
    if len(departments) > 1:
        line += 2
        sheet.set_row(line, 34)  # «Средний разговор» — в две строки
        for col, text in enumerate(("Отдел", "Операторов", "Отработано", "Звонков", "Ответили", "Средний разговор")):
            sheet.write_string(line, col, text, formats("text", "header"))
        for name, total in departments:
            line += 1
            _write(sheet, line, 0, "text", name, formats("text", "cell"))
            for col, (kind, value) in enumerate((
                    ("int", total["people"]), ("hm", total["work"]), ("int", total["calls"]), ("int", total["answered"]),
                    ("ms", _ratio(total["talk"], total["answered"]))), start=1):
                _write(sheet, line, col, kind, value, formats(kind, "cell"))
    line += 2
    sheet.write_string(line, 0, "Как считали", formats("text", "title", bold=True))
    line_chars = int((58 + 13 * last_col) * 1.15)  # буква уже цифры, по которой Excel меряет ширину
    for note in notes:
        line += 1
        sheet.merge_range(line, 0, line, last_col, note, formats("text", "note", text_wrap=True))
        sheet.set_row(line, 15.5 * (1 + len(note) // line_chars))
    sheet.set_paper(9)
    sheet.fit_to_pages(1, 0)


# ── книга ───────────────────────────────────────────────────────────────────

def build_workbook(rows, *, day_from, day_to, home="", groups=None, selected_operators=0, generated_by="",
                   generated_at=None):
    """Строки дней (work_time.person_days) → (поток xlsx, строк). home — выбранный отдел ('' — все), groups — названия
    групп главы «Регионов», selected_operators — сколько сотрудников выбрали поимённо (0 — всех)."""
    rows = list(rows)
    if not rows:
        return None, 0
    labels = person_labels([r["person"] for r in rows])
    for row in rows:
        row["label"] = labels[row["person"].operator_id]
        row["department"] = short_department(row["person"].department) or "Без отдела"
    rows.sort(key=lambda r: (r["label"].lower(), r["person"].operator_id, r["day"]))
    months = _months(rows)

    by_person, by_department = {}, {}
    for row in rows:
        by_person.setdefault(id(row["person"]), []).append(row)
        by_department.setdefault((row["person"].department_id, row["department"]), []).append(row)
    people = []
    for own in by_person.values():
        people.append({**_sum(own), "label": own[0]["label"], "department": own[0]["department"],
                       "by_day": {r["day"]: r["work"] for r in own},
                       "months": {key: _sum([r for r in own if (r["day"].year, r["day"].month) == key])
                                  for key, _label in months}})
    people.sort(key=lambda p: (-p["work"], p["label"].lower()))
    departments = sorted(((name, _people_sum(own)) for (_id, name), own in by_department.items()),
                         key=lambda d: (-d[1]["work"], d[0].lower()))
    several = len(departments) > 1

    scope = ", ".join(groups) if groups else (home or ALL_DEPARTMENTS)
    subtitle = f"{scope} · {calls_export.period_label(day_from, day_to)}"
    if selected_operators:
        subtitle += f" · выбрано сотрудников: {selected_operators}"
    generated_at = generated_at or work_time.local_now()

    stream = BytesIO()
    book = xlsxwriter.Workbook(stream, {"in_memory": True, "strings_to_formulas": False, "strings_to_numbers": False,
                                        "strings_to_urls": False})
    formats = _Formats(book)
    _summary(book, rows, months, formats, subtitle, _notes(day_from, generated_at, generated_by), departments)
    _table(book, SHEET_OPERATORS, _operators(months, several), people, formats, "Операторы на обзвоне", subtitle, 1)
    _table(book, SHEET_DAYS, _days(rows, months, several), people, formats, "Отработано по дням", subtitle, 1)
    _table(book, SHEET_DETAILS, _details(rows, several), rows, formats, "Детализация: оператор и день", subtitle, 2)
    book.close()
    stream.seek(0)
    return stream, len(rows)
