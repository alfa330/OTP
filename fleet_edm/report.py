"""Сборка выгрузки в xlsx.

Четыре листа: «Контекст», «Водители», «Свод по провайдерам», «Провайдеры по
паркам». Первым идёт именно контекст — цифра без даты и без оговорок живёт своей
жизнью, а провайдера водителю меняют, и файл недельной давности уже не «список
провайдеров», а снимок на дату.

Телефоны и идентификаторы лежат ТЕКСТОМ: числом номер теряет ведущие нули и
уезжает в экспоненту, а 32-значный hex Excel и вовсе округлит. Зелёный уголок
«Число сохранено как текст» гасится тем же приёмом, что и в остальных выгрузках
портала (тег <ignoredErrors>); функция приходит аргументом — раздел передаёт
свою потоковую suppress_text_warning (см. ниже).

КНИГА ПИШЕТСЯ ПОТОКОМ (30.11.2026, выгрузка №65 на 244 616 строк). Обычная книга
openpyxl держит в памяти каждую ячейку, и сборка этого файла добавляла 1,6 ГБ
(замерено: пик 1 955 МБ против 338 МБ до сборки); вместе с самим порталом это
больше лимита пода в 2 ГБ. 28.11 Kubernetes 40 раз убивал процесс на «Собираем
файл» (OOMKilled — и оба api, и воркер, три с половиной часа), пока выгрузку не
закрыли «прерывали слишком часто». Поэтому: книга write_only, таблица листа не
копируется в список, а дважды проходится генератором (итоги, потом строки), и
<ignoredErrors> вставляется кусками, а не распаковкой листа в строку.
"""

import shutil
from datetime import date, datetime
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ALMATY = ZoneInfo('Asia/Almaty')

HEADER_FILL = PatternFill('solid', fgColor='1F2937')
HEADER_FONT = Font(bold=True, color='FFFFFF')
TITLE_FONT = Font(bold=True, size=13)
NOTE_FONT = Font(color='6B7280')

COLUMNS = (
    ('park_name', 'Название парка', 34),
    ('park_id', 'ID парка', 34),
    ('contractor_id', 'ID водителя', 34),
    ('full_name', 'ФИО', 32),
    ('phone', 'Телефон', 16),
    ('work_status', 'Статус в Fleet', 16),
    ('employment_type', 'Тип сотрудничества', 20),
    ('provider_name', 'Провайдер ЭДО', 26),
    # IC-371: та же дата, что кабинет пишет под провайдером в карточке водителя
    # («Выбран 5 декабря 2026»). Ячейка — настоящая дата Excel: фильтр и сортировка
    # по ней работают, а не по тексту.
    ('provider_changed_at', 'Дата смены провайдера', 22),
    ('source', 'Источник', 12),
    ('comment', 'Комментарий', 40),
)

# Колонки, которые обязаны остаться текстом (см. шапку модуля).
TEXT_COLUMNS = ('park_id', 'contractor_id', 'phone')

# Колонки-даты и их вид. Формат строчными: заглавное 'DD' Quick Look на Маке читает
# как «день года» (336.12.2026).
DATE_COLUMNS = ('provider_changed_at',)
DATE_FORMAT = 'dd.mm.yyyy'

NOT_FOUND = 'не найден'

# Что пишем в колонку «Провайдер ЭДО» строке из закрытой диспетчерской. Отдельно
# от «не найден» (водитель там может быть) и от пустоты (её читают как «провайдер
# не указан в кабинете») — см. engine.SOURCE_NO_ACCESS.
NO_ACCESS = 'нет доступа'


