"""Правила раздела «Штат» (ТЗ «HR-процесс в iCore — от найма до увольнения», очередь 1).

Чистая логика — ни базы, ни Flask: модуль импортируется в тестах напрямую.

ЗАЯВКА НА НАЙМ (ТЗ 3.3, раздел 4):
    Черновик → На согласовании → Утверждена → В работе → Закрыта;  любой → Отменена.
    «На согласовании» проходит шаги (ФТ-3, ФТ-37, ФТ-41):
        monitoring   «Мониторинг ЗП» — только нелинейный персонал: HR прикладывает итоговый
                     файл и рекомендованный диапазон; без них заявка к согласующему не идёт
                     (предложение ТЗ ФТ-41, принято как правило очереди 1)
        department   согласующий роста по маршруту департамента заявителя
        individual   «Индивидуальные условия» — всегда Сауле (согласующий из настроек), после
                     департамента; если департамент согласовывал тот же человек, шаг не повторяется
    Возврат на доработку и отклонение — с комментарием. Утверждённая заявка получает плановую
    дату закрытия (дата создания + SLA по типу персонала, календарные дни — ФТ-5) и попадает в
    месячную задачу «должность + отдел + месяц» (ФТ-6); назначен рекрутер — «В работе».
    Заявку «Замещение» вручную не завести (ФТ-1): её создают увольнение и перевод (очередь 3).

МЕСЯЧНАЯ ЗАДАЧА НА НАЙМ (ТЗ 3.4): Открыта → Подбор → Оффер → Закрыта (остаток 0);
    Открыта/Подбор → Приостановлена / Отменена (HR, с причиной). «Возобновить» приостановленную —
    сверх буквы ТЗ (без него пауза была бы тупиком), названо в отчёте.

ШТАТНАЯ ЕДИНИЦА (ТЗ 3.2): Планируется / Открыта / Занята / Сокращается / Закрыта.
"""

import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation


