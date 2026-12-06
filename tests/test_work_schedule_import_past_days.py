# -*- coding: utf-8 -*-
"""Импорт графика из Excel не пишет прошедшие дни без подтверждения.

05.12.2026 файл графика на 07–13.12 с ноябрьскими датами в шапке молча переписал 07–13.11 у
70 операторов «Основы» и пересчитал по чужим сменам их часы, опоздания и штрафы. Теперь клетка
раньше сегодняшнего дня (Алматы) без confirm_past_days даёт 409 с периодом прошедших дней, и база
не трогается; с подтверждением импорт идёт как раньше.

Гоняется настоящая функция маршрута из bot_schedule2.py (без декоратора) и настоящие разборщики
шапки и клеток; файл — настоящий xlsx из openpyxl. Подменены база, «сегодня» и расстановка
перерывов (она к правилу не относится).
"""
import ast
import copy
import logging
import unittest
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from openpyxl import Workbook, load_workbook
from werkzeug.utils import secure_filename

from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]
BOT_PATH = ROOT / 'bot_schedule2.py'
TODAY = date(2026, 12, 6)

HELPERS = ('_parse_schedule_excel_header_date', '_normalize_schedule_excel_name_key',
           '_parse_schedule_excel_cell_value')


def _load_route():
    module = source_cache.parse(BOT_PATH.read_text(encoding='utf-8-sig'))
    nodes = []
    for node in module.body:
        if isinstance(node, ast.FunctionDef) and node.name in HELPERS + ('import_work_schedules_excel',):
            node = copy.deepcopy(node)
            node.decorator_list = []
            nodes.append(node)
        elif isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id in ('WORK_SCHEDULE_EXCEL_SHIFT_RE',
                                                      'SCHEDULE_IMPORT_PAST_DAYS_CONFIRM_CODE')
                for t in node.targets):
            nodes.append(copy.deepcopy(node))
    return ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[]))


ROUTE_MODULE = _load_route()


class _Db:
    def __init__(self):
        self.imported = None

    def get_user(self, id):  # noqa: A002 — сигнатура монолита
        return (id, None, 'Супервайзер Тестовый', 'sv')

    def get_operators_with_shifts(self, start, end):
        return [{'id': 11, 'name': 'Оператор Один'}, {'id': 12, 'name': 'Оператор Два'}]

    def find_operator_by_name_fuzzy(self, name):
        return None

    def get_work_schedule_break_rules_map(self):
        return {}

    def get_work_schedule_break_cross_operator_gaps_map(self):
        return {}

    def get_work_schedule_break_overlap_directions(self):
        return set()

    def get_work_schedule_break_fixed_map(self):
        return {}

    def get_work_schedule_break_time_rules_map(self):
        return {}

    def import_work_schedule_excel_entries(self, entries, actor_id=None):
        self.imported = entries
        return {'days_processed': len(entries)}


class _File:
    def __init__(self, data):
        self.filename = 'grafik.xlsx'
        self._data = data

    def read(self):
        return self._data


def _xlsx(days, rows):
    """days — даты шапки; rows — {ФИО: [клетка на каждую дату]}."""
    wb = Workbook()
    ws = wb.active
    ws.cell(row=1, column=1, value='ФИО')
    ws.cell(row=1, column=2, value='Ставка')
    for idx, day in enumerate(days, start=3):
        ws.cell(row=1, column=idx, value=datetime(day.year, day.month, day.day))
    for r, (name, cells) in enumerate(rows.items(), start=2):
        ws.cell(row=r, column=1, value=name)
        ws.cell(row=r, column=2, value=1)
        for c, value in enumerate(cells, start=3):
            ws.cell(row=r, column=c, value=value)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def _run(data, form=None):
    db = _Db()
    form = dict(form or {})
    scope = {
        'db': db,
        'g': SimpleNamespace(user_id=5),
        'request': SimpleNamespace(
            headers={}, files={'file': _File(data)},
            form=SimpleNamespace(get=lambda key, default=None: form.get(key, default))),
        'jsonify': lambda payload: payload,
        'logging': logging,
        'secure_filename': secure_filename,
        'load_workbook': load_workbook,
        'BytesIO': BytesIO,
        'datetime': datetime,
        'timedelta': timedelta,
        'json': __import__('json'),
        're': __import__('re'),
        'dt_date': date,
        '_is_admin_role': lambda role: role in ('admin', 'super_admin'),
        '_is_supervisor_role': lambda role: role == 'sv',
        '_ws_compute_breaks_for_entries': lambda *a, **k: None,
        '_schedule_import_today': lambda: TODAY,
    }
    exec(compile(ROUTE_MODULE, str(BOT_PATH), 'exec'), scope)
    payload, status = scope['import_work_schedules_excel']()
    return payload, status, db


