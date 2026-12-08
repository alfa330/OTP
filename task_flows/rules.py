# -*- coding: utf-8 -*-
"""Правила «Процессов» без базы и Flask: шаблон, поля, прогресс запуска.

ШАБЛОН (definition, JSONB). Конструктор присылает его целиком, сервер приводит к
одному виду (normalize_definition) и отказывает кодом ошибки, если что-то не так:

    {
      "title_label": "Кого оформляем",          # подпись поля «название запуска»
      "launch_fields": [                        # что спросить при запуске
        {"key": "a1", "label": "Дата выхода", "required": false}
      ],
      "stages": [                               # этапы — по порядку
        {"key": "s1", "title": "Учётные записи", "steps": [
          {"key": "t1", "title": "Учётки IT",
           "project_id": 4,                     # доска отдела, куда поступит задача
           "assignees": "all" | [517, 603],     # все исполнители доски или выбранные
           "description": "…", "priority": "normal",
           "delay_minutes": 0,                  # поступает через N минут после начала этапа
           "deadline_minutes": 1440,            # срок — N минут после поступления
           "items": [                           # пункты: галочка или поля
             {"key": "i1", "title": "Учётка корп. чата", "fields": [
               {"key": "f1", "label": "Логин", "type": "text", "required": true},
               {"key": "f2", "label": "Пароль", "type": "secret", "required": true}]},
             {"key": "i2", "title": "Face ID", "fields": []}]}]}]}

Ключи (key) ставит конструктор и они живут, пока живёт элемент: по ним запуск
находит значения полей и отметки. Ключа нет — сервер заводит новый.

ПУНКТ. Без полей — галочка: выполнен, когда отмечен. С полями — выполнен, когда
заполнены его обязательные поля (галочка была бы вторым «готово» к тем же
логину и паролю). Пока не выполнены обязательные пункты, задачу шага не сдать —
как обязательный пункт чек-листа (CHECKLIST_INCOMPLETE).

ЭТАП закрыт, когда каждая его задача сдана — «На проверке» или «Принята»
(владелец: «у отделов, которые выполнили свою часть, задача просто уходит на
проверку»): следующий этап не ждёт приёмки. Удалённая задача этап не держит.
"""

import re
import secrets as _secrets

# ── Пределы ──────────────────────────────────────────────────────────────────
NAME_MAX = 120
DESCRIPTION_MAX = 4000
TITLE_MAX = 120
RUN_TITLE_MAX = 200
LABEL_MAX = 60
VALUE_MAX = 500
MAX_STAGES = 12
MAX_STEPS_PER_STAGE = 10
MAX_STEPS = 40
MAX_ITEMS = 20
MAX_FIELDS = 6
MAX_LAUNCH_FIELDS = 10
MAX_ASSIGNEES = 30
# «Поступает через…» и «срок» — в минутах; потолки — месяц и два.
MAX_DELAY_MINUTES = 30 * 24 * 60
MAX_DEADLINE_MINUTES = 60 * 24 * 60
MAX_LAUNCHERS = 300

FIELD_TEXT = 'text'
FIELD_SECRET = 'secret'
FIELD_TYPES = (FIELD_TEXT, FIELD_SECRET)
PRIORITIES = ('normal', 'urgent', 'critical')
ASSIGN_ALL = 'all'
DEFAULT_TITLE_LABEL = 'Название'

# Статусы задачи раздела, при которых часть отдела выполнена.
DONE_TASK_STATUSES = ('completed', 'accepted')
# Пока задача в этих статусах, исполнитель правит пункты; сданную — нет: её смотрит
# постановщик, и подменять у него на глазах логин нельзя. Вернули — снова можно.
EDITABLE_TASK_STATUSES = ('assigned', 'in_progress', 'returned')

