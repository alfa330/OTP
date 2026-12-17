# -*- coding: utf-8 -*-
"""Справочники и правила раздела «Дисциплина». Чистый модуль: ни базы, ни Flask.

Здесь живёт всё, что ТЗ #254 задаёт словами: стартовые типы нарушений (п. 5.1),
меры (п. 5.2), лестница эскалации (п. 7.3), окно подсчёта (п. 7.1), плашка у
поля «Оператор» (п. 6.2) и статусы записи (п. 5.3). Фронт держит зеркало этих
правил в src/components/discipline/disciplineRules.js; тест сверяет их.

Ключевые решения:

* **Лестница — данные, а не код.** ТЗ требует, чтобы лестницу менял
  руководитель без разработки, поэтому у отдела — свои лестницы с названиями,
  и действует одна из них. По умолчанию одна, «Основная»: объяснительная,
  объяснительная, объяснительная + акт (п. 7.3 ТЗ, по ней написаны критерии
  приёмки). Название и ступени глава отдела меняет сам и заводит свои
  лестницы (владелец, 21.10.2026).
* **Номер нарушения и шаг лестницы не хранятся, а считаются.** ТЗ п. 7.2:
  «при отмене записи счётчик пересчитывается автоматически, а порядковые номера
  последующих нарушений сдвигаются». Храни номер в строке — его пришлось бы
  переписывать у всех соседей при каждой отмене и каждой записи задним числом.
* **Два числа, а не одно.** Порядковый номер в периоде считается без веса
  (ТЗ п. 6.3), а шаг лестницы — по сумме весов («грубое считается за два»,
  п. 5.1). Пока веса равны 1, числа совпадают.
* **Статус записи выводится из фактов** (есть объяснительная, акт, мера,
  закрыта), а не хранится машиной из восьми состояний: так у записи не бывает
  статуса, противоречащего её же полям.

Дополнение к ТЗ IC-389 (СЗоВ, 15.12.2026):

* **Счёт — по оператору и типу нарушения** (п. 4): ступень записи считается по
  записям того же типа в окне, кто бы их ни завёл. Записи, сделанные до
  перехода, считаются как прежде — всеми видами вместе (count_scope, момент
  перехода хранит база: queries.switch_since).
* **Первая ступень — «Предупреждение»** (п. 8, бывший «Тренинг»): проводится
  сразу, устно или онлайн, и запись в системе сразу закрыта (п. 4).
* **Автоматическая фиксация** (п. 2) — в отделах AUTO_DEPARTMENT_CODES:
  опоздание из «Учета часов» и отсутствие на смене по статусам (discipline/auto.py).
"""

import os
import re
from datetime import datetime, timedelta

SECTION_DEPARTMENT_CODES = ('szov', 'op', 'tez')

# ── Типы нарушений (ТЗ п. 5.1) ───────────────────────────────────────────────

SEVERITIES = (
    ('light', 'Лёгкое'),
    ('medium', 'Среднее'),
    ('gross', 'Грубое'),
    ('manual', 'Задаётся вручную'),
)
SEVERITY_LABELS = dict(SEVERITIES)

# Стартовый набор — дословно таблица 5.1. Все веса 1, объяснительная
# обязательна у всех; руководитель правит набор в «Настройках».
DEFAULT_TYPES = (
    {'title': 'Сон на рабочем месте', 'severity': 'gross'},
    {'title': 'Посторонние сайты, игры, соцсети на рабочем ПК', 'severity': 'medium'},
    {'title': 'Отсутствие на рабочем месте сверх регламента перерывов', 'severity': 'medium'},
    {'title': 'Опоздание к началу смены', 'severity': 'light'},
    {'title': 'Уход со смены раньше времени без согласования', 'severity': 'medium'},
    {'title': 'Использование личного телефона на линии', 'severity': 'light'},
    {'title': 'Невыход на смену без предупреждения', 'severity': 'gross'},
    {'title': 'Нарушение этики в общении с коллегами', 'severity': 'medium'},
    # «Иное» — название нарушения вводит тот, кто фиксирует.
    {'title': 'Иное', 'severity': 'manual', 'is_other': True},
)

MAX_WEIGHT = 5

# ── Автоматическая фиксация (ТЗ IC-389, п. 2) ────────────────────────────────
# Опоздание — подтверждённое в «Учете часов» (там же штраф 50 ₸ за минуту);
# отсутствие на смене — перерывы по статусам сверх положенного, одна запись на
# смену. Только в отделе заказчика: ТЗ прислала СЗоВ, ОП и Тез — по слову их глав.
AUTO_LATE = 'late'
AUTO_ABSENCE = 'absence'
AUTO_SOURCES = (AUTO_LATE, AUTO_ABSENCE)
AUTO_DEPARTMENT_CODES = ('szov',)
LATE_TYPE_TITLE = 'Опоздание к началу смены'
ABSENCE_TYPE_TITLE = 'Отсутствие на смене'
# Виды из таблицы п. 2, которых нет в стартовом наборе, — отделу с автоматической
# фиксацией (стартовым набором при первом обращении или дополнением один раз).
# «Опоздание к началу смены» уже есть в стартовом наборе — оно становится
# автоматическим. Вид «Отсутствие на рабочем месте сверх регламента перерывов»
# остаётся ручным: СВ видит отсутствие глазами, а статус при этом «Готов».
AUTO_DEPARTMENT_TYPES = (
    {'title': ABSENCE_TYPE_TITLE, 'severity': 'medium', 'auto_source': AUTO_ABSENCE},
    {'title': 'Без телефона / на исходе / без входа', 'severity': 'light'},
)
AUTO_AUTHOR = 'Автоматически'
# Штраф за минуту опоздания — та же ставка, что у «Учета часов» (db/core.py):
# сумма берётся из штрафа дня, ставка — только если строки штрафа нет.
FINE_RATE_PER_MINUTE = float(os.getenv('SCHEDULE_AUTO_FINE_RATE_PER_MINUTE', '50'))

# Положенные перерывы (ТЗ IC-389, п. 3): 6 часов — 30 минут, 9–10 часов — 60.
# Для других длительностей ТЗ правила ещё уточняет — до тех пор положено столько,
# сколько плановых перерывов стоит в графике (их проставляет сам портал).
ALLOWED_BREAKS = (
    (360, 360, 30),
    (540, 600, 60),
)


