"""Права HR-процесса (очередь 1: заявки на найм). Чистая логика: ни базы, ни Flask.

Контекст — тот же, что у «Воронки найма» (hiring/queries.load_access_context): кто человек, его роль,
отдел, отделы, которые он возглавляет, выдача в воронке. Кто согласует конкретную заявку, решает не
контекст, а маршрут (service: _approver_for) — его сюда передают готовым id.

Роли ТЗ (раздел 2) ложатся на портал так:

    Руководитель            глава отдела: создаёт заявку на рост своего отдела, правит черновик,
                            видит заявки своих отделов
    Согласующий роста       человек из маршрута отдела (по умолчанию — учредитель), «Индивидуальные
                            условия» — согласующий из настроек: утверждает, возвращает, отклоняет
    HRD / HR                руководитель рекрутинга воронки (отдел HR, выдача «Руководитель
                            рекрутинга», суперадмин): видит и правит все заявки, отменяет с причиной,
                            прикладывает мониторинг ЗП, ведёт справочники и маршрут
    Рекрутер                выдача воронки: видит утверждённые заявки (план найма)
    Суперадмин              всё, что у HR, и создаёт заявку за любой отдел

ПИЛОТ (PILOT): вкладка «Заявки» и её ручки открыты только суперадминам и HR — заполнить справочники и
пройти маршрут до того, как заявки начнут заводить руководители. Снимает пилот владелец; на стенде —
переменная HR_PROCESS_PILOT=off (bot_schedule2).
"""

from . import rules

PILOT = True
HR_DEPARTMENT_CODE = 'hr'
_INACTIVE = ('fired', 'dismissal')


def _int_set(values):
    result = set()
    for value in values or ():
        try:
            result.add(int(value))
        except (TypeError, ValueError):
            continue
    return result


def is_working(ctx):
    return bool(ctx) and str(ctx.get('status') or 'working').strip().lower() not in _INACTIVE


def is_super(ctx):
    return str((ctx or {}).get('role') or '').strip().lower() == 'super_admin'


def is_hr(ctx):
    """HR / HRD: отдел HR (член или глава), выдача «Руководитель рекрутинга» в воронке, суперадмин."""
    if not ctx:
        return False
    if is_super(ctx):
        return True
    return is_hr_staff(ctx)


def is_hr_staff(ctx):
    """Сотрудник HR по работе — отдел HR или выдача «Руководитель рекрутинга», без суперадминов: кого заявка
    «ждёт» на мониторинге ЗП. Суперадмин может приложить мониторинг, но в «Ждут вас» это ему не ставится."""
    if not ctx:
        return False
    if str(ctx.get('department_code') or '').strip().lower() == HR_DEPARTMENT_CODE:
        return True
    if HR_DEPARTMENT_CODE in {str(code or '').strip().lower() for code in ctx.get('headed_codes') or ()}:
        return True
    return ctx.get('grant') == 'lead'


def is_recruiter(ctx):
    return bool(ctx) and ctx.get('grant') in ('staff', 'remote')


def headed_ids(ctx):
    return _int_set((ctx or {}).get('headed_ids'))


def is_head(ctx):
    return bool(headed_ids(ctx))


def can_see_requests(ctx, *, approver=False):
    """Вкладка «Заявки». approver — участник заявок: согласующий в маршруте или настройках, наблюдатель или
    решавший по незакрытой заявке (queries.is_request_participant)."""
    if not is_working(ctx):
        return False
    if is_super(ctx) or is_hr(ctx):
        return True
    if PILOT:
        return False
    return is_head(ctx) or approver or is_recruiter(ctx)


def sees_all(ctx):
    return is_super(ctx) or is_hr(ctx)


def can_create(ctx):
    """Заводить заявку на рост: глава отдела — своему отделу, суперадмин — любому (ФТ-1)."""
    if not can_see_requests(ctx):
        return False
    return is_super(ctx) or is_head(ctx)


def creatable_department_ids(ctx, all_department_ids):
    """Отделы, за которые человек может завести заявку: суперадмин — любые, глава — свои."""
    all_ids = _int_set(all_department_ids)
    if not can_create(ctx):
        return []
    if is_super(ctx):
        return sorted(all_ids)
    return sorted(headed_ids(ctx) & all_ids)


def can_create_for(ctx, department_id):
    if not department_id or not can_create(ctx):
        return False
    return is_super(ctx) or int(department_id) in headed_ids(ctx)


