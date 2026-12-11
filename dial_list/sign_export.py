# -*- coding: utf-8 -*-
"""«Детальный отчёт по подписанию» — Excel из вкладки «Аналитика» раздела «Удаленный КЦ» (владелец, 11.12.2026:
«в разделе аналитика под аналитикой подписания нужно добавить скачивание детального отчёта по подписанию»).

Блок «Документы за <месяц>» показывает, сколько водителей базы месяца в каком состоянии подписания; файл — то же по
каждому водителю. Листы:

    «Водители»    строка на водителя базы месяца: кто он (ФИО, ИИН, ID, номер маской, город); статус документов — той
                  же группировкой, что строки блока «Документы» (фильтр по статусу даёт ровно число блока); что Sapar
                  говорит о каждом документе; когда подписал и кому успешка; звонки — сколько, последний, итог и
                  комментарий оператора; этап обзвона; когда Sapar последний раз ответил; файл базы и заметка;
    «По городам»  то же, что картинка «Подписание водителей по городам» в Telegram, на момент выгрузки (тот же запрос
                  sign_report.collect/build): всего, подписали (в том числе «на проверке у Яндекса»), не подписали, доли;
    «Контекст»    отдел, месяц базы и документов, кто и когда собрал, итоги по статусам, как читать колонки.

Состав — база месяца, как в «Аналитике» и журнале (month_base: исключённый не из списка месяца в базу не входит), без
«Реестра тестовых номеров». Строки — запросом журнала руководителя (service._JOURNAL_BASE_SQL): этап, последний звонок
и успешка — теми же правилами, что экран. Картинка в Telegram строится строго по списку месяца («Города по ИИН»): если
в базе есть водители не из списка, у листа «Водители» появляется колонка «В отчёте по городам» — она объясняет
разницу между листами.

Соглашения — как у детализации звонков (calls_export.py): номер водителя — только маской, ИИН и ID — полностью; книга
пишется потоково (write_only), строки идут из базы порциями одного запроса — база месяца бывает в десятки тысяч
водителей (декабрь 2026 — 40 тыс.), а обычная книга на большом объёме уже роняла под по памяти (выгрузка «Провайдера
ЭДО» №65, 28.11.2026 — fleet_edm/report.py); зелёный уголок «Число сохранено как текст» у ИИН и ID гасит функция,
пришедшая аргументом (ручка отдаёт потоковую fleet_edm.report.suppress_text_warning, не функцию монолита: та
разворачивает лист в строку).
"""
import json
from datetime import date, datetime
from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.utils import get_column_letter

from crm import sapar as sapar_api
from test_numbers import keys as test_keys

from . import calls_export, month_base, service, signing

FETCH_CHUNK = calls_export.FETCH_CHUNK
TALK_MIN_SEC = signing.SUCCESS_MIN_BILLSEC

SECTION_TITLE = "Удаленный КЦ"
REPORT_TITLE = "Детальный отчёт по подписанию"
NOT_REMOTE_CC = "Детальный отчёт по подписанию есть только в разделе «Удаленный КЦ»"
BASE_EMPTY = "В базе этого месяца водителей нет"

SHEET_DRIVERS = "Водители"
SHEET_CITIES = "По городам"
SHEET_CONTEXT = calls_export.SHEET_CONTEXT

MOMENT_FORMAT = "DD.MM.YYYY HH:MM"
SHARE_FORMAT = calls_export.CONVERSION_FORMAT

# Статус водителя — строки блока «Документы» «Аналитики» (analytics._TOTALS_SQL, SIGN_BREAKDOWN в signStatus.js):
# «не сформированы» и «отклонены» блок считает «Не подписали» — так же и здесь, а что именно с документами, говорит
# колонка «Документы». Порядок — порядок строк блока.
CARD_ROWS = (
    (signing.SIGNED, "Подписали"),
    (signing.PROCESSING, "На проверке у Яндекса"),
    (signing.UNSIGNED, "Не подписали"),
    (signing.EXPIRED, "Срок подписания истёк"),
    (signing.NO_DOCS, "Документы не поступили"),
    (signing.NOT_CHECKED, "Ещё не проверяли"),
    (signing.NO_IIN, "Нет ИИН"),
)
_CARD_KEY = {signing.NOT_FORMED: signing.UNSIGNED, signing.REJECTED: signing.UNSIGNED}

