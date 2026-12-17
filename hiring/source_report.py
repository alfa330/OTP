# -*- coding: utf-8 -*-
"""«Отчёты → Источники» (просьба HR, 10.12.2026: «Доработка раздела «Отчёты» в iCore»): эффективность каждого источника
кандидатов (HeadHunter, база резюме hh, «Таргет», WhatsApp…) — воронка подбора по этапам, конверсия между ними, отказы и
отсев с причинами; период — день, неделя, месяц или свои даты; отбор по источникам; выгрузка в Excel.

Кто в отчёте. Карточки, впервые взятые в работу в дни периода (по времени Алматы), — тот же подход, что у дашборда
(когорта), только период любой. Что с ними стало — на сегодня: этап засчитан, если карточка хоть раз на нём была;
«Работают сейчас», отказы и отсев — состояние на сегодня. За последние дни часть кандидатов поэтому ещё в пути.

Этапы — пункты просьбы по порядку (STAGES); «Провели собеседование» — строка над пунктами 3 и 4 («онлайн», «в офисе»), как
в отчёте за день (решение владельца 04.12.2026: «Собеседование, с разбивкой»), чтобы воронка шла одной цепочкой. Процент
у этапа — от этапа, из которого он вырастает (база строки), и числитель всегда — часть знаменателя: определение каждого
этапа включает все следующие (card_stages). «Приглашены на обучение» считаются от установивших контакт, а не от прошедших
собеседование: до 04.12.2026 на обучение приглашали без записанного собеседования, и процент вышел бы за 100.

«Завершили обучение» и «Прошли обучение и аттестацию» — по отметке тренера «Сдал / Не сдал» в журнале группы (владелец
10.12.2026: «Надо добавить возможность отметить сдал не сдал»); кто переведён на линию раньше отметок — тоже прошёл.
"""

from collections import defaultdict
from datetime import datetime, time, timedelta
from io import BytesIO

from . import day_report, queries, rules

# (код, подпись, база процента, подсказка). Подсказка — под «i» у строки и строкой листа «Как считается» в Excel.
STAGES = (
    ('taken', 'Взяты в работу', None,
     'Карточки, впервые взятые в работу в эти дни. Что с ними стало — на сегодня: этап засчитан, если кандидат хоть раз '
     'на нём был.'),
    ('contact', 'Установлен контакт', 'taken',
     'Дозвонились или получили ответ: звонок с разговором, отметка «Дозвон» или «Переписка в WhatsApp», сообщение '
     'кандидата в WhatsApp после взятия в работу. Кого пригласили на собеседование или дальше — тоже здесь.'),
    ('interview', 'Провели собеседование', 'contact',
     'Хотя бы одно собеседование состоялось: в офисе — отметка «Пришел», онлайн — записан итог.'),
    ('interview_online', 'онлайн', 'interview', 'Собеседование онлайн состоялось: рекрутер записал итог.'),
    ('interview_office', 'в офисе', 'interview', 'Кандидат пришёл в офис: рекрутер отметил «Пришел».'),
    ('invited', 'Приглашены на обучение', 'contact',
     'Хоть раз были в «Приглашен на обучение». Процент — от установивших контакт: до 04.12.2026 на обучение приглашали '
     'и без отметки собеседования.'),
    ('training', 'Приступили к обучению', 'invited',
     'Вышли на обучение: первая отметка «Был» в журнале группы или кнопка в карточке.'),
    ('completed', 'Завершили обучение', 'training',
     'Тренер отметил аттестацию — «Сдал» или «Не сдал» — или стажёр уже вышел на линию.'),
    ('attested', 'Прошли обучение и аттестацию', 'completed',
     'Аттестация «Сдал» — в журнале группы или в карточке — или выход на линию.'),
    ('line', 'Вышли на линию', 'attested', 'Хоть раз были в «Вышел на линию».'),
    ('working', 'Работают сейчас', 'line',
     'Вышли на линию и работают на сегодня: карточка не в отсеве, учётка сотрудника не уволена.'),
)
LOSSES = (
    ('refused', 'Отказы', 'taken',
     'Сейчас в «Отказ» — наш или кандидата. Процент — от взятых в работу; причины — ниже.'),
    ('dropped', 'Отсев', 'training',
     'Сейчас в «Отсев» — с обучения или с линии. Процент — от приступивших к обучению; причины — ниже.'),
)
# Строки «из них»: разбивка проведённых собеседований.
PARTS = {'interview_online': 'interview', 'interview_office': 'interview'}
ROWS = STAGES + LOSSES
LOSS_CODES = frozenset(code for code, _label, _base, _hint in LOSSES)
ROW_CODES = tuple(code for code, _label, _base, _hint in ROWS)
ROW_LABELS = {code: label for code, label, _base, _hint in ROWS}
ROW_BASES = {code: base for code, _label, base, _hint in ROWS}
ROW_HINTS = {code: hint for code, _label, _base, hint in ROWS}
# Подпись базы процента — для подсказки и листа Excel: «% — от установивших контакт».
BASE_WORDS = {
    'taken': 'от взятых в работу', 'contact': 'от установивших контакт', 'interview': 'от проведённых собеседований',
    'invited': 'от приглашённых на обучение', 'training': 'от приступивших к обучению', 'completed': 'от завершивших обучение',
    'attested': 'от прошедших аттестацию', 'line': 'от вышедших на линию',
}
ALL = 'all'
NO_SOURCE = 0
# Причины потерь — группами, как в справочнике: вид → (этап, инициатор).
REASON_GROUPS = (
    (rules.REASON_REFUSAL_OURS, rules.REFUSED, 'ours'), (rules.REASON_REFUSAL_CANDIDATE, rules.REFUSED, 'candidate'),
    (rules.REASON_DROP_SELF, rules.DROPPED, 'self'), (rules.REASON_DROP_WE, rules.DROPPED, 'we'),
)
REASON_GROUP_LABELS = {
    rules.REASON_REFUSAL_OURS: 'Отказ — наш', rules.REASON_REFUSAL_CANDIDATE: 'Отказ — кандидата',
    rules.REASON_DROP_SELF: 'Отсев — сам', rules.REASON_DROP_WE: 'Отсев — мы',
}
NO_REASON = 'Без причины'
LINE_STAGES = (rules.ON_LINE, rules.HIRED)
CONTACT_STAGES = (rules.INVITED_OFFICE, rules.ONLINE_INTERVIEW)


