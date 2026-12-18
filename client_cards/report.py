# -*- coding: utf-8 -*-
"""Выгрузка отчёта «Карточки клиента» в xlsx (задача #335, п. 11).

Листы: «Сводка», «Темы по городам · линия» (и «· чаты»), «Причины», «Города», «По дням», «Операторы»,
«Список обращений», «Пояснения».

Каждая доля подписана словами — от чего она считается (правило портала после «93 %», которые не
поняли дважды): «Доля от заполненных», «Доля заполненных». Карточка с двумя причинами входит в
строки обеих, поэтому доли причин в сумме бывают больше 100 % — это сказано под таблицей.

«Сводка» и «Темы по городам» (владелец, 18.12.2026: «сделать 1 в 1 как на скриншоте», «читабельным,
коротко и понятно») — блоками, как его сводная «Типы обращений (водители) за …»: жёлтый заголовок,
голубая шапка и «Общий итог», числа по центру, без пояснений текстом (они — на «Пояснениях»).
«Сводка» — всего и по водителям, клиентам и третьим лицам, ниже — линия и чаты; «Темы по городам» —
лист на канал, в нём по ветке «Основные темы» и сразу «Тематика запросов» в цветах шкалы Excel.
Номера телефонов — в «Причинах» (у каждой строки) и в «Списке обращений» («в отчётах не имеется
номеров телефонов»).

Числа лежат числами, доли — числом с форматом процента: файл пересчитывают и фильтруют.
"""

from datetime import date, datetime, time
from io import BytesIO
from statistics import median

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import rules

# Вид таблиц владельца на всех листах (18.12.2026: «сделай такую цветокоррекцию во всех досках»): шапка — голубым
# DCE6F1 жирным чёрным, сетка тонких линий, числа по центру; заголовок блока — жёлтой полосой (OWNER_TITLE_FILL).
HEADER_FILL = PatternFill('solid', fgColor='DCE6F1')
HEADER_FONT = Font(bold=True, color='000000')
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
SHEET_RAW = 'Голая сводка'
SHEET_NOTES = 'Пояснения'

CITY_UNKNOWN = 'Город не указан'
NO_SUBTOPIC = 'без подтемы'
ALL_SUBTOPICS = 'все подтемы'
REASON_WHO = 'Кто обращается'

# ── «Темы по городам» ────────────────────────────────────────────────────────
PIVOT_TOTAL = 'Итог'
PIVOT_GRAND_TOTAL = 'Общий итог'
AUDIENCE_PLURAL = {rules.KIND_DRIVER: 'водители', rules.KIND_CLIENT: 'клиенты', rules.AUDIENCE_THIRD: 'третьи лица'}
# Тематика запросов — в цветах трёхцветной шкалы Excel, как в сводной владельца: наименьшее число
# блока — зелёный, медиана — жёлтый, наибольшее — красный. Цвет записан в ячейку, а не правилом
# условного форматирования: так его видят и просмотр файлов, и Numbers.
SCALE_LOW, SCALE_MID, SCALE_HIGH = '63BE7B', 'FFEB84', 'F8696B'
# Вид сводных владельца (его «Типы обращений (водители)», 18.12.2026: «сделать 1 в 1 как на скриншоте, цветокоррекция
# такая же»): заголовок блока — жёлтой полосой на всю ширину, шапка и «Общий итог» — голубым, числа по центру, сетка
# тонких линий, без пояснений текстом. Цвета сняты с его таблицы.
OWNER_TITLE_FILL = PatternFill('solid', fgColor='FFFF00')
OWNER_HEAD_FILL = HEADER_FILL
_THIN = Side(style='thin', color='000000')
GRID = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
CENTER = Alignment(horizontal='center', vertical='center')
LEFT = Alignment(horizontal='left', vertical='center')
# Подстрока «Сводки» («входящих звонков» под «Обращений») — отступом в тексте: отступ ячейки просмотр файлов не рисует.
SUB = '\u2003\u2003'