# Кому досталось подписание (как строки плитки «Успешки» и карточки водителя): оператору — его имя; без разговора от
# TALK_MIN_SEC с до подписи — «сам» (до загрузки водителя в базу месяца или после); подписал во время звонка — решение
# по успешке ждёт его конца.
SELF_AFTER_UPLOAD = "сам, после загрузки базы"
SELF_BEFORE_UPLOAD = "сам, до загрузки базы"
PENDING_CALL = "ждём конца звонка"

# Этап обзвона — подписи журнала (service.LEAD_STAGES): одно место правды. Этапов со сроком (перезвон, дожим) у
# удалённого КЦ нет, но и встретив их, файл скажет словами Тез, а не кодом.
STAGE_LABELS = dict(service.TEZ_LEAD_STAGES, **service.LEAD_STAGES)

# key, заголовок, ширина. Порядок — как читают: кто водитель, что с документами, кому успешка, что было в обзвоне;
# служебное — в конце.
COLUMNS = (
    ("driver", "Водитель", 30),
    ("iin", "ИИН", 15),
    ("driver_ids", "ID водителя", 38),
    ("phone", "Номер", 17),
    ("city", "Город", 16),
    ("status", "Статус", 22),
    ("documents", "Документы", 44),
    ("signed_at", "Подписал", 17),
    ("success", "Успешка", 26),
    ("calls", "Звонков", 9),
    ("talks", f"Разговоров от {TALK_MIN_SEC} с", 12),
    ("last_call_at", "Последний звонок", 17),
    ("last_operator", "Кто звонил последним", 26),
    ("last_result", "Результат последнего звонка", 20),
    ("outcome", "Итог оператора", 30),
    ("comment", "Комментарий оператора", 44),
    ("stage", "Этап обзвона", 20),
    ("checked_at", "Проверено в Sapar", 17),
    ("file", "Файл базы", 30),
    ("note", "Заметка", 36),
)
# Есть водители базы не из списка месяца — колонка в конце (columns()).
IN_REPORT_COLUMN = ("in_report", "В отчёте по городам", 12)
# Цифрами, но текстом: у ИИН числом пропал бы ведущий ноль, ID — код, а не число.
TEXT_COLUMNS = ("iin", "driver_ids")
MOMENT_COLUMNS = ("signed_at", "last_call_at", "checked_at")
NUMBER_COLUMNS = ("calls", "talks")

CITY_COLUMNS = (
    ("Город", 26),
    ("Всего", 10),
    ("Подписали", 12),
    ("Не подписали", 13),
    ("Доля подписавших", 13),
    ("Доля не подписавших", 13),
)

MONTHS = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь",
          "Декабрь")


def month_label(period):
    """date первого дня → «Декабрь 2026» (как monthLabel сайта)."""
    return f"{MONTHS[period.month - 1]} {period.year}"


def doc_month(period):
    """Месяц документов базы месяца `period` (документы приходят в следующем месяце) — date первого дня."""
    month, year = signing.doc_month_for(period)
    return date(year, month, 1)


def report_filename(period):
    """«Детальный отчёт по подписанию Декабрь 2026.xlsx». Имя скачанного ставит сайт (callsExport.js:
    signExportFileName) — Content-Disposition через CORS ему не виден."""
    return f"{REPORT_TITLE} {month_label(period)}.xlsx"


def columns(with_report_column=False):
    return COLUMNS + ((IN_REPORT_COLUMN,) if with_report_column else ())