def build_workbook(rows, resolution, *, source_name='', generated_at=None,
                   text_warning_patch=None):
    """rows — строки исходного файла в исходном порядке, resolution — то, что
    вернул engine.resolve(). Возвращает BytesIO с готовой книгой."""
    generated_at = generated_at or datetime.now(ALMATY)
    results = resolution.get('results') or {}
    park_names = resolution.get('park_names') or {}
    providers = resolution.get('providers') or []
    no_access_parks = resolution.get('no_access_parks') or ()

    def table():
        # Каждый раз заново: список на 244 тысячи словарей стоил бы сотни мегабайт.
        return _iter_rows_for_sheet(rows, results, park_names, no_access_parks=no_access_parks)

    summary = _summarize(table())

    # Листы в порядке создания — sheet1.xml, sheet2.xml…: «Водители» второй.
    workbook = Workbook(write_only=True)
    _fill_context(workbook.create_sheet('Контекст'), summary, resolution, source_name,
                  generated_at)
    _fill_drivers(workbook.create_sheet('Водители'), table(), summary['total'])
    _fill_summary(workbook.create_sheet('Свод по провайдерам'), summary['counts'],
                  summary['total'])
    _fill_parks(workbook.create_sheet('Провайдеры по паркам'), summary['by_park'], providers)

    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)

    if text_warning_patch and summary['total']:
        # Лист «Водители» — второй в книге, поэтому sheet2.xml.
        first_text_column = get_column_letter(_column_index('park_id'))
        last_text_column = get_column_letter(_column_index('phone'))
        sqref = '{}2:{}{}'.format(first_text_column, last_text_column, summary['total'] + 1)
        try:
            stream = text_warning_patch(stream, sqref, sheet_path='xl/worksheets/sheet2.xml')
        except Exception:
            # Значок в углу ячейки — досадно, но не повод не отдать файл.
            stream.seek(0)
    return stream


def report_filename(source_name='', generated_at=None):
    generated_at = generated_at or datetime.now(ALMATY)
    return 'Провайдер ЭДО — {}.xlsx'.format(generated_at.strftime('%d.%m.%Y %H-%M'))


# Узлы листа, которые по схеме OOXML идут ПОСЛЕ <ignoredErrors>: перед первым из
# них и вставляем, иначе Excel объявит книгу повреждённой (тот же список, что у
# _excel_suppress_number_as_text_warning в bot_schedule2.py).
_TAGS_AFTER = (b'<smartTags', b'<drawing', b'<legacyDrawing', b'<picture', b'<oleObjects',
               b'<controls', b'<webPublishItems', b'<tableParts', b'<extLst')
_SHEET_DATA_END = b'</sheetData>'
_CHUNK = 1 << 20


def suppress_text_warning(stream, sqref, sheet_path='xl/worksheets/sheet1.xml'):
    """То же, что _excel_suppress_number_as_text_warning монолита, но потоком.

    Монолит читает лист целиком и собирает его заново строкой — на «Водителях»
    в 244 тысячи строк это сотни мегабайт сверху. Здесь лист идёт кусками по
    мегабайту, а в памяти остаётся только хвост после </sheetData>: всё, что
    стоит после данных, — несколько коротких узлов, и тег встаёт среди них.
    """
    node = ('<ignoredErrors><ignoredError sqref="%s" numberStoredAsText="1"/>'
            '</ignoredErrors>' % sqref).encode('utf-8')
    stream.seek(0)
    patched = BytesIO()
    with ZipFile(stream) as source, ZipFile(patched, 'w', ZIP_DEFLATED) as target:
        for item in source.infolist():
            info = ZipInfo(item.filename, date_time=item.date_time)
            info.compress_type = ZIP_DEFLATED
            info.external_attr = item.external_attr
            with source.open(item) as reader, target.open(info, 'w') as writer:
                if item.filename == sheet_path:
                    _copy_inserting(reader, writer, node)
                else:
                    shutil.copyfileobj(reader, writer, _CHUNK)
    patched.seek(0)
    return patched