# ── «Список обращений» ───────────────────────────────────────────────────────
LIST_COLUMNS = (
    ('Дата', 12), ('Время', 10), ('Телефон', 17), ('Направление', 15), (REASON_WHO, 19),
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


def reason_rows(categories, with_keys=False):
    """Дерево причин отчёта → строки листа «Причины»: [(кто, путь названий, пометка, карточек)]; with_keys —
    ещё и (id причины, 'all' | 'own'): чьи номера телефонов у строки (queries.reason_phones).

    Сначала причины водителей, потом клиентов, потом третьих лиц (rules.AUDIENCES): у них
    свои ветки, и «кто» стоит первой колонкой. Строка — на причину каждого уровня. У причины с подтемами
    строка — итог её ветки (пометка «все подтемы»), под ней её подтемы и, если выбирали
    её саму, строка «без подтемы». У причины без подтем пометки нет.
    """
    rows = []

    def key(node, part):
        return ((node.get('id'), part),) if with_keys else ()

    def walk(node, who, parents):
        path = parents + [node['title']]
        if not node['children']:
            rows.append((who, path, None, node['count']) + key(node, 'all'))
            return
        rows.append((who, path, ALL_SUBTOPICS, node['count']) + key(node, 'all'))
        for child in node['children']:
            walk(child, who, path)
        if node['own']:
            rows.append((who, path, NO_SUBTOPIC, node['own']) + key(node, 'own'))

    for audience in rules.AUDIENCES:
        for category in categories:
            if category.get('audience', rules.AUDIENCE_DEFAULT) == audience:
                walk(category, rules.AUDIENCE_LABELS[audience], [])
    return rows


PHONES_TITLE = 'Номера телефонов'
PHONES_LIMIT = 300


def phones_text(phones):
    """Номера строки «Причин» через запятую, как у карточек по порядку; один номер на нескольких карточках —
    «×2»; больше PHONES_LIMIT разных — «… и ещё N»."""
    counts = {}
    for phone in phones:
        counts[phone] = counts.get(phone, 0) + 1
    items = [('%s ×%d' % (rules.format_phone(phone) or phone, count)) if count > 1 else (rules.format_phone(phone) or phone)
             for phone, count in counts.items()]
    if len(items) > PHONES_LIMIT:
        return ', '.join(items[:PHONES_LIMIT]) + ' … и ещё %d' % (len(items) - PHONES_LIMIT)
    return ', '.join(items)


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
        cell.border = GRID
    sheet.row_dimensions[row].height = 32


def _grid(sheet, first_row, last_row, last_column):
    """Сетка таблицы и числа по центру — как в таблицах владельца; текст остаётся, где был."""
    if last_row < first_row or last_column < 1:
        return
    for cells in sheet.iter_rows(min_row=first_row, max_row=last_row, max_col=last_column):
        for cell in cells:
            cell.border = GRID
            if isinstance(cell.value, (int, float, date, datetime, time)) and not isinstance(cell.value, bool):
                cell.alignment = Alignment(horizontal='center', vertical=cell.alignment.vertical or 'center',
                                           wrap_text=cell.alignment.wrap_text)


def _share(part, whole):
    return (float(part) / float(whole)) if whole else None


def _duration(seconds):
    """Секунды → коротко (владелец, 18.12.2026: «сделай его читабельным»): «45 с», «2 мин 7 с», «12 мин»,
    «2 ч 15 мин»; None — прочерк. Секунды — только пока меньше 10 минут, минуты — пока меньше часа."""
    if seconds is None:
        return '—'
    total = int(round(float(seconds)))
    if total < 60:
        return '%d с' % total
    minutes, rest = divmod(total, 60)
    if minutes < 10:
        return '%d мин %d с' % (minutes, rest) if rest else '%d мин' % minutes
    if minutes < 60:
        return '%d мин' % minutes
    hours, minutes = divmod(minutes, 60)
    return '%d ч %d мин' % (hours, minutes) if minutes else '%d ч' % hours


def _period_text(date_from, date_to):
    """«за 01.12.2026» или «за 01.12.2026–18.12.2026» — как в заголовке сводной владельца."""
    if date_from == date_to:
        return 'за %s' % date_from.strftime('%d.%m.%Y')
    return 'за %s–%s' % (date_from.strftime('%d.%m.%Y'), date_to.strftime('%d.%m.%Y'))


def _band(sheet, row, last_column, text):
    """Заголовок блока — жёлтой полосой на всю ширину блока, как у владельца."""
    if last_column > 1:
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=last_column)
    for column in range(1, last_column + 1):
        sheet.cell(row=row, column=column).border = GRID
    cell = sheet.cell(row=row, column=1, value=_clean(text))
    cell.font, cell.fill, cell.alignment = BOLD, OWNER_TITLE_FILL, CENTER