# ── запрос ──────────────────────────────────────────────────────────────────
# Водители базы месяца — строками журнала руководителя (service._JOURNAL_BASE_SQL, CTE base: этап, последний звонок,
# успешка) и тем, чего у журнала нет: звонки и разговоры водителя, последний ВЫБРАННЫЙ итог (звонок без итога, например
# недозвон, его не стирает — как выгрузка базы «Активации») и последний комментарий, документы Sapar, ID водителя,
# список месяца. Попытки базы месяца читаются одним проходом (att), а не подзапросом на каждого водителя.
_TAIL_SQL = """,
    att AS (
        SELECT a.lead_id, t.id, t.requested_at, t.cancelled, t.outcome_id, t.outcome_subtype_id,
               COALESCE(t.operator_comment, '') AS operator_comment,
               (""" + service.dialog_talk_sql("t") + """) AS talked
        FROM base b
        JOIN dial_list_assignments a ON a.lead_id = b.id
        JOIN dial_list_attempts t ON t.assignment_id = a.id
    ),
    calls AS (
        SELECT lead_id, COUNT(*) FILTER (WHERE NOT cancelled) AS calls, COUNT(*) FILTER (WHERE talked) AS talks
        FROM att GROUP BY lead_id
    ),
    chosen AS (
        SELECT DISTINCT ON (lead_id) lead_id, outcome_id, outcome_subtype_id
        FROM att WHERE outcome_id IS NOT NULL
        ORDER BY lead_id, requested_at DESC, id DESC
    ),
    remark AS (
        SELECT DISTINCT ON (lead_id) lead_id, operator_comment
        FROM att WHERE operator_comment <> ''
        ORDER BY lead_id, requested_at DESC, id DESC
    )
    SELECT b.id, b.full_name, b.iin, COALESCE(l.yandex_driver_ids, ''), b.phone_norm, b.city,
           b.sign_status, l.sign_docs, b.sign_checked_at, b.signed_at, b.success_attempt_id,
           b.success_operator_name, b.success_resolved_at, b.created_at,
           COALESCE(c.calls, 0), COALESCE(c.talks, 0),
           b.last_call_at, b.last_call_state, b.last_disposition, b.last_billsec, b.last_auto_hangup,
           b.last_talk_detected, b.last_cancelled, b.last_call_operator_name,
           o.name, s.name, COALESCE(r.operator_comment, ''), b.stage, COALESCE(b.first_file, ''), b.note,
           EXISTS (SELECT 1 FROM dial_list_report_roster rr
                   WHERE rr.department_id = b.department_id AND rr.period = b.period AND rr.iin = b.iin)
    FROM base b
    JOIN dial_list_leads l ON l.id = b.id
    LEFT JOIN calls c ON c.lead_id = b.id
    LEFT JOIN chosen ch ON ch.lead_id = b.id
    LEFT JOIN dial_list_outcomes o ON o.id = ch.outcome_id
    LEFT JOIN dial_list_outcome_subtypes s ON s.id = ch.outcome_subtype_id
    LEFT JOIN remark r ON r.lead_id = b.id
    ORDER BY (b.city = ''), lower(b.city), lower(b.full_name), b.created_at, b.id
"""

# База месяца — как у журнала и «Аналитики»: месяц отдела, без исключённых не из списка, без тестовых номеров.
SCOPE_SQL = ("l.department_id = %(department_id)s AND l.period = %(period)s AND " + month_base.in_month_base_sql("l")
             + " AND " + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL)

# Есть ли у месяца список (тогда картинка «по городам» — строго по нему) и сколько водителей базы не из списка.
ROSTER_SQL = """
    SELECT EXISTS (SELECT 1 FROM dial_list_report_roster r
                   WHERE r.department_id = %(department_id)s AND r.period = %(period)s),
           COUNT(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM dial_list_report_roster r
                                              WHERE r.department_id = l.department_id AND r.period = l.period
                                                AND r.iin = l.iin))
    FROM dial_list_leads l
    WHERE """ + SCOPE_SQL


def export_sql(journal_base_sql):
    """Запрос водителей: CTE журнала (service.DialListService._JOURNAL_BASE_SQL) на базе месяца + хвост _TAIL_SQL."""
    return journal_base_sql.rstrip().format(scope=SCOPE_SQL) + _TAIL_SQL


def roster_state(cursor, department_id, period):
    """(есть ли у месяца список, сколько водителей базы не из него). Без списка второе число смысла не имеет — 0."""
    cursor.execute(ROSTER_SQL, {"department_id": int(department_id), "period": period})
    row = cursor.fetchone() or (False, 0)
    has_list = bool(row[0])
    return has_list, int(row[1] or 0) if has_list else 0


# ── строка водителя ─────────────────────────────────────────────────────────

def card_key(iin, sign_status, signed_at):
    """Строка блока «Документы», куда попадает водитель (ключ CARD_ROWS); неизвестный статус Sapar — как есть."""
    code = signing.status_code(iin, sign_status, signed_at)
    return _CARD_KEY.get(code, code)


def status_label(key):
    """Статус водителя словами — как в журнале и карточке («Подписал», «Не подписал»…)."""
    return signing.SIGN_STATUS_LABELS.get(key, key or "")


