# -*- coding: utf-8 -*-
"""Выгрузки раздела «Запросы КЦ» в xlsx (владелец, 17.12.2026).

- Запросы списком — для главы ООЗ: ID водителя или клиента, категория (тип), тематика (причина),
  описание оператора, статус и номер, город, дата и время. С фильтрами экрана.
- «Тематика по городам» — для главы Тез КЦ: обращения и запросы, причина × город.
- «Ошибки в категориях» — что ООЗ исправила за операторами: для тренинга.

Числа лежат числами, даты — датой с форматом 'dd.mm.yyyy hh:mm' (строчными: Quick Look читает
'DD' как день года). Телефон и номер заказа — текстом, без зелёного уголка «Число сохранено как
текст» (узел <ignoredErrors> дописывается в готовый файл: openpyxl его не пишет).
"""

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.utils import get_column_letter

from . import rules
from .report import BOLD, NOTE_FONT, PERCENT, TITLE_FONT, WRAP_TOP, _clean, _header, _widths

DATETIME_FORMAT = 'dd.mm.yyyy hh:mm'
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


def _title(sheet, text, note=''):
    sheet.cell(row=1, column=1, value=_clean(text)).font = TITLE_FONT
    if note:
        sheet.cell(row=2, column=1, value=_clean(note)).font = NOTE_FONT


# ─── Запросы списком (для главы ООЗ) ─────────────────────────────────────────

REQUEST_COLUMNS = (
    ('№ запроса', 10), ('Дата и время', 17), ('Кто обратился', 13), ('ID водителя / клиента', 14),
    ('Имя', 26), ('Телефон', 16), ('Город', 14), ('Отдел', 18), ('Категория (тип запроса)', 26),
    ('Тематика (причина)', 44), ('Описание оператора', 56), ('Номер заказа', 14), ('Статус', 20),
    ('Ответственный', 24), ('Оператор', 24), ('Итог / причина отмены', 44), ('Закрыт', 17),
    # 18.12.2026: откуда запрос — «Звонок» (карточка звонка) или «Чат Тез» (API партнёра).
    ('Источник', 14),
    # 18.12.2026: входящий или исходящий — у ведущих запросы обоих направлений одной доской.
    ('Направление', 14),
)