# ─── Чистые правила ───────────────────────────────────────────────────────────

def card_stages(card):
    """Коды строк отчёта, которые засчитаны карточке. card — строка когорты: stage (нынешний этап), reached (этапы, где
    карточка хоть раз была), interviews (виды состоявшихся собеседований), contacted (дозвон, отметка связи или ответ
    кандидата в WhatsApp после взятия), attestation, employee_closed (учётка сотрудника уволена).

    Каждый этап включает все следующие, поэтому процент «от этапа-базы» никогда не выходит за 100."""
    reached = set(card.get('reached') or ())
    kinds = set(card.get('interviews') or ())
    stage = card.get('stage')
    attestation = card.get('attestation')
    got = {'taken'}
    line = bool(reached & set(LINE_STAGES)) or stage in LINE_STAGES
    if line and stage != rules.DROPPED and not card.get('employee_closed'):
        got.add('working')
    if line:
        got.add('line')
    if attestation == rules.ATTESTATION_PASSED or line:
        got.add('attested')
    if attestation in rules.ATTESTATION_LABELS or line:
        got.add('completed')
    # Отсев бывает только с обучения или с линии — значит, обучение начиналось.
    if rules.ON_TRAINING in reached or 'completed' in got or stage in (rules.ON_TRAINING, rules.DROPPED):
        got.add('training')
    if rules.INVITED_TRAINING in reached or 'training' in got or stage == rules.INVITED_TRAINING:
        got.add('invited')
    if rules.INTERVIEW_ONLINE in kinds:
        got.add('interview_online')
    if rules.INTERVIEW_OFFICE in kinds:
        got.add('interview_office')
    if kinds & {rules.INTERVIEW_ONLINE, rules.INTERVIEW_OFFICE}:
        got.add('interview')
    if card.get('contacted') or 'interview' in got or 'invited' in got or reached & set(CONTACT_STAGES) \
            or stage in CONTACT_STAGES:
        got.add('contact')
    if stage == rules.REFUSED:
        got.add('refused')
    if stage == rules.DROPPED:
        got.add('dropped')
    return got