def _copy_inserting(reader, writer, node):
    pending, tail = b'', None
    while True:
        chunk = reader.read(_CHUNK)
        if not chunk:
            break
        if tail is not None:
            tail += chunk
            continue
        pending += chunk
        at = pending.find(_SHEET_DATA_END)
        if at == -1:
            # Маркер может разрезаться между кусками — его начало придерживаем.
            keep = len(_SHEET_DATA_END) - 1
            if len(pending) > keep:
                writer.write(pending[:-keep])
                pending = pending[-keep:]
            continue
        cut = at + len(_SHEET_DATA_END)
        writer.write(pending[:cut])
        tail, pending = pending[cut:], b''
    if tail is None:
        # Пустой лист (<sheetData/>): весь он и есть хвост.
        tail = pending
    if b'<ignoredErrors' not in tail:
        positions = [pos for pos in (tail.find(tag) for tag in _TAGS_AFTER) if pos != -1]
        at = min(positions) if positions else tail.rfind(b'</worksheet>')
        if at != -1:
            tail = tail[:at] + node + tail[at:]
    writer.write(tail)


# ── листы ────────────────────────────────────────────────────────────────────

def _column_index(key):
    for index, (name, _title, _width) in enumerate(COLUMNS, start=1):
        if name == key:
            return index
    return 1


def _rows_for_sheet(rows, results, park_names, no_access_parks=()):
    return list(_iter_rows_for_sheet(rows, results, park_names, no_access_parks))


def _iter_rows_for_sheet(rows, results, park_names, no_access_parks=()):
    from .engine import (CARD_SOURCES, EMPLOYMENT_LABELS, PARK_EMPLOYEE, SOURCE_NO_ACCESS,
                         SOURCE_NO_PROVIDER, WORK_STATUS_LABELS)

    # Есть закрытые диспетчерские — «ни в одной» превращается в неправду: туда мы
    # не заглядывали. Говорим ровно то, что знаем.
    not_found_comment = ('Водитель не найден ни в одной доступной диспетчерской'
                         if no_access_parks else
                         'Водитель не найден ни в одной диспетчерской')
    for row in rows:
        contractor_id = row.get('contractor_id') or ''
        entry = results.get(contractor_id) or {}
        park_id = entry.get('park_id') or row.get('park_id') or ''
        no_access = entry.get('source') == SOURCE_NO_ACCESS
        comment = ''
        if row.get('error'):
            comment = row['error']
        elif entry.get('comment'):
            # Строку уже прокомментировал обход — например, подтверждение
            # карточкой поправило отставшее значение списка.
            comment = entry['comment']
        elif not entry:
            comment = not_found_comment
        elif (entry.get('source') == SOURCE_NO_PROVIDER
              or entry.get('employment_type') == PARK_EMPLOYEE):
            # Это ОТВЕТ, а не пропуск: поле ЭДО есть только у ИП и самозанятых, а
            # сотрудник парка работает по трудовому договору — провайдера у него
            # не бывает. Формулировка отдельная, чтобы «не применяется» не читали
            # как «мы не смогли узнать».
            comment = 'Сотрудник парка — ЭДО не применяется'
        elif not entry.get('provider_name'):
            # Пусто в карточке — это не «нет провайдера», а «поле не про него»:
            # у сотрудников парка провайдера ЭДО не бывает вовсе.
            comment = 'Провайдер не указан в кабинете'
        yield {
            'park_name': park_names.get(park_id) or row.get('source_park_name') or '',
            'park_id': park_id,
            'contractor_id': contractor_id,
            'full_name': entry.get('full_name') or row.get('source_full_name') or '',
            'phone': entry.get('phone') or row.get('source_phone') or '',
            'work_status': WORK_STATUS_LABELS.get(entry.get('work_status'),
                                                  entry.get('work_status') or ''),
            'employment_type': EMPLOYMENT_LABELS.get(entry.get('employment_type'),
                                                     entry.get('employment_type') or ''),
            'provider_name': entry.get('provider_name') or (
                NOT_FOUND if not entry else NO_ACCESS if no_access else ''),
            'provider_changed_at': _card_day(entry.get('provider_changed_at')),
            # Карточку спросили до IC-371 (выгрузка шла во время выкладки и продолжилась
            # уже с датой): поля в строке нет вовсе. Пустая ячейка тут не «в карточке даты
            # нет», а «не спрашивали» — «Контекст» говорит это числом.
            'date_unasked': bool(entry.get('provider_name')) and entry.get('source') in CARD_SOURCES
                            and 'provider_changed_at' not in entry,
            # Источника у такой строки нет — мы ничего не получили; ответ стоит в
            # колонке провайдера, как у «не найден».
            'source': '' if no_access else (entry.get('source') or ''),
            'comment': comment,
        }