def _grid_row(sheet, row, values, *, fill=None, bold=False):
    """Строка блока в сетке: первая ячейка — слева, числа — по центру."""
    for column, value in enumerate(values, start=1):
        cell = sheet.cell(row=row, column=column, value=_clean(value))
        cell.border = GRID
        cell.alignment = LEFT if column == 1 else CENTER
        if fill is not None:
            cell.fill = fill
        if bold:
            cell.font = BOLD


def has_chats(data):
    """Есть ли в периоде обращения из «Чатов Тез» (rules.DIRECTION_CHAT). Тогда отчёт считает не только
    звонки и подписи говорят «обращений»; без них отчёт выглядит, как раньше."""
    return int((data.get('totals') or {}).get('chats') or 0) > 0


def summary_rows(data, channel=None):
    """Строки «Сводки» (владелец, 18.12.2026: «сделай его читабельным, коротко и понятно»): [(подпись, значение,
    формат | None, ключ столбцов веток | None)]. Ключ — поле queries.audience_totals: у строк, что считаются по
    заполненным карточкам; остальные по веткам не делятся. channel — блок одного канала: у чатов нет входящих и
    исходящих звонков, срока и времени на карточку (у переписки нет конца звонка)."""
    totals, requests = data['totals'], data['requests']
    done, calls = totals['done'], totals['calls']
    chats = has_chats(data)
    chat_only = channel == rules.CHANNEL_CHAT
    rows = [('Обращений' if chats or chat_only else 'Звонков', calls, None, None)]
    if not chat_only:
        rows += [(SUB + 'входящих звонков', totals['incoming'], None, None),
                 (SUB + 'исходящих звонков', totals['outgoing'], None, None)]
        if chats:
            rows.append((SUB + 'из чатов', totals['chats'], None, None))
    rows += [('Заполнено карточек', done, None, 'done'),
             ('Не заполнено', totals['pending'], None, None),
             ('Доля заполненных', _share(done, calls), PERCENT, None),
             ('Без аккаунта в Тез', int(totals.get('no_account') or 0), None, None),
             ('Разных людей', totals['people'], None, 'people')]
    if not chat_only:
        rows += [('Сохранено позже срока', totals['late'], None, 'late'),
                 ('Доля позже срока', _share(totals['late'], done), PERCENT, 'late_share'),
                 ('Время на карточку, в среднем', _duration(totals['avg_wrapup_sec']), None, 'wrapup')]
    rows += [('Запросов в отделы', requests['total'], None, 'requests'),
             (SUB + 'из них без решения', requests['active'], None, 'requests_active'),
             ('Первый ответ отдела, в среднем', _duration(requests['avg_first_reply_sec']), None, 'first_reply')]
    return rows


def audience_values(data, key):
    """Столбцы веток строки «Сводки» по её ключу (summary_rows): ([водители, клиенты, третьи лица], формат | None);
    None — строка не делится или сервер веток не прислал."""
    found = {item['audience']: item for item in data.get('audiences') or []}
    if not key or not found:
        return None
    order = [found.get(audience) or {} for audience in rules.AUDIENCES]
    if key == 'late_share':
        return [_share(item.get('late') or 0, item.get('done') or 0) for item in order], PERCENT
    if key == 'wrapup':
        return [_duration(item.get('avg_wrapup_sec')) for item in order], None
    if key == 'first_reply':
        return [_duration(item.get('avg_first_reply_sec')) for item in order], None
    return [int(item.get(key) or 0) for item in order], None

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


