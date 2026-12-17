# -*- coding: utf-8 -*-
"""Регрессии XLSX-отчёта «Учёт часов»: штрафы и бонусы.

Большой модуль ``database.py`` нельзя импортировать в unit-тесте: при импорте он
настраивает инфраструктуру приложения. Поэтому извлекаем только метод
``Database.generate_excel_report_from_view`` через AST и исполняем его с
минимальным набором зависимостей, как в остальных Excel-тестах проекта.
"""

import ast
import calendar
import logging
import re
import textwrap
import unittest
from collections import defaultdict
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Tuple

from openpyxl import Workbook, load_workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from tests import source_cache


ROOT = Path(__file__).resolve().parents[1]
DATABASE_PATH = source_cache.database_flat_path()


def _load_report_builder():
    source = DATABASE_PATH.read_text(encoding="utf-8-sig")
    module = source_cache.parse(source)
    database_class = next(
        node
        for node in module.body
        if isinstance(node, ast.ClassDef) and node.name == "Database"
    )
    method = next(
        node
        for node in database_class.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "generate_excel_report_from_view"
    )
    method_source = textwrap.dedent(ast.get_source_segment(source, method))
    namespace = {
        "Any": Any,
        "Dict": Dict,
        "List": List,
        "Tuple": Tuple,
        "Alignment": Alignment,
        "Border": Border,
        "BytesIO": BytesIO,
        "CellRichText": CellRichText,
        "Font": Font,
        "InlineFont": InlineFont,
        "PatternFill": PatternFill,
        "Side": Side,
        "TextBlock": TextBlock,
        "Workbook": Workbook,
        "CALCULATION_MODEL_CHAT_MANAGER": "chat_manager",
        "SCHEDULE_AUTO_FINE_RATE_PER_MINUTE": 50,
        "calendar": calendar,
        "date": date,
        "defaultdict": defaultdict,
        "get_column_letter": get_column_letter,
        "logging": logging,
        "re": re,
    }
    exec(compile(method_source, str(DATABASE_PATH), "exec"), namespace)
    return namespace["generate_excel_report_from_view"]


class _FakeDatabase:
    generate_excel_report_from_view = _load_report_builder()

    def _get_cursor(self):
        raise AssertionError("Активные тестовые операторы не должны обращаться к БД")


def _operator(operator_id, name, daily=None, **overrides):
    value = {
        "operator_id": operator_id,
        "name": name,
        "rate": 1.0,
        "norm_hours": 160.0,
        "status": "working",
        "calculation_model_code": "operator",
        "aggregates": {},
        "daily": daily or {},
    }
    value.update(overrides)
    return value


def _find_row(sheet, value, start=1):
    for row in range(start, sheet.max_row + 1):
        if sheet.cell(row=row, column=1).value == value:
            return row
    raise AssertionError(f"Не найдена строка {value!r} на листе {sheet.title!r}")


def _headers(sheet, row):
    return {
        str(cell.value).strip(): cell.column
        for cell in sheet[row]
        if cell.value not in (None, "")
    }


def _metric_column(headers, label, metric):
    """Находит колонку по смыслу, не привязываясь к ``шт``/``шт.``."""
    aliases = {
        "count": ("шт", "колич", "кол-"),
        "minutes": ("мин",),
        "hours": ("час", "(ч", " ч"),
        "amount": ("сумм", "₸", "тенге"),
    }
    label_norm = label.casefold()
    matches = []
    for header, column in headers.items():
        normalized = header.casefold()
        if label_norm not in normalized:
            continue
        if any(alias in normalized for alias in aliases[metric]):
            matches.append((header, column))
    if len(matches) != 1:
        raise AssertionError(
            f"Ожидалась одна колонка {label!r}/{metric}, найдены: {matches}; "
            f"все заголовки: {list(headers)}"
        )
    return matches[0][1]


def _summary(sheet):
    title_row = _find_row(sheet, "Сводка по операторам")
    header_row = title_row + 1
    headers = _headers(sheet, header_row)
    rows = {}
    for row in range(header_row + 1, sheet.max_row + 1):
        name = sheet.cell(row=row, column=1).value
        if name not in (None, ""):
            rows[str(name)] = row
    return title_row, header_row, headers, rows


