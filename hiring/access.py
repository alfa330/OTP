# -*- coding: utf-8 -*-
"""Права раздела «Воронка найма» (ТЗ #404, раздел 2). Чистая логика: ни базы, ни Flask.

Пять ролей ТЗ и откуда они берутся в портале:

    руководитель рекрутинга / HR   супер-админ; глава отдела HR (код hr) и его сотрудники;
                                   плюс те, кому в разделе выдали «Руководитель рекрутинга»
    штатный рекрутер               выдача в разделе («Штатный рекрутер»)
    удалённый рекрутер             выдача в разделе («Удалённый рекрутер»): телефоны видит
                                   только в своих карточках
    тренер                         роль «тренер» (или тренер действующей группы): заводит свои группы
                                   на обучение с вместимостью и видит кандидатов своих групп
    руководитель отдела            глава отдела, куда был найм: кандидаты своего отдела и отсев
                                   с линии; «Отработал 7/10 дней» система ставит сама по сменам

Выдачи — данные (hiring_people), не код: новый удалённый рекрутер появляется без правки
кода, как и в «Кодах 2FA». Уволенный не видит ничего.
"""

from . import rules

HR_DEPARTMENT_CODE = 'hr'
TRAINER_ROLE = 'trainer'
_INACTIVE_STATUSES = ('fired', 'dismissal')


def is_working(ctx):
    return str(ctx.get('status') or 'working').strip().lower() not in _INACTIVE_STATUSES


def is_super_admin(ctx):
    return str(ctx.get('role') or '').strip().lower() == 'super_admin'


def _headed_codes(ctx):
    return {str(code or '').strip().lower() for code in ctx.get('headed_codes') or ()}


def _headed_ids(ctx):
    return {int(x) for x in (ctx.get('headed_ids') or ()) if x}


def is_lead(ctx):
    """Руководитель рекрутинга / HR."""
    if is_super_admin(ctx):
        return True
    if HR_DEPARTMENT_CODE in _headed_codes(ctx):
        return True
    if str(ctx.get('department_code') or '').strip().lower() == HR_DEPARTMENT_CODE:
        return True
    return ctx.get('grant') == rules.GRANT_LEAD


def is_recruiter(ctx):
    """Рекрутер — штатный или удалённый. Руководитель тоже берёт карточки в работу (ТЗ 2)."""
    return ctx.get('grant') in (rules.GRANT_STAFF, rules.GRANT_REMOTE) or is_lead(ctx)


def is_remote(ctx):
    """Удалённый рекрутер: в общем пуле телефонов не видит (ТЗ 2)."""
    return ctx.get('grant') == rules.GRANT_REMOTE and not is_lead(ctx)


def is_trainer(ctx):
    """Тренер: роль «тренер» в портале — раздел открыт ему и без группы, группы он заводит сам (владелец
    18.11.2026); или человек ведёт действующую группу на обучение (тренером группы назначен не тренер)."""
    return str(ctx.get('role') or '').strip().lower() == TRAINER_ROLE or bool(ctx.get('trainer_group_ids'))


def is_dept_head(ctx):
    """Глава отдела, в который ведётся найм (есть вакансия с его отделом)."""
    headed = _headed_ids(ctx)
    wanted = {int(x) for x in (ctx.get('vacancy_department_ids') or ()) if x}
    return bool(headed & wanted)


def can_open_section(ctx):
    """Пускать ли в раздел. Проверяется на КАЖДОМ роуте; тот же ответ портал получает
    флагом hiring_access в профиле и по нему рисует пункт меню."""
    if not is_working(ctx):
        return False
    if is_lead(ctx) or is_recruiter(ctx) or is_trainer(ctx) or is_dept_head(ctx):
        return True
    # HR-процесс (вкладка «Заявки»): заявку на найм заводит глава любого отдела — и без вакансии в воронке.
    # Пока идёт пилот заявок (hr_process/access.PILOT), раздел им не открывается.
    from hr_process import access as hr_access
    return not hr_access.PILOT and bool(_headed_ids(ctx))


def is_hrd(ctx):
    """HRD — глава отдела HR (код hr) — и суперадмин: они открывают вкладку «Нелинейные вакансии» другим (владелец
    07.12.2026: «К этому разделу вообще открывает доступ HRD или Суперадмин»)."""
    return is_super_admin(ctx) or HR_DEPARTMENT_CODE in _headed_codes(ctx)


