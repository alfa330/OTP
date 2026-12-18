# -*- coding: utf-8 -*-
"""Выгрузка отчёта «Карточки клиента» в xlsx (задача #335, п. 11).

Листы: «Сводка», «Темы по городам», «Причины», «Города», «По дням», «Операторы», «Список обращений»,
«Пояснения».

Каждая доля подписана формулой по буквам строк и словами — от чего она считается
(правило портала после «93 %», которые не поняли дважды): на «Сводке» строки названы
буквами, а доли на остальных листах ссылаются на «Б — заполнено карточек». Карточка с
двумя причинами входит в строки обеих, поэтому доли причин в сумме бывают больше 100 % —
это написано прямо под таблицей, а не оставлено на догадку.

«Темы по городам» (владелец, 18.12.2026) — по образцу его сводной «Типы обращений» / «Тематика
обращений»: по каждой ветке «кто обращается» — основные темы × города и тематика запросов × города,
строки и города по убыванию, «Итог» справа, «Общий итог» снизу, тематика — в цветах шкалы Excel
(зелёный — меньше, красный — больше). «Список обращений» — каждое обращение с номером телефона
(«в отчётах не имеется номеров телефонов»).

Числа лежат числами, доли — числом с форматом процента: файл пересчитывают и фильтруют.
"""

from io import BytesIO
from statistics import median

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import rules

HEADER_FILL = PatternFill('solid', fgColor='1F2937')
HEADER_FONT = Font(bold=True, color='FFFFFF')
HEADER_ALIGN = Alignment(horizontal='center', vertical='center', wrap_text=True)
TITLE_FONT = Font(bold=True, size=13)
BOLD = Font(bold=True)
NOTE_FONT = Font(italic=True, color='6B7280')
WRAP_TOP = Alignment(wrap_text=True, vertical='top')
PERCENT = '0.0%'

SHEET_SUMMARY = 'Сводка'
SHEET_CITY_THEMES = 'Темы по городам'
SHEET_REASONS = 'Причины'
SHEET_CITIES = 'Города'
SHEET_DAYS = 'По дням'
SHEET_OPERATORS = 'Операторы'
SHEET_LIST = 'Список обращений'
SHEET_NOTES = 'Пояснения'

CITY_UNKNOWN = 'Город не указан'
NO_SUBTOPIC = 'без подтемы'
ALL_SUBTOPICS = 'все подтемы'
REASON_WHO = 'Кто обращается'

# ── «Темы по городам» ────────────────────────────────────────────────────────
PIVOT_TOTAL = 'Итог'
PIVOT_GRAND_TOTAL = 'Общий итог'
PIVOT_THEME = 'Основная тема'
PIVOT_TOPIC = 'Тематика запроса'
AUDIENCE_PLURAL = {rules.KIND_DRIVER: 'водители', rules.KIND_CLIENT: 'клиенты', rules.AUDIENCE_THIRD: 'третьи лица'}
BLOCK_FONT = Font(bold=True, size=12)
MUTED_FONT = Font(color='6B7280')
TOTAL_FILL = PatternFill('solid', fgColor='F3F4F6')
# Тематика запросов — в цветах трёхцветной шкалы Excel, как в сводной владельца: наименьшее число
# блока — зелёный, медиана — жёлтый, наибольшее — красный. Цвет записан в ячейку, а не правилом
# условного форматирования: так его видят и просмотр файлов, и Numbers.
SCALE_LOW, SCALE_MID, SCALE_HIGH = '63BE7B', 'FFEB84', 'F8696B'

# ── «Список обращений» ───────────────────────────────────────────────────────
LIST_COLUMNS = (
    ('Дата', 11), ('Время', 8), ('Телефон', 17), ('Направление', 12), (REASON_WHO, 16),
    ('ID водителя / клиента', 14), ('Имя', 26), ('Город', 15), ('Основная причина', 30), ('Подтема', 44),
    ('Комментарий оператора', 50), ('Оператор', 26),
)
LIST_WRAP = (9, 10, 11)
LIST_NOT_DONE = 'Карточка не заполнена'
DATE_FORMAT = 'dd.mm.yyyy'
TIME_FORMAT = 'hh:mm'


def report_filename(department_name, date_from, date_to):
    """«Карточка клиента Тез КЦ 01.11.2026–12.11.2026.xlsx»."""
    name = ILLEGAL_CHARACTERS_RE.sub('', str(department_name or '')).strip()
    for char in '\\/:*?"<>|':
        name = name.replace(char, ' ')
    return 'Карточка клиента %s %s–%s.xlsx' % (
        name, date_from.strftime('%d.%m.%Y'), date_to.strftime('%d.%m.%Y'))