class MonthlyHoursExcelReportTests(unittest.TestCase):
    month = "2026-02"

    def _workbook(self, operators, *, include_supervisor=False, report_group_id=None):
        filename, content = _FakeDatabase().generate_excel_report_from_view(
            {"operators": operators},
            {},
            {},
            self.month,
            offline_activities_map={},
            include_supervisor=include_supervisor,
            report_group_id=report_group_id,
        )
        self.assertEqual(filename, f"report_{self.month}.xlsx")
        self.assertTrue(content.startswith(b"PK"))
        return load_workbook(BytesIO(content), data_only=False, rich_text=True)

    def test_chat_score_total_uses_weighted_month_average(self):
        weighted_average = 501 / 101
        operator = _operator(
            99,
            "Чат Оператор",
            calculation_model_code="chat_manager",
            aggregates={},
            daily={
                "1": {
                    "chat_metrics": {
                        "avg_score": 1.0,
                        "score_sum": 1.0,
                        "score_count": 1,
                    },
                },
                "2": {
                    "chat_metrics": {
                        "avg_score": 5.0,
                        "score_sum": 500.0,
                        "score_count": 100,
                    },
                },
            },
        )

        workbook = self._workbook([operator])
        score_sheet = workbook["Средняя оценка"]
        headers = _headers(score_sheet, 1)

        self.assertEqual(score_sheet.cell(2, headers["01.02"]).value, 1.0)
        self.assertEqual(score_sheet.cell(2, headers["02.02"]).value, 5.0)
        self.assertAlmostEqual(
            score_sheet.cell(2, headers["Итого"]).value,
            weighted_average,
            places=12,
        )
        self.assertNotEqual(score_sheet.cell(2, headers["Итого"]).value, 3.0)

    def test_chat_score_fallback_excludes_days_from_another_group(self):
        operator = _operator(
            100,
            "Переведённый чат-оператор",
            calculation_model_code="chat_manager",
            aggregates={},
            group_segments=[
                {"group_id": 10, "start_day": 1, "end_day": 1},
                {"group_id": 20, "start_day": 2, "end_day": 28},
            ],
            daily={
                "1": {
                    "chat_metrics": {
                        "avg_score": 1.0,
                        "score_sum": 1.0,
                        "score_count": 1,
                    },
                },
                "2": {
                    "chat_metrics": {
                        "avg_score": 5.0,
                        "score_sum": 45.0,
                        "score_count": 9,
                    },
                },
            },
        )

        workbook = self._workbook([operator], report_group_id=10)
        score_sheet = workbook["Средняя оценка"]
        headers = _headers(score_sheet, 1)

        self.assertEqual(score_sheet.cell(2, headers["01.02"]).value, 1.0)
        self.assertEqual(score_sheet.cell(2, headers["02.02"]).value, "др.")
        self.assertEqual(score_sheet.cell(2, headers["Итого"]).value, 1.0)

    def test_summaries_aggregate_multiple_records_and_keep_supervisor_layout(self):
        operators = [
            _operator(
                101,
                "Анна Оператор",
                supervisor_name="СВ Север",
                rate=0.75,
                daily={
                    "1": {
                        "fines": [
                            {"reason": "Опоздание", "minutes": 7, "amount": 350},
                            {"reason": "Не выход", "amount": 10000},
                            {"reason": "Нарушение регламента", "amount": 1200},
                        ],
                        "bonuses": [
                            {
                                "type": "Обучение",
                                "training_hours": 1.5,
                                "quantity": 1,
                                "amount": 750,
                            },
                            {"type": "Приведи друга", "quantity": 2, "amount": 10000},
                            {"type": "Премия", "quantity": 1, "amount": 900},
                        ],
                    },
                    "2": {
                        "fines": [
                            {"reason": "Опоздание", "minutes": 3, "amount": 150},
                            {"reason": "Корп такси", "amount": 700},
                            {"reason": "Прокси карта", "amount": 5000},
                        ],
                        "bonuses": [
                            {"type": "Съемки", "quantity": 2, "amount": 10000},
                            {"type": "Приведи друга", "quantity": 1, "amount": 5000},
                        ],
                    },
                },
            ),
            _operator(
                102,
                "Борис Оператор",
                supervisor_name="СВ Юг",
                rate=1.0,
                daily={
                    # Legacy-строка: списка fines нет, штраф должен попасть в сводку.
                    "1": {
                        "fine_amount": 250,
                        "fine_reason": "Опоздание",
                        "fine_comment": "legacy",
                        "bonuses": [],
                    },
                    # Новый список авторитетен: агрегированные legacy-поля не удваиваются.
                    "2": {
                        "fine_amount": 100,
                        "fine_reason": "Опоздание",
                        "fines": [
                            {"reason": "Опоздание", "minutes": 2, "amount": 100},
                        ],
                        "bonuses": [],
                    },
                },
            ),
        ]

        workbook = self._workbook(operators, include_supervisor=True)
        self.assertIn("Штрафы", workbook.sheetnames)
        self.assertIn("Бонусы", workbook.sheetnames)
        self.assertEqual(
            workbook.sheetnames.index("Бонусы"),
            workbook.sheetnames.index("Штрафы") + 1,
        )

        fines = workbook["Штрафы"]
        bonuses = workbook["Бонусы"]
        self.assertEqual([fines.cell(1, col).value for col in range(1, 4)], [
            "ФИО", "Супервайзер", "Ставка",
        ])
        self.assertEqual([bonuses.cell(1, col).value for col in range(1, 4)], [
            "ФИО", "Супервайзер", "Ставка",
        ])
        self.assertEqual(fines.freeze_panes, "D2")
        self.assertEqual(bonuses.freeze_panes, "D2")

        fines_title, fines_header_row, fine_headers, fine_rows = _summary(fines)
        self.assertEqual(fine_headers.get("ФИО"), 1)
        self.assertEqual(fine_headers.get("Супервайзер"), 2)
        self.assertEqual(fine_headers.get("Ставка"), 3)
        self.assertTrue(fines.cell(fines_header_row, 1).font.bold)
        self.assertEqual(fines.cell(fines_header_row, 1).border.left.style, "thin")
        self.assertGreater(fines_title, _find_row(fines, "Легенда причин"))

        anna = fine_rows["Анна Оператор"]
        self.assertEqual(fines.cell(anna, fine_headers["Супервайзер"]).value, "СВ Север")
        self.assertEqual(fines.cell(anna, fine_headers["Ставка"]).value, 0.75)
        self.assertEqual(fines.cell(anna, _metric_column(fine_headers, "опоздани", "count")).value, 2)
        self.assertEqual(fines.cell(anna, _metric_column(fine_headers, "опоздани", "minutes")).value, 10)
        self.assertEqual(fines.cell(anna, _metric_column(fine_headers, "опоздани", "amount")).value, 500)
        self.assertEqual(fines.cell(anna, _metric_column(fine_headers, "такси", "count")).value, 1)
        self.assertEqual(fines.cell(anna, _metric_column(fine_headers, "такси", "amount")).value, 700)
        self.assertEqual(fines.cell(anna, _metric_column(fine_headers, "Не выход", "count")).value, 1)
        self.assertEqual(fines.cell(anna, _metric_column(fine_headers, "Не выход", "amount")).value, 10000)
        self.assertEqual(fines.cell(anna, _metric_column(fine_headers, "прокси", "count")).value, 1)
        self.assertEqual(fines.cell(anna, _metric_column(fine_headers, "прокси", "amount")).value, 5000)
        # Неизвестная причина нормализуется в «Другое».
        self.assertEqual(fines.cell(anna, _metric_column(fine_headers, "друг", "count")).value, 1)
        self.assertEqual(fines.cell(anna, _metric_column(fine_headers, "друг", "amount")).value, 1200)
        self.assertEqual(fines.cell(anna, fine_headers["Всего штрафов"]).value, 6)
        self.assertEqual(fines.cell(anna, fine_headers["Итого"]).value, 17400)

        boris = fine_rows["Борис Оператор"]
        self.assertEqual(fines.cell(boris, _metric_column(fine_headers, "опоздани", "count")).value, 2)
        self.assertEqual(fines.cell(boris, _metric_column(fine_headers, "опоздани", "minutes")).value, 7)
        self.assertEqual(fines.cell(boris, _metric_column(fine_headers, "опоздани", "amount")).value, 350)
        self.assertEqual(fines.cell(boris, fine_headers["Всего штрафов"]).value, 2)
        self.assertEqual(fines.cell(boris, fine_headers["Итого"]).value, 350)

        bonus_title, bonus_header_row, bonus_headers, bonus_rows = _summary(bonuses)
        self.assertEqual(bonus_headers.get("ФИО"), 1)
        self.assertEqual(bonus_headers.get("Супервайзер"), 2)
        self.assertEqual(bonus_headers.get("Ставка"), 3)
        self.assertTrue(bonuses.cell(bonus_header_row, 1).font.bold)
        self.assertEqual(bonuses.cell(bonus_header_row, 1).border.left.style, "thin")
        legend_rows = [
            row
            for row in range(1, bonuses.max_row + 1)
            if str(bonuses.cell(row, 1).value or "").startswith("Легенда")
        ]
        self.assertTrue(legend_rows)
        self.assertGreater(bonus_title, max(legend_rows))

        anna_bonus = bonus_rows["Анна Оператор"]
        self.assertEqual(bonuses.cell(anna_bonus, bonus_headers["Супервайзер"]).value, "СВ Север")
        self.assertEqual(bonuses.cell(anna_bonus, _metric_column(bonus_headers, "Приведи друга", "count")).value, 3)
        self.assertEqual(bonuses.cell(anna_bonus, _metric_column(bonus_headers, "Приведи друга", "amount")).value, 15000)
        self.assertEqual(bonuses.cell(anna_bonus, _metric_column(bonus_headers, "Обучение", "hours")).value, 1.5)
        self.assertEqual(bonuses.cell(anna_bonus, _metric_column(bonus_headers, "Обучение", "amount")).value, 750)
        self.assertEqual(bonuses.cell(anna_bonus, _metric_column(bonus_headers, "Съемки", "count")).value, 2)
        self.assertEqual(bonuses.cell(anna_bonus, _metric_column(bonus_headers, "Съемки", "amount")).value, 10000)
        self.assertEqual(bonuses.cell(anna_bonus, _metric_column(bonus_headers, "Проч", "count")).value, 1)
        self.assertEqual(bonuses.cell(anna_bonus, _metric_column(bonus_headers, "Проч", "amount")).value, 900)
        self.assertEqual(bonuses.cell(anna_bonus, bonus_headers["Всего бонусов"]).value, 5)
        self.assertEqual(bonuses.cell(anna_bonus, bonus_headers["Итого"]).value, 26650)

        # Дневная матрица остаётся числовой по итогу и не заменяется сводкой.
        fine_matrix_headers = _headers(fines, 1)
        bonus_matrix_headers = _headers(bonuses, 1)
        self.assertEqual(fines.cell(2, fine_matrix_headers["Итого"]).value, 17400)
        self.assertEqual(bonuses.cell(2, bonus_matrix_headers["Итого"]).value, 26650)

    def test_group_report_excludes_foreign_days_from_matrix_and_summaries(self):
        operator = _operator(
            201,
            "Переведённый оператор",
            daily={
                "1": {
                    "fines": [{"reason": "Опоздание", "minutes": 1, "amount": 50}],
                    "bonuses": [{"type": "Приведи друга", "quantity": 1, "amount": 5000}],
                },
                "2": {
                    "fines": [{"reason": "Не выход", "amount": 10000}],
                    "bonuses": [{"type": "Съемки", "quantity": 1, "amount": 5000}],
                },
            },
            group_segments=[
                {"group_id": 10, "start_day": 1, "end_day": 1},
                {"group_id": 20, "start_day": 2, "end_day": 28},
            ],
        )

        workbook = self._workbook([operator], report_group_id=10)
        fines = workbook["Штрафы"]
        bonuses = workbook["Бонусы"]
        fine_matrix_headers = _headers(fines, 1)
        bonus_matrix_headers = _headers(bonuses, 1)
        self.assertEqual(fines.cell(2, fine_matrix_headers["02.02"]).value, "др.")
        self.assertEqual(bonuses.cell(2, bonus_matrix_headers["02.02"]).value, "др.")
        self.assertEqual(fines.cell(2, fine_matrix_headers["Итого"]).value, 50)
        self.assertEqual(bonuses.cell(2, bonus_matrix_headers["Итого"]).value, 5000)

        _, _, fine_headers, fine_rows = _summary(fines)
        fine_row = fine_rows["Переведённый оператор"]
        self.assertEqual(fines.cell(fine_row, _metric_column(fine_headers, "опоздани", "count")).value, 1)
        self.assertEqual(fines.cell(fine_row, _metric_column(fine_headers, "Не выход", "count")).value, 0)
        self.assertEqual(fines.cell(fine_row, fine_headers["Всего штрафов"]).value, 1)
        self.assertEqual(fines.cell(fine_row, fine_headers["Итого"]).value, 50)

        _, _, bonus_headers, bonus_rows = _summary(bonuses)
        bonus_row = bonus_rows["Переведённый оператор"]
        self.assertEqual(bonuses.cell(bonus_row, _metric_column(bonus_headers, "Приведи друга", "count")).value, 1)
        self.assertEqual(bonuses.cell(bonus_row, _metric_column(bonus_headers, "Съемки", "count")).value, 0)
        self.assertEqual(bonuses.cell(bonus_row, bonus_headers["Итого"]).value, 5000)

    def test_empty_records_keep_zero_rows_in_both_summaries(self):
        workbook = self._workbook([_operator(301, "Оператор без начислений")])

        for sheet_name, total_header in (("Штрафы", "Всего штрафов"), ("Бонусы", "Всего бонусов")):
            sheet = workbook[sheet_name]
            _, _, headers, rows = _summary(sheet)
            row = rows["Оператор без начислений"]
            self.assertEqual(sheet.cell(row, headers[total_header]).value, 0)
            self.assertEqual(sheet.cell(row, headers["Итого"]).value, 0)
            self.assertTrue(sheet.cell(row, headers["Итого"]).border.left.style)

    def test_efficiency_sheet_is_in_percent_of_work_time(self):
        """Владелец 17.12: «в выгрузке эффективность нужно перевести в проценты».

        Как на экране «Учёта часов»: день — доля эффективности от рабочего
        времени дня (не больше 100 %), без рабочего времени — пусто.
        """
        operator = _operator(
            401,
            "Оператор",
            daily={
                "1": {"work_time": 8.0, "efficiency": 6.0},
                "2": {"work_time": 0, "efficiency": 1.0},
                "3": {"work_time": 4.0, "efficiency": 0},
                "4": {"work_time": 2.0, "efficiency": 3.0},
            },
        )
        sheet = self._workbook([operator])["Эффективность"]
        headers = _headers(sheet, 1)
        self.assertNotIn("Отн.", headers)

        day1 = sheet.cell(2, headers["01.02"])
        self.assertEqual(day1.value, 0.75)
        self.assertEqual(day1.number_format, "0%")
        self.assertEqual(sheet.cell(2, headers["02.02"]).value, None)
        self.assertEqual(sheet.cell(2, headers["03.02"]).value, 0)
        self.assertEqual(sheet.cell(2, headers["03.02"]).number_format, "0%")
        self.assertEqual(sheet.cell(2, headers["04.02"]).value, 1)
        self.assertEqual(sheet.cell(2, headers["05.02"]).value, None)

        total = sheet.cell(2, headers["Итого (%)"])
        self.assertAlmostEqual(total.value, 10.0 / 14.0)
        self.assertEqual(total.number_format, "0.0%")
        self.assertEqual(sheet.cell(2, headers["Итого (ч)"]).value, 10)

    def test_efficiency_percent_skips_days_in_another_group(self):
        operator = _operator(
            402,
            "Переведённый",
            daily={
                "1": {"work_time": 8.0, "efficiency": 4.0},
                "2": {"work_time": 8.0, "efficiency": 8.0},
            },
            group_segments=[
                {"group_id": 10, "start_day": 1, "end_day": 1},
                {"group_id": 20, "start_day": 2, "end_day": 28},
            ],
        )
        sheet = self._workbook([operator], report_group_id=10)["Эффективность"]
        headers = _headers(sheet, 1)
        self.assertEqual(sheet.cell(2, headers["02.02"]).value, "др.")
        self.assertEqual(sheet.cell(2, headers["Итого (%)"]).value, 0.5)
        self.assertEqual(sheet.cell(2, headers["Итого (ч)"]).value, 4)

    def test_efficiency_without_work_time_leaves_month_percent_empty(self):
        operator = _operator(403, "Без работы")
        sheet = self._workbook([operator], include_supervisor=True)["Эффективность"]
        headers = _headers(sheet, 1)
        self.assertEqual(headers["Супервайзер"], 2)
        self.assertEqual(sheet.cell(2, headers["Итого (%)"]).value, None)
        self.assertEqual(sheet.cell(2, headers["Итого (ч)"]).value, 0)