# Состояния шага запуска (task_flow_run_steps.state).
STEP_WAITING = 'waiting'      # этап ещё не начался
STEP_SCHEDULED = 'scheduled'  # этап идёт, задача поступит в open_at
STEP_OPEN = 'open'            # задача поставлена (task_id)
STEP_BLOCKED = 'blocked'      # поставить не вышло (доска в архиве, нет исполнителей)
STEP_CANCELLED = 'cancelled'  # запуск остановили до того, как задача поступила
STEP_STATES = (STEP_WAITING, STEP_SCHEDULED, STEP_OPEN, STEP_BLOCKED, STEP_CANCELLED)

RUN_ACTIVE = 'active'
RUN_DONE = 'done'
RUN_CANCELLED = 'cancelled'
RUN_STATUSES = (RUN_ACTIVE, RUN_DONE, RUN_CANCELLED)

BLOCK_REASONS = {
    'board_missing': 'Доски больше нет',
    'board_archived': 'Доска в архиве',
    'board_personal': 'Личная доска не принимает задачи процесса',
    'no_executors': 'У доски нет исполнителей',
}

ERROR_MESSAGES = {
    'FLOW_NAME_REQUIRED': 'Назовите процесс',
    'FLOW_NAME_TOO_LONG': 'Название процесса — не длиннее %d знаков' % NAME_MAX,
    'FLOW_INVALID': 'Не удалось прочитать процесс — обновите страницу',
    'FLOW_NO_STAGES': 'Добавьте хотя бы один этап',
    'FLOW_TOO_MANY_STAGES': 'Этапов — не больше %d' % MAX_STAGES,
    'FLOW_STAGE_EMPTY': 'В каждом этапе нужна хотя бы одна задача',
    'FLOW_TOO_MANY_STEPS': 'Задач в этапе — не больше %d, во всём процессе — не больше %d' % (
        MAX_STEPS_PER_STAGE, MAX_STEPS),
    'FLOW_STEP_TITLE_REQUIRED': 'У каждой задачи этапа нужно название',
    'FLOW_STEP_BOARD_REQUIRED': 'Выберите доску отдела для каждой задачи этапа',
    'FLOW_STEP_BOARD_INVALID': 'Доска задачи этапа не найдена, в архиве или личная',
    'FLOW_STEP_ASSIGNEES_INVALID': 'Исполнители задачи этапа — только исполнители её доски',
    'FLOW_TOO_MANY_ITEMS': 'Пунктов в задаче — не больше %d, полей в пункте — не больше %d' % (
        MAX_ITEMS, MAX_FIELDS),
    'FLOW_ITEM_TITLE_REQUIRED': 'У каждого пункта нужно название',
    'FLOW_FIELD_LABEL_REQUIRED': 'У каждого поля нужно название',
    'FLOW_FIELD_TYPE_INVALID': 'Поле бывает строкой или паролем',
    'FLOW_TIMING_INVALID': 'Срок и время поступления — от 0 до %d дней' % (MAX_DEADLINE_MINUTES // 1440),
    'FLOW_TOO_MANY_LAUNCH_FIELDS': 'Полей запуска — не больше %d' % MAX_LAUNCH_FIELDS,
    'FLOW_LAUNCHERS_REQUIRED': 'Укажите, кто запускает процесс: отдел или сотрудника',
    'FLOW_DUPLICATE_KEY': 'Не удалось прочитать процесс — обновите страницу',
    'FLOW_NOT_FOUND': 'Процесс не найден',
    'FLOW_ARCHIVED': 'Процесс в архиве — его не запускают',
    'FLOW_REVISION_CONFLICT': 'Процесс успели изменить — откройте его заново',
    'FLOW_MANAGE_FORBIDDEN': 'Процессы собирают админы раздела',
    'FLOW_LAUNCH_FORBIDDEN': 'Этот процесс запускает другой отдел',
    'FLOW_RUN_TITLE_REQUIRED': 'Заполните, кого или что оформляете',
    'FLOW_RUN_TITLE_TOO_LONG': 'Название запуска — не длиннее %d знаков' % RUN_TITLE_MAX,
    'FLOW_LAUNCH_FIELD_REQUIRED': 'Заполните обязательные поля запуска',
    'FLOW_VALUE_TOO_LONG': 'Значение поля — не длиннее %d знаков' % VALUE_MAX,
    'FLOW_RUN_NOT_FOUND': 'Запуск не найден',
    'FLOW_RUN_FORBIDDEN': 'Этот запуск ведёт другой отдел',
    'FLOW_RUN_CLOSED': 'Запуск уже завершён или остановлен',
    'FLOW_STEP_NOT_FOUND': 'Задача процесса не найдена',
    'FLOW_STEP_FORBIDDEN': 'Пункты задачи заполняют её исполнители',
    'FLOW_STEP_LOCKED': 'Задача сдана — пункты меняют после возврата на доработку',
    'FLOW_STEP_NOT_BLOCKED': 'Задача уже поставлена',
    'FLOW_UNKNOWN_ITEM': 'Пункты процесса изменились — обновите карточку',
    'FLOW_STEP_INCOMPLETE': 'Сначала заполните пункты процесса в карточке задачи',
    'FLOW_SECRET_KEY_MISSING': 'Пароли не сохранить: на сервере не настроен ключ шифрования',
}


def error_message(code):
    return ERROR_MESSAGES.get(str(code or ''))


_KEY_RE = re.compile(r'^[a-z0-9_-]{1,24}$')


def _new_key(prefix):
    return prefix + _secrets.token_hex(4)


def _text(value, limit):
    """Строка без пробелов по краям, внутренние переводы строк — пробелом."""
    text = re.sub(r'\s+', ' ', str(value if value is not None else '')).strip()
    return text[:limit]


def _multiline(value, limit):
    text = str(value if value is not None else '').replace('\r\n', '\n').replace('\r', '\n').strip()
    return text[:limit]


def _int_in(value, low, high, code):
    if value is None or value == '':
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(code)
    if number < low or number > high:
        raise ValueError(code)
    return number


class _Keys:
    """Ключи элементов внутри одного шаблона: свои — проверить, чужих повторов — нет."""

    def __init__(self):
        self.seen = set()

    def take(self, raw, prefix):
        key = str(raw or '').strip().lower()
        if key and not _KEY_RE.match(key):
            key = ''
        if not key:
            key = _new_key(prefix)
            while key in self.seen:
                key = _new_key(prefix)
        if key in self.seen:
            raise ValueError('FLOW_DUPLICATE_KEY')
        self.seen.add(key)
        return key


def normalize_name(value):
    name = _text(value, NAME_MAX + 1)
    if not name:
        raise ValueError('FLOW_NAME_REQUIRED')
    if len(name) > NAME_MAX:
        raise ValueError('FLOW_NAME_TOO_LONG')
    return name


def normalize_definition(raw):
    """Шаблон из конструктора → единый вид. Доски и исполнителей сверяет база (service)."""
    if not isinstance(raw, dict):
        raise ValueError('FLOW_INVALID')
    keys = _Keys()

    launch_raw = raw.get('launch_fields') or []
    if not isinstance(launch_raw, list):
        raise ValueError('FLOW_INVALID')
    launch_fields = []
    for item in launch_raw:
        if not isinstance(item, dict):
            raise ValueError('FLOW_INVALID')
        label = _text(item.get('label'), LABEL_MAX)
        if not label:
            continue  # пустая строка конструктора — не поле
        launch_fields.append({
            'key': keys.take(item.get('key'), 'a'),
            'label': label,
            'required': bool(item.get('required')),
        })
    if len(launch_fields) > MAX_LAUNCH_FIELDS:
        raise ValueError('FLOW_TOO_MANY_LAUNCH_FIELDS')

    stages_raw = raw.get('stages')
    if not isinstance(stages_raw, list) or not stages_raw:
        raise ValueError('FLOW_NO_STAGES')
    if len(stages_raw) > MAX_STAGES:
        raise ValueError('FLOW_TOO_MANY_STAGES')
    stages = []
    total_steps = 0
    for stage_index, stage_raw in enumerate(stages_raw):
        if not isinstance(stage_raw, dict):
            raise ValueError('FLOW_INVALID')
        steps_raw = stage_raw.get('steps')
        if not isinstance(steps_raw, list) or not steps_raw:
            raise ValueError('FLOW_STAGE_EMPTY')
        if len(steps_raw) > MAX_STEPS_PER_STAGE:
            raise ValueError('FLOW_TOO_MANY_STEPS')
        total_steps += len(steps_raw)
        if total_steps > MAX_STEPS:
            raise ValueError('FLOW_TOO_MANY_STEPS')
        stages.append({
            'key': keys.take(stage_raw.get('key'), 's'),
            # Без названия этап зовётся по номеру — «Этап 2»: подпись не обязательна.
            'title': _text(stage_raw.get('title'), TITLE_MAX),
            'steps': [_normalize_step(step_raw, keys) for step_raw in steps_raw],
        })

    return {
        'title_label': _text(raw.get('title_label'), LABEL_MAX) or DEFAULT_TITLE_LABEL,
        'launch_fields': launch_fields,
        'stages': stages,
    }


def _normalize_step(raw, keys):
    if not isinstance(raw, dict):
        raise ValueError('FLOW_INVALID')
    title = _text(raw.get('title'), TITLE_MAX)
    if not title:
        raise ValueError('FLOW_STEP_TITLE_REQUIRED')
    try:
        project_id = int(raw.get('project_id') or 0)
    except (TypeError, ValueError):
        raise ValueError('FLOW_STEP_BOARD_REQUIRED')
    if project_id <= 0:
        raise ValueError('FLOW_STEP_BOARD_REQUIRED')

    assignees_raw = raw.get('assignees', ASSIGN_ALL)
    if assignees_raw in (None, '', ASSIGN_ALL):
        assignees = ASSIGN_ALL
    elif isinstance(assignees_raw, list):
        assignees = []
        for value in assignees_raw:
            try:
                person_id = int(value)
            except (TypeError, ValueError):
                raise ValueError('FLOW_STEP_ASSIGNEES_INVALID')
            if person_id > 0 and person_id not in assignees:
                assignees.append(person_id)
        if not assignees:
            assignees = ASSIGN_ALL
        elif len(assignees) > MAX_ASSIGNEES:
            raise ValueError('FLOW_STEP_ASSIGNEES_INVALID')
    else:
        raise ValueError('FLOW_STEP_ASSIGNEES_INVALID')

    priority = str(raw.get('priority') or 'normal').strip().lower()
    if priority not in PRIORITIES:
        priority = 'normal'

    items_raw = raw.get('items') or []
    if not isinstance(items_raw, list):
        raise ValueError('FLOW_INVALID')
    items = []
    for item_raw in items_raw:
        if not isinstance(item_raw, dict):
            raise ValueError('FLOW_INVALID')
        item_title = _text(item_raw.get('title'), TITLE_MAX)
        fields_raw = item_raw.get('fields') or []
        if not isinstance(fields_raw, list):
            raise ValueError('FLOW_INVALID')
        if not item_title and not any(_text((f or {}).get('label'), LABEL_MAX) for f in fields_raw
                                      if isinstance(f, dict)):
            continue  # пустая строка конструктора
        if not item_title:
            raise ValueError('FLOW_ITEM_TITLE_REQUIRED')
        fields = []
        for field_raw in fields_raw:
            if not isinstance(field_raw, dict):
                raise ValueError('FLOW_INVALID')
            label = _text(field_raw.get('label'), LABEL_MAX)
            if not label:
                raise ValueError('FLOW_FIELD_LABEL_REQUIRED')
            field_type = str(field_raw.get('type') or FIELD_TEXT).strip().lower()
            if field_type not in FIELD_TYPES:
                raise ValueError('FLOW_FIELD_TYPE_INVALID')
            fields.append({
                'key': keys.take(field_raw.get('key'), 'f'),
                'label': label,
                'type': field_type,
                # Поле без отметки — обязательное: логин, который можно не вписать, —
                # редкость, а забытый — сорванный выход сотрудника.
                'required': bool(field_raw.get('required', True)),
            })
        if len(fields) > MAX_FIELDS:
            raise ValueError('FLOW_TOO_MANY_ITEMS')
        items.append({
            'key': keys.take(item_raw.get('key'), 'i'),
            'title': item_title,
            # У галочки своя обязательность; у пункта с полями её решают поля.
            'required': bool(item_raw.get('required', True)),
            'fields': fields,
        })
    if len(items) > MAX_ITEMS:
        raise ValueError('FLOW_TOO_MANY_ITEMS')

    return {
        'key': keys.take(raw.get('key'), 't'),
        'title': title,
        'project_id': project_id,
        'assignees': assignees,
        'description': _multiline(raw.get('description'), DESCRIPTION_MAX),
        'priority': priority,
        'delay_minutes': _int_in(raw.get('delay_minutes'), 0, MAX_DELAY_MINUTES, 'FLOW_TIMING_INVALID'),
        'deadline_minutes': _int_in(raw.get('deadline_minutes'), 0, MAX_DEADLINE_MINUTES, 'FLOW_TIMING_INVALID'),
        'items': items,
    }


def normalize_launchers(department_ids, user_ids):
    """Кто запускает: отделы и сотрудники — списки id без повторов."""
    def ids(values):
        result = []
        for value in values or []:
            try:
                number = int(value)
            except (TypeError, ValueError):
                continue
            if number > 0 and number not in result:
                result.append(number)
        return result[:MAX_LAUNCHERS]

    departments, people = ids(department_ids), ids(user_ids)
    if not departments and not people:
        raise ValueError('FLOW_LAUNCHERS_REQUIRED')
    return departments, people


# ── Обход шаблона ────────────────────────────────────────────────────────────

def stage_count(definition):
    return len((definition or {}).get('stages') or [])


def iter_steps(definition):
    """(номер этапа, место в этапе, шаг) — все шаги шаблона по порядку."""
    for stage_index, stage in enumerate((definition or {}).get('stages') or []):
        for position, step in enumerate(stage.get('steps') or []):
            yield stage_index, position, step


def find_step(definition, step_key):
    for _stage_index, _position, step in iter_steps(definition):
        if step.get('key') == step_key:
            return step
    return None


def stage_title(definition, stage_index):
    stages = (definition or {}).get('stages') or []
    if 0 <= stage_index < len(stages):
        return stages[stage_index].get('title') or 'Этап %d' % (stage_index + 1)
    return 'Этап %d' % (stage_index + 1)


def secret_field_keys(step):
    return {field['key'] for item in step.get('items') or [] for field in item.get('fields') or []
            if field.get('type') == FIELD_SECRET}


# ── Запуск ───────────────────────────────────────────────────────────────────

def normalize_launch(definition, title, values):
    """Название запуска и поля запуска → (название, {ключ: значение})."""
    title_norm = _text(title, RUN_TITLE_MAX + 1)
    if not title_norm:
        raise ValueError('FLOW_RUN_TITLE_REQUIRED')
    if len(title_norm) > RUN_TITLE_MAX:
        raise ValueError('FLOW_RUN_TITLE_TOO_LONG')
    values = values if isinstance(values, dict) else {}
    result = {}
    for field in (definition or {}).get('launch_fields') or []:
        raw = values.get(field['key'])
        value = _text(raw, VALUE_MAX + 1)
        if len(value) > VALUE_MAX:
            raise ValueError('FLOW_VALUE_TOO_LONG')
        if not value and field.get('required'):
            raise ValueError('FLOW_LAUNCH_FIELD_REQUIRED')
        if value:
            result[field['key']] = value
    return title_norm, result


def launch_value_rows(definition, values):
    """Поля запуска для показа: [{label, value}] в порядке шаблона, пустые — мимо."""
    values = values or {}
    rows = []
    for field in (definition or {}).get('launch_fields') or []:
        value = values.get(field['key'])
        if value:
            rows.append({'key': field['key'], 'label': field['label'], 'value': value})
    return rows


def task_subject(step_title, run_title):
    """Тема задачи на доске отдела: что сделать · для кого (на карточке видно оба)."""
    subject = '%s · %s' % (step_title, run_title)
    return subject[:255]


# ── Пункты шага ──────────────────────────────────────────────────────────────

def item_done(item, checks, plain_values, secret_keys_filled):
    """Выполнен ли пункт: галочка — отмечена; пункт с полями — заполнены обязательные."""
    fields = item.get('fields') or []
    if not fields:
        return bool((checks or {}).get(item['key']))
    for field in fields:
        if not field.get('required'):
            continue
        if field.get('type') == FIELD_SECRET:
            if field['key'] not in secret_keys_filled:
                return False
        elif not (plain_values or {}).get(field['key']):
            return False
    return True


def item_required(item):
    fields = item.get('fields') or []
    if fields:
        return any(field.get('required') for field in fields)
    return bool(item.get('required', True))


def step_progress(step, checks, plain_values, secret_keys_filled):
    """(выполнено, всего, [названия невыполненных обязательных пунктов])."""
    items = step.get('items') or []
    done = 0
    missing = []
    for item in items:
        if item_done(item, checks, plain_values, secret_keys_filled):
            done += 1
        elif item_required(item):
            missing.append(item['title'])
    return done, len(items), missing


def normalize_step_patch(step, checks, values):
    """Правка исполнителя → (галочки, строки, пароли); чужой ключ — отказ.

    Пустая строка стирает значение (None в словаре правки).
    """
    item_by_key = {item['key']: item for item in step.get('items') or []}
    field_by_key = {field['key']: field for item in step.get('items') or [] for field in item.get('fields') or []}
    checks_update = {}
    if checks is not None:
        if not isinstance(checks, dict):
            raise ValueError('FLOW_UNKNOWN_ITEM')
        for key, value in checks.items():
            item = item_by_key.get(str(key))
            if item is None or item.get('fields'):
                raise ValueError('FLOW_UNKNOWN_ITEM')
            checks_update[item['key']] = bool(value)
    plain_update, secret_update = {}, {}
    if values is not None:
        if not isinstance(values, dict):
            raise ValueError('FLOW_UNKNOWN_ITEM')
        for key, raw in values.items():
            field = field_by_key.get(str(key))
            if field is None:
                raise ValueError('FLOW_UNKNOWN_ITEM')
            if field['type'] == FIELD_SECRET:
                # Пароль не схлопываем: пробелы в нём — его часть. Только края строки.
                value = str(raw if raw is not None else '').strip('\r\n')
            else:
                value = _text(raw, VALUE_MAX + 1)
            if len(value) > VALUE_MAX:
                raise ValueError('FLOW_VALUE_TOO_LONG')
            target = secret_update if field['type'] == FIELD_SECRET else plain_update
            target[field['key']] = value or None
    return checks_update, plain_update, secret_update


# ── Прогресс запуска ─────────────────────────────────────────────────────────

def step_is_done(state, task_status, task_exists):
    """Часть отдела выполнена: задача сдана, принята — или её удалили (этап не держит)."""
    if state != STEP_OPEN:
        return False
    if not task_exists:
        return True
    return task_status in DONE_TASK_STATUSES


def step_status(state, task_status, task_exists):
    """Код состояния шага для экрана — один на все места показа."""
    if state == STEP_WAITING:
        return 'waiting'
    if state == STEP_SCHEDULED:
        return 'scheduled'
    if state == STEP_BLOCKED:
        return 'blocked'
    if state == STEP_CANCELLED:
        return 'cancelled'
    if not task_exists:
        return 'deleted'
    return {
        'assigned': 'new',
        'in_progress': 'in_progress',
        'returned': 'returned',
        'completed': 'review',
        'accepted': 'accepted',
    }.get(task_status, 'new')


def stage_is_done(steps):
    """steps — [(state, task_status, task_exists)] одного этапа."""
    steps = list(steps)
    return bool(steps) and all(step_is_done(*step) for step in steps)