def _card_day(value):
    """«ГГГГ-ММ-ДД» из строки обхода → date для ячейки; не дата → '' (пустая ячейка,
    а не текст, который Excel не отфильтрует как дату)."""
    try:
        return date.fromisoformat(str(value or '').strip()[:10])
    except ValueError:
        return ''


def _summarize(table):
    """Итоги листа за один проход: сколько строк, свод по провайдерам и по
    паркам, сколько определено / не найдено / без доступа и у скольких есть
    дата смены провайдера."""
    counts, parks = {}, {}
    total = resolved = not_found = no_access = dated = date_unasked = 0
    for row in table:
        total += 1
        if row.get('provider_changed_at'):
            dated += 1
        elif row.get('date_unasked'):
            date_unasked += 1
        provider = row['provider_name']
        name = provider or 'не указан'
        counts[name] = counts.get(name, 0) + 1
        bucket = parks.setdefault((row['park_name'] or '—', row['park_id']),
                                  {'total': 0, 'providers': {}})
        bucket['total'] += 1
        bucket['providers'][name] = bucket['providers'].get(name, 0) + 1
        if provider == NOT_FOUND:
            not_found += 1
        elif provider == NO_ACCESS:
            no_access += 1
        elif provider:
            resolved += 1
    return {
        'total': total, 'resolved': resolved, 'not_found': not_found, 'no_access': no_access,
        'dated': dated, 'date_unasked': date_unasked,
        'counts': dict(sorted(counts.items(), key=lambda item: -item[1])),
        'by_park': dict(sorted(parks.items(), key=lambda item: -item[1]['total'])),
    }


def _styled(sheet, value, font=None, fill=None, alignment=None, number_format=None):
    cell = WriteOnlyCell(sheet, value=value)
    if font is not None:
        cell.font = font
    if fill is not None:
        cell.fill = fill
    if alignment is not None:
        cell.alignment = alignment
    if number_format is not None:
        cell.number_format = number_format
    return cell


def _percent_text(part, whole):
    return '{:.1f} %'.format(part / whole * 100).replace('.', ',') if whole else '0 %'


def _verify_lines(verify):
    """Строки «Контекста» про проверку карточкой (engine._verify_by_card). С 30.11.2026
    по умолчанию — каждая строка (verify['every']); иначе — только «Бумажные»."""
    checked = int(verify.get('checked') or 0)          # подтверждено + исправлено
    blank = int(verify.get('blank') or 0)
    fixed = int(verify.get('fixed_total', len(verify.get('fixed') or [])) or 0)
    lines = []
    if verify.get('every'):
        lines.append(('Проверка', 'каждая строка — прямым запросом карточки водителя. Фильтр '
                                  'списка кабинета только находит, в какой диспетчерской '
                                  'человек, и даёт ФИО, телефон и статус'))
        if checked or blank:
            lines.append(('Проверено карточкой',
                          '{} строк: провайдер подтверждён у {}, исправлен у {}, в карточке '
                          'пусто у {}'.format(checked + blank, checked - fixed, fixed, blank)))
    elif checked:
        lines.append(('Подтверждено карточками',
                      '{} строк со значением «Бумажный документооборот». Фильтр списка '
                      'кабинета по такой строке иногда расходится с карточкой того же '
                      'кабинета, поэтому каждую спросили у первоисточника'.format(checked)))
    if verify.get('from_cache'):
        lines.append(('Из карточек за сутки',
                      '{} строк: карточку уже спрашивали за последние сутки, и она совпала с '
                      'сегодняшним списком'.format(verify['from_cache'])))
    if fixed:
        lines.append(('Исправлено по карточке',
                      '{} строк: фильтр списка показывал другое, в файле — значение карточки'
                      .format(fixed)))
        for pair in (verify.get('pairs') or [])[:7]:
            lines.append(('Чем фильтр ошибался', 'фильтр «{}», карточка «{}» — {} строк'.format(
                pair.get('list') or 'провайдера не бывает', pair.get('card') or '—',
                pair.get('count'))))
    if verify.get('silent'):
        lines.append(('НЕ ПРОВЕРЕНО КАРТОЧКОЙ',
                      '{} строк: карточка не ответила — у них ответ фильтра; повторите '
                      'выгрузку позже'.format(verify['silent'])))
    return lines