def allowed_break_minutes(shift_minutes, planned_minutes=0):
    """Положенный перерыв смены, минут; None — правила для такой смены нет."""
    shift_minutes = int(shift_minutes or 0)
    for low, high, allowed in ALLOWED_BREAKS:
        if low <= shift_minutes <= high:
            return allowed
    planned = int(planned_minutes or 0)
    return planned if planned > 0 else None


def is_auto_department(code):
    return str(code or '').strip().lower() in AUTO_DEPARTMENT_CODES

# ── Меры воздействия (ТЗ п. 5.2) ─────────────────────────────────────────────

# Финансовый эффект — колонка таблицы 5.2. «Да» и «возможен» — два разных
# ответа, и в выгрузку на удержания попадают оба: «возможен» без суммы — это
# повод бухгалтерии спросить, а не промолчать.
FINANCE_KINDS = (
    ('none', 'Нет'),
    ('yes', 'Да'),
    ('possible', 'Возможен'),
)
FINANCE_LABELS = dict(FINANCE_KINDS)

# Чем выражена мера в деньгах: процент от переменной части или сумма.
VALUE_KINDS = (
    ('none', 'Без суммы'),
    ('percent', 'Процент'),
    ('amount', 'Сумма'),
)
VALUE_LABELS = dict(VALUE_KINDS)

DEFAULT_MEASURES = (
    {'title': 'Устное замечание', 'needs_approval': False, 'finance': 'none', 'value_kind': 'none'},
    {'title': 'Письменное замечание', 'needs_approval': True, 'finance': 'none', 'value_kind': 'none'},
    {'title': 'Выговор', 'needs_approval': True, 'finance': 'none', 'value_kind': 'none'},
    {'title': 'Лишение переменной части (процент)', 'needs_approval': True, 'finance': 'yes',
     'value_kind': 'percent'},
    {'title': 'Лишение переменной части (фиксированная сумма)', 'needs_approval': True, 'finance': 'yes',
     'value_kind': 'amount'},
    {'title': 'Снятие с проекта / перевод на другую линию', 'needs_approval': True, 'finance': 'possible',
     'value_kind': 'none'},
    {'title': 'Расторжение трудового договора', 'needs_approval': True, 'finance': 'yes',
     'value_kind': 'none'},
)

# ── Лестница эскалации (ТЗ п. 7.3) ───────────────────────────────────────────

# Ступень — одно мероприятие или их сочетание (владелец, 17.12.2026: «есть разные
# виды наказаний — предупреждение, тренинг, акт… возможность комбинаций:
# объяснительная + тренинг, тренинг + предупреждение»). Код ступени — мероприятия
# через «+» в порядке STEP_ORDER; акт всегда с объяснительной, и в коде её при акте
# не пишут: прежние коды остаются прежними — «act» это «объяснительная + акт»,
# «training» — тренинг (занятие отмечается в «Тренингах» и идёт в часы).
STEP_WARNING = 'warning'
STEP_TRAINING = 'training'
STEP_EXPLANATION = 'explanation'
STEP_ACT = 'act'
# Порядок и в коде, и в подписи: «Объясн. №1 + тренинг», «Тренинг + предупреждение».
STEP_ORDER = (STEP_EXPLANATION, STEP_TRAINING, STEP_WARNING, STEP_ACT)
STEP_ACTIONS = STEP_ORDER
STEP_PART_LABELS = {
    STEP_EXPLANATION: 'Объяснительная',
    STEP_TRAINING: 'Тренинг',
    STEP_WARNING: 'Предупреждение',
    STEP_ACT: 'Акт',
}
# Что мероприятие значит для записи — подсказка в настройках лестницы.
STEP_PART_HINTS = {
    STEP_EXPLANATION: 'Оператор сдаёт объяснительную в срок; без неё или акта об отказе запись не закрыть',
    STEP_TRAINING: 'СВ отмечает проведённый тренинг — он ложится в «Тренинги» и идёт в часы',
    STEP_WARNING: 'Проводится сразу, устно или онлайн; ступень из одного предупреждения закрывается сама',
    STEP_ACT: 'Черновик акта, испытательный срок и особый контроль; объяснительная обязательна',
}


def step_parts(action):
    """Мероприятия ступени: frozenset кодов. Акт всегда вместе с объяснительной."""
    parts = {part for part in str(action or '').strip().lower().split('+') if part}
    if STEP_ACT in parts:
        parts.add(STEP_EXPLANATION)
    return frozenset(parts)


def step_code(parts):
    """Код ступени из мероприятий: порядок STEP_ORDER, при акте объяснительную не пишем."""
    parts = set(parts or ())
    if STEP_ACT in parts:
        parts.discard(STEP_EXPLANATION)
    return '+'.join(part for part in STEP_ORDER if part in parts)


def has_act(action):
    return STEP_ACT in step_parts(action)


def has_explanation(action):
    return STEP_EXPLANATION in step_parts(action)


def has_training(action):
    return STEP_TRAINING in step_parts(action)


def is_warning_only(action):
    """Ступень из одного предупреждения: в системе запись сразу «Закрыто» (IC-389, п. 4)."""
    return step_parts(action) == {STEP_WARNING}


def without_act(action):
    """Та же ступень без акта: второй акт на тот же период не составляется."""
    parts = set(step_parts(action)) - {STEP_ACT}
    return step_code(parts or {STEP_EXPLANATION})


def step_label(action):
    """Полная подпись ступени: «Объяснительная + тренинг», «Тренинг + предупреждение»."""
    parts = step_parts(action)
    words = [STEP_PART_LABELS[part] for part in STEP_ORDER if part in parts]
    return ' + '.join([words[0]] + [word.lower() for word in words[1:]]) if words else ''


STEP_LABELS = {code: step_label(code) for code in (STEP_WARNING, STEP_TRAINING, STEP_EXPLANATION, STEP_ACT)}

# Порядок п. 7.3 ТЗ: объяснительная, объяснительная, объяснительная + акт. По
# нему написаны критерии приёмки 2–4 (красная плашка при двух нарушениях,
# третье не закрыть без акта), поэтому он — у лестницы по умолчанию.
LADDER_TZ = (STEP_EXPLANATION, STEP_EXPLANATION, STEP_ACT)
# Порядок со скриншота заказчика: 1-е — тренинг, 2–4-е — объяснительные, на 4-м
# акт. Готовым вариантом не предлагается (лестницу руководитель собирает сам);
# остаётся образцом другой лестницы для тестов.
LADDER_SAMPLE = (STEP_TRAINING, STEP_EXPLANATION, STEP_EXPLANATION, STEP_ACT)
# Лестница ТЗ IC-389 (п. 4): предупреждение → объясн. №1 → объясн. №2 → объясн. + акт.
LADDER_IC389 = (STEP_WARNING, STEP_EXPLANATION, STEP_EXPLANATION, STEP_ACT)
DEFAULT_LADDER = LADDER_TZ
MAX_LADDER = 10