def _pivot_block(sheet, row, title, block, heat=False):
    """Блок сводной (rules.city_pivot) со строки row — 1 в 1 как у владельца: жёлтый заголовок, голубая шапка
    «города… | Итог», строки по убыванию, голубой «Общий итог». heat — числа в цветах шкалы. Возвращает строку
    сразу после блока: следующий блок той же ветки идёт без пустой строки."""
    cities = block['cities']
    last = len(cities) + 2
    _band(sheet, row, last, title)
    row += 1
    _grid_row(sheet, row, [None] + [city or CITY_UNKNOWN for city in cities] + [PIVOT_TOTAL],
              fill=OWNER_HEAD_FILL, bold=True)
    numbers = [item['cities'][city] for item in block['rows'] for city in cities if item['cities'].get(city)]
    scale = (min(numbers), median(numbers), max(numbers)) if heat and numbers else None
    for item in block['rows']:
        row += 1
        _grid_row(sheet, row, [item['title']] + [item['cities'].get(city) or None for city in cities] + [item['total']])
        for column, city in enumerate(cities, start=2):
            color = scale_color(item['cities'].get(city), *scale) if scale else None
            if color:
                sheet.cell(row=row, column=column).fill = PatternFill('solid', fgColor=color)
    row += 1
    _grid_row(sheet, row, [PIVOT_GRAND_TOTAL] + [block['totals'].get(city) or 0 for city in cities] + [block['total']],
              fill=OWNER_HEAD_FILL, bold=True)
    return row + 1


def _has_pivots(pivots):
    return bool((pivots or {}).get('themes') or (pivots or {}).get('topics'))


def city_theme_sheets(pivots):
    """Листы «Темы по городам»: [(название листа, канал | None)] — лист на канал с обращениями (владелец,
    18.12.2026: «чаты/линия отдельно»), без обращений — один пустой лист."""
    channels = [channel for channel in rules.CHANNELS if _has_pivots((pivots or {}).get(channel))]
    if not channels:
        return [(SHEET_CITY_THEMES, None)]
    return [('%s · %s' % (SHEET_CITY_THEMES, rules.CHANNEL_LABELS[channel].lower()), channel) for channel in channels]


def _city_themes_sheet(sheet, data, *, date_from, date_to):
    """Лист «Темы по городам» одного канала — как сводная владельца «Типы обращений (водители) за …»: по каждой
    ветке «кто обращается» — «Основные темы» и сразу под ними «Тематика запросов», ветки — подряд, без пробелов.
    Без пояснений текстом: строки и города — по убыванию, цвет — шкала Excel, как у него."""
    themes, topics = (data or {}).get('themes') or {}, (data or {}).get('topics') or {}
    blocks = list(themes.values()) + list(topics.values())
    _widths(sheet, (34,) + (12,) * (max([len(block['cities']) for block in blocks] or [0]) + 1))
    if not blocks:
        sheet.cell(row=1, column=1, value='За период заполненных карточек и запросов нет.').font = NOTE_FONT
        return
    audiences = [audience for audience in rules.AUDIENCES if audience in themes or audience in topics]
    audiences += sorted((set(themes) | set(topics)) - set(audiences), key=str)
    row = 1
    # Блоки — подряд, без пустых строк (владелец, 18.12.2026: «убери пробелы между таблицами»).
    for audience in audiences:
        who = AUDIENCE_PLURAL.get(audience) or rules.AUDIENCE_LABELS.get(audience) or str(audience)
        if audience in themes:
            row = _pivot_block(sheet, row, 'Основные темы (%s) %s' % (who, _period_text(date_from, date_to)),
                               themes[audience])
        if audience in topics:
            row = _pivot_block(sheet, row, 'Тематика запросов (%s)' % who, topics[audience], heat=True)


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


RAW_HEAD = ('Номер телефона', REASON_WHO)
RAW_TAIL = (('Город', 14), ('Канал', 11), ('Направление', 16), ('Дата', 12), ('Время', 11),
            ('ID водителя / клиента', 14), ('Оператор', 26))


