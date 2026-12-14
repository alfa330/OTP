"""Excel «Аналитики» задач (IC-8, ТЗ §11 и §13: «выгрузка в Excel», «история сроков»).

Книга из отчёта db.get_task_analytics(..., include_tasks=True): показатели со
сравнением периодов, динамика, разрезы, сами задачи периода и переносы их сроков.
Отбор тот же, что на экране, — в файл не попадает ничего сверх видимого.
Даты — 'dd.mm.yyyy' строчными: 'DD' Quick Look на Mac читает как день года.
"""
from datetime import date, datetime
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import task_analytics
import task_projects

DATE_FORMAT = 'dd.mm.yyyy'
DATETIME_FORMAT = 'dd.mm.yyyy hh:mm'
NO_DATA = 'Нет данных'
STATUS_LABELS = {
    'new': 'Новая',
    'backlog': 'Бэклог',
    'in_progress': 'В работе',
    'on_review': 'На проверке',
    'done': 'Завершена',
}
GROUP_HEADER = ('Название', 'Всего', 'Открытые', 'Завершённые', 'Просроченные', 'Возвраты',
                'Доля завершения, %', 'В срок, %', 'Среднее исполнение, ч')
GROUP_WIDTHS = (38, 9, 11, 13, 14, 10, 19, 11, 21)

_HEADER_FONT = Font(bold=True, color='FFFFFF')
_HEADER_FILL = PatternFill(fill_type='solid', fgColor='1F2937')


def _hours(minutes):
    return None if minutes is None else round(float(minutes) / 60.0, 1)


def _day_text(value):
    day = task_analytics.parse_day(value)
    return day.strftime('%d.%m.%Y') if day else ''


def _sheet(workbook, title, header, rows, widths, start_row=1):
    sheet = workbook.create_sheet(title)
    for col, name in enumerate(header, start=1):
        cell = sheet.cell(row=start_row, column=col, value=name)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        sheet.column_dimensions[get_column_letter(col)].width = widths[col - 1] if col - 1 < len(widths) else 14
    for offset, values in enumerate(rows, start=1):
        for col, value in enumerate(values, start=1):
            cell = sheet.cell(row=start_row + offset, column=col, value=value)
            if isinstance(value, datetime):
                cell.number_format = DATETIME_FORMAT
            elif isinstance(value, date):
                cell.number_format = DATE_FORMAT
    sheet.freeze_panes = sheet.cell(row=start_row + 1, column=1).coordinate
    sheet.auto_filter.ref = 'A%d:%s%d' % (start_row, get_column_letter(len(header)), max(start_row + len(rows), start_row + 1))
    return sheet


def _metric_value(item, key='value'):
    value = item.get(key)
    if value is None:
        return NO_DATA
    if item.get('unit') == 'minutes':
        return _hours(value)
    return value


def _unit(item):
    return {'percent': '%', 'minutes': 'ч', 'count': 'шт.'}.get(item.get('unit'), '')


def _group_rows(rows):
    return [[
        row['name'], row['total'], row['open'], row['done'], row['overdue'], row['returns'],
        row['completion_rate'] if row['completion_rate'] is not None else NO_DATA,
        row['on_time_rate'] if row['on_time_rate'] is not None else NO_DATA,
        _hours(row['avg_work']) if row.get('avg_work') is not None else NO_DATA,
    ] for row in rows]


def _task_key(task):
    return task_projects.format_task_key(task.get('project_code'), task.get('project_number')) or f"#{task['id']}"


def _board_label(task):
    return task_analytics.board_group(task)[1]


def _filters_text(report):
    """Фильтры экрана словами — чтобы по файлу было видно, что именно выгружено."""
    filters = report.get('filters') or {}
    options = report.get('options') or {}
    parts = []

    def labels(kind, values):
        known = {item['value']: item['label'] for item in options.get(kind) or []}
        return ', '.join(known.get(str(value), str(value)) for value in values)

    if filters.get('project_ids'):
        parts.append('доски: ' + labels('boards', filters['project_ids']))
    if filters.get('department_ids'):
        parts.append('отделы: ' + labels('departments', filters['department_ids']))
    if filters.get('person_ids'):
        parts.append('сотрудники: ' + labels('people', filters['person_ids']))
    if filters.get('statuses'):
        parts.append('статусы: ' + ', '.join(STATUS_LABELS.get(s, s) for s in filters['statuses']))
    if filters.get('priorities'):
        parts.append('срочность: ' + ', '.join(filters['priorities']))
    if filters.get('tags'):
        parts.append('тип: ' + ', '.join(filters['tags']))
    return '; '.join(parts) or 'нет'