class _FakeDatabaseWithDismissalDates(_FakeDatabase):
    """Строки без ключа dismissal_date (старый ответ): дату ищем формулой экрана в БД."""

    def __init__(self, dismissal_dates):
        self.dismissal_dates = dismissal_dates
        self.requested_ids = []

    def _get_cursor(self):
        from contextlib import nullcontext
        return nullcontext(object())

    def _load_dismissal_dates_tx(self, cursor, operator_ids):
        self.requested_ids.append(list(operator_ids))
        return {op_id: self.dismissal_dates[op_id] for op_id in operator_ids if op_id in self.dismissal_dates}


class FiredOperatorsInMonthlyReportTests(unittest.TestCase):
    """Кто из уволенных попадает в файл «Учета часов».

    Владелец 03.12: в ноябре у чат-менеджеров висел уволенный с 01.11 — норма есть,
    часов нет; с экрана его убрали (a2f0ab95), «убери из выгрузки тоже». Дата
    увольнения — первый день без работы, та же, что у вкладок экрана.
    """

    month = "2026-11"
    worked = {"1": {"work_time": 8.0}}

    def _names(self, operators, database=None):
        database = database or _FakeDatabase()
        _, content = database.generate_excel_report_from_view(
            {"operators": [_operator(1, "Работает", daily=self.worked)] + operators},
            {},
            {},
            self.month,
            offline_activities_map={},
        )
        sheet = load_workbook(BytesIO(content))["Отработанные часы"]
        return {str(sheet.cell(row, 1).value) for row in range(1, sheet.max_row + 1)}

    def _fired(self, operator_id, name, dismissal_date, daily=None):
        return _operator(operator_id, name, daily=daily, status="fired", dismissal_date=dismissal_date)

    def test_dismissed_on_first_day_without_hours_is_left_out(self):
        names = self._names([self._fired(2, "Уволен с 1-го", "2026-11-01")])
        self.assertIn("Работает", names)
        self.assertNotIn("Уволен с 1-го", names)

    def test_dismissed_on_first_day_with_hours_stays(self):
        names = self._names([self._fired(2, "Уволен с 1-го, часы есть", "2026-11-01", daily=self.worked)])
        self.assertIn("Уволен с 1-го, часы есть", names)

    def test_dismissed_within_month_stays_even_without_hours(self):
        names = self._names([
            self._fired(2, "Уволен 2-го", "2026-11-02"),
            self._fired(3, "Уволен 14-го", "2026-11-14"),
        ])
        self.assertIn("Уволен 2-го", names)
        self.assertIn("Уволен 14-го", names)

    def test_dismissed_after_month_stays(self):
        # Уволен с 01.12 — ноябрь отработал.
        names = self._names([self._fired(2, "Уволен с 1 декабря", "2026-12-01")])
        self.assertIn("Уволен с 1 декабря", names)

    def test_dismissed_earlier_is_kept_only_with_hours(self):
        # Прежнее правило файла: уволенный раньше месяца остаётся, если показатели есть.
        names = self._names([
            self._fired(2, "Уволен в октябре", "2026-10-20"),
            self._fired(3, "Уволен в октябре, часы есть", "2026-10-20", daily=self.worked),
        ])
        self.assertNotIn("Уволен в октябре", names)
        self.assertIn("Уволен в октябре, часы есть", names)

    def test_unknown_dismissal_date_is_kept_only_with_hours(self):
        names = self._names([
            self._fired(2, "Без даты", None),
            self._fired(3, "Без даты, часы есть", None, daily=self.worked),
        ])
        self.assertNotIn("Без даты", names)
        self.assertIn("Без даты, часы есть", names)

    def test_row_without_dismissal_key_uses_screen_formula_from_db(self):
        old_payload = _operator(2, "Старый ответ", status="fired")
        old_payload_mid_month = _operator(3, "Старый ответ, уволен 14-го", status="fired")
        database = _FakeDatabaseWithDismissalDates({2: date(2026, 11, 1), 3: date(2026, 11, 14)})
        names = self._names([old_payload, old_payload_mid_month], database=database)
        self.assertEqual(database.requested_ids, [[2, 3]])
        self.assertNotIn("Старый ответ", names)
        self.assertIn("Старый ответ, уволен 14-го", names)


if __name__ == "__main__":
    unittest.main()
