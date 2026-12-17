# -*- coding: utf-8 -*-
"""Права раздела «Карточка клиента». Чистая логика: ни базы, ни Flask.

Раздел выдаётся отделу строкой настроек (client_card_settings): есть строка — отдел
в разделе, флаг enabled в ней — телефон открывает карточку операторам. Так руководитель
успевает завести причины и адресатов до того, как карточка появится на линии.

Кто есть кто (задача #335, п. 3 и 8):

    глобальный админ           всё по всем выданным отделам
    глава отдела, супервайзер  всё по своему отделу: настройки, причины, адресаты,
                               все обращения и запросы, отчёт — «видит всю картину»
    ведущий доску (поимённо)   доска «Запросы» отдела целиком: все запросы, перенос по
                               стадиям, переписка с оператором; обращения, отчёт и
                               настройки отдела — нет
    правит настройки           вкладка «Настройки» отдела целиком: карточка в телефоне,
    (поимённо)                 причины, адресаты, алерты; обращения и отчёт — нет
    остальные сотрудники       карточка в телефоне; в портале — свои запросы и
    отдела                     ответы по ним, свои обращения

Назначение главой ЗАМЕНЯЕТ базовую роль, как во всём портале: админ, возглавляющий
отдел, — руководитель своего отдела, а не глобальный админ.

Контекст (queries.load_access_context):
    user_id, name, role, status, department_id, headed_ids, group_ids,
    departments — {department_id: {'enabled': bool, 'group_ids': [..], 'code': str}}
    выданных отделов.
"""

_ADMIN_ROLES = ('super_admin', 'admin')
_SUPERVISOR_ROLES = ('sv', 'supervisor')
_INACTIVE_STATUSES = ('fired', 'dismissal')

# Кто, кроме руководителей отдела, ведёт его доску «Запросы»: {код отдела: (id учёток)}.
# Поимённо и только по слову владельца, как допуски других разделов. 19.11.2026 — глава
# отдела обработки запросов (ООЗ): по доске Тез КЦ он разбирает запросы техподдержки.
# Выдано учётке, а не должности: сменится глава ООЗ — новому доска сама не откроется.
# 17.12.2026 — трём сотрудникам ООЗ (523, 619, 620), с теми же правами, что у главы. Они
# рядовые, поэтому раздел открывается после QR, как и другие разделы с данными водителей.
BOARD_USER_IDS = {
    'tez': (476, 523, 619, 620),
}

# Кто, кроме руководителей отдела, правит его вкладку «Настройки» целиком (карточка в
# телефоне, причины, адресаты запросов, алерты): {код отдела: (id учёток)}. Это право не
# руководителя: «Обращения» и «Отчёт» отдела оно не открывает. 17.12.2026 — главе ООЗ по
# Тез КЦ, по слову владельца. Выдано учётке, а не должности, как доска выше.
SETTINGS_USER_IDS = {
    'tez': (476,),
}


def _role(ctx):
    return str(ctx.get('role') or '').strip().lower()


def is_working(ctx):
    return str(ctx.get('status') or 'working').strip().lower() not in _INACTIVE_STATUSES


def _headed(ctx):
    return {int(x) for x in (ctx.get('headed_ids') or ()) if x}


def _provided(ctx):
    """Отделы, которым раздел выдан."""
    return {int(key): value for key, value in (ctx.get('departments') or {}).items()}


def is_global_admin(ctx):
    role = _role(ctx)
    if role == 'super_admin':
        return True
    return role == 'admin' and not _headed(ctx)


def managed_department_ids(ctx):
    """Отделы, где человек руководит разделом: настройки, вся картина, отчёт."""
    if not is_working(ctx):
        return []
    provided = _provided(ctx)
    if is_global_admin(ctx):
        return sorted(provided)
    ids = _headed(ctx) & set(provided)
    own = ctx.get('department_id')
    if _role(ctx) in _SUPERVISOR_ROLES and own is not None and int(own) in provided:
        ids.add(int(own))
    return sorted(ids)


def can_manage(ctx, department_id):
    return department_id is not None and int(department_id) in managed_department_ids(ctx)


def card_department_id(ctx):
    """Отдел, в котором человек работает с карточкой сам, — его собственный, если раздел
    отделу выдан. Руководит он при этом может и другими (глава нескольких отделов)."""
    own = ctx.get('department_id')
    if own is None or not is_working(ctx):
        return None
    return int(own) if int(own) in _provided(ctx) else None


def phone_card_enabled(ctx):
    """Открывает ли телефон карточку этому человеку.

    Отделу карточка включена, и человек входит в выбранные группы (группы не
    выбраны — весь отдел). Руководителю отдела группы не указ: он проверяет
    карточку на себе, не числясь в группе линии.
    """
    department_id = card_department_id(ctx)
    if department_id is None:
        return False
    settings = _provided(ctx)[department_id]
    if not settings.get('enabled'):
        return False
    groups = {int(x) for x in (settings.get('group_ids') or ()) if x}
    if not groups or can_manage(ctx, department_id):
        return True
    return bool(groups & {int(x) for x in (ctx.get('group_ids') or ()) if x})