# Лестницы отдела: у каждой название, действует одна. По умолчанию одна —
# «Основная» с порядком ТЗ. Подписи «как в ТЗ» в интерфейсе нет: название
# руководитель даёт сам и заводит свои лестницы (владелец, 21.10.2026: «не
# нужно её подписывать как в ТЗ, нужно, чтобы можно было подписывать, так же
# создавать свою лестницу»). Переименование счёт не трогает; ступени и выбор
# действующей — это правила счёта (COUNTING_KEYS ниже), они версионируются.
DEFAULT_LADDER_ID = 'main'
DEFAULT_LADDER_NAME = 'Основная'
MAX_LADDERS = 10
LADDER_NAME_MAX = 60
_LADDER_ID = re.compile(r'^[a-z0-9][a-z0-9_-]{0,31}$')

# Чем считается счётчик (ТЗ IC-389, п. 4): по оператору и типу нарушения. Записи,
# сделанные до перехода, считаются как раньше — всеми видами вместе.
COUNT_BY_TYPE = 'type'
COUNT_ALL = 'all'
COUNT_BY_TYPE_SWITCH = 'count_by_type'

PERIOD_ROLLING = 'rolling'
PERIOD_MONTH = 'month'
PERIOD_KINDS = (
    (PERIOD_ROLLING, 'Скользящее окно'),
    (PERIOD_MONTH, 'Календарный месяц'),
)

# ── Уведомления (ТЗ п. 12) ───────────────────────────────────────────────────
# Колокол iCore — всегда. Вместо почты — Telegram (отправки почты в портале нет;
# адреса есть, транспорта нет); его руководитель включает по событию.
# (код, событие, кому, Telegram по умолчанию)
NOTIFY_EVENTS = (
    ('recorded', 'Зафиксировано нарушение', 'Оператору', False),
    # ТЗ IC-389, п. 5: о каждой записи, и о предупреждении тоже, — СВ группы
    # оператора, кто бы её ни завёл (в том числе система).
    ('group_recorded', 'Нарушение в группе', 'Супервайзеру группы', True),
    ('explanation_required', 'Требуется объяснительная', 'Оператору', False),
    ('pre_act', 'Нарушение за шаг до акта', 'Супервайзеру группы', False),
    ('act', 'Нарушение на шаге акта', 'Руководителю', True),
    ('act_basis', 'Проверить основание акта', 'Руководителю', True),
    ('refusal', 'Отказ от дачи объяснения', 'Руководителю', True),
    ('under_control', 'Нарушение у оператора на особом контроле', 'Руководителю', True),
    ('explanation_overdue', 'Объяснительная не предоставлена в срок', 'Супервайзеру и руководителю', False),
    ('control_ending', '3 дня до окончания особого контроля', 'Руководителю', True),
    ('control_due', 'Особый контроль закончился — нужно решение', 'Руководителю', True),
    ('measure_finance', 'Утверждена мера с финансовым эффектом', 'Руководителю', False),
)
NOTIFY_EVENT_CODES = tuple(code for code, *_rest in NOTIFY_EVENTS)

DEFAULT_SETTINGS = {
    'period_kind': PERIOD_ROLLING,
    'period_days': 30,
    'ladder': list(DEFAULT_LADDER),
    'ladders': [{'id': DEFAULT_LADDER_ID, 'name': DEFAULT_LADDER_NAME, 'steps': list(DEFAULT_LADDER)}],
    'active_ladder': DEFAULT_LADDER_ID,
    'control_days': 30,
    'explanation_days': 2,
    'telegram': {code: default for code, _label, _who, default in NOTIFY_EVENTS},
    'explanation_addressee': '',
    'count_scope': COUNT_BY_TYPE,
}

# Кому адресована объяснительная — шапка бланка (шаблон организации:
# «Заказчику: Индивидуальному предпринимателю …»). Реквизиты заказчика —
# настройка отдела, а не код: репозиторий публичный. Пусто — в бланке линия.
ADDRESSEE_MAX_LINES = 4
ADDRESSEE_MAX_CHARS = 300

LIMITS = {
    'period_days': (1, 365),
    'control_days': (1, 365),
    'explanation_days': (1, 30),
}
LIMIT_LABELS = {
    'period_days': 'Длительность окна',
    'control_days': 'Срок особого контроля',
    'explanation_days': 'Срок объяснительной',
}

# Правила счёта — окно и лестница. Они действуют на записи, зафиксированные
# после сохранения: прежние записи считаются по правилам своего дня. Иначе
# смена лестницы задним числом требовала бы акт там, где его не составляли,
# и ставила бы «проверить основание» прошлым актам.
COUNTING_KEYS = ('period_kind', 'period_days', 'ladder')

# ── Особый контроль (ТЗ п. 10) ───────────────────────────────────────────────

CONTROL_SOURCES = (
    ('act', 'После акта'),
    ('manual', 'Решение руководителя'),
    ('probation', 'Испытательный срок'),
)
CONTROL_SOURCE_LABELS = dict(CONTROL_SOURCES)

# Решение по окончании (п. 10.5). «Продлить» не закрывает контроль, а двигает
# срок; остальные три его завершают.
CONTROL_DECISIONS = (
    ('removed', 'Снять контроль'),
    ('extended', 'Продлить'),
    ('measure', 'Применить меру'),
    ('termination', 'Инициировать расторжение'),
)
CONTROL_DECISION_LABELS = dict(CONTROL_DECISIONS)
CONTROL_FINAL_DECISIONS = ('removed', 'measure', 'termination')
CONTROL_WARN_DAYS = 3

# ── Файлы (ТЗ п. 8.1, 9, 13) ─────────────────────────────────────────────────