def raw_rows(cards, names, audiences):
    """Строки «Голой сводки» (владелец, 18.12.2026: «нужен ещё один лист с голой сводкой — номер телефона, кто
    обращается, основная причина и т. д., по каждому пройтись»): строка на обращение и его причину, без группировок —
    из неё строят свою сводную. {'done', 'values': [номер, кто], 'path': [основная причина, подтемы…], 'tail': [город,
    канал, направление, дата, время, ID, оператор]}. Две причины — две строки; у незаполненной — одна, без причины."""
    rows = []
    for card in cards:
        created = card.get('created_at')
        account = names.get(card.get('account_id')) or {}
        chat = card.get('direction') == rules.DIRECTION_CHAT
        tail = [
            card.get('city') or '',
            'Чат' if chat else 'Линия',
            # Переписка — входящая: клиент написал сам (rules.inbound_directions).
            rules.DIRECTION_LABELS.get(rules.DIRECTION_IN if chat else card.get('direction'), ''),
            created.date() if created else None,
            created.time().replace(second=0, microsecond=0) if created else None,
            account.get('tez_id') if account else (rules.NO_ACCOUNT_LABEL if rules.has_no_account(card) else None),
            card.get('operator_name') or '',
        ]
        phone = rules.format_phone(card.get('phone')) or (card.get('phone') or '')
        # Незаполненная карточка — без причины, даже если оператор уже что-то отметил: как в «Списке обращений».
        topics = (card.get('topics') or []) if card.get('status') == rules.STATUS_DONE else []
        if not topics:
            rows.append({'done': False, 'values': [phone, rules.KIND_LABELS.get(card.get('account_kind')) or ''],
                         'path': [LIST_NOT_DONE], 'tail': tail})
            continue
        for topic in topics:
            who = rules.AUDIENCE_LABELS.get(audiences.get(topic.get('category_id'))) or \
                rules.KIND_LABELS.get(card.get('account_kind')) or ''
            path = list(topic.get('path') or [topic.get('title') or ''])
            rows.append({'done': True, 'values': [phone, who], 'path': path, 'tail': tail})
    return rows


def _raw_sheet(sheet, card_list):
    """Лист «Голая сводка»: шапка в первой строке и фильтры Excel на ней, строка на обращение и причину, уровни
    причины — каждый в своей колонке, как на листе «Причины»."""
    cards, names, audiences, truncated = card_list
    rows = raw_rows(cards, names, audiences)
    depth = max([2] + [len(item['path']) for item in rows])
    titles = list(RAW_HEAD) + [reason_level_title(level) for level in range(1, depth + 1)] + [t for t, _w in RAW_TAIL]
    _header(sheet, 1, titles)
    _widths(sheet, [20, 18] + [30] * depth + [width for _t, width in RAW_TAIL])
    sheet.freeze_panes = 'B2'
    row = 1
    for item in rows:
        row += 1
        values = item['values'] + (item['path'] + [None] * depth)[:depth] + item['tail']
        for column, value in enumerate(values, start=1):
            cell = sheet.cell(row=row, column=column, value=_clean(value))
            cell.alignment = Alignment(vertical='top')
        dates = len(RAW_HEAD) + depth + 4
        if item['tail'][3] is not None:
            sheet.cell(row=row, column=dates).number_format = DATE_FORMAT
        if item['tail'][4] is not None:
            sheet.cell(row=row, column=dates + 1).number_format = TIME_FORMAT
        if not item['done']:
            sheet.cell(row=row, column=len(RAW_HEAD) + 1).font = NOTE_FONT
    _grid(sheet, 2, row, len(titles))
    if row > 1:
        sheet.auto_filter.ref = 'A1:%s%d' % (get_column_letter(len(titles)), row)
    if truncated:
        sheet.cell(row=row + 2, column=1, value=(
            'Показаны первые %d обращений — выберите период короче, чтобы выгрузить все.' % rules.REPORT_LIST_LIMIT
        )).font = NOTE_FONT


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
    _grid(sheet, 2, row, len(LIST_COLUMNS))
    if row > 1:
        sheet.auto_filter.ref = 'A1:%s%d' % (get_column_letter(len(LIST_COLUMNS)), row)
    sheet.cell(row=row + 2, column=1, value=(
        'Обращений: %d — все, что считает «Сводка» (А), и заполненные, и нет.' % (row - 1))).font = NOTE_FONT
    if truncated:
        sheet.cell(row=row + 3, column=1, value=(
            'Показаны первые %d обращений — выберите период короче, чтобы выгрузить все.' % rules.REPORT_LIST_LIMIT
        )).font = NOTE_FONT


SUMMARY_COLUMNS = 2 + len(rules.AUDIENCES)
CHANNEL_TITLES = {rules.CHANNEL_LINE: 'Линия — звонки', rules.CHANNEL_CHAT: 'Чаты — переписки'}


