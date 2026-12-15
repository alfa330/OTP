# -*- coding: utf-8 -*-
"""Файл выгрузки «Шаттла»: новые обращения, которые СВ забирает на регистрацию.

Один лист. Колонки водителя — в порядке владельца (водитель, driver_id, ВУ,
машина, парк, телефон): по нему регистрируют, и копировать удобнее слева
направо. Перед ними — номер и дата обращения, после — кто его завёл.

Соглашения те же, что у выгрузок «Обращений» и «Жалоб»:

* driver_id, ВУ и телефон — ТЕКСТОМ (числом теряются ведущие нули, длинный
  номер уезжает в экспоненту), зелёный уголок «число как текст» гасится тегом
  <ignoredErrors> — функция приходит аргументом, она живёт в монолите;
* дата — настоящей датой, формат строчными 'dd.mm.yyyy hh:mm': Quick Look на
  Mac читает 'DD' как день года и показывает «349.12.2026»;
* книга потоковая (write_only), ширины и закрепление шапки — до первой строки.
"""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

HEADER_FILL = PatternFill('solid', fgColor='1F2937')
HEADER_FONT = Font(bold=True, color='FFFFFF')
HEADER_ALIGN = Alignment(horizontal='center', vertical='center', wrap_text=True)
TOP = Alignment(vertical='top')
DATE_FORMAT = 'dd.mm.yyyy hh:mm'

COLUMNS = [
    # (заголовок, ключ строки, ширина)
    ('№ обращения', 'id', 12),
    ('Дата обращения', 'created_at', 17),
    ('ФИО водителя', 'driver_name', 32),
    # Так, как назвал поле владелец: по этому слову ID ищут во Флите.
    ('driver_id', 'driver_id', 36),
    ('Номер ВУ', 'driver_licence', 16),
    ('Машина', 'driver_car', 30),
    ('Таксопарк', 'driver_park', 22),
    ('Телефон водителя', 'driver_phone', 18),
    ('Завёл обращение', 'created_by_name', 28),
]

TEXT_KEYS = ('driver_id', 'driver_licence', 'driver_phone')
SHEET_TITLE = 'Шаттл'


def _clean(value):
    if isinstance(value, str):
        return ILLEGAL_CHARACTERS_RE.sub('', value)
    return value


def text_ranges(rows_count):
    """sqref для <ignoredErrors>: по диапазону на каждую текстовую колонку через
    пробел — они стоят не подряд (между ВУ и телефоном машина и парк)."""
    keys = [key for _title, key, _width in COLUMNS]
    letters = [get_column_letter(keys.index(key) + 1) for key in TEXT_KEYS]
    return ' '.join('%s2:%s%d' % (letter, letter, rows_count + 1) for letter in letters)


def build_workbook(items, *, text_warning_patch=None):
    book = Workbook(write_only=True)
    sheet = book.create_sheet(SHEET_TITLE)
    for index, (_title, _key, width) in enumerate(COLUMNS, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = 'A2'

    header = []
    for title, _key, _width in COLUMNS:
        cell = WriteOnlyCell(sheet, value=title)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = HEADER_ALIGN
        header.append(cell)
    sheet.append(header)

    for item in items:
        row = []
        for _title, key, _width in COLUMNS:
            value = item.get(key)
            if key not in ('id', 'created_at'):
                value = _clean(str(value or ''))
            cell = WriteOnlyCell(sheet, value=value if value != '' else None)
            if key == 'created_at' and value:
                cell.number_format = DATE_FORMAT
            if key in TEXT_KEYS:
                cell.number_format = '@'
            cell.alignment = TOP
            row.append(cell)
        sheet.append(row)

    stream = BytesIO()
    book.save(stream)
    stream.seek(0)
    if text_warning_patch and items:
        try:
            stream = text_warning_patch(stream, text_ranges(len(items)))
            stream.seek(0)
        except Exception:  # noqa: BLE001 — уголок в Excel не повод терять выгрузку
            stream.seek(0)
    return stream


def filename(export_id, created_at):
    """«Шаттл — выгрузка 12 от 15.12.2026 16-40.xlsx». Двоеточие во времени
    Windows в имени файла не примет — часы и минуты через дефис."""
    stamp = created_at.strftime('%d.%m.%Y %H-%M') if created_at else ''
    return ('Шаттл — выгрузка %s от %s.xlsx' % (export_id, stamp)).replace('  ', ' ')