MB = 1024 * 1024
# DOC (Word 97–2003) не принимается: макросы внутри него без антивируса не
# проверить (владелец, 23.11.2026) — DOCX проверяется, его и просим.
_DOCS = ('pdf', 'jpg', 'jpeg', 'png', 'heic', 'docx')
FILE_KINDS = {
    'evidence': {'label': 'Доказательство', 'ext': _DOCS + ('mp4',), 'max_bytes': 10 * MB,
                 'video_max_bytes': 50 * MB, 'max_files': 5},
    'explanation': {'label': 'Объяснительная', 'ext': _DOCS, 'max_bytes': 10 * MB, 'max_files': 1},
    'act': {'label': 'Акт', 'ext': ('pdf', 'jpg', 'jpeg', 'png'), 'max_bytes': 20 * MB, 'max_files': 1},
    'refusal_act': {'label': 'Акт об отказе', 'ext': ('pdf', 'jpg', 'jpeg', 'png'), 'max_bytes': 20 * MB,
                    'max_files': 1},
    'act_template': {'label': 'Шаблон акта', 'ext': ('docx',), 'max_bytes': 5 * MB, 'max_files': 1},
}

# Потолок тела запроса: каркас роутов сверяет его с Content-Length до разбора
# формы. Глобального MAX_CONTENT_LENGTH в приложении нет, waitress пропускает до
# 1 ГБ — без потолка файл читался в память целиком, и «больше 10 МБ» звучало уже
# после. Честный запрос — все файлы вида по верхней границе и запас на поля
# формы и заголовки частей; без вложений тело раздела — JSON в несколько КБ.
REQUEST_RESERVE_BYTES = 1 * MB
JSON_MAX_BYTES = 1 * MB


def file_max_bytes(kind):
    """Верхняя граница одного файла вида: у доказательств это видео."""
    spec = FILE_KINDS[kind]
    return max(spec['max_bytes'], spec.get('video_max_bytes') or 0)


def request_max_bytes(kind=None):
    if kind not in FILE_KINDS:
        return JSON_MAX_BYTES
    return FILE_KINDS[kind]['max_files'] * file_max_bytes(kind) + REQUEST_RESERVE_BYTES


