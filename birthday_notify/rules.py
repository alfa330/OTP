# -*- coding: utf-8 -*-
"""Правила отбивки о днях рождения (IC-2) без базы и сети: какие даты сегодня — день рождения, кто из найденного
виден подписчику, письмо человеку и группе Telegram, что делать с ответом Telegram."""

import calendar
import html

SENT = 'sent'
DROPPED = 'dropped'
RETRY = 'retry'
MIGRATED = 'migrated'

# Кто из участников группы Telegram в ней состоит (getChatMember). restricted — состоит, если is_member.
MEMBER_STATUSES = ('creator', 'administrator', 'member')

# Сколько имён в одном письме. В компании в день 2–5 именинников, но человек с десятками групп не должен упереться
# в предел сообщения Telegram (4096 символов) и не получить ничего: сверх списка — «и ещё N».
MAX_PEOPLE_IN_LETTER = 40


def birthday_dates(today):
    """Дни рождения, которые отмечаются сегодня, строками 'ММ-ДД' — как их пишет to_char в queries.pending.

    29 февраля в невисокосный год отмечаем 28-го: иначе человек, родившийся 29 февраля, три года из четырёх
    остался бы без напоминания, а отбивка ровно для того, чтобы день рождения не пропустить."""
    dates = ['%02d-%02d' % (today.month, today.day)]
    if today.month == 2 and today.day == 28 and not calendar.isleap(today.year):
        dates.append('02-29')
    return dates


def visible(rows, scope_of):
    """Строки, которые подписчик вправе получить, — граница «Учета сотрудников»: кто видит всю компанию — любые
    группы, остальные — группы своего отдела. scope_of(user_id, role) -> (видит всех, id отдела); спрашиваем по
    одному разу на подписчика. Группа без отдела — только тому, кто видит всех."""
    scopes = {}
    result = []
    for row in rows:
        user_id = row['user_id']
        if user_id not in scopes:
            scopes[user_id] = scope_of(user_id, row.get('role'))
        sees_all, department_id = scopes[user_id]
        group_department = row.get('group_department_id')
        if sees_all or (department_id is not None and group_department is not None
                        and int(group_department) == int(department_id)):
            result.append(row)
    return result


def letters(rows):
    """Строки «подписчик × именинник × группа» → письма, одно на подписчика: {user_id, chat_id, employee_ids, text}.

    Именинник в письме один раз, даже если он в нескольких выбранных группах (СВ двух групп): берём группу, что
    первой по алфавиту. Группа в строке — только когда человек выбрал больше одной группы: при одной она одна и та же
    у всех и ничего не добавляет. Порядок писем — по id подписчика, имён — по алфавиту."""
    return _letters(rows, 'user_id', lambda row: {'user_id': row['user_id'], 'chat_id': row['chat_id']})


def chat_letters(rows):
    """Строки «группа Telegram × выбравший × именинник × группа портала» → письма, одно на группу Telegram:
    {chat_id, employee_ids, text}. Правила те же, что у личного письма; группа портала подписана, когда в эту группу
    Telegram их уходит больше одной (от всех выбравших вместе)."""
    return _letters(rows, 'chat_id', lambda row: {'chat_id': row['chat_id']})


def _letters(rows, key, head):
    by_key = {}
    for row in rows:
        letter = by_key.setdefault(row[key], {
            'head': head(row),
            'show_groups': int(row.get('groups_total') or 0) > 1,
            'people': {},
        })
        person = letter['people'].get(row['employee_id'])
        group_name = row.get('group_name') or ''
        if person is None or group_name.lower() < (person['group_name'] or '').lower():
            letter['people'][row['employee_id']] = {
                'employee_id': row['employee_id'],
                'name': row.get('employee_name') or '',
                'group_name': group_name,
                'city': row.get('city') or '',
            }
    result = []
    for value in sorted(by_key):
        letter = by_key[value]
        people = sorted(letter['people'].values(), key=lambda item: (item['name'].lower(), item['employee_id']))
        result.append(dict(letter['head'],
                           employee_ids=[item['employee_id'] for item in people],
                           text=letter_html(people, letter['show_groups'])))
    return result


def letter_html(people, show_groups):
    """Текст письма (parse_mode HTML): заголовок и по строке на именинника — «Имя — группа, город»."""
    lines = ['🎂 <b>Сегодня день рождения</b>']
    for person in people[:MAX_PEOPLE_IN_LETTER]:
        details = [value for value in ((person.get('group_name') if show_groups else ''), person.get('city')) if value]
        line = _esc(person.get('name'))
        if details:
            line += ' — ' + _esc(', '.join(details))
        lines.append(line)
    rest = len(people) - MAX_PEOPLE_IN_LETTER
    if rest > 0:
        lines.append('и ещё %d' % rest)
    return '\n'.join(lines)


def outcome(status_code):
    """Ответ Telegram → что записать. 200 — отправлено; 400/403 (чата нет, бот заблокирован) — отказ навсегда,
    повтор не поможет; сеть, 429 и сбои Telegram — повторит следующий заход (как у заявок в IT)."""
    if status_code == 200:
        return SENT
    if status_code in (400, 403):
        return DROPPED
    return RETRY


def telegram_error(response):
    """Описание отказа Telegram для журнала и экрана: description из ответа, иначе код."""
    try:
        description = (response.json() or {}).get('description')
    except Exception:  # noqa: BLE001 — тело не JSON: хватит кода
        description = None
    text = str(description or '').strip()
    return (text or 'HTTP %s' % getattr(response, 'status_code', '?'))[:300]


def migrated_chat_id(response):
    """Новый id группы, если Telegram ответил, что она стала супергруппой (400 с migrate_to_chat_id), иначе None."""
    if getattr(response, 'status_code', None) != 400:
        return None
    try:
        parameters = (response.json() or {}).get('parameters') or {}
        new_id = int(parameters.get('migrate_to_chat_id'))
    except Exception:  # noqa: BLE001 — нет нового id: обычный отказ
        return None
    return new_id or None


def member_state(response):
    """Ответ getChatMember → состоит ли человек в группе: True, False или None — не узнали (сеть, 429, сбой
    Telegram; спросим в следующий раз). 400/403 — чата или человека Telegram не знает, бота выгнали: не состоит."""
    code = getattr(response, 'status_code', None)
    if code in (400, 403):
        return False
    if code != 200:
        return None
    try:
        member = (response.json() or {}).get('result') or {}
    except Exception:  # noqa: BLE001 — 200 без JSON: не узнали
        return None
    status = str(member.get('status') or '')
    if status == 'restricted':
        return bool(member.get('is_member'))
    return status in MEMBER_STATUSES


def _esc(text):
    return html.escape(str(text or ''), quote=False)