def can_nonlinear(ctx):
    """Вкладка «Нелинейные вакансии»: HRD, суперадмин и те, кому они её открыли (hiring_nl_people). Другие роли
    воронки — рекрутер, руководитель рекрутинга — её сами по себе не дают."""
    return is_working(ctx) and (is_hrd(ctx) or bool(ctx.get('nl_granted')))


def can_grant_nonlinear(ctx):
    return is_working(ctx) and is_hrd(ctx)


def can_see_pool(ctx):
    return is_recruiter(ctx)


def can_take(ctx):
    return is_recruiter(ctx)


def can_upload(ctx):
    return is_lead(ctx)


def can_add_response(ctx):
    return is_recruiter(ctx)


def can_manage(ctx):
    """Справочники, выдачи, планы, переназначение и возврат в пул; группы — любые (can_edit_group)."""
    return is_lead(ctx)


def can_manage_groups(ctx):
    """Вкладка «Группы»: руководитель рекрутинга — все группы, тренер — свои (владелец 18.11.2026)."""
    return is_lead(ctx) or is_trainer(ctx)


def can_read_all(ctx):
    """Тренер (роль «тренер») читает всю воронку — все карточки на всех этапах, с телефонами и лентой, — но
    действует только в своих группах (владелец 19.11.2026: «открыть всех рекрутов для чтения для тренера»)."""
    return str(ctx.get('role') or '').strip().lower() == TRAINER_ROLE


def can_create_groups(ctx):
    """Заводить новые группы — руководитель и роль «тренер». Тренер группы без этой роли (его назначил
    руководитель) свою группу ведёт, но новыми группами продлевать себе раздел не может (разбор 18.11.2026)."""
    return is_lead(ctx) or str(ctx.get('role') or '').strip().lower() == TRAINER_ROLE


def can_edit_group(ctx, group):
    """Править группу: руководитель — любую, тренер — ту, где тренером он сам."""
    if is_lead(ctx):
        return True
    trainer_id = (group or {}).get('trainer_id')
    return bool(trainer_id) and int(trainer_id) == int(ctx['user_id'])


def can_see_all_motivation(ctx):
    return is_lead(ctx)


def can_see_reports(ctx):
    """Отчёты и дашборд целиком — руководитель и HR; рекрутер видит их только по себе."""
    return is_lead(ctx)


def sees_phone(ctx, card):
    """Удалённый рекрутер видит телефон только в карточках, которые взял (ТЗ 2)."""
    if not is_remote(ctx):
        return True
    recruiter_id = card.get('recruiter_id')
    return bool(recruiter_id) and int(recruiter_id) == int(ctx['user_id'])


def capabilities(ctx):
    return {
        'lead': is_lead(ctx),
        'recruiter': is_recruiter(ctx),
        'remote': is_remote(ctx),
        'trainer': is_trainer(ctx),
        'dept_head': is_dept_head(ctx),
        'super_admin': is_super_admin(ctx),
        'pool': can_see_pool(ctx),
        'take': can_take(ctx),
        'upload': can_upload(ctx),
        'add_response': can_add_response(ctx),
        'manage': can_manage(ctx),
        'groups': can_manage_groups(ctx),
        'create_groups': can_create_groups(ctx),
        'read_all': can_read_all(ctx),
        'reports': can_see_reports(ctx),
        'headed_ids': sorted(_headed_ids(ctx)),
        'trainer_group_ids': sorted({int(x) for x in (ctx.get('trainer_group_ids') or ())}),
        'nonlinear': can_nonlinear(ctx),
        'nonlinear_grant': can_grant_nonlinear(ctx),
    }


def scope_label(ctx):
    """Кем человек входит в раздел — для подписи на рабочем столе."""
    if is_lead(ctx):
        return 'Руководитель рекрутинга'
    if ctx.get('grant') == rules.GRANT_REMOTE:
        return 'Удалённый рекрутер'
    if ctx.get('grant') == rules.GRANT_STAFF:
        return 'Штатный рекрутер'
    if is_trainer(ctx):
        return 'Тренер'
    if is_dept_head(ctx):
        return 'Руководитель отдела'
    return ''