def _named_department_ids(ctx, grants):
    """Выданные отделы, где учётка стоит в поимённом списке {код отдела: (id учёток)}."""
    if not is_working(ctx):
        return []
    user_id = int(ctx.get('user_id') or 0)
    return sorted(department_id for department_id, settings in _provided(ctx).items()
                  if user_id in grants.get(str((settings or {}).get('code') or '').strip().lower(), ()))


def board_department_ids(ctx):
    """Отделы, доску «Запросы» которых человек ведёт поимённо (BOARD_USER_IDS)."""
    return _named_department_ids(ctx, BOARD_USER_IDS)


def settings_department_ids(ctx):
    """Отделы, вкладку «Настройки» которых человек правит: где руководит и поимённо
    (SETTINGS_USER_IDS)."""
    if not is_working(ctx):
        return []
    return sorted(set(managed_department_ids(ctx)) | set(_named_department_ids(ctx, SETTINGS_USER_IDS)))


def can_edit_settings(ctx, department_id):
    """Править настройки отдела: карточку в телефоне, причины, адресатов, алерты."""
    return department_id is not None and int(department_id) in settings_department_ids(ctx)


def works_board(ctx, department_id):
    """Ведёт ли человек доску «Запросы» отдела: видит все его запросы и переносит их по
    стадиям. Руководитель отдела — всегда, остальные — поимённо."""
    if department_id is None:
        return False
    return can_manage(ctx, department_id) or int(department_id) in board_department_ids(ctx)


def can_open_section(ctx):
    """Пускать ли в раздел портала. Проверяется на КАЖДОМ роуте; тот же ответ портал
    получает флагом client_cards_access в профиле и по нему рисует пункт меню.

    Руководителю и тому, кто правит настройки, — всегда: настраивают раздел до включения.
    Ведущему доску — всегда: запросы приходят к нему от операторов. Сотруднику отдела —
    когда карточка ему включена: до этого у него нет ни обращений, ни запросов.
    """
    if not is_working(ctx):
        return False
    return (bool(settings_department_ids(ctx)) or bool(board_department_ids(ctx))
            or phone_card_enabled(ctx))


def section_department_ids(ctx):
    """Отделы, данные которых человек видит в разделе: где руководит, где правит настройки,
    чью доску ведёт и свой."""
    ids = set(settings_department_ids(ctx)) | set(board_department_ids(ctx))
    own = card_department_id(ctx)
    if own is not None and phone_card_enabled(ctx):
        ids.add(own)
    return sorted(ids)


def sees_all(ctx, department_id):
    """Вся картина отдела (п. 8: «руководитель видит всю картину целиком»)."""
    return can_manage(ctx, department_id)


def has_journal(ctx, department_id):
    """Вкладка «Обращения» отдела: руководителю — все обращения, оператору с карточкой —
    свои. Ведущему доску её не показываем: своих обращений у него нет, а чужие ему не
    открыты (sees_all)."""
    if can_manage(ctx, department_id):
        return True
    own = card_department_id(ctx)
    return own is not None and department_id is not None and int(department_id) == own \
        and phone_card_enabled(ctx)


def can_view_request(ctx, request):
    """Запрос виден автору и тем, кто ведёт доску его отдела."""
    if request.get('created_by') is not None and int(request['created_by']) == int(ctx['user_id']):
        return True
    return works_board(ctx, request.get('department_id'))


def can_act_on_request(ctx, request):
    """Написать в переписку запроса — тот же круг, что видит запрос: руководитель
    подхватывает запрос оператора, который ушёл со смены, ведущий доску спрашивает
    у оператора недостающее."""
    return can_view_request(ctx, request)


def can_move_request(ctx, request):
    """Перенести запрос по доске — тем, кто её ведёт. Автор-оператор следит за стадией и
    пишет в переписку, но сам запрос не двигает: решает тот, кто его разбирает."""
    return works_board(ctx, request.get('department_id'))


def can_edit_card(ctx, card):
    """Править карточку: её оператор и руководитель отдела."""
    if int(card.get('operator_id') or 0) == int(ctx['user_id']):
        return True
    return can_manage(ctx, card.get('department_id'))


def can_view_card(ctx, card):
    """Открыть обращение. Оператору отдела — любое обращение своего отдела: историю
    водителя ведут все операторы линии, и по чужой записи он продолжает разговор."""
    if can_edit_card(ctx, card):
        return True
    own = card_department_id(ctx)
    return own is not None and int(card.get('department_id') or 0) == own and phone_card_enabled(ctx)


def can_unlink(ctx, link, department_id):
    """Снять привязку номера к аккаунту: тот, кто её поставил (ошибся ссылкой), и
    руководитель. Привязку, найденную самим Тез, руками не снимают — она вернётся
    со следующим звонком."""
    if link.get('origin') != 'manual':
        return False
    if link.get('created_by') is not None and int(link['created_by']) == int(ctx['user_id']):
        return True
    return can_manage(ctx, department_id)


def capabilities(ctx):
    """Сводка для экрана: кнопки рисуются по ней, а не по роли."""
    managed = managed_department_ids(ctx)
    return {
        'manage': bool(managed),
        'managed_department_ids': managed,
        'settings_department_ids': settings_department_ids(ctx),
        'board_department_ids': board_department_ids(ctx),
        'card': phone_card_enabled(ctx),
        'card_department_id': card_department_id(ctx),
        'global_admin': is_global_admin(ctx),
    }