def reason_group(card):
    """Группа причины потери карточки (вид справочника) или None — карточка не в отказе и не в отсеве."""
    for kind, stage, initiator in REASON_GROUPS:
        if card.get('stage') == stage and card.get('close_initiator') == initiator:
            return kind
    return None


def parse_sources(value):
    """'1,4,596' → [1, 4, 596]; пусто и мусор — []. 0 — карточки без источника."""
    raw = value if isinstance(value, (list, tuple)) else str(value or '').split(',')
    return sorted({int(item) for item in raw if str(item).strip().isdigit()})


def column_key(source_id):
    return ALL if source_id == ALL else str(NO_SOURCE if source_id is None else int(source_id))


def cell_key(column, row):
    """Ключ цифры для списка карточек: «<столбец>:<строка>», столбец — id источника или all."""
    return '%s:%s' % (column, row)


def reason_key(column, kind, reason):
    return '%s:reason:%s:%s' % (column, kind, reason)


# ─── Расчёт ───────────────────────────────────────────────────────────────────

_COHORT_SQL = """
    WITH first_work AS (
        SELECT card_id, MIN(entered_at) AS taken_first
          FROM hiring_card_stages WHERE stage = 'in_work'
         GROUP BY card_id
        HAVING MIN(entered_at) >= %(from)s AND MIN(entered_at) < %(to)s
    )
    SELECT c.id, c.source_id, c.stage, c.close_initiator, c.close_reason_text, c.attestation, fw.taken_first,
           ARRAY(SELECT DISTINCT st.stage FROM hiring_card_stages st WHERE st.card_id = c.id) AS reached,
           ARRAY(SELECT DISTINCT i.kind FROM hiring_interviews i WHERE i.card_id = c.id) AS interviews,
           (EXISTS (SELECT 1 FROM hiring_touches t
                     WHERE t.card_id = c.id
                       AND ((t.kind = 'call' AND t.result = 'dial') OR (t.kind = 'system' AND t.result = ANY(%(marks)s))))
            OR EXISTS (SELECT 1 FROM hiring_wa_chats ch JOIN hiring_wa_messages m ON m.chat_key = ch.key
                        WHERE (ch.card_id = c.id OR ch.key = c.phone OR ch.key = c.whatsapp)
                          AND NOT m.from_me AND m.sent_at >= fw.taken_first)) AS contacted,
           (c.employee_user_id IS NOT NULL AND lower(COALESCE(u.status, '')) IN ('fired', 'dismissal')) AS employee_closed
      FROM first_work fw
      JOIN hiring_cards c ON c.id = fw.card_id
      LEFT JOIN users u ON u.id = c.employee_user_id
"""