class HrpError(Exception):
    """Ошибка, которую видит человек: текст по-русски, код для экрана, поля с ошибкой."""

    def __init__(self, message, code='HRP_INVALID', status=400, fields=None, extra=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.fields = fields or {}
        self.extra = extra or {}


# ─── Тип персонала и SLA ─────────────────────────────────────────────────────

STAFF_LINEAR = 'linear'
STAFF_NONLINEAR = 'nonlinear'
STAFF_TYPES = (STAFF_LINEAR, STAFF_NONLINEAR)
STAFF_TYPE_LABELS = {STAFF_LINEAR: 'Линейный', STAFF_NONLINEAR: 'Нелинейный'}
# ТЗ 3.1, 8.1: линейный — 2 недели (14 календарных дней), нелинейный — 1 месяц. Значения по
# умолчанию; правит HR в «Справочниках» (настройка sla_days), код при этом не меняется.
DEFAULT_SLA_DAYS = {STAFF_LINEAR: 14, STAFF_NONLINEAR: 30}
MAX_SLA_DAYS = 365
# Срок мониторинга ЗП (ТЗ: «из справочника сроков, значение утверждается»).
DEFAULT_MONITORING_DAYS = 3
# Срок решения согласующего (ТЗ 6: «В Telegram дублируются уведомления о нарушении сроков: … согласования»). В ТЗ
# числа нет — значение по умолчанию, правит HR в «Настройки → Согласование».
DEFAULT_APPROVAL_DAYS = 3
MAX_APPROVAL_DAYS = 60

# ─── Заявка на найм ──────────────────────────────────────────────────────────

REASON_GROWTH = 'growth'
REASON_REPLACEMENT = 'replacement'
REASONS = (REASON_GROWTH, REASON_REPLACEMENT)
REASON_LABELS = {REASON_GROWTH: 'Рост', REASON_REPLACEMENT: 'Замещение'}

R_DRAFT = 'draft'
R_APPROVAL = 'approval'
R_APPROVED = 'approved'
R_IN_WORK = 'in_work'
R_CLOSED = 'closed'
R_CANCELLED = 'cancelled'
REQUEST_STATUSES = (R_DRAFT, R_APPROVAL, R_APPROVED, R_IN_WORK, R_CLOSED, R_CANCELLED)
REQUEST_STATUS_LABELS = {
    R_DRAFT: 'Черновик',
    R_APPROVAL: 'На согласовании',
    R_APPROVED: 'Утверждена',
    R_IN_WORK: 'В работе',
    R_CLOSED: 'Закрыта',
    R_CANCELLED: 'Отменена',
}
FINAL_REQUEST_STATUSES = (R_CLOSED, R_CANCELLED)
# Утверждённые заявки — в плане найма (ФТ-4: до утверждения заявка в план не попадает).
PLANNED_REQUEST_STATUSES = (R_APPROVED, R_IN_WORK, R_CLOSED)

STEP_MONITORING = 'monitoring'
STEP_DEPARTMENT = 'department'
STEP_INDIVIDUAL = 'individual'
APPROVAL_STEPS = (STEP_MONITORING, STEP_DEPARTMENT, STEP_INDIVIDUAL)
STEP_LABELS = {
    STEP_MONITORING: 'Мониторинг ЗП',
    STEP_DEPARTMENT: 'Согласование роста',
    STEP_INDIVIDUAL: 'Индивидуальные условия',
}

DECISION_APPROVE = 'approve'
DECISION_RETURN = 'return'
DECISION_REJECT = 'reject'
DECISIONS = (DECISION_APPROVE, DECISION_RETURN, DECISION_REJECT)
DECISION_LABELS = {DECISION_APPROVE: 'Утвердить', DECISION_RETURN: 'Вернуть на доработку', DECISION_REJECT: 'Отклонить'}

FORMAT_OFFICE = 'office'
FORMAT_HYBRID = 'hybrid'
FORMAT_REMOTE = 'remote'
WORK_FORMATS = (FORMAT_OFFICE, FORMAT_HYBRID, FORMAT_REMOTE)
WORK_FORMAT_LABELS = {FORMAT_OFFICE: 'Офис', FORMAT_HYBRID: 'Гибрид', FORMAT_REMOTE: 'Удалённо'}
# «Город: допустимо значение «Удаленно»; на отчёты не влияет» (ТЗ 3.3).
REMOTE_CITY = 'Удаленно'

MAX_FTE_PER_REQUEST = 100
MAX_MONEY = Decimal('999999999.99')
MAX_OBSERVERS = 20

# Типы договоров (ТЗ 3.1). Код — тот же, что у карточки сотрудника (users.employment_type):
# принятый по заявке сотрудник получит его без перевода кодов. «Иные» HR заводит в справочнике.
DEFAULT_CONTRACT_TYPES = (
    ('of', 'ТД', 'Трудовой договор'),
    ('gph', 'ГПХ', 'Договор гражданско-правового характера'),
    ('smz', 'СМЗ', 'Самозанятый'),
)

# ─── Справочники ТЗ 3.1: чек-листы, сроки увольнения, причины увольнения ─────
# Ролевой чек-лист должности: по событию — подзадачи отделам с текстом и сроком относительно даты события
# (−N — за N дней до, 0 — в день, +N — после). Нужен очередям 2–3 (приём, увольнение, перевод); ведёт HR.
CHECKLIST_EVENTS = (('hire', 'Приём'), ('dismissal', 'Увольнение'), ('change', 'Изменение условий'))
CHECKLIST_EVENT_CODES = tuple(code for code, _label in CHECKLIST_EVENTS)
MAX_CHECKLIST_ITEMS = 30
MAX_OFFSET_DAYS = 90
# Исполнитель шага увольнения (ТЗ 5.6): отдел портала или роль по отношению к увольняемому.
EXECUTOR_KINDS = (('department', 'Отдел'), ('manager', 'Руководитель сотрудника'),
                  ('contract_owner', 'Ответственный за договор'), ('hr', 'HR'))
EXECUTOR_CODES = tuple(code for code, _label in EXECUTOR_KINDS)
INITIATORS = (('employee', 'Сотрудник'), ('company', 'Компания'))
INITIATOR_CODES = tuple(code for code, _label in INITIATORS)
# Засев сроков увольнения — таблица ТЗ 5.6 («сроки заменяются регламентными после передачи таблицы»).
SEED_OFFBOARDING = (
    # title, executor, executor_label, department_code, offset_days, contract_types
    ('Удаление доступов, приём оборудования', 'department', 'IT', 'it', 0, ('of', 'gph')),
    ('Приказ, табель', 'department', 'Отдел кадров', None, 0, ('of',)),
    ('Закрытие договора ГПХ', 'contract_owner', '', None, 0, ('gph',)),
    ('Расчёт отпуска и выплаты', 'department', 'Бухгалтерия', 'accounting', 0, ('of',)),
    ('Бонусная часть', 'department', 'Фин. отдел', 'finance', 0, ('of', 'gph')),
    ('Передача дел', 'manager', '', None, -1, ('of', 'gph')),
    ('Контроль закрытия offboarding', 'hr', '', None, 1, ('of', 'gph')),
)
# Причины увольнения из ТЗ: «Не прошёл ИС» названа в ФТ-26; остальные HR заводит сам.
SEED_DISMISSAL_REASONS = (
    ('own_wish', 'По собственному желанию', 'employee'),
    ('probation_failed', 'Не прошёл испытательный срок', 'company'),
)


def clean_offset(value, label='Срок, дней'):
    """Смещение срока относительно события: −90…+90 дней (0 — в день события)."""
    if value in (None, ''):
        return 0
    if isinstance(value, bool):
        raise HrpError('Поле «%s»: ожидается число' % label)
    try:
        number = int(str(value).strip().replace('−', '-'))
    except (TypeError, ValueError):
        raise HrpError('Поле «%s»: ожидается целое число' % label) from None
    if abs(number) > MAX_OFFSET_DAYS:
        raise HrpError('Поле «%s»: от −%d до +%d' % (label, MAX_OFFSET_DAYS, MAX_OFFSET_DAYS))
    return number


def offset_text(days):
    """«за 2 дн. до», «в день», «через 1 дн. после» — срок шага по-человечески."""
    days = int(days or 0)
    if days < 0:
        return 'за %d дн. до' % -days
    if days > 0:
        return 'через %d дн. после' % days
    return 'в день события'


def clean_checklists(data):
    """Ролевые чек-листы должности: {событие: [{department_id, text, offset_days, required}]}."""
    data = data if isinstance(data, dict) else {}
    result = {}
    for event in CHECKLIST_EVENT_CODES:
        rows = data.get(event) or []
        if not isinstance(rows, list):
            raise HrpError('Чек-лист: ожидается список')
        items = []
        for row in rows:
            row = row if isinstance(row, dict) else {}
            text = clean_text(row.get('text'), 300, label='Пункт чек-листа')
            if not text:
                continue
            items.append({'department_id': clean_int(row.get('department_id'), label='Отдел-исполнитель'), 'text': text,
                          'offset_days': clean_offset(row.get('offset_days')),
                          'required': True if row.get('required') is None else clean_bool(row.get('required'))})
        if len(items) > MAX_CHECKLIST_ITEMS:
            raise HrpError('Пунктов чек-листа — не больше %d' % MAX_CHECKLIST_ITEMS)
        result[event] = items
    return result


CONTRACT_CODE_RE = re.compile(r'^[a-z][a-z0-9_]{1,15}$')


def clean_contract_type(data, *, existing_code=None):
    data = data if isinstance(data, dict) else {}
    short = clean_text(data.get('short_name'), 16, label='Кратко', required=True)
    name = clean_text(data.get('name'), 120, label='Название', required=True)
    code = existing_code
    if not code:
        code = clean_text(data.get('code'), 16, label='Код')
        if code and not CONTRACT_CODE_RE.match(code):
            raise HrpError('Код — латиницей, от 2 до 16 знаков', code='HRP_BAD_CODE', fields={'code': 'Латиница и цифры'})
    return {'code': code, 'short_name': short, 'name': name,
            'is_active': True if data.get('is_active') is None else clean_bool(data.get('is_active'))}


def clean_offboarding_step(data):
    data = data if isinstance(data, dict) else {}
    executor = clean_choice(data.get('executor'), EXECUTOR_CODES, label='Исполнитель') or 'department'
    department_id = clean_int(data.get('department_id'), label='Отдел') if executor == 'department' else None
    contract_types = data.get('contract_types') or []
    if not isinstance(contract_types, list) or not contract_types:
        raise HrpError('Отметьте хотя бы один тип договора', code='HRP_FIELD_REQUIRED',
                       fields={'contract_types': 'Для какого договора шаг'})
    return {
        'title': clean_text(data.get('title'), 200, label='Шаг', required=True),
        'executor': executor, 'department_id': department_id,
        'executor_label': clean_text(data.get('executor_label'), 80, label='Исполнитель') if executor == 'department' else None,
        'offset_days': clean_offset(data.get('offset_days')),
        'contract_types': sorted({clean_text(code, 16, label='Тип договора') for code in contract_types if code}),
        'required': True if data.get('required') is None else clean_bool(data.get('required')),
        'is_active': True if data.get('is_active') is None else clean_bool(data.get('is_active')),
    }


def clean_dismissal_reason(data):
    data = data if isinstance(data, dict) else {}
    initiator = clean_choice(data.get('initiator'), INITIATOR_CODES, label='Инициатор')
    if not initiator:
        raise HrpError('Выберите инициатора', code='HRP_FIELD_REQUIRED', fields={'initiator': 'Сотрудник или компания'})
    return {'name': clean_text(data.get('name'), 200, label='Причина', required=True), 'initiator': initiator,
            'is_active': True if data.get('is_active') is None else clean_bool(data.get('is_active'))}


# ─── Портрет кандидата и процесс отбора (ТЗ 3.3) ────────────────────────────
# Поле: ключ, подпись, длина, для кого показывается, для кого обязательно при отправке.
# Линейному персоналу портрет приходит из шаблона должности (ФТ-2): «по шаблону».
L, N = STAFF_LINEAR, STAFF_NONLINEAR
PORTRAIT_FIELDS = (
    # key, label, limit, shown_for, required_for
    ('goal', 'Цель позиции, ключевые задачи', 2000, (N,), (N,)),
    ('results', 'Ожидаемый результат через 3 и 6 месяцев', 2000, (N,), ()),
    ('experience', 'Опыт: минимальный и обязательный', 1000, (L, N), (N,)),
    ('experience_extra', 'Желательный и отраслевой опыт, компании-источники', 1000, (N,), ()),
    ('skills_hard', 'Навыки: обязательные / hard skills', 1500, (L, N), (N,)),
    ('skills_soft', 'Soft skills', 1000, (L, N), (N,)),
    ('languages', 'Языки и уровень', 300, (L, N), ()),
    ('schedule_requirements', 'Требования к графику (сменность, ночные смены)', 500, (L,), ()),
    ('systems_education', 'Системы и технологии, образование', 1000, (N,), ()),
    ('management', 'Управленческий опыт, размер команды', 500, (N,), ()),
    ('special', 'Особые требования', 1000, (L,), ()),
    ('stop_factors', 'Стоп-факторы', 1000, (L, N), (N,)),
    ('compromises', 'Допустимые компромиссы', 1000, (N,), ()),
)
PORTRAIT_KEYS = tuple(field[0] for field in PORTRAIT_FIELDS)

# Процесс отбора: да/нет и что к ним уточнить. Обязательность — ТЗ «Условная обязательность».
SELECTION_FLAGS = (
    ('phone_screening', 'Телефонный скрининг'),
    ('manager_interview', 'Собеседование с руководителем'),
    ('tech_interview', 'Техническое собеседование'),
    ('test_task', 'Тестовое задание'),
    ('reference_check', 'Reference check'),
    ('training', 'Обучение'),
    ('attestation', 'Аттестация'),
)
SELECTION_FLAG_KEYS = tuple(flag[0] for flag in SELECTION_FLAGS)
SELECTION_TEXTS = (
    ('interview_stages', 'Этапы интервью, участники, финальный ЛПР', 1000),
    ('tech_interviewer', 'Кто проводит техническое собеседование', 300),
    ('test_task_details', 'Тестовое: ссылка или описание, срок, проверяющий', 1000),
    ('attestation_pass', 'Аттестация: формат и проходной результат', 500),
)
SELECTION_TEXT_KEYS = tuple(text[0] for text in SELECTION_TEXTS)
MAX_TRAINING_DAYS = 60
MAX_PROBATION_DAYS = 366

# ─── Месячная задача на найм (ТЗ 3.4) ────────────────────────────────────────

M_OPEN = 'open'
M_SELECTION = 'selection'
M_OFFER = 'offer'
M_CLOSED = 'closed'
M_PAUSED = 'paused'
M_CANCELLED = 'cancelled'
MONTHLY_STATUSES = (M_OPEN, M_SELECTION, M_OFFER, M_CLOSED, M_PAUSED, M_CANCELLED)
MONTHLY_STATUS_LABELS = {
    M_OPEN: 'Открыта',
    M_SELECTION: 'Подбор',
    M_OFFER: 'Оффер',
    M_CLOSED: 'Закрыта',
    M_PAUSED: 'Приостановлена',
    M_CANCELLED: 'Отменена',
}
ACTIVE_MONTHLY_STATUSES = (M_OPEN, M_SELECTION, M_OFFER)
# Переходы рекрутера по ходу подбора (ТЗ раздел 4: «Открыта → Подбор → Оффер → Закрыта»;
# «Закрыта» ставит система при остатке 0).
RECRUITER_MOVES = {M_OPEN: (M_SELECTION,), M_SELECTION: (M_OFFER,)}
# «Открыта/Подбор → Приостановлена / Отменена: HR, причина обязательна».
PAUSABLE = (M_OPEN, M_SELECTION)
CANCELLABLE = (M_OPEN, M_SELECTION)

# Подзадачи месячной задачи (ТЗ 3.4, ФТ-8: «рекрутер создаёт подзадачи — поиск, собеседования, оффер»). Вид задаёт
# название по умолчанию; «Другое» — своё название.
SUBTASK_KINDS = (('search', 'Поиск кандидатов'), ('interview', 'Собеседования'), ('offer', 'Оффер'), ('other', 'Другое'))
SUBTASK_KIND_CODES = tuple(code for code, _label in SUBTASK_KINDS)
SUBTASK_KIND_LABELS = dict(SUBTASK_KINDS)
SUB_OPEN = 'open'
SUB_DONE = 'done'
SUB_CANCELLED = 'cancelled'
SUBTASK_STATUSES = (SUB_OPEN, SUB_DONE, SUB_CANCELLED)
MAX_SUBTASKS = 30


def clean_subtask(data, *, today, default_due=None):
    """Подзадача из формы: вид, название (у «Другое» — обязательно), срок (по умолчанию — срок задачи), исполнитель."""
    data = data if isinstance(data, dict) else {}
    kind = clean_choice(data.get('kind'), SUBTASK_KIND_CODES, label='Вид подзадачи') or 'other'
    title = clean_text(data.get('title'), 200, label='Название')
    if not title:
        if kind == 'other':
            raise HrpError('Напишите, что сделать', code='HRP_FIELD_REQUIRED', fields={'title': 'Название обязательно'})
        title = SUBTASK_KIND_LABELS[kind]
    due = clean_date(data.get('due_date'), label='срок подзадачи') or default_due
    if due and due < today:
        raise HrpError('Срок подзадачи уже прошёл', code='HRP_BAD_DATE', fields={'due_date': 'Не раньше сегодня'})
    return {'kind': kind, 'title': title, 'due_date': due,
            'assignee_id': clean_int(data.get('assignee_id'), label='Исполнитель')}


# Структура плана: из чего сложен план FTE.
ITEM_GROWTH = 'growth'
ITEM_REPLACEMENT = 'replacement'
ITEM_CARRY = 'carry'
ITEM_KINDS = (ITEM_GROWTH, ITEM_REPLACEMENT, ITEM_CARRY)
ITEM_KIND_LABELS = {ITEM_GROWTH: 'Рост', ITEM_REPLACEMENT: 'Замещение', ITEM_CARRY: 'Перенос'}

# ─── Штатная единица (ТЗ 3.2) ────────────────────────────────────────────────

FTE_PLANNED = 'planned'
FTE_OPEN = 'open'
FTE_OCCUPIED = 'occupied'
FTE_REDUCING = 'reducing'
FTE_CLOSED = 'closed'
FTE_STATUSES = (FTE_PLANNED, FTE_OPEN, FTE_OCCUPIED, FTE_REDUCING, FTE_CLOSED)
FTE_STATUS_LABELS = {
    FTE_PLANNED: 'Планируется',
    FTE_OPEN: 'Открыта',
    FTE_OCCUPIED: 'Занята',
    FTE_REDUCING: 'Сокращается',
    FTE_CLOSED: 'Закрыта',
}

# ─── Закрытие без нового кандидата (ТЗ 3.3, ФТ-47) ───────────────────────────
# «Закрыта за счёт внутренних ресурсов или бывших сотрудников»: ставится вместо добавления нового кандидата, закрытая
# так FTE засчитывается в факт месячной задачи.
CLOSE_INTERNAL = 'internal'
CLOSE_FORMER = 'former'
CLOSURE_VARIANTS = (CLOSE_INTERNAL, CLOSE_FORMER)
CLOSURE_LABELS = {CLOSE_INTERNAL: 'Внутренний ресурс', CLOSE_FORMER: 'Бывший сотрудник'}
EMPLOYEE_SEARCH_MIN = 2
EMPLOYEE_SEARCH_LIMIT = 20

# ─── «Участники» раздела: поимённые роли поверх отделов ──────────────────────
# Роли ТЗ (раздел 2), которых нет в оргструктуре портала: «Права хранятся в настройках ролей
# iCore, а не в коде» — их выдаёт HR в «Справочниках».
MEMBER_HRD = 'hrd'
MEMBER_HR = 'hr'
MEMBER_VIEWER = 'viewer'
MEMBER_ROLES = (MEMBER_HRD, MEMBER_HR, MEMBER_VIEWER)
MEMBER_ROLE_LABELS = {MEMBER_HRD: 'HRD', MEMBER_HR: 'HR', MEMBER_VIEWER: 'Просмотр всего'}

# ─── Журнал (ТЗ 8.2: неизменяемый журнал ключевых действий) ──────────────────

EVENT_LABELS = {
    'request_created': 'Заявка создана',
    'request_saved': 'Заявка изменена',
    'request_submitted': 'Отправлена на согласование',
    'monitoring_attached': 'Приложен мониторинг ЗП',
    'step_approved': 'Согласовано',
    'request_returned': 'Возвращена на доработку',
    'request_rejected': 'Отклонена',
    'request_approved': 'Утверждена',
    'request_in_work': 'Взята в работу',
    'request_cancelled': 'Отменена',
    'request_closed': 'Закрыта',
    'fte_created': 'Созданы штатные единицы',
    'monthly_created': 'Создана месячная задача',
    'monthly_added': 'Добавлено в план',
    'recruiter_set': 'Назначен рекрутер',
    'monthly_status': 'Статус задачи',
    'monthly_carried': 'Перенос на следующий месяц',
    'sla_overdue': 'Просрочен SLA',
    'monitoring_overdue': 'Просрочен мониторинг ЗП',
    'monitoring_assigned': 'Назначен ответственный за мониторинг ЗП',
    'approval_overdue': 'Затянулось согласование',
    'internal_closed': 'FTE закрыта без нового кандидата',
    'internal_undone': 'Отменено закрытие без нового кандидата',
    'approver_changed': 'Сменился согласующий',
    'position_saved': 'Должность сохранена',
    'settings_saved': 'Справочник изменён',
}


def event_label(kind):
    return EVENT_LABELS.get(kind, kind)


# ─── Разбор значений ─────────────────────────────────────────────────────────

def clean_text(value, limit, *, label=None, required=False):
    """Строка без краевых пробелов; пустая — None."""
    text = '' if value is None else str(value).strip()
    if required and not text:
        raise HrpError('Заполните поле «%s»' % (label or 'текст'), code='HRP_FIELD_REQUIRED')
    if len(text) > limit:
        raise HrpError('Поле «%s» длиннее %d символов' % (label or 'текст', limit), code='HRP_FIELD_TOO_LONG')
    return text or None


def clean_int(value, *, label=None, required=False, minimum=1, maximum=2_000_000_000):
    if value in (None, '', 'null'):
        if required:
            raise HrpError('Заполните поле «%s»' % (label or 'значение'), code='HRP_FIELD_REQUIRED')
        return None
    if isinstance(value, bool):
        raise HrpError('Поле «%s»: ожидается число' % (label or 'значение'))
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise HrpError('Поле «%s»: ожидается целое число' % (label or 'значение')) from None
    if number < minimum or number > maximum:
        raise HrpError('Поле «%s»: от %d до %d' % (label or 'значение', minimum, maximum))
    return number


def clean_bool(value):
    if isinstance(value, bool):
        return value
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'да', 'on')


