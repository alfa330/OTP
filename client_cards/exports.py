# -*- coding: utf-8 -*-
"""Выгрузки раздела «Запросы КЦ» в xlsx (владелец, 17–18.12.2026).

- «Реестр запросов» — для главы ООЗ: кто обратился и его ID, категория, тематика, описание
  оператора, статус и номер, город, дата и время отдельно. Отчётом за период и выгрузкой
  списка «Запросы» с его фильтрами — одни и те же колонки.
- «Тематика по городам» — для главы Тез КЦ: обращения и запросы, причина × город.
- «Ошибки в категориях» — что ООЗ исправила за операторами: для тренинга.

Числа лежат числами, дата и время — ячейками даты и времени с форматами 'dd.mm.yyyy' и 'hh:mm'
(строчными: Quick Look читает 'DD' как день года).
"""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import rules
from .report import BOLD, NOTE_FONT, PERCENT, TITLE_FONT, WRAP_TOP, _clean, _header, _widths

DATE_FORMAT = 'dd.mm.yyyy'
CITY_UNKNOWN = 'Город не указан'
TOTAL = 'Всего'


def export_filename(title, department_name='', date_from=None, date_to=None):
    """«Запросы Тез КЦ 01.12.2026–17.12.2026.xlsx»; без периода — «Запросы Тез КЦ.xlsx»."""
    name = ILLEGAL_CHARACTERS_RE.sub('', ' '.join(part for part in (title, department_name) if part)).strip()
    for char in '\\/:*?"<>|':
        name = name.replace(char, ' ')
    if date_from and date_to:
        name += ' %s–%s' % (date_from.strftime('%d.%m.%Y'), date_to.strftime('%d.%m.%Y'))
    return name + '.xlsx'


def _save(workbook):
    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)
    return stream


def _title(sheet, text, note=''):
    sheet.cell(row=1, column=1, value=_clean(text)).font = TITLE_FONT
    if note:
        sheet.cell(row=2, column=1, value=_clean(note)).font = NOTE_FONT


# ─── «Реестр запросов» (для главы ООЗ) ───────────────────────────────────────

# Колонки — в порядке владельца (18.12.2026): «айди вод/пасс, категория, тематика; от опера — описание,
# статус сделки и номер, город; дата и время обращения отдельно». Направление и источник — признаки
# запроса, которые в списке «Запросы» стоят пометкой (правило владельца того же дня: «пометка что это
# исход» — и в выгрузках): звонок входящий или исходящий, запрос из звонка или из чата Тез.
REGISTRY_COLUMNS = (
    ('Водитель / клиент', 17), ('ID', 10), ('Категория', 30), ('Тематика', 36), ('Описание оператора', 60),
    ('Статус', 20), ('№ запроса', 11), ('Город', 17), ('Дата', 11), ('Время', 8), ('Направление', 13),
    ('Источник', 12),
)
TIME_FORMAT = 'hh:mm'
TOP = Alignment(vertical='top')
# Уровень причины в «Тематике по городам» — отступом в самом тексте (по два широких пробела на уровень):
# отступ ячейки Quick Look не показывает, и дерево в просмотре выглядело бы плоским.
LEVEL_INDENT = '\u2003\u2003'