def reason_level_title(level):
    """Заголовок колонки уровня причин: 1 — основная причина, дальше — подтемы по уровням."""
    return 'Основная причина' if level == 1 else 'Подтема %d-го уровня' % (level - 1)


def reason_rows(categories):
    """Дерево причин отчёта → строки листа «Причины»: [(кто, путь названий, пометка, карточек)].

    Сначала причины водителей, потом клиентов, потом третьих лиц (rules.AUDIENCES): у них
    свои ветки, и «кто» стоит первой колонкой. Строка — на причину каждого уровня. У причины с подтемами
    строка — итог её ветки (пометка «все подтемы»), под ней её подтемы и, если выбирали
    её саму, строка «без подтемы». У причины без подтем пометки нет.
    """
    rows = []

    def walk(node, who, parents):
        path = parents + [node['title']]
        if not node['children']:
            rows.append((who, path, None, node['count']))
            return
        rows.append((who, path, ALL_SUBTOPICS, node['count']))
        for child in node['children']:
            walk(child, who, path)
        if node['own']:
            rows.append((who, path, NO_SUBTOPIC, node['own']))

    for audience in rules.AUDIENCES:
        for category in categories:
            if category.get('audience', rules.AUDIENCE_DEFAULT) == audience:
                walk(category, rules.AUDIENCE_LABELS[audience], [])
    return rows


def _clean(value):
    return ILLEGAL_CHARACTERS_RE.sub('', value) if isinstance(value, str) else value


def _widths(sheet, widths):
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


def _header(sheet, row, titles):
    for column, title in enumerate(titles, start=1):
        cell = sheet.cell(row=row, column=column, value=title)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = HEADER_ALIGN
    sheet.row_dimensions[row].height = 32


def _share(part, whole):
    return (float(part) / float(whole)) if whole else None