def _is_author_side(ctx, request):
    """Сторона заявителя: автор заявки или руководитель её отдела."""
    user_id = int(ctx['user_id'])
    if int(request.get('created_by') or 0) == user_id:
        return True
    if request.get('manager_id') and int(request['manager_id']) == user_id:
        return True
    department_id = request.get('department_id')
    return bool(department_id) and int(department_id) in headed_ids(ctx)


def can_view(ctx, request, *, approver_ids=()):
    """Видит ли человек заявку. approver_ids — кто согласовывал или согласует её (шаги маршрута); наблюдатели
    и участники (кто решал, кто прикладывал мониторинг) — в самой заявке."""
    if not ctx:
        return False
    user_id = int(ctx['user_id'])
    # Сторона заявителя тоже «участник»: руководителем HR может поставить не главу отдела, а глава мог смениться —
    # заявку, которая ждёт их («Вернули вам»), они должны открыть.
    involved = (user_id in _int_set(approver_ids) or user_id in _int_set(request.get('observer_ids'))
                or user_id in _int_set(request.get('participant_ids')) or _is_author_side(ctx, request))
    if not can_see_requests(ctx, approver=involved):
        return False
    if sees_all(ctx) or involved:
        return True
    # Рекрутер видит утверждённые заявки — это его план найма.
    return is_recruiter(ctx) and request.get('status') in rules.PLANNED_REQUEST_STATUSES


def can_edit(ctx, request):
    """Правка черновика: заявитель (автор, руководитель отдела) и HR. После отправки заявка не правится —
    её возвращают на доработку (ТЗ раздел 4)."""
    if request.get('status') != rules.R_DRAFT:
        return False
    return sees_all(ctx) or _is_author_side(ctx, request)


def can_submit(ctx, request):
    return can_edit(ctx, request) and request.get('reason') == rules.REASON_GROWTH


def can_attach_monitoring(ctx, request):
    """ФТ-41: итоговый файл и рекомендованный диапазон прикладывает HR."""
    return (request.get('status') == rules.R_APPROVAL and request.get('approval_step') == rules.STEP_MONITORING
            and is_hr(ctx))


def can_assign_monitoring(ctx, request):
    """ТЗ 3.3: «Ответственный HR — назначается при создании подзадачи», заполняет HRD (или система). Сменить его, пока
    заявка на шаге мониторинга, может HR (роль ТЗ «HRD / HR»)."""
    return (request.get('status') == rules.R_APPROVAL and request.get('approval_step') == rules.STEP_MONITORING
            and is_hr(ctx))


def can_decide(ctx, request, approver_id):
    """Утвердить / вернуть / отклонить — только согласующий текущего шага (ФТ-3)."""
    if request.get('status') != rules.R_APPROVAL:
        return False
    if request.get('approval_step') not in (rules.STEP_DEPARTMENT, rules.STEP_INDIVIDUAL):
        return False
    return bool(approver_id) and int(approver_id) == int(ctx['user_id'])


def can_cancel(ctx, request):
    """«Любой → Отменена: HR, причина обязательна». Свой черновик заявитель тоже может отменить —
    удаления в процессе нет (ТЗ 8.2)."""
    if request.get('status') in rules.FINAL_REQUEST_STATUSES:
        return False
    if is_hr(ctx):
        return True
    return request.get('status') == rules.R_DRAFT and _is_author_side(ctx, request)


def can_close_internally(ctx, request):
    """ФТ-47: «вместо добавления нового кандидата» — FTE заявки закрыть внутренним ресурсом или бывшим сотрудником. Пока
    заявка в плане найма: HR и рекрутер её месячной задачи (подбор ведёт он)."""
    if request.get('status') not in (rules.R_APPROVED, rules.R_IN_WORK):
        return False
    if is_hr(ctx):
        return True
    recruiter_id = request.get('plan_recruiter_id')
    return bool(recruiter_id) and int(recruiter_id) == int(ctx['user_id'])


def can_undo_internal(ctx, request):
    """Ошибочное закрытие сотрудником отменяет HR, пока заявка в работе: закрытую заявку назад не открываем."""
    return request.get('status') in (rules.R_APPROVED, rules.R_IN_WORK) and is_hr(ctx)


def can_change_manager(ctx):
    """«Руководитель: из оргструктуры; меняется только при наличии прав» — HR и суперадмин."""
    return is_hr(ctx)