def clean_optional_bool(value):
    """Да / нет / не выбрано: «не выбрано» — не то же, что «нет» (ответ ещё не дан)."""
    if value is None or value == '':
        return None
    return clean_bool(value)


def clean_date(value, *, label=None, required=False):
    if value in (None, '', 'null'):
        if required:
            raise HrpError('Укажите дату: %s' % (label or 'дата'), code='HRP_FIELD_REQUIRED')
        return None
    if isinstance(value, datetime):
        day = value.date()
    elif isinstance(value, date):
        day = value
    else:
        text = str(value).strip()[:10]
        day = None
        for pattern in ('%Y-%m-%d', '%d.%m.%Y'):
            try:
                day = datetime.strptime(text, pattern).date()
                break
            except ValueError:
                continue
        if day is None:
            raise HrpError('Дата не разобрана: %s' % (label or 'дата'))
    if day.year < 2000 or day.year > 2100:
        raise HrpError('Неверная дата: %s' % (label or 'дата'))
    return day


def clean_money(value, *, label='Сумма'):
    if value in (None, '', 'null'):
        return None
    if isinstance(value, bool):
        raise HrpError('Поле «%s»: ожидается сумма' % label)
    text = re.sub(r'[\s  ]', '', str(value)).replace(',', '.')
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        raise HrpError('Поле «%s»: ожидается сумма' % label) from None
    if not number.is_finite() or number < 0:
        raise HrpError('Поле «%s»: сумма не может быть отрицательной' % label)
    if number > MAX_MONEY:
        raise HrpError('Поле «%s»: слишком большая сумма' % label)
    return number.quantize(Decimal('0.01'))