def build_registry_workbook(items, *, department_name='', date_from=None, date_to=None, truncated=False,
                            generated_by='', generated_at=None):
    """Реестр запросов: заголовок в первой строке и фильтры Excel на нём — таблицу сразу сортируют и
    сводят. ID и номер — числами, дата и время — отдельными ячейками даты и времени."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Реестр запросов'
    _header(sheet, 1, [title for title, _width in REGISTRY_COLUMNS])
    _widths(sheet, [width for _title, width in REGISTRY_COLUMNS])
    sheet.freeze_panes = 'A2'
    row_index = 1
    for item in items:
        row_index += 1
        values = [
            item.get('kind_label') or '', item.get('tez_id'), item.get('category') or '', item.get('topic') or '',
            item.get('body') or '', item.get('stage_label') or '', item.get('id'), item.get('city') or '',
            item.get('date'), item.get('time'),
            rules.DIRECTION_LABELS.get(item.get('direction'), rules.DIRECTION_LABELS[rules.DIRECTION_IN]),
            # Запрос из карточки переписки «Чатов Тез» — «WhatsApp», не «Звонок» (card_direction).
            rules.source_label(item.get('source'), item.get('card_direction')),
        ]
        for column, value in enumerate(values, start=1):
            cell = sheet.cell(row=row_index, column=column, value=_clean(value))
            cell.alignment = WRAP_TOP if column in (3, 4, 5) else TOP
            if column == 9 and value is not None:
                cell.number_format = DATE_FORMAT
            elif column == 10 and value is not None:
                cell.number_format = TIME_FORMAT
    if row_index > 1:
        sheet.auto_filter.ref = 'A1:%s%d' % (get_column_letter(len(REGISTRY_COLUMNS)), row_index)
    period = (' · %s–%s' % (date_from.strftime('%d.%m.%Y'), date_to.strftime('%d.%m.%Y'))) if date_from and date_to else ''
    note = 'Реестр запросов · %s%s · запросов: %d · выгрузил(а): %s%s.' % (
        department_name or '—', period, len(items), generated_by or '—',
        (' ' + generated_at.strftime('%d.%m.%Y %H:%M')) if generated_at else '')
    sheet.cell(row=row_index + 2, column=1, value=_clean(note)).font = NOTE_FONT
    if truncated:
        sheet.cell(row=row_index + 3, column=1, value=_clean(
            'Показаны первые %d запросов — выберите период короче, чтобы выгрузить все.' % rules.REGISTRY_LIMIT
        )).font = NOTE_FONT
    return _save(workbook)


# ─── «Тематика по городам» (для главы Тез КЦ) ────────────────────────────────

# Тон ячейки — сколько обращений, как на экране (rules.heat_level): светлее — меньше, темнее — больше.
HEAT_FILLS = {level: PatternFill('solid', fgColor=color)
              for level, color in ((1, 'EFF6FF'), (2, 'DBEAFE'), (3, 'BFDBFE'), (4, '93C5FD'))}
SECTION_FILL = PatternFill('solid', fgColor='F3F4F6')
MUTED_FONT = Font(color='6B7280')


def city_columns(table):
    """Города колонками: от частых к редким, «Город не указан» — последним (он не город)."""
    cities = [item['city'] for item in table.get('cities') or []]
    return [city for city in cities if city] + [city for city in cities if not city]


def city_rows(table):
    """Таблица queries.topic_city_table → строки листа в порядке экрана: [(вид, глубина, название,
    {город: число}, всего, есть ли подтемы)]. Вид 'section' — заголовок «Водитель» / «Клиент», когда
    в таблице больше одной ветки «кто обратился»; 'topic' — причина любого уровня."""
    tree = table.get('tree') or []
    audiences = [audience for audience in rules.AUDIENCES if any(node.get('audience') == audience for node in tree)]
    audiences += sorted({node.get('audience') for node in tree} - set(audiences), key=str)
    named = len(audiences) > 1
    result = []

    def walk(nodes, depth):
        for node in nodes:
            children = node.get('children') or []
            result.append(('topic', depth, node.get('title') or '', node.get('cities') or {}, node.get('total') or 0,
                           bool(children)))
            walk(children, depth + 1)

    for audience in audiences:
        nodes = [node for node in tree if node.get('audience') == audience]
        if named:
            result.append(('section', 0, rules.AUDIENCE_LABELS.get(audience, audience or ''), {}, None, True))
        walk(nodes, 0)
    return result


def _city_sheet(sheet, table, title, note):
    _title(sheet, title, note)
    sheet.cell(row=3, column=1, value=_clean(
        'Цвет — сколько обращений: чем темнее, тем больше. Строки с подтемами сворачиваются кнопками «−» '
        'слева.')).font = NOTE_FONT
    cities = city_columns(table)
    city_totals = {item['city']: item['count'] for item in table.get('cities') or []}
    rows = city_rows(table)
    # Тон — у тем без подтем (у причины с подтемами число — их сумма), от самого большого из этих чисел.
    peak = max([counts.get(city) or 0 for kind, _depth, _label, counts, _total, has_children in rows
                if kind == 'topic' and not has_children for city in cities if city] or [0])
    header_row = 4
    _header(sheet, header_row, ['Тематика', TOTAL] + [city or CITY_UNKNOWN for city in cities])
    _widths(sheet, [56, 10] + [13] * len(cities))
    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=3)
    # Итог ветки — над её подтемами: так Excel сворачивает подтемы под строку причины.
    sheet.sheet_properties.outlinePr.summaryBelow = False
    row_index = header_row
    for kind, depth, label, counts, total, has_children in rows:
        row_index += 1
        first = sheet.cell(row=row_index, column=1, value=_clean(label if kind == 'section' else LEVEL_INDENT * depth + label))
        if kind == 'section':
            for column in range(1, len(cities) + 3):
                sheet.cell(row=row_index, column=column).fill = SECTION_FILL
            first.font = BOLD
            continue
        first.alignment = WRAP_TOP
        # Причина с подтемами — жирным: её число — сумма строк под ней.
        if has_children or depth == 0:
            first.font = BOLD
        if depth:
            sheet.row_dimensions[row_index].outlineLevel = min(depth, 7)
        sheet.cell(row=row_index, column=2, value=total).font = BOLD
        for column, city in enumerate(cities, start=3):
            value = counts.get(city) or None
            cell = sheet.cell(row=row_index, column=column, value=value)
            if not city:
                cell.font = MUTED_FONT
            elif value and not has_children:
                level = rules.heat_level(value, peak)
                if level:
                    cell.fill = HEAT_FILLS[level]
    row_index += 1
    sheet.cell(row=row_index, column=1, value=TOTAL).font = BOLD
    sheet.cell(row=row_index, column=2, value=table.get('total') or 0).font = BOLD
    for column, city in enumerate(cities, start=3):
        sheet.cell(row=row_index, column=column, value=city_totals.get(city) or 0).font = BOLD
    for column in range(1, len(cities) + 3):
        sheet.cell(row=row_index, column=column).fill = SECTION_FILL
    if table.get('unknown'):
        sheet.cell(row=row_index + 2, column=1, value=_clean(
            'Без причины в справочнике: %d (запросы до 17.12.2026 или скрытая причина).' % table['unknown'])).font = NOTE_FONT
    sheet.cell(row=row_index + 3, column=1, value=_clean(
        'Число у причины с подтемами — обращения с любой её подтемой, без двойного счёта; обращение с двумя '
        'причинами входит в строки обеих, поэтому сумма строк бывает больше итога.')).font = NOTE_FONT


def build_cities_workbook(data, *, department_name='', date_from=None, date_to=None, generated_by='',
                          generated_at=None):
    """Два листа: «Обращения» и «Запросы» — тематика × город (queries.topics_by_city)."""
    workbook = Workbook()
    period = ('%s–%s' % (date_from.strftime('%d.%m.%Y'), date_to.strftime('%d.%m.%Y'))) if date_from and date_to else ''
    who = ('Выгрузил(а): %s · %s' % (generated_by, generated_at.strftime('%d.%m.%Y %H:%M'))) if generated_at else ''
    cards = workbook.active
    cards.title = 'Обращения'
    _city_sheet(cards, data.get('cards') or {}, 'Тематика по городам — обращения · %s %s' % (department_name, period),
                who)
    requests = workbook.create_sheet('Запросы')
    _city_sheet(requests, data.get('requests') or {},
                'Тематика по городам — запросы в отделы · %s %s' % (department_name, period), who)
    return _save(workbook)


# ─── «Ошибки в категориях» (тренинг операторов) ──────────────────────────────

def _diff_text(from_title, to_title):
    """(где, что выбрал, на что исправили) — строками: общее начало пути отдельно, без повторов."""
    common, before, after = rules.topic_diff(from_title, to_title)
    return (rules.PATH_SEPARATOR.join(common), rules.PATH_SEPARATOR.join(before) or 'без причины',
            rules.PATH_SEPARATOR.join(after))


def build_corrections_workbook(data, *, department_name='', date_from=None, date_to=None, generated_by='',
                               generated_at=None):
    """Листы: «По операторам» (сколько исправлений, доля от запросов и самая частая ошибка),
    «Исправления» (каждое: дата и время отдельно, где в дереве, что выбрал оператор, на что
    исправили) и «Частые ошибки» (пары «выбрал → исправили на» и кто так ошибался)."""
    workbook = Workbook()
    period = ('%s–%s' % (date_from.strftime('%d.%m.%Y'), date_to.strftime('%d.%m.%Y'))) if date_from and date_to else ''
    who = ('Выгрузил(а): %s · %s' % (generated_by, generated_at.strftime('%d.%m.%Y %H:%M'))) if generated_at else ''

    summary = workbook.active
    summary.title = 'По операторам'
    _title(summary, 'Ошибки в категориях · %s %s' % (department_name, period), who)
    _header(summary, 4, ['Оператор', 'Запросов за период', 'Исправлено', 'Доля исправленных',
                         'Частая ошибка: выбрал', 'Исправили на', 'Сколько раз'])
    _widths(summary, [30, 14, 13, 14, 40, 40, 12])
    summary.freeze_panes = 'B5'
    row_index = 4
    for item in data.get('operators') or []:
        row_index += 1
        top = item.get('top_error') or {}
        _where, before, after = _diff_text(top.get('from_title'), top.get('to_title')) if top else ('', '', '')
        values = [item.get('name') or '—', item.get('requests') or 0, item.get('corrections') or 0,
                  (float(item['corrections']) / float(item['requests'])) if item.get('requests') else None,
                  before if top else '', after, top.get('count') if top else None]
        for column, value in enumerate(values, start=1):
            cell = summary.cell(row=row_index, column=column, value=_clean(value))
            cell.alignment = WRAP_TOP if column in (5, 6) else TOP
            if column == 4:
                cell.number_format = PERCENT
    summary.cell(row=row_index + 2, column=1, value=_clean(
        'Доля — исправленные запросы оператора от всех его запросов за тот же период (C / B). Частая ошибка — '
        'пара «выбрал → исправили на», которая у оператора повторялась чаще других.')).font = NOTE_FONT

    detail = workbook.create_sheet('Исправления')
    _header(detail, 1, ['Дата', 'Время', '№ запроса', 'Оператор', 'Где в дереве причин', 'Оператор выбрал',
                        'Исправлено на', 'Кто исправил'])
    _widths(detail, [11, 8, 11, 26, 40, 36, 36, 24])
    detail.freeze_panes = 'A2'
    row_index = 1
    for item in data.get('items') or []:
        row_index += 1
        moment = item.get('corrected_at')
        where, before, after = _diff_text(item.get('from_title'), item.get('to_title'))
        values = [moment.date() if moment else None, moment.time().replace(second=0, microsecond=0) if moment else None,
                  item.get('request_id'), item.get('operator_name') or '—', where, before, after,
                  item.get('corrected_by_name') or '']
        for column, value in enumerate(values, start=1):
            cell = detail.cell(row=row_index, column=column, value=_clean(value))
            cell.alignment = WRAP_TOP if column in (5, 6, 7) else TOP
            if column == 1 and value is not None:
                cell.number_format = DATE_FORMAT
            elif column == 2 and value is not None:
                cell.number_format = TIME_FORMAT
    if row_index > 1:
        detail.auto_filter.ref = 'A1:H%d' % row_index

    pairs = workbook.create_sheet('Частые ошибки')
    _header(pairs, 1, ['Где в дереве причин', 'Оператор выбрал', 'Исправлено на', 'Сколько раз', 'Кто так ошибался'])
    _widths(pairs, [40, 36, 36, 12, 44])
    pairs.freeze_panes = 'A2'
    row_index = 1
    for item in data.get('pairs') or []:
        row_index += 1
        where, before, after = _diff_text(item.get('from_title'), item.get('to_title'))
        people = ', '.join('%s (%d)' % (person.get('name') or '—', person.get('count') or 0) if (person.get('count') or 0) > 1
                           else (person.get('name') or '—') for person in item.get('operators') or [])
        for column, value in enumerate([where, before, after, item.get('count') or 0, people], start=1):
            pairs.cell(row=row_index, column=column, value=_clean(value)).alignment = WRAP_TOP if column != 4 else TOP
    for sheet in (summary, detail, pairs):
        for column in range(1, sheet.max_column + 1):
            sheet.column_dimensions[get_column_letter(column)].bestFit = False
    return _save(workbook)
