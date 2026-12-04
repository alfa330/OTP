# -*- coding: utf-8 -*-
"""«Отчёты → Все карточки»: голая выгрузка воронки — строка на каждую карточку (отклик или контакт), поступившую за
выбранные дни, со всеми её полями. Владелец 01.12.2026: «возможность выгрузить голый отчёт по всем откликам и карточкам».

Без расчётов отчёта: что в карточке, то и в строке — канал (тот же, что в отчёте за день), источник, партия, рекрутер,
этап и подэтап сейчас, даты этапов, закрытие, касания и звонки. Дальше человек считает в Excel сам.

Строк может быть десятки тысяч (базы контактов), поэтому книга пишется потоком (write_only) прямо из курсора на
стороне сервера: в памяти — одна порция строк, а не вся выборка (большая книга обычным способом роняла поды —
памятка big-xlsx-export-oom-write-only). Телефон пишется «+7 707 123 45 01»: такую строку Excel не считает числом,
и предупреждения «число сохранено как текст» нет.
"""

from datetime import datetime, time, timedelta
from io import BytesIO

from . import day_report, rules

FETCH = 2000
CURSOR_NAME = 'hiring_raw_export'

COLUMNS = (
    ('№ кандидата', 12), ('Тип', 10), ('Поступил', 17), ('Канал', 14), ('Источник', 16), ('Партия (файл базы)', 24),
    ('Кампания', 16), ('Кто привёл', 18), ('ФИО', 28), ('Телефон', 17), ('WhatsApp', 17), ('Город', 14),
    ('Вакансия', 24), ('Рекрутер', 26), ('Взят в работу', 17), ('Этап', 22), ('Подэтап', 20),
    ('Следующий контакт', 17), ('Визит в офис', 17), ('Собеседование онлайн', 17), ('Собеседование прошло', 17),
    ('Итог собеседования', 30), ('Группа обучения', 24), ('Дата обучения', 13),
    ('Вышел на обучение', 13), ('Вышел на линию', 13), ('Смен', 7), ('Отработал 7 дней', 17),
    ('Отработал 10 дней', 17), ('Закрыта', 9), ('Дата закрытия', 17), ('Инициатор закрытия', 18),
    ('Причина закрытия', 28), ('Этап закрытия', 13), ('День закрытия', 9), ('Комментарий закрытия', 30),
    ('Касаний', 9), ('Звонков', 9), ('Последнее касание', 17), ('Повтор карточки №', 12), ('Реактиваций', 11),
    ('Внёс', 26), ('Комментарий', 30), ('ID карточки', 11),
)

_SQL = """
    WITH base AS (
        SELECT id FROM hiring_cards WHERE received_at >= %(start)s AND received_at < %(end)s
    ), touch AS (
        SELECT t.card_id,
               COUNT(*) FILTER (WHERE t.kind IN ('call', 'whatsapp', 'comment')) AS touches,
               COUNT(*) FILTER (WHERE t.kind = 'call') AS calls,
               MAX(t.at) FILTER (WHERE t.kind IN ('call', 'whatsapp', 'comment')) AS last_touch
          FROM hiring_touches t WHERE t.card_id IN (SELECT id FROM base) GROUP BY t.card_id
    ), first_work AS (
        SELECT st.card_id, MIN(st.entered_at) AS taken_first
          FROM hiring_card_stages st WHERE st.stage = 'in_work' AND st.card_id IN (SELECT id FROM base)
         GROUP BY st.card_id
    )
    SELECT c.id, c.candidate_no, c.kind, c.received_at, s.code AS source_code, s.name AS source_name, c.created_by,
           c.batch_id, b.file_name AS batch_file, c.campaign, c.referred_by, c.full_name, c.phone, c.whatsapp, c.city,
           COALESCE(v.name, c.vacancy_text) AS vacancy_name, r.name AS recruiter_name, fw.taken_first, c.stage,
           c.substage, c.next_contact_at, c.office_visit_at, c.online_at, c.interview_at, c.interview_result,
           g.name AS group_name, c.training_date,
           c.training_started_at, c.line_started_at, c.shifts_done, c.hired_at, c.hired10_at, c.is_closed, c.closed_at,
           c.close_initiator, c.close_reason_text, c.close_stage, c.close_day, c.close_comment, tc.touches, tc.calls,
           tc.last_touch, rep.candidate_no AS repeat_of_no, c.reactivations, cb.name AS created_by_name, c.comment
      FROM hiring_cards c
      JOIN base ON base.id = c.id
      LEFT JOIN hiring_sources s ON s.id = c.source_id
      LEFT JOIN hiring_batches b ON b.id = c.batch_id
      LEFT JOIN hiring_vacancies v ON v.id = c.vacancy_id
      LEFT JOIN users r ON r.id = c.recruiter_id
      LEFT JOIN users cb ON cb.id = c.created_by
      LEFT JOIN hiring_groups g ON g.id = c.group_id
      LEFT JOIN hiring_cards rep ON rep.id = c.repeat_of_card_id
      LEFT JOIN touch tc ON tc.card_id = c.id
      LEFT JOIN first_work fw ON fw.card_id = c.id
     ORDER BY c.received_at, c.id
"""