def clean_choice(value, allowed, *, label):
    if value in (None, ''):
        return None
    text = str(value).strip()
    if text not in allowed:
        raise HrpError('Поле «%s»: неизвестное значение' % label)
    return text


def clean_id_list(value, *, label, limit):
    """Список id без повторов, в порядке выбора."""
    if value in (None, ''):
        return []
    if not isinstance(value, (list, tuple)):
        raise HrpError('Поле «%s»: ожидается список' % label)
    result = []
    for item in value:
        number = clean_int(item, label=label, required=True)
        if number not in result:
            result.append(number)
    if len(result) > limit:
        raise HrpError('Поле «%s»: не больше %d' % (label, limit))
    return result


def month_start(day):
    return date(day.year, day.month, 1)


def next_month(day):
    start = month_start(day)
    return date(start.year + (start.month == 12), start.month % 12 + 1, 1)


def clean_month(value, *, label='месяц'):
    """«2026-12», «2026-12-01» или дата → первое число месяца."""
    if value in (None, ''):
        return None
    text = str(value).strip()
    if re.fullmatch(r'\d{4}-\d{2}', text):
        text += '-01'
    return month_start(clean_date(text, label=label))


# ─── SLA и план (ФТ-5) ───────────────────────────────────────────────────────

def clean_sla_days(data):
    """Настройка «SLA по типу персонала» из формы справочника."""
    data = data if isinstance(data, dict) else {}
    result = {}
    for staff_type in STAFF_TYPES:
        result[staff_type] = clean_int(data.get(staff_type), label='SLA: %s' % STAFF_TYPE_LABELS[staff_type],
                                       required=True, maximum=MAX_SLA_DAYS)
    return result