def _control_lines(check, every=False):
    """Строки «Контекста» про контрольную сверку (engine._control_check): сколько
    строк спросили прямым запросом карточки, что нашли и что из этого следует для
    всего файла — простыми словами, с долей «что ÷ что»."""
    checked = int(check.get('checked') or 0)
    mismatches = int(check.get('mismatches', len(check.get('mismatched') or [])) or 0)
    population = int(check.get('population') or 0)
    sample = int(check.get('sample') or 0)
    if every and not population and not checked:
        return [('Контрольная сверка', 'не понадобилась: ответа фильтра не осталось ни в одной '
                                       'строке — каждую проверили карточкой')]
    lines = [
        ('Контрольная сверка',
         'прямой запрос карточки водителя у {}случайных строк, ответ которых дал фильтр '
         'списка, — независимый путь, не тот, которым собирались данные'.format(
             '{} '.format(sample) if sample else '')),
        ('Сверено строк', checked),
        ('Совпало', int(check.get('matched') or 0)),
        ('Расхождений', '{} ({} от сверенных) — исправлены в файле по карточке'.format(
            mismatches, _percent_text(mismatches, checked)) if mismatches else 0),
    ]
    if checked >= 100 and not mismatches:
        lines.append(('Что это значит',
                      'Ошибок фильтра в выборке нет: доля неверных ответов фильтра во всём '
                      'файле, вероятнее всего (95 %), меньше {}'.format(
                          _percent_text(3, checked))))
    elif mismatches:
        estimate = round(mismatches / checked * population) if checked else 0
        lines.append(('ВНИМАНИЕ: ФИЛЬТР ОШИБАЕТСЯ',
                      'в {} строк из {} сверенных. Ответ фильтра стоит у {} строк файла — по этой '
                      'доле неверными среди них могут быть ~{}; исправлены только сверенные'.format(
                          mismatches, checked, population, estimate)))
        for pair in (check.get('pairs') or [])[:5]:
            lines.append(('Расхождение', 'фильтр «{}», карточка «{}» — {} строк'.format(
                pair.get('list') or 'провайдера не бывает', pair.get('card') or '—',
                pair.get('count'))))
    if check.get('not_found'):
        lines.append(('Без карточки в этом парке',
                      '{} строк выборки: водителя в диспетчерской уже нет, сравнивать не с чем'
                      .format(check['not_found'])))
    if check.get('silent'):
        lines.append(('Карточка не ответила',
                      '{} строк выборки — в сверку не вошли'.format(check['silent'])))
    return lines


