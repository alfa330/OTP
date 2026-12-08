# -*- coding: utf-8 -*-
"""Разделы «Маркетинга» по должностям. Чистая логика: ни базы, ни Flask.

Таблица владельца 08.12.2026 («Доступ маркетинга к разделам iCORE»): по строкам —
разделы портала, по столбцам — должности отдела (руководитель, SMM-менеджер,
видеограф, таргетолог, контекстолог); зелёным отмечено, кому раздел нужен. Слова
владельца: «если уже есть доступ так же оставить» — модуль только ДОБАВЛЯЕТ
разделы. Всё, что у людей уже было по роли, отделу или поимённо, остаётся как
было и сюда не переписано.

Должность
---------
Руководитель — глава отдела 'marketing' (departments.head_user_id): сменится
глава — разделы перейдут к новому без правки кода. Остальные четверо носят одну
роль marketing_manager, и различает их только «Должность» в карточке
(users.job_title). Её пишут руками («Маркетолог - таргетолог», «SMM»…), поэтому
сравнение — по корню слова без регистра, а не по строке целиком. Должность,
которую модуль не узнал, разделов сверх прежних не получает.

Человек вне отдела «Маркетинг» должности здесь не имеет, даже если в карточке у
него осталось «таргетолог»: перевели в другой отдел — разделы маркетинга за ним
не едут (тот же приём, что у наблюдателя «Маркетинга», _is_marketing_observer).

Уровень доступа внутри раздела решает сам раздел — по ответам владельца на
вопросы того же дня: «Графики работы» рядовым — сетка своего отдела только на
просмотр; «Отметки» — главе отметки сотрудников отдела, сотруднику — свои;
«Чаты/Заявки Syntony» — окно, рядовым через QR; «Воронка ОП», «Обзвон СЗоК»,
«Чаты ChatApp» — только просмотр; «Касания» — весь раздел, как у поимённых.
«Рассылки» главе владелец открывать не стал (в разделе нет просмотра без
отправки) — их здесь нет.

Зеркало ключей на фронте — src/utils/marketingAccess.js: портал не считает
должность сам, а получает готовый список разделов в профиле (marketing_grants).
"""

DEPARTMENT_CODE = 'marketing'
EMPLOYEE_ROLE = 'marketing_manager'

HEAD = 'head'
SMM = 'smm'
VIDEOGRAPHER = 'videographer'
TARGETOLOGIST = 'targetologist'
CONTEXTOLOGIST = 'contextologist'

EMPLOYEE_POSITIONS = (SMM, VIDEOGRAPHER, TARGETOLOGIST, CONTEXTOLOGIST)
POSITIONS = (HEAD,) + EMPLOYEE_POSITIONS

# Корень слова в «Должности» → должность. Порядок важен только для строки с
# двумя корнями сразу; таргетолог и контекстолог получают одни и те же разделы.
_TITLE_ROOTS = (
    ('таргет', TARGETOLOGIST),
    ('target', TARGETOLOGIST),
    ('контекст', CONTEXTOLOGIST),
    ('context', CONTEXTOLOGIST),
    ('smm', SMM),
    ('смм', SMM),
    ('видео', VIDEOGRAPHER),
    ('video', VIDEOGRAPHER),
)

# Ключ раздела → должности, которым он выдан СВЕРХ прежнего. Ключи — те же, что
# в marketingAccess.js; тест сверяет оба места.
#   profile            «Профиль» руководителю (рядовым он был и так)
#   group_late_bot     «Отметки»: главе — сотрудники отдела, рядовому — свои
#   work_schedules     «Графики работы» рядовым: сетка своего отдела, просмотр
#   syntony            «Чаты Syntony» и «Заявки Syntony» — окно Syntony
#   touches            «Касания»
#   op_funnel          «Воронка ОП», просмотр
#   chatapp            «Чаты ChatApp», просмотр
#   driver_activation  «Обзвон СЗоК» (бывш. «Активация водителей»), просмотр
_ANALYSTS = frozenset({HEAD, TARGETOLOGIST, CONTEXTOLOGIST})
SECTION_POSITIONS = {
    'profile': frozenset({HEAD}),
    'group_late_bot': frozenset(POSITIONS),
    'work_schedules': frozenset(EMPLOYEE_POSITIONS),
    'syntony': _ANALYSTS,
    'touches': _ANALYSTS,
    'op_funnel': _ANALYSTS,
    'chatapp': frozenset({HEAD}),
    'driver_activation': frozenset({HEAD}),
}

_INACTIVE_STATUSES = ('fired', 'dismissal')


def _norm(value):
    return str(value or '').strip().lower()


def position_from_job_title(job_title):
    """Должность рядового по «Должности» из карточки или None."""
    text = _norm(job_title).replace('ё', 'е')
    if not text:
        return None
    for root, position in _TITLE_ROOTS:
        if root in text:
            return position
    return None


def position_of(*, role=None, department_code=None, headed_department_codes=(), job_title=None,
                status=None):
    """Должность человека в «Маркетинге» (HEAD, SMM, …) или None.

    Глава отдела 'marketing' — HEAD при любой базовой роли: назначение главой и есть
    должность «Руководитель». Рядовой — только marketing_manager, числящийся в
    отделе: оператора или СВ с «таргетологом» в карточке модуль не узнаёт.
    """
    if _norm(status) in _INACTIVE_STATUSES:
        return None
    headed = {_norm(code) for code in (headed_department_codes or ()) if code}
    if DEPARTMENT_CODE in headed:
        return HEAD
    if headed:
        # Глава другого отдела — руководитель там, а не сотрудник маркетинга здесь.
        return None
    if _norm(role) != EMPLOYEE_ROLE or _norm(department_code) != DEPARTMENT_CODE:
        return None
    return position_from_job_title(job_title)


def allows(position, section):
    """Выдан ли раздел section должности position."""
    return bool(position) and position in SECTION_POSITIONS.get(section, ())


def sections_for(position):
    """Ключи разделов должности по алфавиту — список для профиля (marketing_grants)."""
    if not position:
        return []
    return sorted(key for key, positions in SECTION_POSITIONS.items() if position in positions)