def _summary_block(sheet, row, title, data, channel=None):
    """Блок «Сводки» со строки row: жёлтый заголовок, голубая шапка «Всего · Водители · Клиенты · Третьи лица»,
    строки summary_rows. Возвращает строку сразу после блока."""
    _band(sheet, row, SUMMARY_COLUMNS, title)
    row += 1
    _grid_row(sheet, row, [None, 'Всего'] + [rules.AUDIENCE_GROUP_LABELS[audience] for audience in rules.AUDIENCES],
              fill=OWNER_HEAD_FILL, bold=True)
    for label, value, number_format, key in summary_rows(data, channel):
        row += 1
        split = audience_values(data, key)
        values, split_format = split if split else (['—'] * len(rules.AUDIENCES), None)
        _grid_row(sheet, row, [label, '—' if value is None else value] + ['—' if item is None else item for item in values])
        if number_format and value is not None:
            sheet.cell(row=row, column=2).number_format = number_format
        if split_format:
            for offset, item in enumerate(values):
                if item is not None:
                    sheet.cell(row=row, column=3 + offset).number_format = split_format
    # Следующий блок — сразу под этим (владелец, 18.12.2026: «убери пробелы между таблицами»).
    return row + 1


def _summary_sheet(sheet, data, channels, *, department_name, date_from, date_to):
    """«Сводка» (владелец, 18.12.2026: «сделай его читабельным, коротко и понятно, цветокоррекцию исправить») —
    блоками, как его сводные: всего и по водителям, клиентам и третьим лицам; без фильтра «Линия / Чаты» и при
    обращениях в обоих каналах — ниже такие же блоки линии и чатов (channels — {канал: queries.report}).
    Как считается каждая строка — на листе «Пояснения»."""
    _widths(sheet, (34,) + (14,) * (SUMMARY_COLUMNS - 1))
    busy = [channel for channel in rules.CHANNELS
            if int(((channels or {}).get(channel) or {}).get('totals', {}).get('calls') or 0) > 0]
    both = len(busy) == len(rules.CHANNELS)
    title = '%s — %s %s' % ('Линия и чаты' if both else 'Сводка', department_name or '', _period_text(date_from, date_to))
    row = _summary_block(sheet, 1, title, data)
    for channel in busy if both else ():
        row = _summary_block(sheet, row, CHANNEL_TITLES[channel], channels[channel], channel)