def _plural(n, one, few, many):
    tail100, tail10 = abs(n) % 100, abs(n) % 10
    if 10 < tail100 < 20:
        return many
    if tail10 == 1:
        return one
    if 2 <= tail10 <= 4:
        return few
    return many


def documents_text(docs):
    """Документы водителя за месяц словами Sapar, как в карточке водителя: «3 документа: подписан ×2 · ждёт подписи
    водителя». Документов нет (не поступили, не проверяли) — пусто."""
    if isinstance(docs, str):
        try:
            docs = json.loads(docs or "[]")
        except ValueError:
            docs = []
    items = [d for d in (docs or []) if isinstance(d, dict)]
    if not items:
        return ""
    counts = {}
    for d in items:
        label = sapar_api.status_label(d.get("status"))
        counts[label] = counts.get(label, 0) + 1
    parts = [f"{label} ×{n}" if n > 1 else label for label, n in counts.items()]
    return f"{len(items)} {_plural(len(items), 'документ', 'документа', 'документов')}: {' · '.join(parts)}"


def success_text(signed_at, success_attempt_id, success_operator_name, success_resolved_at, created_at):
    """Кому досталось подписание: имя оператора / «сам, …» / «ждём конца звонка»; не подписал — пусто."""
    if signed_at is None:
        return ""
    if success_attempt_id is not None:
        return success_operator_name or "оператор"
    if success_resolved_at is None:
        return PENDING_CALL
    if created_at is not None and signed_at < created_at:
        return SELF_BEFORE_UPLOAD
    return SELF_AFTER_UPLOAD


def driver_from_row(r, seen_at=None, has_list=False):
    """Строка запроса export_sql → водитель словарём (одно место, где колонки запроса знают по номерам).
    seen_at(lead_id, stored) — точное «проверено» из памяти круга проверки (service._sign_checked_at)."""
    (lead_id, full_name, iin, driver_ids, phone_norm, city, sign_status, sign_docs, sign_checked_at, signed_at,
     success_attempt_id, success_operator_name, success_resolved_at, created_at, calls, talks,
     last_call_at, last_state, last_disposition, last_billsec, last_auto_hangup, last_talk_detected, last_cancelled,
     last_operator, outcome_name, subtype_name, comment, stage, first_file, note, in_roster) = r
    key = card_key(iin, sign_status, signed_at)
    last_result = ""
    if last_call_at is not None:
        result = service.attempt_outcome(last_state or "", last_disposition or "", last_billsec,
                                         last_auto_hangup or "", last_talk_detected, cancelled=bool(last_cancelled))
        last_result = calls_export.RESULT_LABELS.get(result, result)
    checked = seen_at(lead_id, sign_checked_at) if callable(seen_at) else sign_checked_at
    return {
        "lead_id": str(lead_id),
        "driver": full_name or "",
        "iin": iin or "",
        "driver_ids": driver_ids or "",
        "phone": service.mask_phone(phone_norm),
        "city": (city or "").strip(),
        "card": key,
        "status": status_label(key),
        "documents": documents_text(sign_docs),
        "signed_at": calls_export._local(signed_at),
        "success": success_text(signed_at, success_attempt_id, success_operator_name, success_resolved_at,
                                created_at),
        "calls": int(calls or 0),
        "talks": int(talks or 0),
        "last_call_at": calls_export._local(last_call_at),
        "last_operator": (last_operator or "") if last_call_at is not None else "",
        "last_result": last_result,
        "outcome": " · ".join(part for part in (outcome_name, subtype_name) if part),
        "comment": comment or "",
        "stage": STAGE_LABELS.get(stage, stage or ""),
        # Проверка ходит только к водителям с ИИН; у подписавшего время — последнего ответа Sapar.
        "checked_at": calls_export._local(checked) if (iin or "").strip() else None,
        "file": first_file or "",
        "note": note or "",
        # Картинка «по городам» без списка месяца — вся база; со списком — только его водители.
        "in_report": bool(in_roster) or not has_list,
    }


def iter_drivers(cursor, journal_base_sql, params, seen_at=None, has_list=False, chunk=FETCH_CHUNK):
    """Водители базы месяца по городу и ФИО — порциями ОДНОГО запроса (один снимок базы, как
    calls_export.iter_calls). params — параметры журнала: department_id, period, max_attempts, retry_hours."""
    cursor.execute(export_sql(journal_base_sql), dict(params))
    while True:
        rows = cursor.fetchmany(int(chunk))
        if not rows:
            return
        for row in rows:
            yield driver_from_row(row, seen_at=seen_at, has_list=has_list)


