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

Запросы между отделами (IC-370, 17.12.2026). Запрос адресован отделу-получателю
(client_card_destinations), и у отдела свои люди (client_card_destination_members):

    исполнитель отдела         видит запросы своего отдела, принимает их в работу; ведёт
                               (пишет, меняет статус, передаёт) — только принятый им
    руководитель отдела        все запросы отдела: ведёт любой, переназначает, узнаёт о
                               просрочке
    ответственный              ведёт свой запрос, даже если его уже убрали из отдела

«Каждый отдел видит только запросы, адресованные ему» (п. 2 ТЗ): человек из «Финансов» не
видит запросы L2. В отделе, из которого запросы создают, их видят все операторы линии —
не только свои (владелец, 17.12.2026: «чтобы оператор не видел только свои, а все заявки»).
Видеть — не вести: менять статус, назначать и передавать любой запрос отдела может глава
и СВ, если их роль отмечена в настройках (see_all_roles, п. 2: «доступ руководителей и
супервайзеров настраивается отдельно по ролям»; по умолчанию — да, как было до IC-370).
Одновременную обработку исключает «Принять в работу»: принятый запрос ведёт ответственный
(и руководители), остальные исполнители его только видят.

Контекст (queries.load_access_context):
    user_id, name, role, status, department_id, headed_ids, group_ids,
    departments — {department_id: {'enabled': bool, 'group_ids': [..], 'code': str,
                   'see_all_roles': [..]}} выданных отделов;
    queues — {id отдела-получателя: {'department_id', 'role', 'title'}} — где человек состоит.