def _fill_context(sheet, summary, resolution, source_name, generated_at):
    check = resolution.get('check') or {}
    stats = resolution.get('stats') or {}
    total = summary['total']
    resolved = summary['resolved']
    lines = [
        ('Выгрузка «Провайдер ЭДО»', None),
        ('', None),
        ('1. Главное', None),
        ('Данные собраны из диспетчерских Яндекс.Fleet', None),
        ('Дата и время сборки', generated_at.strftime('%d.%m.%Y %H:%M') + ' (Алматы)'),
        ('Исходный файл', source_name or '—'),
        ('Строк в файле', total),
        ('Провайдер определён', '{} ({:.3f}%)'.format(
            resolved, (resolved / total * 100) if total else 0)),
        ('Дата смены провайдера', 'есть у {} строк — из карточки водителя'.format(
            summary['dated'])),
        ('Не найдено в кабинете', summary['not_found']),
        ('Запросов в кабинет', resolution.get('requests') or 0),
        ('', None),
        ('2. Как это проверялось', None),
    ] + _verify_lines(resolution.get('verify') or {}) + _control_lines(
        check, every=bool((resolution.get('verify') or {}).get('every'))) + [
        ('', None),
        ('3. Что важно знать про эти данные', None),
        ('«Бумажный документооборот» — это выбранный провайдер, а не пропуск.',
         'Не путать с «не найден»: там водителя нет в кабинете.'),
        ('Провайдера можно сменить.', 'Значение верно на дату сборки, выше.'),
        ('Дата смены провайдера — из карточки водителя.',
         'Та же, что кабинет пишет под провайдером («Выбран …»). Пусто — в карточке '
         'даты нет или карточку спросить не удалось.'),
        ('Пустой провайдер у сотрудника парка — норма.',
         'Поле ЭДО есть только у ИП и самозанятых.'),
        ('Соединение по ID водителя, а не по ФИО.', 'Совпадение точное.'),
    ]
    verify = resolution.get('verify') or {}
    for fixed in (verify.get('fixed') or [])[:10]:
        lines.append(('Поправлено по карточке',
                      '{}: список «{}», карточка «{}»'.format(
                          fixed['contractor_id'], fixed['list'], fixed['card'])))
    if summary.get('date_unasked'):
        lines.append(('ДАТУ СМЕНЫ ПРОВАЙДЕРА НЕ СПРАШИВАЛИ',
                      '{} строк: их карточку проверили до того, как выгрузка стала брать '
                      'дату (выгрузка шла во время обновления раздела). «Собрать заново» в '
                      'истории выгрузок даст дату и им'.format(summary['date_unasked'])))
    if stats.get('unverified'):
        lines.append(('НЕ СМОГЛИ ПРОВЕРИТЬ',
                      '{} строк: диспетчерские не ответили на запрос карточки. Это '
                      'не «водителя нет» — это «мы не смогли спросить»; повторите '
                      'выгрузку позже'.format(stats['unverified'])))
    no_access_parks = resolution.get('no_access_parks') or []
    # По строкам файла, а не по уникальным ID обхода: число обязано сойтись со
    # сводом по провайдерам, где один ID дважды — это две строки.
    no_access_rows = summary['no_access']
    if no_access_rows:
        lines.append(('НЕТ ДОСТУПА К ДИСПЕТЧЕРСКИМ',
                      '{} строк: у учётки кабинета нет прав на их парки, провайдера '
                      'не узнать. Повтор не поможет — нужно выдать учётке доступ к '
                      'этим паркам или убрать строки из файла'.format(no_access_rows)))
    if no_access_parks:
        lines.append(('Диспетчерские без доступа',
                      '{} шт.: {}. «Не найден» в этом файле значит «не найден в '
                      'доступных диспетчерских»'.format(
                          len(no_access_parks), ', '.join(no_access_parks[:20]))))
    if stats.get('no_provider_by_kind'):
        lines.append(('Сотрудников парка', '{} строк — ЭДО к ним не применяется '
                                           '(работают по трудовому договору)'
                                           .format(stats['no_provider_by_kind'])))
    if stats.get('from_card'):
        lines.append(('Добрано из карточек', '{} строк — список кабинета их не отдал'
                                             .format(stats['from_card'])))
    if stats.get('from_prior'):
        from .engine import KNOWN_PROVIDER_DAYS
        lines.append(('Взято из прежних выгрузок',
                      '{} строк: настоящий провайдер по данным кабинета не старше {} '
                      'дней. С настоящего провайдера на «Бумажный» не переходят, '
                      'поэтому карточку заново не спрашивали; дата записи — в колонке '
                      '«Комментарий». ФИО, телефон и статус у этих строк — сегодняшние'
                      .format(stats['from_prior'], KNOWN_PROVIDER_DAYS)))
    if resolution.get('park_probe_requests'):
        lines.append(('В файле не было ID парка',
                      'Поиск по паркам стоил {} запросов из {}'.format(
                          resolution['park_probe_requests'], resolution.get('requests') or 0)))
    if resolution.get('skipped_orphans'):
        lines.append(('НЕ ИСКАЛИ по всем паркам',
                      '{} строк: без ID парка каждая такая строка стоит до 86 запросов'
                      .format(resolution['skipped_orphans'])))
    for mismatch in (check.get('mismatched') or [])[:10]:
        lines.append(('Расхождение при сверке',
                      '{}: список «{}», карточка «{}»'.format(
                          mismatch['contractor_id'], mismatch['list'], mismatch['card'])))

    # Книга пишется потоком: ширины, закрепление и высоты — до первой строки.
    sheet.column_dimensions['A'].width = 46
    sheet.column_dimensions['B'].width = 76
    wrap = Alignment(vertical='top', wrap_text=True)
    for left, right in lines:
        title = bool(left) and right is None and not left.startswith(' ')
        sheet.append([_styled(sheet, left, font=TITLE_FONT if title else None),
                      _styled(sheet, right, alignment=wrap)])