def _minutes(seconds):
    """Секунды → «1 мин 05 с»; None — прочерк."""
    if seconds is None:
        return '—'
    total = int(round(float(seconds)))
    return '%d мин %02d с' % (total // 60, total % 60) if total >= 60 else '%d с' % total


def has_chats(data):
    """Есть ли в периоде обращения из «Чатов Тез» (rules.DIRECTION_CHAT). Тогда отчёт считает не только
    звонки и подписи говорят «обращений»; без них отчёт выглядит, как раньше."""
    return int((data.get('totals') or {}).get('chats') or 0) > 0


def summary_rows(data):
    """Строки «Сводки»: (буква, подпись, значение, формат | None, пояснение)."""
    totals, requests = data['totals'], data['requests']
    done, calls = totals['done'], totals['calls']
    chats = has_chats(data)
    if chats:
        # Обращение из «Чатов Тез» — карточка, которую оператор начал в переписке (18.12.2026).
        heads = [
            ('А', 'Обращений с карточкой (звонки и чаты)', calls, None,
             'Звонки периода, по которым телефон открыл карточку, и переписки «Чатов Тез», в которых оператор '
             'начал карточку. Звонки без разговора и без записи и нетронутые карточки чатов не считаются.'),
            ('Б', 'Заполнено карточек (из А)', done, None,
             'Оператор выбрал аккаунт (или отметил, что его нет) и причину и сохранил карточку. ' + AUDIENCE_NOTE),
            ('В', 'Не заполнено карточек (из А)', totals['pending'], None, 'А = Б + В.'),
            ('Г', 'Доля заполненных = Б ÷ А', _share(done, calls), PERCENT, 'От всех обращений.'),
            ('Д', 'Входящих звонков (из А)', totals['incoming'], None, ''),
            ('Е', 'Исходящих звонков (из А)', totals['outgoing'], None, ''),
            ('Ё', 'Обращений из чатов (из А)', totals['chats'], None, 'Переписки «Чатов Тез». А = Д + Е + Ё.'),
        ]
    else:
        heads = [
            ('А', 'Состоявшихся звонков с карточкой', calls, None,
             'Все звонки периода, по которым телефон открыл карточку. Звонки без разговора и без записи не считаются.'),
            ('Б', 'Заполнено карточек (из А)', done, None,
             'Оператор выбрал аккаунт (или отметил, что его нет) и причину и сохранил карточку. ' + AUDIENCE_NOTE),
            ('В', 'Не заполнено карточек (из А)', totals['pending'], None, 'А = Б + В.'),
            ('Г', 'Доля заполненных = Б ÷ А', _share(done, calls), PERCENT, 'От всех состоявшихся звонков.'),
            ('Д', 'Входящих (из А)', totals['incoming'], None, ''),
            ('Е', 'Исходящих (из А)', totals['outgoing'], None, 'А = Д + Е.'),
        ]
    unit = 'обращениями' if chats else 'звонками'
    return heads + [
        ('Ж', 'Обращений водителей (из Б)', totals['drivers'], None, 'По виду выбранного аккаунта.'),
        ('З', 'Обращений клиентов (из Б)', totals['clients'], None, ''),
        ('И', 'Обращений без аккаунта (из Б)', totals.get('no_account', 0), None,
         'Оператор отметил «Аккаунта нет»: звонивший не зарегистрирован в Тез. Б = Ж + З + И.'),
        ('К', 'Разных людей обратилось', totals['people'], None,
         'По аккаунту, а где его нет — по номеру. Один человек с пятью %s — один.' % unit),
        ('Л', 'Сохранено позже срока постобработки (из Б)', totals['late'], None,
         'Карточку сохранили после того, как вышло время постобработки.'),
        ('М', 'Доля сохранённых позже срока = Л ÷ Б', _share(totals['late'], done), PERCENT,
         'От заполненных карточек, не от всех %s.' % ('обращений' if chats else 'звонков')),
        ('Н', 'Среднее время на карточку после звонка', _minutes(totals['avg_wrapup_sec']), None,
         'От конца звонка до сохранения. Карточки, сохранённые ещё во время разговора, в среднее не входят.'
         + (' Карточки чатов тоже: у переписки нет конца звонка.' if chats else '')),
        ('О', 'Запросов в другие отделы', requests['total'], None, 'Созданы в периоде.'),
        ('П', 'Из них без решения (из О)', requests['active'], None, 'Ждут ответа или ответ есть, но запрос не закрыт.'),
        ('Р', 'Среднее время до первого ответа отдела', _minutes(requests['avg_first_reply_sec']), None,
         'По запросам, на которые ответили.'),
    ]


def scale_color(value, low, mid, high):
    """Цвет числа по трёхцветной шкале Excel (low — зелёный, mid — жёлтый, high — красный), 'RRGGBB'.
    None — числа нет или все числа блока равны: сравнивать нечего."""
    if not value or high <= low:
        return None

    def mix(start, end, share):
        pairs = zip((int(start[i:i + 2], 16) for i in (0, 2, 4)), (int(end[i:i + 2], 16) for i in (0, 2, 4)))
        # Половина — вверх, как у Excel (round в Python округляет половину к чётному).
        return ''.join('%02X' % int(a + (b - a) * share + 0.5) for a, b in pairs)

    if value <= low:
        return SCALE_LOW
    if value >= high:
        return SCALE_HIGH
    if value <= mid:
        return mix(SCALE_LOW, SCALE_MID, float(value - low) / float(mid - low))
    return mix(SCALE_MID, SCALE_HIGH, float(value - mid) / float(high - mid))


def _is_city(city):
    """Настоящий город, а не «Город не указан» ('') и не «Аккаунта нет»."""
    return bool(city) and city != rules.NO_ACCOUNT_LABEL


def _pivot_block(sheet, row, title, block, first, heat=False):
    """Блок сводной (rules.city_pivot) со строки row: название, шапка «тема | города… | Итог», строки по
    убыванию, «Общий итог». heat — цвет чисел по шкале. Возвращает первую свободную строку после блока."""
    cities = block['cities']
    last = len(cities) + 2
    sheet.cell(row=row, column=1, value=_clean(title)).font = BLOCK_FONT
    row += 1
    _header(sheet, row, [first] + [city or CITY_UNKNOWN for city in cities] + [PIVOT_TOTAL])
    numbers = [item['cities'][city] for item in block['rows'] for city in cities
               if _is_city(city) and item['cities'].get(city)]
    scale = (min(numbers), median(numbers), max(numbers)) if heat and numbers else None
    for item in block['rows']:
        row += 1
        sheet.cell(row=row, column=1, value=_clean(item['title'])).alignment = WRAP_TOP
        for column, city in enumerate(cities, start=2):
            value = item['cities'].get(city) or None
            cell = sheet.cell(row=row, column=column, value=value)
            if not _is_city(city):
                cell.font = MUTED_FONT
            elif scale and value:
                color = scale_color(value, *scale)
                if color:
                    cell.fill = PatternFill('solid', fgColor=color)
        sheet.cell(row=row, column=last, value=item['total']).font = BOLD
    row += 1
    sheet.cell(row=row, column=1, value=PIVOT_GRAND_TOTAL)
    for column, city in enumerate(cities, start=2):
        sheet.cell(row=row, column=column, value=block['totals'].get(city) or 0)
    sheet.cell(row=row, column=last, value=block['total'])
    for column in range(1, last + 1):
        cell = sheet.cell(row=row, column=column)
        cell.font, cell.fill = BOLD, TOTAL_FILL
    # Обращение с двумя основными темами — в строках обеих, а в «Общий итог» — один раз: сумма столбца
    # тогда больше итога. Пишем это, только когда так и вышло.
    if any(sum(item['cities'].get(city) or 0 for item in block['rows']) != block['totals'].get(city, 0)
           for city in cities):
        row += 1
        sheet.cell(row=row, column=1, value=(
            'Обращение с двумя основными темами входит в строки обеих, а в «%s» — один раз.' % PIVOT_GRAND_TOTAL
        )).font = NOTE_FONT
    return row + 2


CHANNEL_SECTION_TITLES = {rules.CHANNEL_LINE: 'Линия — звонки, входящие и исходящие',
                          rules.CHANNEL_CHAT: 'Чаты — переписки «Чатов Тез» и чата Тез'}
SECTION_FONT = Font(bold=True, size=13)


def _has_pivots(pivots):
    return bool((pivots or {}).get('themes') or (pivots or {}).get('topics'))


def _city_themes_sheet(sheet, pivots, *, department_name, date_from, date_to):
    """Лист «Темы по городам»: по каналу (линия, чаты — владелец, 18.12.2026: «чаты/линия отдельно») и в
    нём по каждой ветке «кто обращается» — основные темы и тематика запросов. pivots — {канал:
    queries.city_pivots}; канал без обращений не показывается."""
    sheet.cell(row=1, column=1, value=_clean('Темы по городам — %s · %s–%s' % (
        department_name or '', date_from.strftime('%d.%m.%Y'), date_to.strftime('%d.%m.%Y')))).font = TITLE_FONT
    sheet.cell(row=2, column=1, value=(
        'Строки и города — по убыванию. Тематика запросов — запросы в отделы из карточек; '
        'зелёный — меньше, красный — больше.')).font = NOTE_FONT
    channels = [channel for channel in rules.CHANNELS if _has_pivots(pivots.get(channel))]
    blocks = [block for channel in channels for part in ('themes', 'topics')
              for block in (pivots[channel].get(part) or {}).values()]
    _widths(sheet, (46,) + (13,) * max([len(block['cities']) for block in blocks] or [0]) + (10,))
    sheet.freeze_panes = 'B1'
    row = 4
    if not channels:
        sheet.cell(row=row, column=1, value='За период заполненных карточек и запросов нет.').font = NOTE_FONT
        return
    unknown_cards = unknown_requests = 0
    for channel_number, channel in enumerate(channels):
        data = pivots[channel]
        themes, topics = data.get('themes') or {}, data.get('topics') or {}
        unknown_cards += data.get('themes_unknown') or 0
        unknown_requests += data.get('topics_unknown') or 0
        # Между каналами — две пустые строки сверх обычной.
        row += 2 if channel_number else 0
        sheet.cell(row=row, column=1, value=CHANNEL_SECTION_TITLES[channel]).font = SECTION_FONT
        row += 2
        audiences = [audience for audience in rules.AUDIENCES if audience in themes or audience in topics]
        audiences += sorted((set(themes) | set(topics)) - set(audiences), key=str)
        for number, audience in enumerate(audiences):
            who = AUDIENCE_PLURAL.get(audience) or rules.AUDIENCE_LABELS.get(audience) or str(audience)
            # Между блоками одной ветки — пустая строка, между ветками — две.
            row += 1 if number else 0
            if audience in themes:
                row = _pivot_block(sheet, row, 'Основные темы — %s' % who, themes[audience], PIVOT_THEME)
            if audience in topics:
                row = _pivot_block(sheet, row, 'Тематика запросов — %s' % who, topics[audience], PIVOT_TOPIC,
                                   heat=True)
    unknown = [part for part in (('обращений — %d' % unknown_cards) if unknown_cards else '',
                                 ('запросов — %d' % unknown_requests) if unknown_requests else '') if part]
    if unknown:
        sheet.cell(row=row, column=1, value=(
            'Без причины в справочнике (причину скрыли или удалили, запрос до 17.12.2026): %s.' % ', '.join(unknown)
        )).font = NOTE_FONT

def card_list_rows(cards, names, audiences):
    """Строки «Списка обращений» (queries.report_card_list) в порядке LIST_COLUMNS. Несколько причин —
    в одной ячейке, каждая с новой строки; у незаполненной карточки вместо причины — LIST_NOT_DONE."""
    rows = []
    for card in cards:
        created = card.get('created_at')
        account = names.get(card.get('account_id')) or {}
        topics = card.get('topics') or []
        who = []
        for topic in topics:
            label = rules.AUDIENCE_LABELS.get(audiences.get(topic.get('category_id')))
            if label and label not in who:
                who.append(label)
        if not who and rules.KIND_LABELS.get(card.get('account_kind')):
            who.append(rules.KIND_LABELS[card['account_kind']])
        done = card.get('status') == rules.STATUS_DONE
        many = len(topics) > 1
        source = card.get('source') or rules.SOURCE_CARD
        rows.append({
            'done': done,
            'values': [
                created.date() if created else None,
                created.time().replace(second=0, microsecond=0) if created else None,
                rules.format_phone(card.get('phone')) or (card.get('phone') or ''),
                (rules.source_label(source) if source != rules.SOURCE_CARD
                 else rules.DIRECTION_LABELS.get(card.get('direction'), '')),
                ', '.join(who),
                account.get('tez_id') if account else (rules.NO_ACCOUNT_LABEL if rules.has_no_account(card) else None),
                account.get('full_name') or '',
                card.get('city') or '',
                '\n'.join(topic.get('title') or '' for topic in topics) if done else LIST_NOT_DONE,
                '\n'.join(topic.get('sub_title') or ('—' if many else '') for topic in topics) if done else '',
                card.get('comment') or '',
                card.get('operator_name') or '',
            ],
        })
    return rows


def _card_list_sheet(sheet, card_list):
    """Лист «Список обращений»: шапка в первой строке и фильтры Excel на ней; дата и время — ячейками
    даты и времени, ID — числом."""
    cards, names, audiences, truncated = card_list
    _header(sheet, 1, [title for title, _width in LIST_COLUMNS])
    _widths(sheet, [width for _title, width in LIST_COLUMNS])
    sheet.freeze_panes = 'D2'
    row = 1
    for item in card_list_rows(cards, names, audiences):
        row += 1
        for column, value in enumerate(item['values'], start=1):
            cell = sheet.cell(row=row, column=column, value=_clean(value))
            cell.alignment = WRAP_TOP if column in LIST_WRAP else Alignment(vertical='top')
            if column == 1 and value is not None:
                cell.number_format = DATE_FORMAT
            elif column == 2 and value is not None:
                cell.number_format = TIME_FORMAT
        if not item['done']:
            sheet.cell(row=row, column=9).font = NOTE_FONT
    if row > 1:
        sheet.auto_filter.ref = 'A1:%s%d' % (get_column_letter(len(LIST_COLUMNS)), row)
    sheet.cell(row=row + 2, column=1, value=(
        'Обращений: %d — все, что считает «Сводка» (А), и заполненные, и нет.' % (row - 1))).font = NOTE_FONT
    if truncated:
        sheet.cell(row=row + 3, column=1, value=(
            'Показаны первые %d обращений — выберите период короче, чтобы выгрузить все.' % rules.REPORT_LIST_LIMIT
        )).font = NOTE_FONT


# Столбцы «Сводки» по веткам «кто обращается» (владелец, 18.12.2026: «деление между клиентами, водителями
# и посторонним обращением именно по сводкам»): по ветке причины заполненной карточки, как лист «Причины».
# Строки, где в счёт идут и незаполненные карточки (у них причины нет), не делятся — в них прочерк.
SUMMARY_HEAD = ('', 'Показатель', 'Всего') + tuple(rules.AUDIENCE_GROUP_LABELS[audience]
                                                   for audience in rules.AUDIENCES) + ('Как считается',)
SUMMARY_NOTE_COLUMN = len(SUMMARY_HEAD)
AUDIENCE_NOTE = ('Водители, клиенты и третьи лица — по ветке причины (как лист «Причины»); карточка с причинами '
                 'двух веток — в обеих.')


def audience_columns(data):
    """{буква «Сводки»: ([водители, клиенты, третьи лица], формат | None)} — из queries.audience_totals."""
    found = {item['audience']: item for item in data.get('audiences') or []}
    if not found:
        return {}
    order = [found.get(audience) or {} for audience in rules.AUDIENCES]

    def take(key):
        return [int(item.get(key) or 0) for item in order]

    return {
        'Б': (take('done'), None),
        'К': (take('people'), None),
        'Л': (take('late'), None),
        'М': ([_share(item.get('late') or 0, item.get('done') or 0) for item in order], PERCENT),
        'Н': ([_minutes(item.get('avg_wrapup_sec')) for item in order], None),
        'О': (take('requests'), None),
        'П': (take('requests_active'), None),
        'Р': ([_minutes(item.get('avg_first_reply_sec')) for item in order], None),
    }


def channel_rows(data, channel):
    """Строки блока «Линия» / «Чаты» «Сводки»: (подпись, значение, формат | None, буква «Сводки», чьи
    столбцы веток взять | None). У переписки нет конца звонка: срок и время на карточку — только у линии."""
    totals, requests = data['totals'], data['requests']
    line = channel == rules.CHANNEL_LINE
    rows = [('Звонков с карточкой' if line else 'Обращений из чатов', totals['calls'], None, None),
            ('Заполнено карточек', totals['done'], None, 'Б'),
            ('Не заполнено карточек', totals['pending'], None, None),
            ('Доля заполненных', _share(totals['done'], totals['calls']), PERCENT, None)]
    if line:
        rows += [('Входящих', totals['incoming'], None, None), ('Исходящих', totals['outgoing'], None, None)]
    rows.append(('Разных людей', totals['people'], None, 'К'))
    if line:
        rows += [('Сохранено позже срока', totals['late'], None, 'Л'),
                 ('Доля сохранённых позже срока', _share(totals['late'], totals['done']), PERCENT, 'М'),
                 ('Среднее время на карточку после звонка', _minutes(totals['avg_wrapup_sec']), None, 'Н')]
    rows += [('Запросов в другие отделы', requests['total'], None, 'О'),
             ('Из них без решения', requests['active'], None, 'П'),
             ('Среднее время до первого ответа отдела', _minutes(requests['avg_first_reply_sec']), None, 'Р')]
    return rows


def _summary_value(cell, value, number_format, muted=False):
    cell.value = value if value is not None else '—'
    if number_format and value is not None:
        cell.number_format = number_format
    cell.alignment = Alignment(horizontal='right')
    if muted:
        cell.font = MUTED_FONT


def _summary_line(sheet, row, letter, label, value, number_format, split, note=''):
    """Строка «Сводки»: буква, подпись, «Всего», столбцы веток (split — ([…], формат) или None — прочерк)."""
    sheet.cell(row=row, column=1, value=letter or None).font = BOLD
    sheet.cell(row=row, column=2, value=label)
    _summary_value(sheet.cell(row=row, column=3), value, number_format)
    values, split_format = split if split else ([None] * len(rules.AUDIENCES), None)
    for offset, item in enumerate(values):
        _summary_value(sheet.cell(row=row, column=4 + offset), item, split_format, muted=not split)
    if note:
        sheet.cell(row=row, column=SUMMARY_NOTE_COLUMN, value=note).alignment = WRAP_TOP


def _summary_section(sheet, row, title, note=''):
    """Заголовок блока «Сводки» — серой строкой во всю ширину."""
    for column in range(1, SUMMARY_NOTE_COLUMN + 1):
        sheet.cell(row=row, column=column).fill = TOTAL_FILL
    sheet.cell(row=row, column=2, value=title).font = BOLD
    if note:
        sheet.cell(row=row, column=SUMMARY_NOTE_COLUMN, value=note).font = NOTE_FONT


def _summary_sheet(sheet, data, channels, *, department_name, date_from, date_to):
    """«Сводка»: строки с буквами (на них ссылаются доли других листов), столбцы «Всего» и ветки «кто
    обращается»; без фильтра «Линия / Чаты» и при обращениях в обоих каналах — ниже блоки «Линия» и «Чаты»
    (channels — {канал: queries.report})."""
    _widths(sheet, (6, 52, 12, 12, 12, 13, 90))
    sheet.cell(row=1, column=1, value=_clean('Карточка клиента — %s' % (department_name or ''))).font = TITLE_FONT
    sheet.cell(row=2, column=1, value='Период: %s – %s' % (date_from.strftime('%d.%m.%Y'),
                                                           date_to.strftime('%d.%m.%Y')))
    _header(sheet, 4, SUMMARY_HEAD)
    sheet.freeze_panes = 'C5'
    split = audience_columns(data)
    busy = [channel for channel in rules.CHANNELS
            if int(((channels or {}).get(channel) or {}).get('totals', {}).get('calls') or 0) > 0]
    both = len(busy) == len(rules.CHANNELS)
    row = 5
    if both:
        _summary_section(sheet, row, 'Линия и чаты вместе')
        row += 1
    for letter, label, value, number_format, note in summary_rows(data):
        _summary_line(sheet, row, letter, label, value, number_format, split.get(letter), note)
        row += 1
    if channels and not both:
        # Один канал за период — блоки повторили бы строки выше: говорим одной строкой, какой это канал.
        empty = [rules.CHANNEL_LABELS[channel].lower() for channel in rules.CHANNELS if channel not in busy]
        if busy and empty:
            sheet.cell(row=row + 1, column=2, value='За период обращений только по каналу «%s»: %s — нет.' % (
                rules.CHANNEL_LABELS[busy[0]], ', '.join(empty))).font = NOTE_FONT
        return
    for channel in busy if both else ():
        row += 1
        part = channels[channel]
        _summary_section(sheet, row, CHANNEL_SECTION_TITLES[channel])
        row += 1
        columns = audience_columns(part)
        for label, value, number_format, letter in channel_rows(part, channel):
            _summary_line(sheet, row, '', label, value, number_format, columns.get(letter) if letter else None)
            row += 1


def build_workbook(data, *, department_name, date_from, date_to, generated_by='', generated_at=None,
                   pivots=None, card_list=None, channels=None):
    """Книга отчёта. date_to — последний день периода включительно. Возвращает поток.

    pivots — {канал: queries.city_pivots} (лист «Темы по городам»), card_list — queries.report_card_list
    (лист «Список обращений»); без них этих листов нет. channels — {канал: queries.report}: блоки «Линия» и
    «Чаты» «Сводки», когда выгрузка не по одному каналу."""
    workbook = Workbook()
    done = data['totals']['done']
    chats = has_chats(data)
    counted = 'Обращений' if chats else 'Звонков'

    # ── Сводка ───────────────────────────────────────────────────────────────
    sheet = workbook.active
    sheet.title = SHEET_SUMMARY
    _summary_sheet(sheet, data, channels, department_name=department_name, date_from=date_from, date_to=date_to)

    # ── Темы по городам ──────────────────────────────────────────────────────
    if pivots is not None:
        _city_themes_sheet(workbook.create_sheet(SHEET_CITY_THEMES), pivots, department_name=department_name,
                           date_from=date_from, date_to=date_to)

    # ── Причины ──────────────────────────────────────────────────────────────
    # Колонка на уровень дерева: основная причина, подтема 1-го уровня, 2-го… — сколько
    # уровней в данных, столько и колонок (не меньше двух: лист не меняет вид, пока подтем нет).
    reasons = reason_rows(data['categories'])
    depth = max([2] + [len(titles) + (1 if note else 0) for _who, titles, note, _count in reasons])
    sheet = workbook.create_sheet(SHEET_REASONS)
    _widths(sheet, (16,) + (40,) * depth + (14, 22))
    _header(sheet, 1, (REASON_WHO,) + tuple(reason_level_title(level) for level in range(1, depth + 1))
            + ('Карточек', 'Доля = карточек ÷ Б'))
    row = 2
    for who, titles, note, count in reasons:
        # Жирным — основная причина целиком: по ней глаз находит начало ветки.
        font = BOLD if len(titles) == 1 and note != NO_SUBTOPIC else None
        sheet.cell(row=row, column=1, value=who)
        for column, title in enumerate(titles, start=2):
            cell = sheet.cell(row=row, column=column, value=_clean(title))
            if font and column == 2:
                cell.font = font
        if note:
            sheet.cell(row=row, column=len(titles) + 2, value=note).font = NOTE_FONT
        number = sheet.cell(row=row, column=depth + 2, value=count)
        share = sheet.cell(row=row, column=depth + 3, value=_share(count, done))
        share.number_format = PERCENT
        if font:
            number.font = share.font = font
        row += 1
    sheet.cell(row=row + 1, column=1, value=(
        'Б — заполнено карточек за период: %d (лист «Сводка»). Карточка с двумя причинами входит в строки обеих, '
        'поэтому доли в сумме бывают больше 100 %%. Число в строке «все подтемы» — карточки с любой подтемой '
        'этой причины, без двойного счёта. У водителей, клиентов и третьих лиц свои причины: колонка «%s».'
        % (done, REASON_WHO))).font = NOTE_FONT
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = 'A1:%s%d' % (get_column_letter(depth + 3), max(row - 1, 1))

    # ── Города ───────────────────────────────────────────────────────────────
    sheet = workbook.create_sheet(SHEET_CITIES)
    _widths(sheet, (40, 14, 22))
    _header(sheet, 1, ('Город', 'Карточек', 'Доля = карточек ÷ Б'))
    row = 2
    for city in data['cities']:
        sheet.cell(row=row, column=1, value=_clean(city['city']) or CITY_UNKNOWN)
        sheet.cell(row=row, column=2, value=city['count'])
        sheet.cell(row=row, column=3, value=_share(city['count'], done)).number_format = PERCENT
        row += 1
    # Обращения без аккаунта — своей строкой: города у них быть не может.
    no_account = int(data['totals'].get('no_account') or 0)
    if no_account:
        sheet.cell(row=row, column=1, value=rules.NO_ACCOUNT_LABEL)
        sheet.cell(row=row, column=2, value=no_account)
        sheet.cell(row=row, column=3, value=_share(no_account, done)).number_format = PERCENT
        row += 1
    sheet.cell(row=row + 1, column=1, value=(
        'Город — город аккаунта на момент обращения. Сумма строк = Б (%d): у карточки один город, '
        'у обращения без аккаунта — строка «%s».' % (done, rules.NO_ACCOUNT_LABEL))
    ).font = NOTE_FONT
    sheet.freeze_panes = 'A2'

    # ── По дням ──────────────────────────────────────────────────────────────
    sheet = workbook.create_sheet(SHEET_DAYS)
    _widths(sheet, (14, 22, 22, 26))
    _header(sheet, 1, ('Дата', 'Обращений' if chats else 'Состоявшихся звонков', 'Заполнено карточек',
                       'Доля заполненных = заполнено ÷ %s' % counted.lower()))
    for offset, day in enumerate(data['days']):
        row = 2 + offset
        sheet.cell(row=row, column=1, value=day['date']).number_format = 'DD.MM.YYYY'
        sheet.cell(row=row, column=2, value=day['calls'])
        sheet.cell(row=row, column=3, value=day['done'])
        sheet.cell(row=row, column=4, value=_share(day['done'], day['calls'])).number_format = PERCENT
    sheet.freeze_panes = 'A2'

    # ── Операторы ────────────────────────────────────────────────────────────
    sheet = workbook.create_sheet(SHEET_OPERATORS)
    _widths(sheet, (36, 14, 14, 16, 26, 20, 24))
    _header(sheet, 1, ('Оператор', counted, 'Заполнено', 'Не заполнено',
                       'Доля заполненных = заполнено ÷ %s' % counted.lower(), 'Сохранено позже срока',
                       'Среднее время на карточку'))
    for offset, operator in enumerate(data['operators']):
        row = 2 + offset
        sheet.cell(row=row, column=1, value=_clean(operator['name']))
        sheet.cell(row=row, column=2, value=operator['calls'])
        sheet.cell(row=row, column=3, value=operator['done'])
        sheet.cell(row=row, column=4, value=operator['pending'])
        sheet.cell(row=row, column=5, value=_share(operator['done'], operator['calls'])).number_format = PERCENT
        sheet.cell(row=row, column=6, value=operator['late'])
        sheet.cell(row=row, column=7, value=_minutes(operator['avg_wrapup_sec']))
    sheet.freeze_panes = 'A2'

    # ── Список обращений ─────────────────────────────────────────────────────
    if card_list is not None:
        _card_list_sheet(workbook.create_sheet(SHEET_LIST), card_list)

    # ── Пояснения ────────────────────────────────────────────────────────────
    sheet = workbook.create_sheet(SHEET_NOTES)
    _widths(sheet, (30, 110))
    lines = [
        ('Что в файле', 'Отчёт по карточкам клиента: причины обращений и их подтемы всех уровней, города, дни и операторы.'
         + (' «Темы по городам» — основные темы и тематика запросов по городам.' if pivots is not None else '')
         + (' «Список обращений» — каждое обращение с номером телефона.' if card_list is not None else '')),
        ('Период', '%s – %s включительно, время Алматы. Звонок относится к дню, когда он начался.'
         % (date_from.strftime('%d.%m.%Y'), date_to.strftime('%d.%m.%Y'))),
        ('Что такое карточка', 'Запись об одном звонке: телефон открывает её, когда звонок поступил или начат. '
                               'Оператор выбирает аккаунт Тез и причину обращения. У звонившего нет '
                               'аккаунта — оператор отмечает «Аккаунта нет»; такие обращения идут своей '
                               'строкой в «Сводке» (И) и в «Городах».'
                               + (' Карточку обращения из «Чатов Тез» открывает чат; в отчёт она входит, когда '
                                  'оператор начал её заполнять (Ё в «Сводке»).' if chats else '')),
        ('Что не считается', 'Звонки, которые не состоялись (не ответили, и оператор ничего не записал), '
                             'в отчёт не входят.'),
        ('Не заполнено', 'Звонок состоялся, а карточка не сохранена: причины у неё нет, поэтому в листах '
                         '«Причины» и «Города» её нет — только в «Сводке», «По дням» и «Операторах».'),
        ('Доли', 'У каждой доли в заголовке написано, что на что делится. Б — строка «Заполнено карточек» '
                 'листа «Сводка».'),
        ('Выгрузил', generated_by or ''),
        ('Выгружен', generated_at.strftime('%d.%m.%Y %H:%M') if generated_at else ''),
    ]
    for offset, (label, value) in enumerate(lines, start=1):
        sheet.cell(row=offset, column=1, value=label).font = BOLD
        sheet.cell(row=offset, column=2, value=_clean(value)).alignment = WRAP_TOP

    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)
    return stream
