# -*- coding: utf-8 -*-
"""Выгрузки раздела «Запросы КЦ» в xlsx (владелец, 17–18.12.2026).

- «Реестр запросов» — для главы ООЗ: колонки прежней выгрузки списка «Запросы» — номер, кто обратился
  и его ID, отдел, категория и тематика, описание оператора, статус, ответственный, итог; дата и время
  обращения и закрытия — отдельными колонками. Отчётом за период и выгрузкой списка «Запросы» с его
  фильтрами — одни и те же колонки.
- «Тематика по городам» — для главы Тез КЦ: обращения и запросы, причина × город.
- «Ошибки в категориях» — что ООЗ исправила за операторами: для тренинга.

Числа лежат числами, дата и время — ячейками даты и времени с форматами 'dd.mm.yyyy' и 'hh:mm'
(строчными: Quick Look читает 'DD' как день года). Номер заказа — текстом, без зелёного уголка «Число
сохранено как текст» (узел <ignoredErrors> дописывается в готовый файл: openpyxl его не пишет).
"""

from io import BytesIO
from statistics import median
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import rules
from .report import (
    BOLD, HEADER_FILL, NOTE_FONT, PERCENT, WRAP_TOP, _band, _clean, _grid, _header, _widths, scale_color,
)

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


def _suppress_number_as_text(stream, sqrefs):
    """Гасит «Число сохранено как текст» у диапазонов {путь листа: 'A2:A9'} — так же, как
    _excel_suppress_number_as_text_warning в bot_schedule2 (сюда не импортируется: цикл)."""
    tags_after = ('<smartTags', '<drawing', '<legacyDrawing', '<picture', '<oleObjects', '<controls',
                  '<webPublishItems', '<tableParts', '<extLst')
    source = ZipFile(stream)
    patched = BytesIO()
    try:
        with ZipFile(patched, 'w', ZIP_DEFLATED) as target:
            for item in source.infolist():
                data = source.read(item.filename)
                sqref = sqrefs.get(item.filename)
                if sqref:
                    xml = data.decode('utf-8')
                    if '<ignoredErrors' not in xml:
                        node = '<ignoredErrors><ignoredError sqref="%s" numberStoredAsText="1"/></ignoredErrors>' % sqref
                        positions = [pos for pos in (xml.find(tag) for tag in tags_after) if pos != -1]
                        insert_at = min(positions) if positions else xml.rfind('</worksheet>')
                        if insert_at != -1:
                            data = (xml[:insert_at] + node + xml[insert_at:]).encode('utf-8')
                target.writestr(item, data)
    finally:
        source.close()
    patched.seek(0)
    return patched


def _save(workbook, sqrefs=None):
    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)
    return _suppress_number_as_text(stream, sqrefs) if sqrefs else stream


# ─── «Реестр запросов» (для главы ООЗ) ───────────────────────────────────────

# Колонки — те же, что в прежней выгрузке списка «Запросы», с правками владельца (18.12.2026): дата и время
# обращения и закрытия — отдельными колонками («дата и время обращения отдельно», «столбец закрыт нужно
# разделить на две»); отдел — по ветке причины, когда отдела-получателя нет («отдел по ветке причины»);
# категория и тематика — разными колонками («в один столбец Финансовые запросы, рядом подтема»;
# rules.registry_topic). Направление и источник — признаки запроса, которые в списке стоят пометкой.
REGISTRY_COLUMNS = (
    ('№ запроса', 14), ('Дата обращения', 13), ('Время обращения', 12), ('Кто обратился', 15),
    ('ID водителя / клиента', 14), ('Имя', 26), ('Телефон', 16), ('Город', 15), ('Отдел', 16), ('Категория', 28),
    ('Тематика', 34), ('Описание оператора', 56), ('Номер заказа', 16), ('Статус', 20), ('Ответственный', 26),
    ('Оператор', 26), ('Итог / причина отмены', 40), ('Дата закрытия', 13), ('Время закрытия', 12),
    ('Источник', 13), ('Направление', 15),
)
_REGISTRY_TITLES = [title for title, _width in REGISTRY_COLUMNS]
_REGISTRY_INDEX = {title: index + 1 for index, title in enumerate(_REGISTRY_TITLES)}
_REGISTRY_WRAP = {_REGISTRY_INDEX[title] for title in ('Категория', 'Тематика', 'Описание оператора',
                                                       'Итог / причина отмены')}