def _fill_drivers(sheet, table, total):
    for index, (_key, _title, width) in enumerate(COLUMNS, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = 'A1:{}{}'.format(get_column_letter(len(COLUMNS)), max(1, total + 1))
    sheet.row_dimensions[1].height = 24
    centered = Alignment(horizontal='center', vertical='center')
    sheet.append([_styled(sheet, title, font=HEADER_FONT, fill=HEADER_FILL, alignment=centered)
                  for _key, title, _width in COLUMNS])
    text_keys = frozenset(TEXT_COLUMNS)
    date_keys = frozenset(DATE_COLUMNS)
    for row in table:
        values = []
        for key, _title, _width in COLUMNS:
            value = row.get(key, '')
            if key in text_keys:
                # Текстом всегда, даже если значение пришло числом (см. шапку модуля).
                value = _styled(sheet, '' if value is None else str(value), number_format='@')
            elif key in date_keys and value:
                value = _styled(sheet, value, number_format=DATE_FORMAT)
            values.append(value)
        sheet.append(values)


def _fill_summary(sheet, counts, total):
    sheet.column_dimensions['A'].width = 30
    sheet.column_dimensions['B'].width = 12
    sheet.column_dimensions['C'].width = 10
    sheet.freeze_panes = 'A2'
    sheet.append([_styled(sheet, title, font=HEADER_FONT, fill=HEADER_FILL)
                  for title in ('Провайдер ЭДО', 'Водителей', 'Доля, %')])
    for name, count in counts.items():
        sheet.append([name, count, round(count / total * 100, 2) if total else 0])


def _fill_parks(sheet, by_park, providers):
    names = [provider['name'] for provider in providers]
    tail = ['не указан', NOT_FOUND]
    # Колонка «нет доступа» — только когда такие строки есть: в обычном файле она
    # была бы пустой колонкой на каждом парке.
    if any(bucket['providers'].get(NO_ACCESS) for bucket in by_park.values()):
        tail.append(NO_ACCESS)
    headers = ['Парк', 'ID парка', 'Водителей'] + names + tail
    sheet.column_dimensions['A'].width = 32
    sheet.column_dimensions['B'].width = 34
    sheet.column_dimensions['C'].width = 12
    for index in range(4, len(headers) + 1):
        sheet.column_dimensions[get_column_letter(index)].width = 15
    sheet.freeze_panes = 'C2'
    sheet.row_dimensions[1].height = 30
    header = Alignment(horizontal='center', vertical='center', wrap_text=True)
    sheet.append([_styled(sheet, title, font=HEADER_FONT, fill=HEADER_FILL, alignment=header)
                  for title in headers])
    for (park_name, park_id), bucket in by_park.items():
        sheet.append([park_name, _styled(sheet, str(park_id or ''), number_format='@'),
                      bucket['total']]
                     + [bucket['providers'].get(name, 0) or None for name in names + tail])