def build_workbook(data, *, department_name, date_from, date_to, generated_by='', generated_at=None,
                   pivots=None, card_list=None, channels=None, reason_phones=None):
    """Книга отчёта. date_to — последний день периода включительно. Возвращает поток.

    pivots — {канал: queries.city_pivots} (лист «Темы по городам»), card_list — queries.report_card_list
    (лист «Список обращений»); без них этих листов нет. channels — {канал: queries.report}: блоки «Линия» и
    «Чаты» «Сводки», когда выгрузка не по одному каналу. reason_phones — queries.reason_phones: номера телефонов
    строк «Причин»."""
    workbook = Workbook()
    done = data['totals']['done']
    chats = has_chats(data)
    counted = 'Обращений' if chats else 'Звонков'

    # ── Сводка ───────────────────────────────────────────────────────────────
    sheet = workbook.active
    sheet.title = SHEET_SUMMARY
    _summary_sheet(sheet, data, channels, department_name=department_name, date_from=date_from, date_to=date_to)

    # ── Голая сводка ─────────────────────────────────────────────────────────
    if card_list is not None:
        _raw_sheet(workbook.create_sheet(SHEET_RAW), card_list)

    # ── Темы по городам ──────────────────────────────────────────────────────
    if pivots is not None:
        for name, channel in city_theme_sheets(pivots):
            _city_themes_sheet(workbook.create_sheet(name), pivots.get(channel) if channel else None,
                               date_from=date_from, date_to=date_to)

    # ── Причины ──────────────────────────────────────────────────────────────
    # Колонка на уровень дерева: основная причина, подтема 1-го уровня, 2-го… — сколько
    # уровней в данных, столько и колонок (не меньше двух: лист не меняет вид, пока подтем нет).
    reasons = reason_rows(data['categories'], with_keys=True)
    depth = max([2] + [len(titles) + (1 if note else 0) for _who, titles, note, _count, _key in reasons])
    sheet = workbook.create_sheet(SHEET_REASONS)
    # Номера телефонов (владелец, 18.12.2026: «в листе причины нет номеров, исправляй») — последней колонкой.
    phones = reason_phones is not None
    # Уровни — уже, чем раньше: номера стоят сразу за долей и видны без прокрутки вправо.
    _widths(sheet, (18,) + (32,) * depth + (12, 15) + ((90,) if phones else ()))
    _header(sheet, 1, (REASON_WHO,) + tuple(reason_level_title(level) for level in range(1, depth + 1))
            + ('Карточек', 'Доля от заполненных') + ((PHONES_TITLE,) if phones else ()))
    row = 2
    for who, titles, note, count, (node_id, part) in reasons:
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
        if phones:
            sheet.cell(row=row, column=depth + 4,
                       value=_clean(phones_text((reason_phones.get(node_id) or {}).get(part) or [])))
        row += 1
    _grid(sheet, 2, row - 1, depth + 3 + (1 if phones else 0))
    sheet.cell(row=row + 1, column=1, value=(
        'Доля — от заполненных карточек (%d). Карточка с двумя причинами — в строках обеих.' % done)).font = NOTE_FONT
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = 'A1:%s%d' % (get_column_letter(depth + 3 + (1 if phones else 0)), max(row - 1, 1))

    # ── Города ───────────────────────────────────────────────────────────────
    sheet = workbook.create_sheet(SHEET_CITIES)
    _widths(sheet, (40, 14, 22))
    _header(sheet, 1, ('Город', 'Карточек', 'Доля от заполненных'))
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
    _grid(sheet, 2, row - 1, 3)
    sheet.cell(row=row + 1, column=1, value='Город — город аккаунта на момент обращения.').font = NOTE_FONT
    sheet.freeze_panes = 'A2'

    # ── По дням ──────────────────────────────────────────────────────────────
    sheet = workbook.create_sheet(SHEET_DAYS)
    _widths(sheet, (14, 22, 22, 26))
    _header(sheet, 1, ('Дата', 'Обращений' if chats else 'Состоявшихся звонков', 'Заполнено карточек',
                       'Доля заполненных = заполнено ÷ %s' % counted.lower()))
    for offset, day in enumerate(data['days']):
        row = 2 + offset
        sheet.cell(row=row, column=1, value=day['date']).number_format = DATE_FORMAT
        sheet.cell(row=row, column=2, value=day['calls'])
        sheet.cell(row=row, column=3, value=day['done'])
        sheet.cell(row=row, column=4, value=_share(day['done'], day['calls'])).number_format = PERCENT
    _grid(sheet, 2, 1 + len(data['days']), 4)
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
        sheet.cell(row=row, column=7, value=_duration(operator['avg_wrapup_sec']))
    _grid(sheet, 2, 1 + len(data['operators']), 7)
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
                               'аккаунта — оператор отмечает «Аккаунта нет»; такие обращения — строка «Без аккаунта '
                               'в Тез» в «Сводке» и своя строка в «Городах».'
                               + (' Карточку обращения из «Чатов Тез» открывает чат; в отчёт она входит, когда '
                                  'оператор начал её заполнять (строка «из чатов» в «Сводке»).' if chats else '')),
        ('Водители, клиенты, третьи лица', 'По ветке причины заполненной карточки, как лист «Причины». У незаполненной '
                                           'причины нет — она только во «Всего»; карточка с причинами двух веток — в обеих.'),
        ('Время', 'На карточку — от конца звонка до сохранения (у переписки конца звонка нет); первый ответ отдела — от '
                  'запроса до первого ответа, по запросам, на которые ответили.'),
        ('Что не считается', 'Звонки, которые не состоялись (не ответили, и оператор ничего не записал), '
                             'в отчёт не входят.'),
        ('Не заполнено', 'Звонок состоялся, а карточка не сохранена: причины у неё нет, поэтому в листах '
                         '«Причины» и «Города» её нет — только в «Сводке», «По дням» и «Операторах».'),
        ('Доли', 'Доля заполненных — от всех обращений; остальные доли — от заполненных карточек.'),
        ('Выгрузил', generated_by or ''),
        ('Выгружен', generated_at.strftime('%d.%m.%Y %H:%M') if generated_at else ''),
    ]
    for offset, (label, value) in enumerate(lines, start=1):
        sheet.cell(row=offset, column=1, value=label).font = BOLD
        sheet.cell(row=offset, column=2, value=_clean(value)).alignment = WRAP_TOP
    _grid(sheet, 1, len(lines), 2)

    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)
    return stream