def sla_days_for(staff_type, settings_sla=None):
    """Срок закрытия по типу персонала: из справочника, иначе значение ТЗ."""
    source = settings_sla if isinstance(settings_sla, dict) else {}
    value = source.get(staff_type)
    try:
        days = int(value)
    except (TypeError, ValueError):
        days = 0
    if days <= 0:
        days = DEFAULT_SLA_DAYS.get(staff_type, DEFAULT_SLA_DAYS[STAFF_LINEAR])
    return days


def plan_close_date(created_day, sla_days):
    """ФТ-5: плановая дата закрытия = дата создания заявки + SLA (календарные дни)."""
    return created_day + timedelta(days=int(sla_days))


def plan_month(close_day):
    """ФТ-5: месяц плана — месяц плановой даты закрытия."""
    return month_start(close_day)


# ─── Маршрут согласования (ФТ-3, ФТ-37, ФТ-41) ──────────────────────────────

def approval_steps(request):
    """Шаги «На согласовании» по существу заявки.

    Рост: мониторинг ЗП (нелинейный), согласующий департамента, Сауле при индивидуальных
    условиях. Замещение (из увольнения и перевода): «на тех же условиях» — без согласования;
    иначе — только индивидуальные условия (ФТ-29)."""
    individual = bool(request.get('individual_conditions'))
    if request.get('reason') == REASON_REPLACEMENT:
        if request.get('same_conditions'):
            return ()
        return (STEP_INDIVIDUAL,) if individual else ()
    steps = []
    if request.get('staff_type') == STAFF_NONLINEAR:
        steps.append(STEP_MONITORING)
    steps.append(STEP_DEPARTMENT)
    if individual:
        steps.append(STEP_INDIVIDUAL)
    return tuple(steps)