def request_too_large_text(kind=None):
    spec = FILE_KINDS.get(kind)
    if not spec:
        return 'Запрос слишком большой'
    if spec['max_files'] == 1:
        return 'Файл больше %d МБ' % (spec['max_bytes'] // MB)
    text = 'Не больше %d файлов за раз, файл — до %d МБ' % (spec['max_files'], spec['max_bytes'] // MB)
    if spec.get('video_max_bytes'):
        text += ', видео — до %d МБ' % (spec['video_max_bytes'] // MB)
    return text


REFUSAL_MIN_WITNESSES = 2
DESCRIPTION_MIN_CHARS = 30

# ── Статусы записи (ТЗ п. 5.3) ───────────────────────────────────────────────
# (код, подпись, тон). Тон — смысл, а не украшение: красный — нужен акт или
# мера, янтарный — ждём действия, зелёный — сделано, серый — нейтрально.
STATES = (
    ('explanation_requested', 'Объяснительная запрошена', 'amber'),
    ('explanation_received', 'Объяснительная получена', 'slate'),
    ('explanation_refused', 'Отказ от объяснения', 'amber'),
    ('training_required', 'Провести тренинг', 'rose'),
    ('training_done', 'Тренинг проведён', 'green'),
    ('act_required', 'Требуется акт', 'red'),
    ('act_done', 'Акт составлен', 'red'),
    ('measure_required', 'Нужна мера', 'red'),
    ('measure_pending', 'Мера на утверждении', 'amber'),
    ('measure_applied', 'Мера применена', 'blue'),
    ('recorded', 'Зафиксировано', 'slate'),
    ('closed', 'Закрыто', 'slate'),
    ('cancelled', 'Отменено', 'slate'),
)
STATE_LABELS = {code: label for code, label, _tone in STATES}
STATE_TONES = {code: tone for code, _label, tone in STATES}

CLOSE_BLOCKERS = {
    'explanation': 'Нет объяснительной или акта об отказе',
    'training': 'Тренинг не проведён',
    'act': 'Не приложен подписанный акт',
    'measure': 'Мера не утверждена руководителем',
}

_ORDINALS = ('первое', 'второе', 'третье', 'четвёртое', 'пятое', 'шестое', 'седьмое',
             'восьмое', 'девятое', 'десятое')


def ordinal_word(number):
    number = int(number or 0)
    if 1 <= number <= len(_ORDINALS):
        return _ORDINALS[number - 1]
    return '%d-е' % number


def plural_violations(count):
    count = abs(int(count or 0))
    if count % 10 == 1 and count % 100 != 11:
        return 'нарушение'
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return 'нарушения'
    return 'нарушений'


# ── Настройки ────────────────────────────────────────────────────────────────

class SettingsError(ValueError):
    pass


def normalize_step(raw):
    """Ступень из формы или из сохранённого: код («act», «explanation+training») или
    список мероприятий (['training', 'warning']) → канонический код."""
    if isinstance(raw, (list, tuple, set, frozenset)):
        parts = {str(part or '').strip().lower() for part in raw}
    else:
        parts = {part for part in str(raw or '').strip().lower().split('+')}
    parts.discard('')
    if not parts:
        raise SettingsError('Выберите, что входит в ступень')
    if parts - set(STEP_ORDER):
        raise SettingsError('Неизвестная ступень лестницы')
    return step_code(parts)


def normalize_ladder(raw):
    if not isinstance(raw, (list, tuple)) or not raw:
        raise SettingsError('В лестнице должна быть хотя бы одна ступень')
    if len(raw) > MAX_LADDER:
        raise SettingsError('В лестнице не больше %d ступеней' % MAX_LADDER)
    return [normalize_step(item) for item in raw]


def _ladder_name(raw):
    name = ' '.join(str(raw or '').split())
    if not name:
        raise SettingsError('Назовите лестницу')
    if len(name) > LADDER_NAME_MAX:
        raise SettingsError('Название лестницы — не длиннее %d символов' % LADDER_NAME_MAX)
    return name


def normalize_ladders(raw, active):
    """Лестницы отдела и действующая. Каждая — {id, name, steps}: id даёт тот,
    кто её завёл (форма), имя — непустое и не повторяется в отделе."""
    if not isinstance(raw, (list, tuple)) or not raw:
        raise SettingsError('У отдела должна быть хотя бы одна лестница')
    if len(raw) > MAX_LADDERS:
        raise SettingsError('Лестниц — не больше %d' % MAX_LADDERS)
    ladders, ids, names = [], set(), set()
    for item in raw:
        if not isinstance(item, dict):
            raise SettingsError('Лестница передана неверно')
        ladder_id = str(item.get('id') or '').strip().lower()
        if not _LADDER_ID.match(ladder_id) or ladder_id in ids:
            raise SettingsError('Лестница передана неверно')
        name = _ladder_name(item.get('name'))
        if name.casefold() in names:
            raise SettingsError('Лестница «%s» уже есть — назовите эту иначе' % name)
        ladders.append({'id': ladder_id, 'name': name, 'steps': normalize_ladder(item.get('steps'))})
        ids.add(ladder_id)
        names.add(name.casefold())
    active = str(active or '').strip().lower()
    if active not in ids:
        raise SettingsError('Выберите, какая лестница действует')
    return ladders, active


def _stored_ladders(source):
    """Лестницы из сохранённых настроек. Настройки до названных лестниц (одна
    «ladder») становятся одной «Основной» с теми же ступенями."""
    if source.get('ladders'):
        return normalize_ladders(source.get('ladders'), source.get('active_ladder'))
    steps = normalize_ladder(source.get('ladder') or list(DEFAULT_LADDER))
    return [{'id': DEFAULT_LADDER_ID, 'name': DEFAULT_LADDER_NAME, 'steps': steps}], DEFAULT_LADDER_ID


def active_ladder(settings):
    """Действующая лестница отдела: {id, name, steps}."""
    ladders = (settings or {}).get('ladders') or []
    active = (settings or {}).get('active_ladder')
    return next((ladder for ladder in ladders if ladder.get('id') == active), ladders[0] if ladders else None)


_ADDRESSEE_CONTROL = re.compile('[\x00-\x08\x0e-\x1b\ufffe\uffff]')
_ADDRESSEE_SPACE = re.compile('[\\s\x1c-\x1f\x85\ufeff]+')


def normalize_addressee(raw, strict=True):
    """Шапка бланка объяснительной. Строки — только по переводу строки (\\n, \\r\\n,
    \\r); внутри строки любые пробельные — один пробел; управляющие символы
    (вставка из 1С и Excel) убраны; пустые строки убраны. Клиент делит так же
    (disciplineRules.addresseeLines), длину оба считают в символах — тест сверяет.
    strict — присланное из формы (длинное — отказ); иначе сохранённое (обрезается)."""
    if raw is None:
        return ''
    if not isinstance(raw, str):
        if strict:
            raise SettingsError('Кому адресована объяснительная — укажите текстом')
        return ''
    text = _ADDRESSEE_CONTROL.sub('', raw.replace('\r\n', '\n').replace('\r', '\n'))
    lines = [line for line in (_ADDRESSEE_SPACE.sub(' ', part).strip() for part in text.split('\n')) if line]
    text = '\n'.join(lines)
    if len(lines) > ADDRESSEE_MAX_LINES or len(text) > ADDRESSEE_MAX_CHARS:
        if strict:
            raise SettingsError('Кому адресована объяснительная — не больше %d строк и %d символов'
                                % (ADDRESSEE_MAX_LINES, ADDRESSEE_MAX_CHARS))
        text = '\n'.join(lines[:ADDRESSEE_MAX_LINES])[:ADDRESSEE_MAX_CHARS]
    return text


def _int_in(raw, key):
    low, high = LIMITS[key]
    label = LIMIT_LABELS.get(key, 'Значение')
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise SettingsError('%s — укажите число дней' % label) from None
    if not low <= value <= high:
        raise SettingsError('%s — от %d до %d дней' % (label, low, high))
    return value


def normalize_settings(raw, base=None):
    """Настройки отдела: недостающее берётся из base (или из значений по умолчанию),
    присланное проверяется. Неизвестные ключи отбрасываются."""
    source = dict(base or DEFAULT_SETTINGS)
    raw = raw or {}
    ladders, active = _stored_ladders(source)
    result = {
        'period_kind': source.get('period_kind') or PERIOD_ROLLING,
        'period_days': int(source.get('period_days') or 30),
        'ladder': [],
        'ladders': ladders,
        'active_ladder': active,
        'control_days': int(source.get('control_days') or 30),
        'explanation_days': int(source.get('explanation_days') or 2),
        'telegram': dict(DEFAULT_SETTINGS['telegram']),
        'explanation_addressee': normalize_addressee(source.get('explanation_addressee'), strict=False),
        # Не настройка отдела: счёт по типу — правило раздела (IC-389). Записям до
        # перехода SettingsCache отдаёт COUNT_ALL.
        'count_scope': COUNT_BY_TYPE,
    }
    result['telegram'].update({k: bool(v) for k, v in (source.get('telegram') or {}).items()
                               if k in NOTIFY_EVENT_CODES})
    if 'period_kind' in raw:
        kind = str(raw.get('period_kind') or '').strip()
        if kind not in dict(PERIOD_KINDS):
            raise SettingsError('Неизвестный тип периода')
        result['period_kind'] = kind
    for key in ('period_days', 'control_days', 'explanation_days'):
        if key in raw:
            result[key] = _int_in(raw.get(key), key)
    if 'ladders' in raw:
        result['ladders'], result['active_ladder'] = normalize_ladders(
            raw.get('ladders'), raw.get('active_ladder', result['active_ladder']))
    elif 'active_ladder' in raw:
        result['ladders'], result['active_ladder'] = normalize_ladders(result['ladders'], raw.get('active_ladder'))
    if 'ladder' in raw and 'ladders' not in raw:
        # Прежняя форма — ступени действующей лестницы.
        steps = normalize_ladder(raw.get('ladder'))
        result['ladders'] = [dict(item, steps=steps) if item['id'] == result['active_ladder'] else item
                             for item in result['ladders']]
    # Счёт читает ступени из «ladder» — это всегда ступени действующей лестницы.
    result['ladder'] = list(active_ladder(result)['steps'])
    if 'telegram' in raw:
        telegram = raw.get('telegram') or {}
        if not isinstance(telegram, dict):
            raise SettingsError('Каналы уведомлений переданы неверно')
        for code, value in telegram.items():
            if code in NOTIFY_EVENT_CODES:
                result['telegram'][code] = bool(value)
    if 'explanation_addressee' in raw:
        result['explanation_addressee'] = normalize_addressee(raw.get('explanation_addressee'))
    return result


def counting_rules(settings):
    """Окно и лестница из настроек — то, по чему считаются номер и ступень."""
    settings = settings or {}
    return {
        'period_kind': settings.get('period_kind') or PERIOD_ROLLING,
        'period_days': int(settings.get('period_days') or 30),
        'ladder': list(settings.get('ladder') or DEFAULT_LADDER),
    }


def rules_at(versions, at):
    """Правила счёта, действовавшие в момент at. versions — [(с какого момента,
    правила)] по возрастанию; пусто — истории правок нет, действуют текущие."""
    chosen = None
    for valid_from, rules in versions or ():
        if valid_from <= at:
            chosen = rules
        else:
            break
    return chosen


def act_step(ladder):
    """Номер (с 1) первой ступени с актом или None, если акта в лестнице нет."""
    for index, step in enumerate(ladder or (), start=1):
        if has_act(step):
            return index
    return None


def step_action(weighted, ladder):
    """Ступень для суммы весов: за последней ступенью повторяется последняя."""
    ladder = list(ladder or ())
    if weighted <= 0 or not ladder:
        return None
    return ladder[min(int(weighted), len(ladder)) - 1]


def effective_action(action, control=None, record_id=None):
    """Ступень с поправкой на особый контроль после акта.

    ТЗ п. 7.3 и 18.2: нарушение в период особого контроля — это обязательная
    мера, а не новый акт («четвёртое подряд идёт уже как нарушение в период
    особого контроля»). Поэтому под контролем, начатым актом, ступень «акт»
    читается как объяснительная: второй акт на тот же период не составляется,
    а закрыть запись нельзя без утверждённой меры. Испытательный срок и
    контроль по решению руководителя акт не заменяют — там лестница как есть,
    пока по ней не составлен акт: контроль решением руководителя акт продолжает,
    а во время испытательного срока у акта свой контроль рядом (п. 19.5).
    Сама запись-основание акта остаётся актом."""
    if has_act(action) and control and control.get('act_id') and (
            record_id is None or control.get('act_record_id') != record_id):
        return without_act(action)
    return action


def covered_by_act(record_id, steps=None, act_triggers=(), act_members=()):
    """Период записи на ступени «акт» уже покрыт актом: запись входит в состав
    акта, в её окне есть основание другого акта или она сама — в окне более
    позднего акта (запись задним числом встала раньше уже составленного).
    Второй акт на тот же период не составляется (ТЗ п. 7.3, 18.2).

    steps — {запись: {'window_ids', …}} из compute_steps."""
    if record_id is None or record_id in act_triggers:
        return False
    if record_id in act_members:
        return True
    steps = steps or {}
    window = (steps.get(record_id) or {}).get('window_ids') or ()
    if any(other != record_id and other in act_triggers for other in window):
        return True
    return any(record_id in ((steps.get(trigger) or {}).get('window_ids') or ()) for trigger in act_triggers)


def effective_step(action, control=None, record_id=None, steps=None, act_triggers=(), act_members=()):
    """Ступень записи со всеми поправками: контроль после акта и период,
    уже покрытый актом, — объяснительная вместо второго акта."""
    action = effective_action(action, control, record_id)
    if has_act(action) and covered_by_act(record_id, steps, act_triggers, act_members):
        return without_act(action)
    return action


def step_title(action, explanation_no=None):
    """Подпись ступени в строке журнала — как на скриншоте заказчика: «Объясн. №2»,
    «Объясн. №3 + акт», сочетания — «Объясн. №1 + тренинг», «Тренинг + предупреждение»."""
    parts = step_parts(action)
    words = []
    for part in STEP_ORDER:
        if part not in parts:
            continue
        if part == STEP_EXPLANATION:
            words.append('Объясн. №%d' % explanation_no if explanation_no else STEP_PART_LABELS[part])
        else:
            words.append(STEP_PART_LABELS[part])
    return ' + '.join([words[0]] + [word.lower() for word in words[1:]]) if words else ''


# ── Окно подсчёта (ТЗ п. 7.1) ────────────────────────────────────────────────

def window_start(at, settings):
    """(граница, включительно ли). Скользящее окно — N суток до момента
    нарушения, не включая границу; месяц — с первого числа месяца нарушения."""
    if (settings or {}).get('period_kind') == PERIOD_MONTH:
        return at.replace(day=1, hour=0, minute=0, second=0, microsecond=0), True
    days = int((settings or {}).get('period_days') or 30)
    return at - timedelta(days=days), False


def in_window(moment, at, settings):
    start, inclusive = window_start(at, settings)
    if moment > at:
        return False
    return moment >= start if inclusive else moment > start


def _weight(record):
    try:
        return max(1, min(MAX_WEIGHT, int(record.get('weight') or 1)))
    except (TypeError, ValueError):
        return 1


def _order_key(record):
    return (record['occurred_at'], int(record['id']))


def type_key(record):
    """Чем записи «одного типа» для счётчика (ТЗ IC-389, п. 4): тип из
    справочника отдела — его переименование счёт не рвёт; без ссылки на
    справочник — название, как его записали."""
    type_id = (record or {}).get('type_id')
    if type_id is not None:
        try:
            return 'id:%d' % int(type_id)
        except (TypeError, ValueError):
            pass
    return 'title:' + ' '.join(str((record or {}).get('type_title') or '').split()).casefold()


def by_type(settings):
    return (settings or {}).get('count_scope') == COUNT_BY_TYPE


def compute_steps(records, settings_for):
    """Номер, сумма весов и ступень каждой НЕотменённой записи ОДНОГО оператора.

    records — [{'id', 'occurred_at', 'created_at', 'weight', 'department_id', 'cancelled',
    'type_id', 'type_title'}].
    settings_for(department_id, at) — настройки отдела записи: лестница и окно
    берутся по отделу, где нарушение зафиксировано, и по правилам, которые
    действовали в момент фиксации (at — created_at записи). История при этом
    общая — в счётчик идут все записи человека, в каком бы отделе их ни завели
    (при переводе история едет вместе с ним).

    Счёт по типу (count_scope = COUNT_BY_TYPE, ТЗ IC-389): в окно записи идут
    только записи того же типа; записи до перехода считаются всеми видами вместе.

    Возвращает {id: {'ordinal', 'weighted', 'action', 'explanation_no', 'window_ids', 'by_type'}}.
    """
    live = sorted((r for r in records or () if not r.get('cancelled')), key=_order_key)
    result = {}
    for index, record in enumerate(live):
        settings = settings_for(record.get('department_id'), record.get('created_at'))
        key = type_key(record) if by_type(settings) else None
        window = [item for item in live[:index + 1]
                  if in_window(item['occurred_at'], record['occurred_at'], settings)
                  and (key is None or type_key(item) == key)]
        weighted = sum(_weight(item) for item in window)
        result[record['id']] = {
            'ordinal': len(window),
            'weighted': weighted,
            'action': step_action(weighted, settings.get('ladder')),
            'window_ids': [item['id'] for item in window],
            'by_type': key is not None,
        }
    for record in live:
        info = result[record['id']]
        if has_explanation(info['action']):
            info['explanation_no'] = sum(
                1 for item_id in info['window_ids'] if has_explanation(result[item_id]['action']))
        else:
            info['explanation_no'] = None
    return result


def current_window(records, at, settings, key=None):
    """Неотменённые записи человека в окне, которое заканчивается моментом at;
    key — только записи этого типа (type_key)."""
    return sorted((r for r in records or () if not r.get('cancelled')
                   and in_window(r['occurred_at'], at, settings)
                   and (key is None or type_key(r) == key)), key=_order_key)


# Запись, которой ещё нет: для «что будет, если зафиксировать сейчас». Номер
# больше любого настоящего — при равном времени она встаёт последней, как и
# встанет после сохранения (новый id всегда больше прежних).
NEW_RECORD_ID = 2 ** 62
_NEW_RECORD_DEPARTMENT = '__new__'


def _new_record_covered(records, at, settings, new_weight, settings_for, act_triggers, act_members, new_type=None):
    """Будет ли новая запись на ступени «акт» покрыта уже составленным актом —
    тем же правилом, что сохранённая (covered_by_act): её окно и окна актов
    пересчитываются вместе с ней."""
    virtual = {'id': NEW_RECORD_ID, 'occurred_at': at, 'created_at': None, 'weight': new_weight,
               'department_id': _NEW_RECORD_DEPARTMENT, 'cancelled': False,
               'type_id': (new_type or {}).get('type_id'), 'type_title': (new_type or {}).get('type_title')}

    def rules(department_id, created_at):
        if department_id == _NEW_RECORD_DEPARTMENT:
            return settings
        return settings_for(department_id, created_at)

    steps = compute_steps(list(records or ()) + [virtual], rules)
    return covered_by_act(NEW_RECORD_ID, steps, act_triggers, act_members)


def next_step(records, at, settings, new_weight=1, settings_for=None, act_triggers=(), act_members=(),
              new_type=None):
    """Что будет, если зафиксировать нарушение сейчас: номер, ступень, № объяснительной.

    records — вся история человека: ступени записей окна считаются так же, как
    после сохранения (по всей истории и по правилам своего дня), иначе номер
    объяснительной на плашке расходился бы с номером в журнале.

    new_type — {'type_id', 'type_title'} новой записи. При счёте по типу (IC-389)
    без него ступень не определить: окно — все нарушения периода, action — None,
    кроме пустого окна (тогда любое нарушение — первое).

    act_triggers / act_members — записи-основания актов и записи из их состава
    (service._act_sets). Период, уже покрытый актом, второго акта не требует
    (covered_by_act): без них плашка обещала бы «потребуется акт», а сохранённая
    запись шла бы объяснительной — так и было после досрочного снятия контроля."""
    counted_by_type = by_type(settings)
    key = type_key(new_type) if counted_by_type and new_type else None
    type_known = not counted_by_type or new_type is not None
    window = current_window(records, at, settings, key)
    settings_for = settings_for or (lambda *_: settings)
    infos = compute_steps(records, settings_for)
    weight = max(1, int(new_weight or 1))
    weighted = sum(_weight(item) for item in window) + weight
    action = step_action(weighted, settings.get('ladder'))
    if not type_known and window:
        action = None
    if has_act(action) and act_triggers and _new_record_covered(
            records, at, settings, weight, settings_for, act_triggers, act_members, new_type):
        action = without_act(action)
    explanation_no = None
    if has_explanation(action):
        explanation_no = 1 + sum(1 for item in window
                                 if has_explanation((infos.get(item['id']) or {}).get('action')))
    return {
        'count': len(window),
        'weighted': weighted - weight,
        'ordinal': len(window) + 1,
        'action': action,
        'explanation_no': explanation_no,
        'window': window,
        'by_type': counted_by_type,
        'type_known': type_known,
    }


def next_steps_by_type(records, at, settings, settings_for=None, act_triggers=(), act_members=()):
    """При счёте по типу (IC-389) — «что будет дальше» по каждому типу, который
    есть в окне: [(тип, next_step)], ближний к акту первым. Для «Сводки» (кто за
    шаг до акта) и шапки карточки человека, где тип будущей записи не выбран."""
    latest = {}
    for record in current_window(records, at, settings):
        latest[type_key(record)] = {'type_id': record.get('type_id'), 'type_title': record.get('type_title')}
    result = [(new_type, next_step(records, at, settings, settings_for=settings_for, act_triggers=act_triggers,
                                   act_members=act_members, new_type=new_type))
              for new_type in latest.values()]
    result.sort(key=lambda pair: (not has_act(pair[1]['action']), -pair[1]['weighted'], -pair[1]['count'],
                                  str(pair[0].get('type_title') or '')))
    return result


def _step_suffix(action, explanation_no):
    """« — объяснительная №1 + тренинг» для текста плашки."""
    parts = step_parts(action)
    words = []
    for part in STEP_ORDER:
        if part not in parts or part == STEP_ACT:
            continue
        if part == STEP_EXPLANATION and explanation_no:
            words.append('объяснительная №%d' % explanation_no)
        else:
            words.append(STEP_PART_LABELS[part].lower())
    return ' — ' + ' + '.join(words) if words else ''


def _short_date(value):
    return value.strftime('%d.%m') if hasattr(value, 'strftime') else ''


def _day_text(value):
    return value.strftime('%d.%m.%Y') if hasattr(value, 'strftime') else str(value or '')


def plate(step, control=None, also=()):
    """Плашка под полем «Оператор» (ТЗ п. 6.2): тон, заголовок, текст.

    step — результат next_step; control — главный действующий особый контроль
    человека ({'end_date', 'reason', 'act_id'}) или None; also — второй
    действующий контроль (испытательный срок рядом с контролем после акта).

    Особый контроль кладётся «поверх остальных»: красная плашка контроля сверху,
    а обычная плашка счёта остаётся под ней (under) — число нарушений за период
    и «потребуется акт» под контролем не пропадают. Под контролем после акта
    второй акт не составляется (effective_action), и плашка счёта его не обещает.
    """
    if not control:
        return _count_plate(step)
    reason = str(control.get('reason') or '').strip()
    text = 'Причина: %s. ' % reason if reason else ''
    text += 'Обязательно назначение меры. Уведомление уйдёт руководителю.'
    for other in also or ():
        text += ' %s — до %s.' % (CONTROL_SOURCE_LABELS.get(other.get('source'), 'Особый контроль'),
                                  _day_text(other.get('end_date')))
    under = _count_plate(dict(step, action=effective_action(step['action'], control)))
    return {
        'tone': 'red',
        'title': 'Оператор на особом контроле до %s' % _day_text(control.get('end_date')),
        'text': text,
        'count': step['count'],
        'under': under,
    }


def _count_plate(step):
    """Плашка счёта за период: 0, 1, 2 и «потребуется акт» (ТЗ п. 6.2). При счёте
    по типу (IC-389) — нарушения этого типа; пока тип не выбран, ступень не
    обещается: только сколько нарушений за период всего."""
    count = step['count']
    action = step['action']
    ordinal = ordinal_word(step['ordinal'])
    window = step['window']
    of_type = ' этого типа' if step.get('by_type') and step.get('type_known', True) else ''
    if step.get('by_type') and not step.get('type_known', True) and count:
        return {
            'tone': 'yellow',
            'title': 'За период уже %d %s' % (count, plural_violations(count)),
            'text': 'Ступень считается по каждому типу отдельно — выберите тип нарушения.',
            'count': count,
        }
    if has_act(action):
        return {
            'tone': 'red',
            'title': 'За период уже %d %s%s' % (count, plural_violations(count), of_type),
            'text': 'Это %s — потребуется акт. Объяснительная обязательна, запись нельзя будет '
                    'закрыть без прикреплённого акта.' % ordinal,
            'count': count,
        }
    if count == 0:
        return {
            'tone': 'gray',
            'title': 'Нарушений%s за период нет' % of_type,
            'text': 'Это будет первое%s.' % _step_suffix(action, step['explanation_no']),
            'count': 0,
        }
    last = window[-1]
    detail = ''
    if count == 1:
        detail = (' (%s)' % _short_date(last['occurred_at']) if of_type
                  else ' (%s, %s)' % (_short_date(last['occurred_at']), last.get('type_title') or ''))
    return {
        'tone': 'yellow',
        'title': 'За период уже %d %s%s%s' % (count, plural_violations(count), of_type, detail),
        'text': 'Это будет %s%s.' % (ordinal, _step_suffix(action, step['explanation_no'])),
        'count': count,
    }


# ── Сроки ────────────────────────────────────────────────────────────────────

def _holidays():
    """Праздники и выходные дни по постановлениям РК — общий календарь портала
    (resource_fte.calendar_model, им же считают «Почта» и прогноз нагрузки).
    Модуль тянет numpy, поэтому берётся лениво; не нашёлся — без праздников,
    как было: срок от этого раньше, а не позже."""
    try:
        from resource_fte.calendar_model import KZ_HOLIDAYS
    except Exception:  # noqa: BLE001
        return frozenset()
    return KZ_HOLIDAYS


def is_working_day(day):
    """Рабочий день: пн–пт и не праздник РК."""
    return day.weekday() < 5 and day.isoformat()[:10] not in _holidays()


def add_working_days(moment, days):
    """Плюс N рабочих дней (пн–пт без праздников РК), время суток сохраняется.
    Срок объяснительной по умолчанию — 2 рабочих дня с фиксации (ТЗ п. 8.3):
    запись перед 16 декабря или мартовскими праздниками не становится
    просроченной в праздник."""
    result = moment
    left = int(days or 0)
    while left > 0:
        result = result + timedelta(days=1)
        if is_working_day(result.date() if isinstance(result, datetime) else result):
            left -= 1
    return result


# ── Статус записи (ТЗ п. 5.3) ────────────────────────────────────────────────

def needs_explanation(record, action):
    return has_explanation(action) and bool(record.get('needs_explanation', True))


def explanation_done(record):
    return bool(record.get('explanation_received_at') or record.get('refused_at'))


def record_state(record, action, *, act_has_file=False, under_control=False):
    """Код статуса записи по её фактам. Порядок — как в ТЗ: объяснительная →
    акт → тренинг → мера → закрыто. Ступень из одного предупреждения закрывается
    сразу (IC-389), у сочетаний — по каждому мероприятию."""
    if record.get('cancelled_at'):
        return 'cancelled'
    if record.get('closed_at'):
        return 'closed'
    expl_needed = needs_explanation(record, action)
    if expl_needed and not explanation_done(record):
        return 'explanation_requested'
    if has_act(action) and not act_has_file:
        return 'act_required'
    if has_training(action) and not record.get('training_id'):
        return 'training_required'
    measure_state = record.get('measure_state')
    if under_control or measure_state:
        if measure_state == 'approved':
            return 'measure_applied'
        if measure_state == 'proposed':
            return 'measure_pending'
        if under_control:
            return 'measure_required'
    if has_act(action):
        return 'act_done'
    if record.get('refused_at'):
        return 'explanation_refused'
    if expl_needed:
        return 'explanation_received'
    if has_training(action) and record.get('training_id'):
        return 'training_done'
    return 'recorded'


def close_blockers(record, action, *, act_has_file=False, under_control=False):
    """Чего не хватает, чтобы закрыть запись. Пусто — можно закрывать."""
    blockers = []
    if needs_explanation(record, action) and not explanation_done(record):
        blockers.append('explanation')
    if has_training(action) and not record.get('training_id'):
        blockers.append('training')
    if has_act(action) and not act_has_file:
        blockers.append('act')
    if under_control and record.get('measure_state') != 'approved':
        blockers.append('measure')
    return blockers


def explanation_due(record, settings):
    """Срок объяснительной — от момента, когда её запросили: при фиксации или
    позже (ступень сдвинулась, прежний файл признан недействительным). Иначе
    позднему запросу срок приходил бы уже прошедшим."""
    asked = record.get('explanation_requested_at') or record.get('created_at')
    if not isinstance(asked, datetime):
        return None
    return add_working_days(asked, int((settings or {}).get('explanation_days') or 2))


def explanation_overdue(record, action, settings, now):
    if not needs_explanation(record, action) or explanation_done(record):
        return False
    if record.get('cancelled_at') or record.get('closed_at'):
        return False
    due = explanation_due(record, settings)
    return bool(due and now > due)


def format_number(prefix, year, number):
    return '%s-%d-%04d' % (prefix, int(year), int(number))
