"""Таблица за период: чаты, где ИИ Syntony не зарегистрировал водителя (команда /otkazy).

Лист «Чаты» — строка на случай, шапка первой строкой: по ней сразу фильтруют. Лист «По дням» —
сколько случаев каждого вида и скольким водителям так и не ответил оператор.
"""

from collections import OrderedDict
from datetime import timedelta
from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import rules

_HEADER_FILL = PatternFill('solid', fgColor='1F2937')
_HEADER_FONT = Font(bold=True, color='FFFFFF')
_HEADER_ALIGN = Alignment(horizontal='center', vertical='center', wrap_text=True)
_WRAP = Alignment(vertical='top', wrap_text=True)
_TOP = Alignment(vertical='top')
_TOP_LEFT = Alignment(vertical='top', horizontal='left')
_LINK_FONT = Font(color='2563EB', underline='single')
_STAMP = 'DD.MM.YYYY HH:MM'

NOT_ANSWERED = 'не ответил'

_COLUMNS = (
    ('Дата и время', 17), ('Телефон водителя', 19), ('Имя в чате', 22), ('Тип обращения', 17),
    ('Что произошло', 24), ('Подробнее', 34), ('Таксопарк', 20), ('Номер, куда писал', 19),
    ('Писал водитель', 46), ('Ответ ИИ', 52), ('Кратко от ИИ', 46), ('Повторов в чате', 11),
    ('Оператор ответил', 17), ('Через, минут', 11), ('Кто ответил', 24), ('Чат', 11), ('В самой Syntony', 12),
)


def _text(value):
    """Текст переписки в ячейку: без управляющих знаков и без превращения в формулу."""
    body = ILLEGAL_CHARACTERS_RE.sub('', str(value or ''))
    return "'" + body if body[:1] in ('=', '@') else body


def _stamp(moment):
    return rules.local(moment).replace(tzinfo=None, microsecond=0) if moment is not None else None


def _header(sheet, columns):
    for index, (title, width) in enumerate(columns, start=1):
        cell = sheet.cell(row=1, column=index, value=title)
        cell.fill, cell.font, cell.alignment = _HEADER_FILL, _HEADER_FONT, _HEADER_ALIGN
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.row_dimensions[1].height = 32
    sheet.freeze_panes = 'A2'


def _case(item):
    replied = item.get('human_reply_at')
    return [
        _stamp(item['event_at']), rules.phone_text(item.get('phone')), _text(item.get('contact_name')),
        rules.TOPIC_LABELS.get(item.get('topic'), ''), rules.KIND_LABELS.get(item['kind'], ''),
        rules.happened(item), _text(item.get('park')), rules.phone_text(item.get('channel_phone')),
        _text(item.get('client_text')), _text(item.get('ai_text')), _text(item.get('summary')), item.get('repeats') or None,
        _stamp(replied) or NOT_ANSWERED,
        round((replied - item['event_at']).total_seconds() / 60) if replied is not None else None,
        _text(item.get('human_name')), 'Открыть' if rules.portal_chat_url(item) else None, 'Открыть',
    ]


def by_day(items, start, end, covered):
    """{день: {вид: сколько, 'total', 'lost'}}. Дни без случаев — нулями, а дни, за которые данных нет,
    — пусто: ноль читался бы как «таких чатов не было». То же с «Не ответил» до включения отбивки."""
    first = rules.local(covered.since).date() if covered.since else None
    live = rules.local(covered.live).date() if covered.live else None
    days = OrderedDict()
    day = start
    while day <= end:
        if first is not None and day < first:
            days[day] = dict.fromkeys(rules.KINDS + ('total', 'lost'))
        else:
            days[day] = dict({kind: 0 for kind in rules.KINDS}, total=0, lost=0)
            if live is not None and day < live:
                days[day][rules.KIND_SILENT] = None
        day += timedelta(days=1)
    for item in items:
        row = days.get(rules.local(item['event_at']).date())
        if row is not None:
            for key, plus in ((item['kind'], 1), ('total', 1), ('lost', int(item.get('human_reply_at') is None))):
                row[key] = (row[key] or 0) + plus
    return days