def allowed_actions(ctx, request, approver_id=None):
    actions = []
    if can_edit(ctx, request):
        actions.append('edit')
    if can_submit(ctx, request):
        actions.append('submit')
    if can_attach_monitoring(ctx, request):
        actions.append('monitoring')
    if can_assign_monitoring(ctx, request):
        actions.append('assign_monitoring')
    if can_decide(ctx, request, approver_id):
        actions.extend(['approve', 'return', 'reject'])
    if can_close_internally(ctx, request):
        actions.append('close_internal')
    if can_undo_internal(ctx, request):
        actions.append('undo_internal')
    if can_cancel(ctx, request):
        actions.append('cancel')
    return actions


def waits_for(ctx, request, approver_id=None):
    """Ждёт ли заявка именно этого человека: согласование — согласующего, мониторинг — ответственного HR (или
    любого сотрудника HR, если ответственный не назначен), но не суперадмина."""
    if can_decide(ctx, request, approver_id):
        return True
    # Вернули на доработку — черновик снова ждёт заявителя, пока его не отправят заново.
    if request.get('status') == rules.R_DRAFT and request.get('returned_at'):
        return _is_author_side(ctx, request)
    if not can_attach_monitoring(ctx, request):
        return False
    responsible = request.get('monitoring_hr_id')
    if responsible:
        return int(responsible) == int(ctx['user_id'])
    return is_hr_staff(ctx)


# ─── План найма (месячная задача) ───────────────────────────────────────────

def can_move_plan(ctx, plan, target):
    """Ход подбора — рекрутер плана (и HR); пауза, отмена и возобновление — HR с причиной."""
    status = plan.get('status') or rules.M_OPEN
    if target in rules.RECRUITER_MOVES.get(status, ()):
        recruiter_id = plan.get('recruiter_id')
        return is_hr(ctx) or (bool(recruiter_id) and int(recruiter_id) == int(ctx['user_id']))
    if not is_hr(ctx):
        return False
    if target == rules.M_PAUSED:
        return status in rules.PAUSABLE
    if target == rules.M_CANCELLED:
        return status in rules.CANCELLABLE or status == rules.M_PAUSED
    if target == rules.M_OPEN:
        return status == rules.M_PAUSED
    return False


def can_manage_subtasks(ctx, plan):
    """ФТ-8: «рекрутер создаёт подзадачи» месячной задачи — он и HR (ведёт задачу): заводят, правят, отменяют."""
    recruiter_id = plan.get('recruiter_id')
    return is_hr(ctx) or (bool(recruiter_id) and int(recruiter_id) == int(ctx['user_id']))


def can_toggle_subtask(ctx, plan, subtask):
    """Отметить подзадачу выполненной (или вернуть) — ещё и её исполнитель."""
    if can_manage_subtasks(ctx, plan):
        return True
    assignee = subtask.get('assignee_id')
    return bool(assignee) and int(assignee) == int(ctx['user_id'])


# ─── Справочники ─────────────────────────────────────────────────────────────

def can_manage_settings(ctx):
    """Справочники и маршрут согласования ведёт HR (ТЗ 2: «Справочники — HRD/HR: Р»)."""
    return is_hr(ctx)


def can_edit_portrait(ctx, position):
    """ТЗ 3.1: «Шаблоны портретов кандидата создают и ведут руководители отделов по своим должностям» — глава отдела
    должности; HR — любой (справочник должностей ведёт он). Общую должность (без отдела) — только HR."""
    if not position or not can_see_requests(ctx):
        return False
    if is_hr(ctx):
        return True
    department_id = position.get('department_id')
    return bool(department_id) and int(department_id) in headed_ids(ctx)


def can_edit_portraits(ctx):
    """Кнопка «Шаблоны портретов» во вкладке: HR и главы отделов."""
    return can_see_requests(ctx) and (is_hr(ctx) or is_head(ctx))


def capabilities(ctx, *, approver=False):
    return {
        'requests': can_see_requests(ctx, approver=approver),
        'requests_all': sees_all(ctx),
        'requests_create': can_create(ctx),
        'requests_settings': can_manage_settings(ctx),
        'requests_manager': can_change_manager(ctx),
        'requests_hr': is_hr(ctx),
        'requests_portraits': can_edit_portraits(ctx),
    }