def cohort(cursor, day_from, day_to, sources=None, recruiter_id=None):
    """Карточки, впервые взятые в работу с day_from по day_to включительно, — со всем, что нужно card_stages."""
    where, params = [], {'from': datetime.combine(day_from, time()), 'to': datetime.combine(day_to + timedelta(days=1), time()),
                         'marks': list(rules.ANSWER_MARKS)}
    if sources:
        real = [source for source in sources if source != NO_SOURCE]
        parts = []
        if real:
            parts.append("c.source_id = ANY(%(sources)s)")
            params['sources'] = real
        if NO_SOURCE in sources:
            parts.append("c.source_id IS NULL")
        where.append('(' + ' OR '.join(parts) + ')')
    if recruiter_id:
        where.append("c.recruiter_id = %(recruiter)s")
        params['recruiter'] = int(recruiter_id)
    cursor.execute(_COHORT_SQL + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY fw.taken_first, c.id", params)
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _rate(count, base):
    return rules.through_rate(count, base)


def build(cursor, day_from, day_to, *, sources=None, recruiter_id=None, now=None):
    """Отчёт: столбцы — источники (по числу взятых в работу) и «Итого», строки — этапы и потери, ниже — причины.
    В ids — карточки за каждой цифрой (ключи cell_key / reason_key): список по клику считает их тем же расчётом."""
    now = now or rules.now_almaty()
    cards = cohort(cursor, day_from, day_to, sources=sources, recruiter_id=recruiter_id)
    dictionary = {row['id']: row for row in queries.list_sources(cursor)}
    by_column = defaultdict(list)
    for card in cards:
        card['got'] = card_stages(card)
        card['reason_group'] = reason_group(card)
        by_column[column_key(card['source_id'])].append(card)
    ids = {}

    def column_of(key, members, label, color, source_id):
        counts, conversions, through = {}, {}, {}
        for code in ROW_CODES:
            hit = [card['id'] for card in members if code in card['got']]
            counts[code] = len(hit)
            ids[cell_key(key, code)] = hit
        for code in ROW_CODES:
            base = ROW_BASES[code]
            conversions[code] = _rate(counts[code], counts[base]) if base else None
            through[code] = _rate(counts[code], counts['taken'])
        return {'key': key, 'source_id': source_id, 'label': label, 'color': color, 'counts': counts,
                'conversions': conversions, 'through': through}

    columns = []
    for key, members in by_column.items():
        source_id = None if key == str(NO_SOURCE) else int(key)
        source = dictionary.get(source_id) or {}
        columns.append(column_of(key, members, source.get('name') or 'Без источника', source.get('color'), source_id))
    columns.sort(key=lambda column: (-column['counts']['taken'], column['label'].lower()))
    total = column_of(ALL, cards, 'Итого', None, None)

    # Причины отказов и отсева — строкой на причину внутри группы, по убыванию итога; пустых групп нет.
    reasons = []
    for kind, _stage, _initiator in REASON_GROUPS:
        members = [card for card in cards if card['reason_group'] == kind]
        if not members:
            continue
        texts = defaultdict(list)
        for card in members:
            texts[(card.get('close_reason_text') or '').strip() or NO_REASON].append(card)
        rows = []
        for text, group in sorted(texts.items(), key=lambda item: (-len(item[1]), item[0].lower())):
            counts = {}
            for column in columns:
                hit = [card['id'] for card in group if column_key(card['source_id']) == column['key']]
                counts[column['key']] = len(hit)
                ids[reason_key(column['key'], kind, text)] = hit
            counts[ALL] = len(group)
            ids[reason_key(ALL, kind, text)] = [card['id'] for card in group]
            rows.append({'reason': text, 'counts': counts})
        group_counts = {column['key']: sum(1 for card in members if column_key(card['source_id']) == column['key'])
                        for column in columns}
        group_counts[ALL] = len(members)
        for column in columns:
            ids[reason_key(column['key'], kind, '*')] = [card['id'] for card in members if column_key(card['source_id']) == column['key']]
        ids[reason_key(ALL, kind, '*')] = [card['id'] for card in members]
        reasons.append({'kind': kind, 'label': REASON_GROUP_LABELS[kind], 'counts': group_counts, 'rows': rows})

    return {
        'from': day_from, 'to': day_to, 'title': day_report.period_title(day_from, day_to),
        'generated_at': now, 'today': now.date(),
        'sources': list(sources or []),
        'rows': [{'code': code, 'label': label, 'base': base, 'base_label': BASE_WORDS.get(base), 'hint': hint,
                  'part': code in PARTS, 'loss': code in LOSS_CODES}
                 for code, label, base, hint in ROWS],
        'columns': columns,
        'total': total,
        'reasons': reasons,
        'ids': ids,
    }


def card_ids_for(cursor, day_from, day_to, key, *, sources=None, recruiter_id=None):
    """Карточки за цифрой отчёта — тем же расчётом."""
    data = build(cursor, day_from, day_to, sources=sources, recruiter_id=recruiter_id)
    return list(data['ids'].get(key) or [])


def public(data):
    """Ответ ручке: без списков карточек за цифрами (их отдаёт /cards по ключу)."""
    return {key: value for key, value in data.items() if key != 'ids'}


# ─── Excel ────────────────────────────────────────────────────────────────────

def export(data, source_names=None):
    """Тот же отчёт книгой Excel: лист «По источникам» (как на экране: этапы × источники, у каждого — число и процент),
    лист «Причины» и лист «Как считается» — определения этапов, чтобы файл понимали без портала."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    header_fill = PatternFill('solid', fgColor='1F2937')
    header_font = Font(bold=True, color='FFFFFF')
    sub_fill = PatternFill('solid', fgColor='F1F5F9')
    bold = Font(bold=True)
    muted = Font(color='64748B')
    thin = Side(style='thin', color='E2E8F0')
    columns = list(data['columns']) + ([data['total']] if len(data['columns']) != 1 else [])
    book = Workbook()
    ws = book.active
    ws.title = 'По источникам'
    picked = ', '.join(source_names) if source_names else 'все'
    ws.append(['Воронка найма — кандидаты по источникам'])
    ws['A1'].font = Font(bold=True, size=13)
    ws.append(['Взяты в работу: %s · источники: %s · на %s' % (
        data['title'], picked, data['generated_at'].strftime('%d.%m.%Y %H:%M'))])
    ws['A2'].font = muted
    ws.append([])
    head = ['Показатель']
    for column in columns:
        head += [column['label'], '']
    ws.append(head)
    ws.append([''] + ['Кол-во', '%'] * len(columns))
    top, second = ws.max_row - 1, ws.max_row
    for row_index in (top, second):
        for cell in ws[row_index]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    ws.merge_cells(start_row=top, start_column=1, end_row=second, end_column=1)
    for index in range(len(columns)):
        start = 2 + index * 2
        ws.merge_cells(start_row=top, start_column=start, end_row=top, end_column=start + 1)
    for row in data['rows']:
        if row['code'] == LOSSES[0][0]:
            ws.append([])
        label = ('    ' + row['label']) if row['part'] else row['label']
        values = [label]
        for column in columns:
            rate = column['conversions'].get(row['code'])
            values += [column['counts'].get(row['code'], 0), (rate / 100.0) if rate is not None else None]
        ws.append(values)
        current = ws.max_row
        for index in range(len(columns)):
            ws.cell(row=current, column=3 + index * 2).number_format = '0.0%'
        if row['code'] in ('taken', 'line', 'working'):
            ws.cell(row=current, column=1).font = bold
        if row['part']:
            ws.cell(row=current, column=1).font = muted
        for cell in ws[current]:
            cell.border = Border(bottom=thin)
    ws.column_dimensions['A'].width = 36
    for index in range(len(columns)):
        ws.column_dimensions[get_column_letter(2 + index * 2)].width = 12
        ws.column_dimensions[get_column_letter(3 + index * 2)].width = 9
    ws.freeze_panes = ws.cell(row=second + 1, column=2)

    sheet = book.create_sheet('Причины')
    sheet.append(['Причины отказов и отсева · %s' % data['title']])
    sheet['A1'].font = Font(bold=True, size=13)
    sheet.append([])
    sheet.append(['Причина'] + [column['label'] for column in columns])
    for cell in sheet[sheet.max_row]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    if not data['reasons']:
        sheet.append(['Отказов и отсева нет'])
    for group in data['reasons']:
        sheet.append([group['label']] + [group['counts'].get(column['key'], 0) for column in columns])
        for cell in sheet[sheet.max_row]:
            cell.font = bold
            cell.fill = sub_fill
        for row in group['rows']:
            sheet.append(['    ' + row['reason']] + [row['counts'].get(column['key'], 0) for column in columns])
    sheet.column_dimensions['A'].width = 52
    for index in range(len(columns)):
        sheet.column_dimensions[get_column_letter(2 + index)].width = 14
    sheet.freeze_panes = 'B4'

    notes = book.create_sheet('Как считается')
    notes.append(['Как считается'])
    notes['A1'].font = Font(bold=True, size=13)
    notes.append(['Кандидаты отчёта — карточки, впервые взятые в работу в дни периода. Этапы — что с ними стало к моменту '
                  'выгрузки. Процент у этапа — от этапа-базы.'])
    notes['A2'].alignment = Alignment(wrap_text=True, vertical='top')
    notes.append([])
    notes.append(['Показатель', 'Процент', 'Как считается'])
    for cell in notes[notes.max_row]:
        cell.fill = header_fill
        cell.font = header_font
    for row in data['rows']:
        notes.append([row['label'] if not row['part'] else 'Собеседование ' + row['label'], row['base_label'] or '—', row['hint']])
        notes.cell(row=notes.max_row, column=3).alignment = Alignment(wrap_text=True, vertical='top')
    notes.column_dimensions['A'].width = 34
    notes.column_dimensions['B'].width = 30
    notes.column_dimensions['C'].width = 100
    notes.merge_cells(start_row=2, start_column=1, end_row=2, end_column=3)
    notes.row_dimensions[2].height = 30

    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()