def build(items, start, end, covered):
    """Книга xlsx → байты. start, end — даты периода включительно; covered — history.Coverage."""
    book = Workbook()
    sheet = book.active
    sheet.title = 'Чаты'
    _header(sheet, _COLUMNS)
    for index, item in enumerate(items, start=2):
        sheet.append(_case(item))
        for cell in sheet[index]:
            # «Оператор ответил» — то время, то «не ответил»: прижаты к одному краю.
            cell.alignment = _WRAP if cell.column in (6, 9, 10, 11) else _TOP_LEFT if cell.column == 13 else _TOP
        sheet.cell(row=index, column=1).number_format = _STAMP
        sheet.cell(row=index, column=13).number_format = _STAMP
        # Через портал — переписка в любом парке; в самой Syntony — если там выбран парк из строки.
        for column, url in ((len(_COLUMNS) - 1, rules.portal_chat_url(item)), (len(_COLUMNS), rules.chat_url(item['conversation_id']))):
            if url:
                link = sheet.cell(row=index, column=column)
                link.hyperlink, link.font = url, _LINK_FONT
    sheet.auto_filter.ref = 'A1:%s%d' % (get_column_letter(len(_COLUMNS)), max(len(items) + 1, 1))

    days = book.create_sheet('По дням')
    _header(days, (('День', 13),) + tuple((rules.KIND_LABELS[kind], 18) for kind in rules.KINDS)
            + (('Всего чатов', 14), ('Оператор так и не ответил', 18)))
    for day, row in by_day(items, start, end, covered).items():
        days.append([day] + [row[kind] for kind in rules.KINDS] + [row['total'], row['lost']])
        days.cell(row=days.max_row, column=1).number_format = 'DD.MM.YYYY'
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def period_text(start, end):
    one = start.strftime('%d.%m.%Y')
    return one if start == end else '%s — %s' % (one, end.strftime('%d.%m.%Y'))


def file_name(start, end):
    return 'Отказы ИИ Syntony %s.xlsx' % period_text(start, end)


def coverage_notes(start, end, covered):
    """Чего в таблице нет — чтобы пустое место не читалось как «таких чатов не было»."""
    if covered.since is None:
        return ['Прошлые дни ещё загружаются — повторите через несколько минут.']
    first = rules.local(covered.since).date()
    if end < first:
        return ['За эти дни данных нет: переписка Syntony хранится у нас с %s.' % first.strftime('%d.%m.%Y')]
    notes = []
    if start < first:
        notes.append('Данные есть с %s: более ранней переписки Syntony у нас нет.' % first.strftime('%d.%m.%Y'))
    live = rules.local(covered.live).date() if covered.live else None
    if live is not None and start < live:
        notes.append('«%s» считается с %s.' % (rules.KIND_LABELS[rules.KIND_SILENT], live.strftime('%d.%m.%Y')))
    return notes


def caption(items, start, end, covered):
    """Подпись к файлу: период, сколько чатов, по видам и сколько водителей без ответа."""
    lines = ['<b>ИИ Syntony не зарегистрировал водителя</b>', period_text(start, end), '']
    notes = coverage_notes(start, end, covered)
    if not items:
        # «Таких чатов нет» — только про дни, за которые данные есть.
        known = covered.since is not None and end >= rules.local(covered.since).date()
        return '\n'.join(lines + (['За этот период таких чатов нет.'] if known else []) + notes)
    lines.append('Чатов: %d' % len(items))
    for kind in rules.KINDS:
        count = sum(1 for item in items if item['kind'] == kind)
        if count:
            lines.append('%s: %d' % (rules.KIND_LABELS[kind], count))
    lost = sum(1 for item in items if item.get('human_reply_at') is None)
    lines += ['', 'Оператор так и не ответил: %d из %d' % (lost, len(items))]
    return '\n'.join(lines + ([''] + notes if notes else []))