def _days(start, count):
    return [start + timedelta(days=i) for i in range(count)]


class ImportPastDaysTests(unittest.TestCase):
    def test_november_dates_for_a_december_file_ask_first_and_write_nothing(self):
        data = _xlsx(_days(date(2026, 11, 7), 7), {
            'Оператор Один': ['9*18'] * 5 + ['Выходной'] * 2,
            'Оператор Два': ['Выходной'] + ['10*19'] * 6,
        })
        payload, status, db = _run(data)
        self.assertEqual(status, 409)
        self.assertEqual(payload['code'], 'IMPORT_PAST_DAYS_CONFIRM_REQUIRED')
        self.assertEqual(payload['past_days'], {
            'start_date': '2026-11-07', 'end_date': '2026-11-13', 'days': 7, 'employees': 2, 'cells': 14})
        self.assertEqual(payload['file_period'], {'start_date': '2026-11-07', 'end_date': '2026-11-13'})
        self.assertIsNone(db.imported, 'без подтверждения график не должен меняться')

    def test_confirmation_lets_the_same_file_through(self):
        data = _xlsx(_days(date(2026, 11, 7), 7), {'Оператор Один': ['9*18'] * 7})
        for flag in ('1', 'true', 'on'):
            payload, status, db = _run(data, {'confirm_past_days': flag})
            self.assertEqual(status, 200, flag)
            self.assertEqual(len(db.imported), 7)

    def test_wrong_flag_value_is_not_a_confirmation(self):
        data = _xlsx(_days(date(2026, 11, 7), 2), {'Оператор Один': ['9*18', '9*18']})
        for flag in ('', '0', 'false', 'нет'):
            payload, status, db = _run(data, {'confirm_past_days': flag})
            self.assertEqual(status, 409, flag)
            self.assertIsNone(db.imported)

    def test_today_and_future_need_no_confirmation(self):
        data = _xlsx(_days(TODAY, 7), {'Оператор Один': ['9*18'] * 7, 'Оператор Два': ['Выходной'] * 7})
        payload, status, db = _run(data)
        self.assertEqual(status, 200)
        self.assertEqual(len(db.imported), 14)

    def test_only_filled_past_cells_count(self):
        # Шапка начинается вчера, но вчерашние клетки пустые — прошедшее не пишется, спрашивать не о чем.
        data = _xlsx(_days(TODAY - timedelta(days=1), 3), {'Оператор Один': [None, '9*18', '9*18']})
        payload, status, db = _run(data)
        self.assertEqual(status, 200)
        self.assertEqual([e['date'] for e in db.imported], ['2026-12-06', '2026-12-07'])

    def test_mixed_file_reports_only_the_past_part(self):
        # У второго только будущие клетки: в «сотрудники прошедших дней» он не входит.
        data = _xlsx(_days(date(2026, 12, 3), 7), {
            'Оператор Один': ['9*18'] * 7,
            'Оператор Два': [None, None, None, 'Выходной', '9*18', '9*18', '9*18'],
        })
        payload, status, db = _run(data)
        self.assertEqual(status, 409)
        self.assertEqual(payload['past_days'], {
            'start_date': '2026-12-03', 'end_date': '2026-12-05', 'days': 3, 'employees': 1, 'cells': 3})
        self.assertEqual(payload['file_period'], {'start_date': '2026-12-03', 'end_date': '2026-12-09'})
        self.assertIsNone(db.imported)

    def test_today_is_almaty_date(self):
        source = BOT_PATH.read_text(encoding='utf-8-sig')
        body = source[source.index('def _schedule_import_today():'):]
        body = body[:body.index('\n\n\n')]
        self.assertIn("ZoneInfo('Asia/Almaty')", body)


if __name__ == '__main__':
    unittest.main()