def build_requests_workbook(rows, names, labels, *, department_name='', generated_by='', generated_at=None):
    """Запросы — по строке на запрос, в колонках REQUEST_COLUMNS. names — аккаунты строк
    (queries.account_names), labels — свои названия статусов отделов."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Запросы'
    _header(sheet, 1, [title for title, _width in REQUEST_COLUMNS])
    _widths(sheet, [width for _title, width in REQUEST_COLUMNS])
    sheet.freeze_panes = 'B2'
    row_index = 1
    for item in rows:
        row_index += 1
        account = (names or {}).get(item.get('account_id')) or {}
        kind = account.get('kind')
        values = [
            item['id'], item.get('created_at'),
            rules.KIND_LABELS.get(kind, 'Без аккаунта') if kind else 'Без аккаунта',
            account.get('tez_id'), account.get('full_name') or '',
            rules.format_phone(item.get('phone')) or (item.get('phone') or ''),
            item.get('city') or account.get('city') or '',
            item.get('destination_title') or 'Без отдела', item.get('type_title') or '',
            item.get('topic_title') or '', item.get('body') or '', item.get('order_number') or '',
            rules.stage_label(item.get('stage'), (labels or {}).get(item.get('department_id'))),
            item.get('assignee_name') or '', item.get('created_by_name') or '', item.get('resolution') or '',
            item.get('resolved_at'), rules.source_label(item.get('source')),
            rules.DIRECTION_LABELS.get(item.get('direction'), rules.DIRECTION_LABELS[rules.DIRECTION_IN]),
        ]
        for column, value in enumerate(values, start=1):
            cell = sheet.cell(row=row_index, column=column, value=_clean(value))
            if column in (2, 17) and value is not None:
                cell.number_format = DATETIME_FORMAT
            if column in (10, 11, 16):
                cell.alignment = WRAP_TOP
    note_row = row_index + 2
    sheet.cell(row=note_row, column=1, value=_clean(
        'Выгрузил(а): %s · %s · запросов: %d. Телефон и номер заказа — текстом: так не теряются ведущие нули.'
        % (generated_by or '—', generated_at.strftime('%d.%m.%Y %H:%M') if generated_at else '', len(rows)))).font = NOTE_FONT
    sqref = None
    if row_index >= 2:
        sqref = 'F2:F%d L2:L%d' % (row_index, row_index)
    return _save(workbook, {'xl/worksheets/sheet1.xml': sqref} if sqref else None)


# ─── «Тематика по городам» (для главы Тез КЦ) ────────────────────────────────

def city_rows(table):
    """Таблица queries.topic_city_table → строки: [(путь причины, глубина, {город: число}, всего)]
    в порядке дерева; у ветки с несколькими «кто звонит» — пометка ветки в начале пути."""
    audiences = {node.get('audience') for node in table.get('tree') or []}
    named = len(audiences) > 1
    result = []

    def walk(nodes, path, depth, audience):
        for node in nodes:
            root = node.get('audience') if depth == 0 else audience
            titles = path + [node.get('title') or '']
            label = rules.PATH_SEPARATOR.join(titles)
            if named and root:
                label = '%s · %s' % (rules.AUDIENCE_LABELS.get(root, ''), label)
            result.append((label, depth, node.get('cities') or {}, node.get('total') or 0))
            walk(node.get('children') or [], titles, depth + 1, root)

    walk(table.get('tree') or [], [], 0, None)
    return result


def _city_sheet(sheet, table, title, note):
    _title(sheet, title, note)
    cities = [item['city'] for item in table.get('cities') or []]
    header_row = 4
    _header(sheet, header_row, ['Тематика'] + [city or CITY_UNKNOWN for city in cities] + [TOTAL])
    _widths(sheet, [64] + [13] * len(cities) + [10])
    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=2)
    row_index = header_row
    for label, depth, counts, total in city_rows(table):
        row_index += 1
        cell = sheet.cell(row=row_index, column=1, value=_clean(label))
        if depth == 0:
            cell.font = BOLD
        for column, city in enumerate(cities, start=2):
            sheet.cell(row=row_index, column=column, value=counts.get(city) or None)
        total_cell = sheet.cell(row=row_index, column=len(cities) + 2, value=total)
        total_cell.font = BOLD
    row_index += 1
    sheet.cell(row=row_index, column=1, value='Всего').font = BOLD
    for column, item in enumerate(table.get('cities') or [], start=2):
        sheet.cell(row=row_index, column=column, value=item['count']).font = BOLD
    sheet.cell(row=row_index, column=len(cities) + 2, value=table.get('total') or 0).font = BOLD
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

def build_corrections_workbook(data, *, department_name='', date_from=None, date_to=None, generated_by='',
                               generated_at=None):
    """Листы: «По операторам» (сколько исправлений и доля от запросов), «Исправления» (каждое),
    «Частые ошибки» (пары «выбрал → исправили на»)."""
    workbook = Workbook()
    period = ('%s–%s' % (date_from.strftime('%d.%m.%Y'), date_to.strftime('%d.%m.%Y'))) if date_from and date_to else ''
    who = ('Выгрузил(а): %s · %s' % (generated_by, generated_at.strftime('%d.%m.%Y %H:%M'))) if generated_at else ''

    summary = workbook.active
    summary.title = 'По операторам'
    _title(summary, 'Ошибки в категориях · %s %s' % (department_name, period), who)
    _header(summary, 4, ['Оператор', 'Исправлений', 'Запросов за период', 'Доля исправленных'])
    _widths(summary, [34, 14, 18, 18])
    row_index = 4
    for item in data.get('operators') or []:
        row_index += 1
        summary.cell(row=row_index, column=1, value=_clean(item.get('name') or '—'))
        summary.cell(row=row_index, column=2, value=item.get('corrections') or 0)
        summary.cell(row=row_index, column=3, value=item.get('requests') or 0)
        share = summary.cell(row=row_index, column=4, value=(
            float(item['corrections']) / float(item['requests']) if item.get('requests') else None))
        share.number_format = PERCENT
    summary.cell(row=row_index + 2, column=1, value=_clean(
        'Доля — исправленные запросы оператора от всех его запросов за тот же период (B / C).')).font = NOTE_FONT

    detail = workbook.create_sheet('Исправления')
    _header(detail, 1, ['Дата и время', '№ запроса', 'Оператор', 'Оператор выбрал', 'Исправлено на', 'Кто исправил'])
    _widths(detail, [17, 11, 26, 46, 46, 24])
    detail.freeze_panes = 'A2'
    row_index = 1
    for item in data.get('items') or []:
        row_index += 1
        values = [item.get('corrected_at'), item.get('request_id'), item.get('operator_name') or '—',
                  item.get('from_title') or 'без причины', item.get('to_title') or '', item.get('corrected_by_name') or '']
        for column, value in enumerate(values, start=1):
            cell = detail.cell(row=row_index, column=column, value=_clean(value))
            if column == 1 and value is not None:
                cell.number_format = DATETIME_FORMAT
            if column in (4, 5):
                cell.alignment = WRAP_TOP

    pairs = workbook.create_sheet('Частые ошибки')
    _header(pairs, 1, ['Оператор выбрал', 'Исправлено на', 'Сколько раз'])
    _widths(pairs, [46, 46, 13])
    row_index = 1
    for item in data.get('pairs') or []:
        row_index += 1
        pairs.cell(row=row_index, column=1, value=_clean(item.get('from_title') or 'без причины')).alignment = WRAP_TOP
        pairs.cell(row=row_index, column=2, value=_clean(item.get('to_title') or '')).alignment = WRAP_TOP
        pairs.cell(row=row_index, column=3, value=item.get('count') or 0)
    for sheet in (summary, detail, pairs):
        for column in range(1, sheet.max_column + 1):
            sheet.column_dimensions[get_column_letter(column)].bestFit = False
    return _save(workbook)