def next_step(request, current, *, approvers=None):
    """Следующий шаг после `current` (None — первый). approvers — {шаг: id согласующего}:
    шаг «Индивидуальные условия» пропускается, если департамент согласовывал тот же человек
    (одно лицо не утверждает одну заявку дважды подряд). None — согласование пройдено."""
    steps = approval_steps(request)
    approvers = approvers or {}
    start = 0 if current is None else (steps.index(current) + 1 if current in steps else len(steps))
    for step in steps[start:]:
        if (step == STEP_INDIVIDUAL and STEP_DEPARTMENT in steps and approvers.get(STEP_INDIVIDUAL)
                and approvers.get(STEP_INDIVIDUAL) == approvers.get(STEP_DEPARTMENT)):
            continue
        return step
    return None


def track(request):
    """Путь заявки для полосы шагов в карточке: [{code, label, state}].
    state: done / current / todo / stopped (отменена или отклонена)."""
    status = request.get('status')
    step = request.get('approval_step')
    codes = [R_DRAFT] + list(approval_steps(request)) + [R_APPROVED, R_IN_WORK, R_CLOSED]
    labels = dict(REQUEST_STATUS_LABELS)
    labels.update(STEP_LABELS)
    labels[R_APPROVED] = 'Утверждена'
    if status == R_APPROVAL:
        current = step if step in codes else codes[1] if len(codes) > 1 else R_DRAFT
    elif status == R_CANCELLED:
        current = request.get('cancelled_from') or R_DRAFT
        if current not in codes:
            current = R_DRAFT
    else:
        current = status if status in codes else R_DRAFT
    result = []
    reached = False
    for code in codes:
        if code == current:
            if status == R_CANCELLED:
                state = 'stopped'
            elif status == R_CLOSED:
                state = 'done'
            else:
                state = 'current'
            reached = True
        else:
            state = 'todo' if reached else 'done'
        result.append({'code': code, 'label': labels.get(code, code), 'state': state})
    return result


# ─── Заявка: разбор формы и проверка перед отправкой (ФТ-38) ─────────────────

REQUEST_TEXT_LIMITS = {
    'city': 80,
    'subdivision': 200,
    'variable_part': 500,
    'motivation': 1000,
    'schedule': 200,
    'work_address': 300,
    'probation_terms': 1000,
    'benefits': 1000,
}


def clean_portrait(data, staff_type=None):
    data = data if isinstance(data, dict) else {}
    result = {}
    for key, label, limit, _shown, _required in PORTRAIT_FIELDS:
        value = clean_text(data.get(key), limit, label=label)
        if value:
            result[key] = value
    return result


def clean_selection(data):
    data = data if isinstance(data, dict) else {}
    result = {}
    for key, _label in SELECTION_FLAGS:
        value = clean_optional_bool(data.get(key))
        if value is not None:
            result[key] = value
    for key, label, limit in SELECTION_TEXTS:
        value = clean_text(data.get(key), limit, label=label)
        if value:
            result[key] = value
    days = clean_int(data.get('training_days'), label='Дней обучения', maximum=MAX_TRAINING_DAYS)
    if days:
        result['training_days'] = days
    return result