# ── книга ───────────────────────────────────────────────────────────────────

def _moment(sheet, value):
    if value is None:
        return None
    cell = WriteOnlyCell(sheet, value=value)
    cell.number_format = MOMENT_FORMAT
    return cell


def _driver_cells(sheet, driver, cols):
    cells = []
    for key, _title, _width in cols:
        if key in MOMENT_COLUMNS:
            cell = _moment(sheet, driver[key])
        elif key in NUMBER_COLUMNS:
            cell = WriteOnlyCell(sheet, value=int(driver[key]))
        elif key == "driver_ids":
            cell = calls_export._ids_cell(sheet, driver[key])
        elif key in TEXT_COLUMNS:
            cell = calls_export._text(sheet, driver[key], keep_format=True)
        elif key == "in_report":
            cell = calls_export._text(sheet, "да" if driver[key] else "нет")
        else:
            cell = calls_export._text(sheet, driver[key])
        cells.append(cell)
    return cells


def _city_cells(sheet, item, total_row=False):
    style = (calls_export.TOTAL_FONT, calls_export.TOTAL_FILL) if total_row else None

    def plain(value, number_format=None):
        cell = WriteOnlyCell(sheet, value=value)
        if number_format:
            cell.number_format = number_format
        if style:
            cell.font, cell.fill = style
        return cell

    name = plain(calls_export._clean(item["city"]))
    name.data_type = "s"
    total = int(item["total"])
    return [
        name,
        plain(total),
        plain(int(item["signed"])),
        plain(int(item["unsigned"])),
        plain(item["signed"] / total if total else None, SHARE_FORMAT),
        plain(item["unsigned"] / total if total else None, SHARE_FORMAT),
    ]


def _fill_cities(sheet, cities):
    calls_export._header(sheet, [title for title, _w in CITY_COLUMNS], [width for _t, width in CITY_COLUMNS])
    for item in cities["cities"]:
        sheet.append(_city_cells(sheet, item))
    if cities["cities"]:
        sheet.append(_city_cells(sheet, dict(cities["totals"], city="ИТОГО"), total_row=True))


def _context_lines(*, department, period, generated_at, generated_by, written, counts, has_list, outside):
    docs = month_label(doc_month(period))
    lines = [
        (f"{SECTION_TITLE} — {REPORT_TITLE.lower()}", None),
        ("", None),
        ("Отдел", department or "—"),
        ("Месяц базы", month_label(period)),
        ("Документы за", docs),
        ("Собрано", generated_at.strftime("%d.%m.%Y %H:%M") + " (Алматы)"),
        ("Собрал", generated_by or "—"),
        ("Водителей", written),
        ("", None),
        ("Итоги — как блок «Документы» «Аналитики»", None),
    ]
    # Как блок: строки с водителями и всегда «Подписали».
    lines += [(label, counts.get(key, 0)) for key, label in CARD_ROWS
              if counts.get(key, 0) or key == signing.SIGNED]
    other = sum(v for k, v in counts.items() if k not in dict(CARD_ROWS))
    if other:
        lines.append(("Другой статус Sapar", other))
    lines += [
        ("", None),
        ("Как читать", None),
        ("Состав", "Водители базы месяца — те же, что в «Аналитике» и в журнале раздела. По городу, внутри города — по "
                   "ФИО."),
        ("Статус", f"Документы за {docs.lower()} (документы месяца приходят в следующем): «Подписал» — водитель "
                   "подписал все документы, в том числе если они ещё на проверке у Яндекса; «На проверке у Яндекса» — "
                   "проверка ещё не обновила строку, на ближайшем круге она станет «Подписал»; «Не подписал» — есть "
                   "неподписанные, не сформированные или отклонённые документы; «Срок подписания истёк» — подписать "
                   "уже нельзя. Фильтр по статусу даёт ровно числа блока «Документы»."),
        ("Документы", "Что Sapar говорит о каждом документе водителя, как в его карточке. Общий статус — худший из "
                      "документов."),
        ("Подписал", "Когда водитель подписал последний из документов. Время — Алматы."),
        ("Успешка", f"Оператор, которому засчитана успешка: последний, кто говорил с водителем не меньше "
                    f"{TALK_MIN_SEC} секунд до подписи. «{SELF_AFTER_UPLOAD}» — подписал без такого разговора; "
                    f"«{SELF_BEFORE_UPLOAD}» — подписал раньше, чем попал в базу месяца; «{PENDING_CALL}» — подписал "
                    "во время разговора, успешка решится, когда он закончится."),
        ("Звонков", "Звонки водителю по базе этого месяца, кроме отменённых оператором до ответа."),
        (f"Разговоров от {TALK_MIN_SEC} с", "Только такой разговор может принести успешку."),
        ("Последний звонок", "Когда, кто и чем кончился по данным Binotel — как в журнале раздела."),
        ("Итог оператора", "Последний итог, который ставил оператор (звонок без итога, например недозвон, его не "
                           "стирает); тип итога — через точку. Комментарий — последний непустой."),
        ("Этап обзвона", "Где водитель в обзвоне сейчас — как в журнале раздела."),
        ("Проверено в Sapar", "Когда Sapar последний раз ответил о водителе."),
        ("Файл базы", "Каким файлом водитель попал в базу месяца."),
        ("Заметка", "Заметка руководителя из карточки водителя."),
        ("ID водителя", "Yandex Driver Id из Sapar — тот же, что в выгрузке услуг iTaxi. Аккаунтов несколько — все, "
                        "через запятую. Пусто — Sapar водителя не знает."),
        ("ИИН", "Полностью, из базы водителей раздела."),
        ("Номер", "Только последние четыре цифры, как в журнале раздела. «нет номера» — водитель списка месяца без "
                  "номера: он только в отчёте о подписании."),
        (SHEET_CITIES, "То же, что картинка «Подписание водителей по городам» в Telegram, на момент выгрузки: "
                       "«Подписали» — в том числе «на проверке у Яндекса»"
                       + ("; в картинке — только водители списка месяца (загрузка «Города по ИИН»)." if has_list
                          else ".")),
    ]
    if outside:
        lines.append((IN_REPORT_COLUMN[1], f"«нет» — водитель базы не из списка месяца ({outside}): его обзванивают, "
                                           f"но в картинку и на лист «{SHEET_CITIES}» он не входит."))
    lines.append(("Тестовые номера", "Водители с номерами из «Реестра тестовых номеров» в файл не входят."))
    return lines


