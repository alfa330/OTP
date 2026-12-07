# -*- coding: utf-8 -*-
"""Выгрузки «Нелинейных вакансий» в Excel (владелец 07.12.2026: «выгрузить информацию в excel по статистике каждой
вакансии и по статистике конкретной вакансии»).

Все вакансии — лист «Вакансии» в колонках его отчёта «Recruitment report.xlsx» (nonlinear.EXPORT_COLUMNS: те же
заголовки, тот же порядок, синие и зелёные заголовки как в файле): выгрузку можно продолжать вести как прежний файл.
Одна вакансия — та же строка, лист «Кандидаты» (каждое резюме: шаги с датами, отказ, ссылки) и лист «Описание».

Книги маленькие (вакансий — десятки, резюме — сотни), поэтому обычная книга, а не потоковая. Телефон пишется
«+7 707 123 45 01»: такую строку Excel не считает числом и не ставит «число сохранено как текст».
"""

from io import BytesIO

from . import nonlinear as nl

HEADER_FONT_COLOR = 'FFFFFF'
DATE_FORMAT = 'DD.MM.YYYY'


def _phone_text(value):
    digits = ''.join(ch for ch in str(value or '') if ch.isdigit())
    if len(digits) == 11 and digits[0] in '78':
        digits = digits[1:]
    if len(digits) == 10:
        return '+7 %s %s %s %s' % (digits[:3], digits[3:6], digits[6:8], digits[8:])
    return str(value or '') or None


def _header(sheet, columns, fills=None):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    for index, column in enumerate(columns, start=1):
        label, width = column[0], column[1]
        fill = (fills or {}).get(index) or (column[2] if len(column) > 2 else '1F2937')
        cell = sheet.cell(row=1, column=index, value=label)
        cell.fill = PatternFill('solid', fgColor=fill)
        cell.font = Font(bold=True, color=HEADER_FONT_COLOR)
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.row_dimensions[1].height = 48
    sheet.freeze_panes = 'A2'


def _vacancy_rows(sheet, lines):
    from openpyxl.styles import Alignment
    for line in lines:
        sheet.append(line)
        row = sheet.max_row
        for index in nl.EXPORT_DATE_COLUMNS:
            cell = sheet.cell(row=row, column=index + 1)
            if cell.value is not None and not isinstance(cell.value, str):
                cell.number_format = DATE_FORMAT
        for index in nl.EXPORT_PERCENT_COLUMNS:
            sheet.cell(row=row, column=index + 1).number_format = '0.00%'
        sheet.cell(row=row, column=5).alignment = Alignment(wrap_text=True, vertical='top')


def _about(book, title, generated_by, now, rows=()):
    sheet = book.create_sheet('О выгрузке')
    sheet.column_dimensions['A'].width = 22
    sheet.column_dimensions['B'].width = 70
    for label, value in (('Выгрузка', title), ('Сформирована', now.strftime('%d.%m.%Y %H:%M')),
                         ('Кто выгрузил', generated_by or '')) + tuple(rows):
        sheet.append([label, value])


def _bytes(book):
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def vacancies_book(lines, *, generated_by=None, now):
    """Все вакансии по отбору — строкой каждая (колонки отчёта рекрутера)."""
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    sheet.title = 'Вакансии'
    _header(sheet, nl.EXPORT_COLUMNS)
    _vacancy_rows(sheet, lines)
    if lines:
        sheet.auto_filter.ref = 'A1:%s%d' % (_letter(len(nl.EXPORT_COLUMNS)), len(lines) + 1)
    _about(book, 'Воронка найма · Нелинейные вакансии', generated_by, now, (
        ('Вакансий', len(lines)),
        ('Как считается', 'Дни в работе — от открытия до закрытия, у открытой — до сегодня. % выполнения сроков — '
                          'плановые дни ÷ дни в работе. Резюме и шаги — сколько кандидатов дошло до шага (отказ после '
                          'шага его не отменяет). Принятый — кандидат, принявший предложение.'),
    ))
    return _bytes(book)


def vacancy_book(vacancy, line, candidate_rows, *, generated_by=None, now):
    """Одна вакансия: строка статистики, кандидаты, описание."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment
    book = Workbook()
    sheet = book.active
    sheet.title = 'Вакансия'
    _header(sheet, nl.EXPORT_COLUMNS)
    _vacancy_rows(sheet, [line])

    people = book.create_sheet('Кандидаты')
    _header(people, [(label, width, '1F2937') for label, width in nl.CANDIDATE_EXPORT_COLUMNS])
    for values in candidate_rows:
        values = list(values)
        values[1] = _phone_text(values[1])
        people.append(values)
        row = people.max_row
        for index, value in enumerate(values, start=1):
            if value is not None and hasattr(value, 'year') and not isinstance(value, str):
                people.cell(row=row, column=index).number_format = DATE_FORMAT
    if candidate_rows:
        people.auto_filter.ref = 'A1:%s%d' % (_letter(len(nl.CANDIDATE_EXPORT_COLUMNS)), len(candidate_rows) + 1)

    texts = [(label, vacancy.get(key)) for key, label in (('description', 'Описание'), ('portrait', 'Портрет'),
                                                          ('requirements', 'Требования')) if vacancy.get(key)]
    if texts:
        about = book.create_sheet('Описание')
        about.column_dimensions['A'].width = 16
        about.column_dimensions['B'].width = 110
        for label, text in texts:
            about.append([label, text])
            about.cell(row=about.max_row, column=2).alignment = Alignment(wrap_text=True, vertical='top')
            about.cell(row=about.max_row, column=1).alignment = Alignment(vertical='top')
    _about(book, 'Вакансия «%s»' % vacancy.get('title'), generated_by, now, (('Резюме', len(candidate_rows)),))
    return _bytes(book)


def _letter(index):
    from openpyxl.utils import get_column_letter
    return get_column_letter(index)
