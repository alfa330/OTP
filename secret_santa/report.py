# -*- coding: utf-8 -*-
"""Выгрузка учёта «Тайного Санты» в Excel — сначала для СЗоВ (владелец 07.12.2026:
«сделать кнопку выгрузки для сзов… все колонки которые сейчас есть»; затем —
«нужно сделать так чтобы в выгрузке были все вне зависимости участвует он или нет»),
с 08.12.2026 — для всех отделов в игре.

Один лист «Сотрудники»: строки — все, кто в учёте отдела (состав игры), вступили
они или нет, в том же порядке, что в учёте; колонки — те же, что видят в учёте
руководитель и супер-админы, вместе с «Принёс подарок». У не вступившего в
«Вступил» — «—» или «Открыто после срока», как в учёте; дальше — «—». Убранные
из игры этого года (08.12.2026) — в конце, с «Убран(а) из игры» в «Вступил».
Подписи колонок — дословно как в шапке учёта (SantaSettings.jsx), это сторожит тест.

Соглашения выгрузок портала: шапка тёмной заливкой и закреплена, у колонок
автофильтр, «Вступил» — настоящей датой (сортируется), длинное пожелание
переносится внутри ячейки. Пары, заданные руководителем заранее, в файл не идут
(service.export_people): в «Дарит подарок» — кого человек вытянул.

Игра без жеребьёвки (09.12.2026, СЗоВ: «в таблице должно остаться сотрудник,
вступление, пожелание и отметка, что человек принёс подарок») — те же четыре
колонки, что в учёте (NO_DRAW_COLUMNS): пар нет, «Принёс подарок» — у вступившего.
"""

import re
from datetime import date, datetime
from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

SHEET_TITLE = 'Сотрудники'

# Подпись — дословно как в шапке учёта; ширина — в символах.
COLUMNS = (
    ('Сотрудник', 34),
    ('Вступил', 13),
    ('Пожелание', 60),
    ('Дарит подарок', 34),
    ('Его Санта', 34),
    ('Принёс подарок', 16),
)

# Игра без жеребьёвки (09.12.2026): пар нет — четыре колонки, как в учёте.
NO_DRAW_COLUMNS = (
    ('Сотрудник', 34),
    ('Вступил', 13),
    ('Пожелание', 60),
    ('Принёс подарок', 16),
)

NONE = '—'
BROUGHT = 'Да'
NOT_BROUGHT = 'Нет'
# Пометки ушедших — те же, что у имени в учёте.
RECEIVER_GONE = 'ушёл(ла) из игры, тянет заново'
SANTA_GONE = 'ушёл(ла) из игры'
# Не вступил, но вступление открыто после срока — как метка «Открыто» в учёте.
LATE_JOIN_OPEN = 'Открыто после срока'
# Убран из игры этого года (08.12.2026) — в конце файла, остальные колонки пустые.
REMOVED = 'Убран(а) из игры'

HEADER_FILL = PatternFill('solid', fgColor='1F2937')
HEADER_FONT = Font(bold=True, color='FFFFFF')
HEADER_ALIGN = Alignment(horizontal='center', vertical='center', wrap_text=True)
TOP = Alignment(vertical='top')
WRAP_TOP = Alignment(vertical='top', wrap_text=True)
CENTER_TOP = Alignment(horizontal='center', vertical='top')
# Строчными: Excel читает «DD» и «dd» одинаково, а просмотр файлов на Mac (Quick Look)
# понимает «DD» как номер дня в году — 2 декабря выходило «336.12.2026».
DAY_FORMAT = 'dd.mm.yyyy'


def _text(value):
    """Строка для ячейки: без управляющих символов, которые openpyxl не пишет."""
    return ILLEGAL_CHARACTERS_RE.sub('', str(value or '')).strip()


def _day(value):
    """День вступления из ISO-строки учёта (время Алматы без пояса) — или None."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or '')[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _who(person, gone_note):
    """Имя в «Дарит подарок» / «Его Санта»: ушедший из игры — с пометкой, как на экране."""
    if not person:
        return NONE
    name = _text(person.get('name')) or NONE
    return name if person.get('in_game', True) else '%s — %s' % (name, gone_note)


def _joined_cell(person):
    """«Вступил»: день вступления — у вступившего; у остальных — открыто ли им
    вступление после срока, иначе «—»."""
    if person.get('joined'):
        return _day(person.get('accepted_at') or person.get('joined_at'))
    return LATE_JOIN_OPEN if person.get('late_join') else NONE


def row_values(person, no_draw=False):
    """Значения строки сотрудника по COLUMNS (без форматов) — их же проверяет тест;
    no_draw — по NO_DRAW_COLUMNS: отметка подарка — у вступившего."""
    columns = NO_DRAW_COLUMNS if no_draw else COLUMNS
    if person.get('removed'):
        return [_text(person.get('name')), REMOVED] + [NONE] * (len(columns) - 2)
    if no_draw:
        brought = (BROUGHT if person.get('gift') else NOT_BROUGHT) if person.get('joined') else NONE
        return [_text(person.get('name')), _joined_cell(person), _text(person.get('wish')) or NONE, brought]
    receiver = person.get('receiver')
    if not receiver:
        brought = NONE
    else:
        brought = BROUGHT if person.get('gift') else NOT_BROUGHT
    return [
        _text(person.get('name')),
        _joined_cell(person),
        _text(person.get('wish')) or NONE,
        _who(receiver, RECEIVER_GONE),
        _who(person.get('santa'), SANTA_GONE),
        brought,
    ]


def build_workbook(people, no_draw=False):
    """Книга xlsx: строки — сотрудники учёта (service.export_people), вступили они
    или нет; no_draw — игра без жеребьёвки, колонки NO_DRAW_COLUMNS. Возвращает
    BytesIO, готовый к send_file."""
    columns = NO_DRAW_COLUMNS if no_draw else COLUMNS
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SHEET_TITLE
    for index, (title, width) in enumerate(columns, start=1):
        cell = sheet.cell(row=1, column=index, value=title)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = HEADER_ALIGN
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.row_dimensions[1].height = 22
    for row_index, person in enumerate(people, start=2):
        for column, value in enumerate(row_values(person, no_draw=no_draw), start=1):
            cell = sheet.cell(row=row_index, column=column, value=value)
            if column == 2:
                # По центру: дата (число) и «—» (текст) иначе встали бы к разным краям.
                cell.number_format = DAY_FORMAT
                cell.alignment = CENTER_TOP
            elif column == 3:
                cell.alignment = WRAP_TOP
            elif column == len(columns):
                cell.alignment = CENTER_TOP
            else:
                cell.alignment = TOP
    last_column = get_column_letter(len(columns))
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = 'A1:%s%d' % (last_column, max(1, len(people) + 1))
    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)
    return stream


_UNSAFE_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def report_filename(season, department_name, day):
    """«Тайный Санта 2026 — СЗоВ — 07.12.2026.xlsx»: сезон, отдел и день выгрузки.
    Знаки, которых не любят файловые системы, — пробелом (то же — exportFileName в
    santaModel.js: экран называет файл сам)."""
    name = re.sub(r'\s+', ' ', _UNSAFE_NAME.sub(' ', str(department_name or ''))).strip() or 'отдел'
    return 'Тайный Санта %s — %s — %s.xlsx' % (season, name, day.strftime('%d.%m.%Y'))