_REGISTRY_DATES = {_REGISTRY_INDEX['Дата обращения'], _REGISTRY_INDEX['Дата закрытия']}
_REGISTRY_TIMES = {_REGISTRY_INDEX['Время обращения'], _REGISTRY_INDEX['Время закрытия']}
TIME_FORMAT = 'hh:mm'
TOP = Alignment(vertical='top')
# Уровень причины в «Тематике по городам» — отступом в самом тексте (по два широких пробела на уровень):
# отступ ячейки Quick Look не показывает, и дерево в просмотре выглядело бы плоским.
LEVEL_INDENT = '\u2003\u2003'


def registry_values(item):
    """Строка реестра (rules.registry_row) → значения колонок REGISTRY_COLUMNS по порядку."""
    return [
        item.get('id'), item.get('date'), item.get('time'), item.get('kind_label') or '', item.get('tez_id'),
        item.get('name') or '', item.get('phone') or '', item.get('city') or '', item.get('department') or '',
        item.get('category') or '', item.get('topic') or '', item.get('body') or '', item.get('order_number') or '',
        item.get('stage_label') or '', item.get('assignee') or '', item.get('author') or '', item.get('resolution') or '',
        item.get('closed_date'), item.get('closed_time'),
        # Запрос из карточки переписки «Чатов Тез» — «WhatsApp», не «Звонок» (card_direction).
        rules.source_label(item.get('source'), item.get('card_direction')),
        rules.DIRECTION_LABELS.get(item.get('direction'), rules.DIRECTION_LABELS[rules.DIRECTION_IN]),
    ]