def _fill_context(sheet, lines):
    sheet.column_dimensions["A"].width = 30
    sheet.column_dimensions["B"].width = 100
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


def build_workbook(drivers, *, cities, department, period, has_list=False, outside=0, generated_by="",
                   generated_at=None, text_warning_patch=None):
    """drivers — итерируемое водителей (driver_from_row; можно генератор), cities — sign_report.build(...).
    → (BytesIO, водителей). outside — водителей базы не из списка месяца: есть — колонка «В отчёте по городам»."""
    generated_at = generated_at or datetime.now(service.PERIOD_TZ)
    cols = columns(bool(has_list and outside))
    workbook = Workbook(write_only=True)
    # Порядок создания = порядок листов: «Водители» — sheet1.xml (по нему гасится уголок).
    drivers_sheet = workbook.create_sheet(SHEET_DRIVERS)
    cities_sheet = workbook.create_sheet(SHEET_CITIES)
    context_sheet = workbook.create_sheet(SHEET_CONTEXT)

    calls_export._header(drivers_sheet, [title for _k, title, _w in cols], [width for _k, _t, width in cols])
    written = 0
    counts = {}
    for driver in drivers:
        drivers_sheet.append(_driver_cells(drivers_sheet, driver, cols))
        written += 1
        counts[driver["card"]] = counts.get(driver["card"], 0) + 1
    if written:
        drivers_sheet.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{written + 1}"

    _fill_cities(cities_sheet, cities)
    _fill_context(context_sheet, _context_lines(
        department=department, period=period, generated_at=generated_at, generated_by=generated_by, written=written,
        counts=counts, has_list=has_list, outside=outside if has_list else 0))

    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)
    if callable(text_warning_patch) and written:
        index = {key: i for i, (key, _title, _width) in enumerate(cols, start=1)}
        sqref = " ".join("{0}2:{0}{1}".format(get_column_letter(index[key]), written + 1) for key in TEXT_COLUMNS)
        try:
            stream = text_warning_patch(stream, sqref, sheet_path="xl/worksheets/sheet1.xml")
        except Exception:  # noqa: BLE001 — значок в углу ячейки не повод не отдать файл
            stream.seek(0)
    return stream, written