def build_workbook(report):
    workbook = Workbook()
    workbook.remove(workbook.active)
    period = report.get('period') or {}
    previous = report.get('previous_period') or {}
    names = report.get('names') or {}

    sheet = _sheet(
        workbook, 'Показатели',
        ('Показатель', 'Значение', 'Ед.', 'Прошлый период', 'Изменение', 'Числитель', 'Знаменатель'),
        [[item['label'], _metric_value(item), _unit(item), _metric_value(item, 'previous'),
          _metric_value(item, 'delta') if item.get('delta') is not None else '',
          item.get('numerator', ''), item.get('denominator', '')]
         for item in report.get('metrics') or []],
        (44, 14, 7, 17, 12, 12, 13), start_row=6)
    sheet['A1'] = 'Аналитика задач · %s' % report.get('mode_label', '')
    sheet['A1'].font = Font(bold=True, size=13)
    sheet['A2'] = 'Период: %s — %s (отбор по: %s)' % (
        _day_text(period.get('from')), _day_text(period.get('to')), (report.get('basis_label') or '').lower())
    sheet['A3'] = 'Сравнение с периодом %s — %s' % (_day_text(previous.get('from')), _day_text(previous.get('to')))
    sheet['A4'] = 'Фильтры: %s' % _filters_text(report)

    dynamics = report.get('dynamics') or {}
    _sheet(workbook, 'Динамика', ('Начало периода', 'Поставлено', 'Завершено', 'Просрочено'),
           [[task_analytics.parse_day(row['start']), row['created'], row['done'], row['overdue']]
            for row in dynamics.get('rows') or []],
           (17, 13, 12, 13))

    groups = report.get('groups') or {}
    _sheet(workbook, 'По доскам', GROUP_HEADER, _group_rows(groups.get('boards') or []), GROUP_WIDTHS)
    # Сотрудники и отделы — только в отчёте руководителя и только его зоны (ТЗ §03–04): в своих
    # задачах этих разрезов нет — нет и листов.
    if isinstance(groups.get('people'), list):
        _sheet(workbook, 'Сотрудники', GROUP_HEADER, _group_rows(groups['people']), GROUP_WIDTHS)
    if isinstance(groups.get('departments'), list):
        _sheet(workbook, 'Отделы', GROUP_HEADER, _group_rows(groups['departments']), GROUP_WIDTHS)
    if groups.get('directions'):
        _sheet(workbook, 'Направления', GROUP_HEADER, _group_rows(groups['directions']), GROUP_WIDTHS)

    tasks = sorted(report.get('tasks') or [], key=lambda task: task['id'])
    task_rows, due_rows = [], []
    for task in tasks:
        assignee_names = ', '.join(names.get(pid) or 'Сотрудник' for pid in task.get('assignee_ids') or ())
        task_rows.append([
            _task_key(task), task.get('subject') or '', _board_label(task),
            STATUS_LABELS.get(task_analytics.status_key(task), task.get('status') or ''),
            assignee_names, names.get(task.get('created_by')) or '',
            task.get('created_at'), task.get('due_at'), task.get('initial_due_at'),
            task.get('submitted_at'), task.get('accepted_at') if task.get('status') == 'accepted' else None,
            int(task.get('postponements') or 0), int(task.get('returns') or 0),
            _hours(task.get('work_minutes')), _hours(task.get('estimate_minutes')),
            _hours(task.get('spent_minutes')),
        ])
        for old_due, new_due, reason, changed_at, changed_by_name in task.get('due_changes') or ():
            due_rows.append([_task_key(task), task.get('subject') or '', old_due, new_due,
                             reason or '', changed_by_name or '', changed_at])
    _sheet(workbook, 'Задачи',
           ('Ключ', 'Задача', 'Доска', 'Статус', 'Исполнители', 'Постановщик', 'Поставлена', 'Срок',
            'Первый срок', 'Сдана', 'Принята', 'Переносов срока', 'Возвратов', 'Исполнение, ч',
            'Оценка, ч', 'Факт, ч'),
           task_rows, (11, 46, 28, 13, 32, 24, 17, 17, 17, 17, 17, 10, 11, 13, 10, 9))
    _sheet(workbook, 'Переносы срока', ('Ключ', 'Задача', 'Было', 'Стало', 'Причина', 'Кто', 'Когда'),
           due_rows, (11, 46, 17, 17, 46, 24, 17))

    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)
    return stream