"""

from . import rules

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

# Кто правит дерево причин отдела («Причины обращений» в «Настройках») и исправляет причину
# в пришедшем запросе: {код отдела: (id учёток)}. Владелец, 17.12.2026: «для ООЗ — открыть
# доступ для редактирования категорий, так же редактирования категорий после выбора опера» —
# вся ООЗ: глава (476) и сотрудники (523, 619, 620). Остальные настройки отдела это не открывает.
CATEGORY_USER_IDS = {
    'tez': (476, 523, 619, 620),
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


# «Чаты Тез» (18.12.2026): переписка ChatApp Тез КЦ. Карточка обращения по ней — карточка этого отдела.
CHAT_DEPARTMENT_CODE = 'tez'


def chat_department_id(ctx, code=CHAT_DEPARTMENT_CODE):
    """Отдел карточек «Чатов Тез» — по коду (у копий базы id свой); None — разделу он не выдан."""
    for department_id, settings in _provided(ctx).items():
        if str((settings or {}).get('code') or '').strip().lower() == code:
            return department_id
    return None


def chat_card_enabled(ctx, department_id):
    """Карточка обращения по переписке «Чатов Тез» в отделе department_id.

    Отдел — тот, чья переписка (Тез КЦ), а не тот, где человек числится: супер-админ не числится
    в Тез КЦ, и по правилу телефона (card_department_id) карточки у него нет. Кому: тем, кому телефон
    открывает карточку этого отдела (группы линии и руководители), главе отдела и супер-админу
    (владелец, 18.12.2026: «открыть доступ к карточкам для суперадминов и Главы отдела»). Карточка
    отделу выключена — никому, как и в телефоне."""
    if department_id is None or not is_working(ctx):
        return False
    settings = _provided(ctx).get(int(department_id))
    if not settings or not settings.get('enabled'):
        return False
    if _role(ctx) == 'super_admin' or int(department_id) in _headed(ctx):
        return True
    return card_department_id(ctx) == int(department_id) and phone_card_enabled(ctx)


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


def category_department_ids(ctx):
    """Отделы, дерево причин которых человек правит: кто правит настройки, и поимённо
    (CATEGORY_USER_IDS)."""
    if not is_working(ctx):
        return []
    return sorted(set(settings_department_ids(ctx)) | set(_named_department_ids(ctx, CATEGORY_USER_IDS)))


def can_edit_categories(ctx, department_id):
    """Править причины обращений отдела: добавить, переименовать, скрыть, переставить."""
    return department_id is not None and int(department_id) in category_department_ids(ctx)


def _see_all_roles(ctx, department_id):
    """Кто из руководства отдела видит все его запросы (настройка see_all_roles)."""
    settings = _provided(ctx).get(int(department_id)) or {}
    roles = settings.get('see_all_roles')
    return set(rules.SEE_ALL_ROLES if roles is None else roles)


def works_board(ctx, department_id):
    """Ведёт ли человек все запросы отдела: видит их и меняет статус любого.

    Глобальный админ и названные поимённо (BOARD_USER_IDS) — всегда. Глава и супервайзер
    отдела — если их роль отмечена в настройках «видят все запросы» (IC-370, п. 2); без
    отметки они настраивают раздел и видят свои запросы и запросы своих отделов-получателей.
    """
    if department_id is None or not is_working(ctx):
        return False
    department_id = int(department_id)
    if department_id in board_department_ids(ctx):
        return True
    if not can_manage(ctx, department_id):
        return False
    if is_global_admin(ctx):
        return True
    roles = _see_all_roles(ctx, department_id)
    if department_id in _headed(ctx):
        return rules.SEE_ALL_HEAD in roles
    return rules.SEE_ALL_SV in roles


def _queues(ctx):
    return {int(key): value for key, value in (ctx.get('queues') or {}).items()} if is_working(ctx) else {}


def queue_role(ctx, destination_id):
    """Роль человека в отделе-получателе: исполнитель, руководитель или None — не состоит."""
    if destination_id is None:
        return None
    item = _queues(ctx).get(int(destination_id))
    return item.get('role') if item else None


def queue_ids(ctx):
    """Отделы-получатели, где человек состоит."""
    return sorted(_queues(ctx))


def lead_queue_ids(ctx):
    """Отделы-получатели, которыми человек руководит."""
    return sorted(key for key, value in _queues(ctx).items() if value.get('role') == rules.MEMBER_LEAD)


def queue_department_ids(ctx):
    """Отделы раздела, чьи запросы приходят человеку как получателю."""
    provided = _provided(ctx)
    return sorted({int(value['department_id']) for value in _queues(ctx).values()
                   if value.get('department_id') is not None and int(value['department_id']) in provided})


def _is_assignee(ctx, request):
    assignee = request.get('assignee_id')
    return assignee is not None and int(assignee) == int(ctx['user_id'])


def _is_author(ctx, request):
    author = request.get('created_by')
    return author is not None and int(author) == int(ctx['user_id'])


def is_participant(ctx, request):
    """Человек сам присоединился к запросу (владелец, 17.12.2026): следит за ним и пишет в
    переписку. participant_ids приходят вместе с запросом (queries._REQUEST_SELECT)."""
    return int(ctx['user_id']) in {int(x) for x in (request.get('participant_ids') or ()) if x}


def is_open(request):
    return request.get('stage') not in rules.REQUEST_STAGES_CLOSED


def handles_request(ctx, request):
    """Ведёт ли человек запрос как получатель: пишет автору, меняет статус, передаёт.

    Те, кто ведёт все запросы отдела, руководитель отдела-получателя и ответственный.
    Исполнитель, не принявший запрос, его только видит — так один запрос не разбирают двое.
    """
    if not is_working(ctx):
        return False
    if works_board(ctx, request.get('department_id')):
        return True
    if queue_role(ctx, request.get('destination_id')) == rules.MEMBER_LEAD:
        return True
    return _is_assignee(ctx, request)


def can_open_section(ctx):
    """Пускать ли в раздел портала. Проверяется на КАЖДОМ роуте; тот же ответ портал
    получает флагом client_cards_access в профиле и по нему рисует пункт меню.

    Руководителю и тому, кто правит настройки, — всегда: настраивают раздел до включения.
    Ведущему доску — всегда: запросы приходят к нему от операторов. Сотруднику отдела —
    когда карточка ему включена: до этого у него нет ни обращений, ни запросов. Человеку
    отдела-получателя (IC-370) — всегда: запросы приходят к нему, из какого бы отдела
    портала он ни был.
    """
    if not is_working(ctx):
        return False
    return (bool(category_department_ids(ctx)) or bool(board_department_ids(ctx))
            or phone_card_enabled(ctx) or bool(queue_department_ids(ctx)))


def section_department_ids(ctx):
    """Отделы, данные которых человек видит в разделе: где руководит, где правит настройки,
    чью доску ведёт, свой и те, чьи запросы приходят ему как получателю."""
    ids = (set(category_department_ids(ctx)) | set(board_department_ids(ctx))
           | set(queue_department_ids(ctx)))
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


def sees_department_requests(ctx, department_id):
    """Видит ли человек в списке ВСЕ запросы отдела: ведёт их (works_board) или он оператор
    этой линии с карточкой в телефоне (владелец, 17.12.2026: «чтобы оператор не видел только
    свои, а все заявки»). Видеть — не вести: статус меняют те, кто ведёт запросы."""
    if department_id is None:
        return False
    if works_board(ctx, department_id):
        return True
    own = card_department_id(ctx)
    return own is not None and phone_card_enabled(ctx) and int(department_id) == own


def same_line_operator(ctx, request):
    """Оператор того же отдела с карточкой в телефоне. Клиента ведёт вся линия: открытый
    запрос коллеги по тому же человеку он видит и дополняет (п. 10 ТЗ: «чтобы оператор мог
    дополнить существующий запрос»), как продолжает разговор по чужой карточке."""
    own = card_department_id(ctx)
    return own is not None and phone_card_enabled(ctx) and int(request.get('department_id') or 0) == own


def can_view_request(ctx, request):
    """Запрос видят автор, те, кто ведёт все запросы его отдела, люди отдела-получателя,
    ответственный и операторы той же линии."""
    if _is_author(ctx, request) or _is_assignee(ctx, request):
        return True
    if works_board(ctx, request.get('department_id')):
        return True
    if queue_role(ctx, request.get('destination_id')) is not None:
        return True
    # Присоединившийся видит запрос и после того, как его передали в чужой отдел.
    if is_working(ctx) and is_participant(ctx, request):
        return True
    return same_line_operator(ctx, request)


def can_act_on_request(ctx, request):
    """Написать в переписку запроса: автор и те, кто его ведёт (handles_request), а в открытый
    — и оператор той же линии. Исполнитель, не принявший запрос, сначала принимает его в работу."""
    if _is_author(ctx, request) or handles_request(ctx, request):
        return True
    # Присоединившийся пишет в общую переписку (владелец: «одна лента для всех»).
    if is_open(request) and is_working(ctx) and is_participant(ctx, request):
        return True
    return is_open(request) and same_line_operator(ctx, request)


def can_join(ctx, request):
    """«Присоединиться к запросу»: тот, кто его видит, но сам не автор и ещё не участник."""
    return (is_working(ctx) and not _is_author(ctx, request) and not is_participant(ctx, request)
            and can_view_request(ctx, request))


def can_correct_topic(ctx, request):
    """Исправить причину (категорию) в пришедшем запросе: те, кто его ведёт, и кто правит
    причины отдела (ООЗ). Автор не исправляет сам себя: ошибка видна в отчёте для тренинга."""
    if not is_working(ctx) or _is_author(ctx, request):
        return False
    return handles_request(ctx, request) or can_edit_categories(ctx, request.get('department_id'))


def can_move_request(ctx, request):
    """Сменить статус запроса — тем, кто его ведёт. Автор следит за статусом и пишет в
    переписку, но сам запрос не двигает: решает тот, кто его разбирает; закрытый автор
    возвращает в работу отдельной кнопкой (can_reopen)."""
    return handles_request(ctx, request)


def can_take(ctx, request):
    """«Принять в работу» (п. 4): открытый запрос без ответственного — исполнителю и
    руководителю отдела-получателя и тем, кто ведёт все запросы отдела."""
    if not is_open(request) or request.get('assignee_id') is not None or not is_working(ctx):
        return False
    if works_board(ctx, request.get('department_id')):
        return True
    return queue_role(ctx, request.get('destination_id')) is not None


def can_assign(ctx, request):
    """Назначить или сменить ответственного: руководитель отдела-получателя, ведущие все
    запросы отдела и сам ответственный — передать коллеге."""
    return is_open(request) and handles_request(ctx, request)


def can_transfer(ctx, request):
    """Передать в другой отдел (п. 4: «если изначально выбран неверный получатель»)."""
    return is_open(request) and handles_request(ctx, request)


def can_reopen(ctx, request):
    """Вернуть закрытый запрос в работу (п. 5) — автору: вопрос остался нерешённым."""
    return not is_open(request) and _is_author(ctx, request) and is_working(ctx)


def can_see_notes(ctx, department_id):
    """Внутренние комментарии в переписке запросов отдела (владелец, 18.12.2026: «его не видят операторы,
    видят суперадмины, руководитель Тез КЦ и весь состав ООЗ»): суперадмин, глава отдела и те, кто ведёт его
    доску поимённо (BOARD_USER_IDS — ООЗ). Они же пишут комментарии."""
    if department_id is None or not is_working(ctx):
        return False
    department_id = int(department_id)
    if _role(ctx) == 'super_admin':
        return True
    if department_id in _headed(ctx) and department_id in _provided(ctx):
        return True
    return department_id in board_department_ids(ctx)


def can_see_analytics(ctx, department_id):
    """Аналитика по запросам (п. 9): тем, кто ведёт все запросы отдела, и руководителям
    отделов-получателей (им — по своим отделам)."""
    return works_board(ctx, department_id) or bool(lead_queue_ids(ctx))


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
        'category_department_ids': category_department_ids(ctx),
        'board_department_ids': board_department_ids(ctx),
        'card': phone_card_enabled(ctx),
        'card_department_id': card_department_id(ctx),
        'global_admin': is_global_admin(ctx),
        'queue_ids': queue_ids(ctx),
        'lead_queue_ids': lead_queue_ids(ctx),
    }