def clean_request_form(data):
    """Поля заявки из формы. Черновик сохраняется и неполным: здесь только типы и пределы,
    полноту проверяет submit_problems() при отправке."""
    data = data if isinstance(data, dict) else {}
    result = {
        'staff_type': clean_choice(data.get('staff_type'), STAFF_TYPES, label='Тип персонала'),
        'company_id': clean_int(data.get('company_id'), label='Компания'),
        'department_id': clean_int(data.get('department_id'), label='Отдел'),
        'vacancy_id': clean_int(data.get('vacancy_id'), label='Должность'),
        'manager_id': clean_int(data.get('manager_id'), label='Руководитель'),
        'fte_count': clean_int(data.get('fte_count'), label='Количество FTE', maximum=MAX_FTE_PER_REQUEST),
        'desired_start': clean_date(data.get('desired_start'), label='желаемая дата выхода'),
        'contract_type': clean_text(data.get('contract_type'), 16, label='Тип договора'),
        'salary': clean_money(data.get('salary'), label='Оклад / ставка'),
        'salary_min': clean_money(data.get('salary_min'), label='Диапазон ЗП: от'),
        'salary_max': clean_money(data.get('salary_max'), label='Диапазон ЗП: до'),
        'work_format': clean_choice(data.get('work_format'), WORK_FORMATS, label='Формат работы'),
        'probation': clean_optional_bool(data.get('probation')),
        'probation_days': clean_int(data.get('probation_days'), label='Срок ИС, дней', maximum=MAX_PROBATION_DAYS),
        'individual_conditions': clean_bool(data.get('individual_conditions')),
        'observer_ids': clean_id_list(data.get('observer_ids'), label='Наблюдатели', limit=MAX_OBSERVERS),
        'portrait': clean_portrait(data.get('portrait')),
        'selection': clean_selection(data.get('selection')),
    }
    for key, limit in REQUEST_TEXT_LIMITS.items():
        result[key] = clean_text(data.get(key), limit, label=key)
    if result['salary_min'] is not None and result['salary_max'] is not None \
            and result['salary_min'] > result['salary_max']:
        raise HrpError('Диапазон ЗП: «от» больше «до»', code='HRP_RANGE_INVERTED',
                       fields={'salary_max': 'Меньше нижней границы'})
    return result


def shown_portrait_fields(staff_type):
    return [field for field in PORTRAIT_FIELDS if staff_type in field[3]]


def submit_problems(request):
    """Чего не хватает для отправки: {поле: подпись}. Пустой словарь — можно отправлять.

    Условная обязательность — по таблице ТЗ 3.3; ключи полей те же, что в форме
    (портрет и отбор — «portrait.<ключ>», «selection.<ключ>»): экран подсвечивает их сам."""
    problems = {}

    def need(key, label):
        problems[key] = label

    staff_type = request.get('staff_type')
    if staff_type not in STAFF_TYPES:
        need('staff_type', 'Выберите тип персонала')
    for key, label in (('company_id', 'Выберите компанию'), ('department_id', 'Выберите отдел'),
                       ('vacancy_id', 'Выберите должность'), ('manager_id', 'Укажите руководителя')):
        if not request.get(key):
            need(key, label)
    if not (request.get('city') or '').strip():
        need('city', 'Укажите город или «Удаленно»')
    if not request.get('fte_count') or int(request.get('fte_count') or 0) < 1:
        need('fte_count', 'Не меньше 1')
    if not request.get('desired_start'):
        need('desired_start', 'Укажите желаемую дату выхода')

    # Условия работы
    if not request.get('contract_type'):
        need('contract_type', 'Выберите тип договора')
    if not request.get('individual_conditions') and not request.get('salary'):
        need('salary', 'Укажите оклад или отметьте «Индивидуальные условия»')
    if not (request.get('schedule') or '').strip():
        need('schedule', 'Укажите график')
    if request.get('work_format') not in WORK_FORMATS:
        need('work_format', 'Выберите формат работы')
    elif request.get('work_format') == FORMAT_OFFICE and not (request.get('work_address') or '').strip():
        need('work_address', 'Для офиса нужен адрес')
    if request.get('probation') is None:
        need('probation', 'Ответьте: ИС да или нет')
    elif request.get('probation') and not request.get('probation_days'):
        need('probation_days', 'Укажите срок ИС')

    # Портрет: нелинейный — ключевые задачи, опыт, hard и soft skills, стоп-факторы; линейный —
    # шаблон должности («обязательно»): хотя бы одно поле портрета.
    portrait = request.get('portrait') or {}
    if staff_type == STAFF_NONLINEAR:
        for key, label, _limit, _shown, required in PORTRAIT_FIELDS:
            if STAFF_NONLINEAR in required and not (portrait.get(key) or '').strip():
                need('portrait.%s' % key, 'Заполните: %s' % label)
    elif staff_type == STAFF_LINEAR:
        shown = {field[0] for field in shown_portrait_fields(STAFF_LINEAR)}
        if not any((portrait.get(key) or '').strip() for key in shown):
            need('portrait', 'Нужен портрет: выберите должность с шаблоном или заполните его')

    # Отбор
    selection = request.get('selection') or {}
    if staff_type == STAFF_NONLINEAR and not (selection.get('interview_stages') or '').strip():
        need('selection.interview_stages', 'Опишите этапы интервью и финального ЛПР')
    if selection.get('test_task') and not (selection.get('test_task_details') or '').strip():
        need('selection.test_task_details', 'Ссылка или описание и проверяющий')
    if selection.get('training') and not selection.get('training_days'):
        need('selection.training_days', 'Сколько дней обучения')
    if selection.get('attestation') and not (selection.get('attestation_pass') or '').strip():
        need('selection.attestation_pass', 'Формат и проходной результат')
    return problems


# ─── Мониторинг ЗП (ФТ-41) ───────────────────────────────────────────────────

def clean_monitoring(data):
    data = data if isinstance(data, dict) else {}
    low = clean_money(data.get('monitoring_min'), label='Рекомендованный диапазон: от')
    high = clean_money(data.get('monitoring_max'), label='Рекомендованный диапазон: до')
    fields = {}
    if low is None:
        fields['monitoring_min'] = 'Укажите нижнюю границу'
    if high is None:
        fields['monitoring_max'] = 'Укажите верхнюю границу'
    if fields:
        raise HrpError('Укажите рекомендованный диапазон ЗП', code='HRP_MONITORING_RANGE', fields=fields)
    if low > high:
        raise HrpError('Диапазон: «от» больше «до»', code='HRP_RANGE_INVERTED', fields={'monitoring_max': 'Меньше нижней'})
    return {
        'monitoring_min': low,
        'monitoring_max': high,
        'monitoring_comment': clean_text(data.get('monitoring_comment'), 2000, label='Комментарий HR'),
    }