def phone_text(value):
    """«7071234501» → «+7 707 123 45 01»; иначе как есть (пустое — пусто)."""
    digits = ''.join(ch for ch in str(value or '') if ch.isdigit())
    if len(digits) == 11 and digits[0] in '78':
        digits = digits[1:]
    if len(digits) == 10:
        return '+7 %s %s %s %s' % (digits[:3], digits[3:6], digits[6:8], digits[8:])
    return str(value or '') or None


def _initiator_label(value):
    for kind in (rules.REFUSED, rules.DROPPED):
        label = rules.SUBSTAGE_LABELS.get(kind, {}).get(value)
        if label:
            return label
    return value or None


def row_values(row):
    """Строка выгрузки из строки выборки (словарь по именам колонок _SQL) — в порядке COLUMNS."""
    channel = day_report.channel_of(row['source_code'], row['created_by'], row['batch_id'])
    stage = row['stage']
    return [
        row['candidate_no'], rules.KIND_LABELS.get(row['kind'], row['kind']), row['received_at'],
        day_report.CHANNEL_LABELS.get(channel, channel), row['source_name'], row['batch_file'], row['campaign'],
        row['referred_by'], row['full_name'] or None, phone_text(row['phone']), phone_text(row['whatsapp']),
        row['city'], row['vacancy_name'], row['recruiter_name'], row['taken_first'],
        rules.STAGE_LABELS.get(stage, stage), rules.SUBSTAGE_LABELS.get(stage, {}).get(row['substage'], row['substage']),
        row['next_contact_at'], row['office_visit_at'], row['online_at'], row['interview_at'], row['interview_result'],
        row['group_name'], row['training_date'],
        row['training_started_at'], row['line_started_at'], row['shifts_done'], row['hired_at'], row['hired10_at'],
        'Да' if row['is_closed'] else 'Нет', row['closed_at'], _initiator_label(row['close_initiator']),
        row['close_reason_text'], rules.DROP_STAGE_LABELS.get(row['close_stage'], row['close_stage']),
        row['close_day'], row['close_comment'], int(row['touches'] or 0), int(row['calls'] or 0), row['last_touch'],
        row['repeat_of_no'], int(row['reactivations'] or 0), row['created_by_name'], row['comment'], row['id'],
    ]


def period_bounds(day_from, day_to):
    return datetime.combine(day_from, time.min), datetime.combine(day_to, time.min) + timedelta(days=1)


def export_cards(cursor, day_from, day_to, *, title=None, generated_by=None, now=None):
    """xlsx-байты: лист «Карточки» (строка на карточку, поступившую с day_from по day_to включительно) и лист
    «О выгрузке». cursor — курсор открытой транзакции: строки читаются курсором на стороне сервера порциями."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Alignment, Font, PatternFill

    start, end = period_bounds(day_from, day_to)
    book = Workbook(write_only=True)
    sheet = book.create_sheet('Карточки')
    # Ширины, закрепление и фильтр — до первой строки: в потоковой книге потом их не поставить.
    for index, (_label, width) in enumerate(COLUMNS, start=1):
        sheet.column_dimensions[_column_letter(index)].width = width
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = 'A1:%s1' % _column_letter(len(COLUMNS))
    fill = PatternFill('solid', fgColor='1F2937')
    font = Font(bold=True, color='FFFFFF')
    header = []
    for label, _width in COLUMNS:
        cell = WriteOnlyCell(sheet, value=label)
        cell.fill, cell.font = fill, font
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        header.append(cell)
    sheet.append(header)

    # Курсор на стороне сервера (именованный) — выборка не ложится в память целиком; JIT на разовой выгрузке не нужен.
    cursor.execute("SET LOCAL jit = off")
    rows = cursor.connection.cursor(name=CURSOR_NAME)
    rows.itersize = FETCH
    count = 0
    try:
        rows.execute(_SQL, {'start': start, 'end': end})
        names = None
        while True:
            batch = rows.fetchmany(FETCH)
            if not batch:
                break
            if names is None:
                names = [column[0] for column in rows.description]
            for values in batch:
                sheet.append(row_values(dict(zip(names, values))))
                count += 1
    finally:
        rows.close()

    about = book.create_sheet('О выгрузке')
    about.column_dimensions['A'].width = 22
    about.column_dimensions['B'].width = 60
    moment = now or rules.now_almaty()
    for label, value in (('Выгрузка', title or 'Воронка найма · все карточки'),
                         ('Период поступления', '%s — %s' % (day_from.strftime('%d.%m.%Y'), day_to.strftime('%d.%m.%Y'))),
                         ('Карточек', count), ('Сформирована', moment.strftime('%d.%m.%Y %H:%M')),
                         ('Кто выгрузил', generated_by or ''),
                         ('Что в строке', 'Каждая карточка (отклик или контакт), поступившая в эти дни: этап и подэтап '
                                          'сейчас, даты этапов, закрытие, касания и звонки. Канал — как в отчёте за день.')):
        about.append([label, value])
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue(), count


def _column_letter(index):
    from openpyxl.utils import get_column_letter
    return get_column_letter(index)