def build_registry_workbook(items, *, department_name='', date_from=None, date_to=None, truncated=False,
                            generated_by='', generated_at=None):
    """Реестр запросов: заголовок в первой строке и фильтры Excel на нём — таблицу сразу сортируют и
    сводят. № и ID — числами, даты и время — ячейками даты и времени, номер заказа — текстом (ведущие
    нули), без зелёного уголка «Число сохранено как текст»."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Реестр запросов'
    _header(sheet, 1, _REGISTRY_TITLES)
    _widths(sheet, [width for _title, width in REGISTRY_COLUMNS])
    sheet.freeze_panes = 'B2'
    row_index = 1
    for item in items:
        row_index += 1
        for column, value in enumerate(registry_values(item), start=1):
            cell = sheet.cell(row=row_index, column=column, value=_clean(value))
            cell.alignment = WRAP_TOP if column in _REGISTRY_WRAP else TOP
            if column in _REGISTRY_DATES and value is not None:
                cell.number_format = DATE_FORMAT
            elif column in _REGISTRY_TIMES and value is not None:
                cell.number_format = TIME_FORMAT
    _grid(sheet, 2, row_index, len(REGISTRY_COLUMNS))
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
    order = get_column_letter(_REGISTRY_INDEX['Номер заказа'])
    return _save(workbook, {'xl/worksheets/sheet1.xml': '%s2:%s%d' % (order, order, row_index)} if row_index > 1 else None)


# ─── «Тематика по городам» (для главы Тез КЦ) ────────────────────────────────

# Вид — как таблицы владельца (18.12.2026: «сделай такую цветокоррекцию во всех досках»): заголовок — жёлтой полосой,
# шапка, ветки и «Всего» — голубым, сетка; число — в цветах трёхцветной шкалы Excel (report.scale_color): наименьшее —
# зелёный, медиана — жёлтый, наибольшее — красный.
SECTION_FILL = HEADER_FILL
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
    """Лист «Тематика по городам»: жёлтый заголовок, сразу под ним шапка «Тематика | Всего | города…», ветки
    «Водитель / Клиент» и итог — голубым, числа тем без подтем — в цветах шкалы; пояснения — под таблицей."""
    cities = city_columns(table)
    city_totals = {item['city']: item['count'] for item in table.get('cities') or []}
    rows = city_rows(table)
    last = len(cities) + 2
    _band(sheet, 1, last, title)
    header_row = 2
    _header(sheet, header_row, ['Тематика', TOTAL] + [city or CITY_UNKNOWN for city in cities])
    _widths(sheet, [56, 10] + [13] * len(cities))
    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=3)
    # Цвет — у тем без подтем (у причины с подтемами число — их сумма), по шкале из их чисел.
    numbers = [counts.get(city) for kind, _depth, _label, counts, _total, has_children in rows
               if kind == 'topic' and not has_children for city in cities if city and counts.get(city)]
    scale = (min(numbers), median(numbers), max(numbers)) if numbers else None
    # Итог ветки — над её подтемами: так Excel сворачивает подтемы под строку причины.
    sheet.sheet_properties.outlinePr.summaryBelow = False
    row_index = header_row
    for kind, depth, label, counts, total, has_children in rows:
        row_index += 1
        first = sheet.cell(row=row_index, column=1, value=_clean(label if kind == 'section' else LEVEL_INDENT * depth + label))
        if kind == 'section':
            for column in range(1, last + 1):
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
            elif value and not has_children and scale:
                color = scale_color(value, *scale)
                if color:
                    cell.fill = PatternFill('solid', fgColor=color)
    row_index += 1
    sheet.cell(row=row_index, column=1, value=TOTAL).font = BOLD
    sheet.cell(row=row_index, column=2, value=table.get('total') or 0).font = BOLD
    for column, city in enumerate(cities, start=3):
        sheet.cell(row=row_index, column=column, value=city_totals.get(city) or 0).font = BOLD
    for column in range(1, last + 1):
        sheet.cell(row=row_index, column=column).fill = SECTION_FILL
    _grid(sheet, header_row + 1, row_index, last)
    notes = [note] if note else []
    if table.get('unknown'):
        notes.append('Без причины в справочнике: %d (запросы до 17.12.2026 или скрытая причина).' % table['unknown'])
    notes.append('Число у причины с подтемами — обращения с любой её подтемой, без двойного счёта; обращение с двумя '
                 'причинами входит в строки обеих, поэтому сумма строк бывает больше итога.')
    for offset, text in enumerate(notes, start=2):
        sheet.cell(row=row_index + offset, column=1, value=_clean(text)).font = NOTE_FONT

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
    _band(summary, 1, 7, 'Ошибки в категориях · %s %s' % (department_name, period))
    _header(summary, 2, ['Оператор', 'Запросов за период', 'Исправлено', 'Доля исправленных',
                         'Частая ошибка: выбрал', 'Исправили на', 'Сколько раз'])
    _widths(summary, [30, 14, 13, 14, 40, 40, 12])
    summary.freeze_panes = 'B3'
    row_index = 2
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
    _grid(summary, 3, row_index, 7)
    summary.cell(row=row_index + 2, column=1, value=_clean(
        'Доля — исправленные запросы оператора от всех его запросов за тот же период (C / B). Частая ошибка — '
        'пара «выбрал → исправили на», которая у оператора повторялась чаще других.')).font = NOTE_FONT
    if who:
        summary.cell(row=row_index + 3, column=1, value=_clean(who)).font = NOTE_FONT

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
    _grid(detail, 2, row_index, 8)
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
    _grid(pairs, 2, row_index, 5)
    for sheet in (summary, detail, pairs):
        for column in range(1, sheet.max_column + 1):
            sheet.column_dimensions[get_column_letter(column)].bestFit = False
    return _save(workbook)