def salary_vs_range(request):
    """ФТ-41: «Размер ЗП в заявке сверяется с рекомендованным диапазоном». None — сверять не с
    чем; иначе 'below' / 'inside' / 'above' для оклада (или границ «Диапазона ЗП»)."""
    low, high = request.get('monitoring_min'), request.get('monitoring_max')
    if low is None or high is None:
        return None
    values = [value for value in (request.get('salary'), request.get('salary_min'), request.get('salary_max'))
              if value is not None]
    if not values:
        return None
    if min(values) < Decimal(str(low)):
        return 'below'
    if max(values) > Decimal(str(high)):
        return 'above'
    return 'inside'


# ─── Должность (ТЗ 3.1, ФТ-2) ────────────────────────────────────────────────

POSITION_TEXT_LIMITS = {
    'name': 200,
    'motivation': 1000,
    'schedule': 200,
    'requirements': 2000,
}


def clean_position(data):
    data = data if isinstance(data, dict) else {}
    name = clean_text(data.get('name'), POSITION_TEXT_LIMITS['name'], label='Название', required=True)
    staff_type = clean_choice(data.get('staff_type'), STAFF_TYPES, label='Тип персонала')
    if not staff_type:
        raise HrpError('Выберите тип персонала', code='HRP_FIELD_REQUIRED', fields={'staff_type': 'Выберите'})
    result = {
        'name': name,
        'staff_type': staff_type,
        'department_id': clean_int(data.get('department_id'), label='Отдел'),
        'salary': clean_money(data.get('salary'), label='Типовой оклад'),
        'salary_min': clean_money(data.get('salary_min'), label='Диапазон: от'),
        'salary_max': clean_money(data.get('salary_max'), label='Диапазон: до'),
        'motivation': clean_text(data.get('motivation'), POSITION_TEXT_LIMITS['motivation'], label='Мотивационная схема'),
        'contract_type': clean_text(data.get('contract_type'), 16, label='Тип договора'),
        'schedule': clean_text(data.get('schedule'), POSITION_TEXT_LIMITS['schedule'], label='График работы'),
        'work_format': clean_choice(data.get('work_format'), WORK_FORMATS, label='Формат работы'),
        'probation': clean_optional_bool(data.get('probation')),
        'probation_days': clean_int(data.get('probation_days'), label='Срок ИС, дней', maximum=MAX_PROBATION_DAYS),
        'portrait': clean_portrait(data.get('portrait')),
        'selection': clean_selection(data.get('selection')),
        'is_active': True if data.get('is_active') is None else clean_bool(data.get('is_active')),
    }
    if result['salary_min'] is not None and result['salary_max'] is not None \
            and result['salary_min'] > result['salary_max']:
        raise HrpError('Диапазон: «от» больше «до»', code='HRP_RANGE_INVERTED', fields={'salary_max': 'Меньше нижней'})
    if result['probation'] and not result['probation_days']:
        raise HrpError('Укажите типовой срок ИС', code='HRP_FIELD_REQUIRED', fields={'probation_days': 'Сколько дней'})
    selection = result['selection']
    if selection.get('training') and not selection.get('training_days'):
        raise HrpError('Укажите, сколько дней обучения', code='HRP_FIELD_REQUIRED',
                       fields={'selection.training_days': 'Дней'})
    return result


def position_defaults(position):
    """ФТ-2: что подставляется в заявку при выборе должности — минимум ручного ввода."""
    if not position:
        return {}
    keys = ('staff_type', 'salary', 'salary_min', 'salary_max', 'motivation', 'contract_type', 'schedule',
            'work_format', 'probation', 'probation_days')
    result = {key: position.get(key) for key in keys if position.get(key) not in (None, '')}
    if position.get('portrait'):
        result['portrait'] = dict(position['portrait'])
    if position.get('selection'):
        result['selection'] = dict(position['selection'])
    return result


# ─── Месячная задача ─────────────────────────────────────────────────────────

def monthly_numbers(items, fact=0):
    """План, его структура и остаток месячной задачи из её строк плана."""
    structure = {kind: 0 for kind in ITEM_KINDS}
    for item in items or ():
        kind = item.get('kind') if item.get('kind') in ITEM_KINDS else ITEM_GROWTH
        structure[kind] += int(item.get('fte') or 0)
    plan = sum(structure.values())
    fact = int(fact or 0)
    return {'plan': plan, 'structure': structure, 'fact': fact, 'remainder': max(plan - fact, 0)}


def employee_search_words(text):
    """Поиск сотрудника «по первым буквам ФИО» (ТЗ 3.3): слова запроса, ё = е; слишком короткий запрос — пусто."""
    words = [word for word in re.split(r'\s+', str(text or '').strip().lower().replace('ё', 'е')) if word]
    if sum(len(word) for word in words) < EMPLOYEE_SEARCH_MIN:
        return []
    return words[:4]


def allocate_fact(requests, fact):
    """Факт месячной задачи по её заявкам: раньше плановая дата — раньше закрывается. requests — [(id, FTE)]
    в порядке плановой даты; ответ — {id: сколько FTE заявки закрыл факт}."""
    left = max(float(fact or 0), 0.0)
    covered = {}
    for request_id, fte in requests or ():
        take = min(max(float(fte or 0), 0.0), left)
        covered[request_id] = take
        left -= take
    return covered


def monthly_overdue(task, today):
    """Просрочена ли месячная задача. Срок у строки плана — planned_date (hiring_plans), у сводки — due_date."""
    due = task.get('due_date') or task.get('planned_date')
    return bool(due and task.get('status') in ACTIVE_MONTHLY_STATUSES and due < today)
