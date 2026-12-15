"""«Итоги года»: кому показываются — правило без базы (владелец 14.12.2026).

«Они должны отображаться у супервайзеров СЗоВ и ОП, так же для их операторов в группах; тренерам, стажёрам и
руководителям это не нужно; Тез КЦ и остальным не нужно подключать».

* Супервайзер — роль «Супервайзер» и отдел в карточке СЗоВ или ОП, либо сейчас ведёт группу этих отделов.
* Оператор — роль «Оператор» и сейчас состоит в группе СЗоВ или ОП (чат-менеджеры и верификаторы — тоже
  операторы своих групп).
* Руководитель — глава СЗоВ или ОП (departments.head_user_id): свои итоги по отделу целиком (владелец 15.12.2026:
  «такие же итоги для руководителя сзов и оп»), при любой роли в карточке.
* Не попадают: стажёры и тренеры (по роли), главы других отделов, админы и остальные роли; люди Тез КЦ и других
  отделов; оператор без группы; уволенные.
Состав — на сегодня по Алматы. Показ сверх правила решает админ: общий выключатель сезона и скрытые люди
(year_review/schema.py).
"""

AUDIENCE_DEPARTMENTS = ('szov', 'op')
DEPARTMENT_LABELS = {'szov': 'СЗоВ', 'op': 'ОП'}
SV_ROLES = frozenset({'sv', 'supervisor'})
OPERATOR_ROLE = 'operator'
# Подпись человека в списке — по модели его группы: у чатников и верификаторов своя работа.
MODEL_TITLES = {'chat_manager': 'Чат-менеджер', 'op_verificator': 'Верификатор'}
SV_TITLE = 'Супервайзер'
OPERATOR_TITLE = 'Оператор'
HEAD_TITLE = 'Руководитель отдела'
ROLE_ORDER = {'head': 0, 'sv': 1, 'operator': 2}


def _code(value):
    return str(value or '').strip().lower()


def build_audience(users, memberships, heads):
    """Кому из людей положены итоги.

    users       — [{'id', 'name', 'role', 'department_code'}] — действующие сотрудники;
    memberships — [{'user_id', 'kind' ('operator' | 'sv'), 'group_id', 'group_name', 'model', 'department_code'}] —
                  членство на сегодня в группах отделов AUDIENCE_DEPARTMENTS;
    heads       — {id: [коды отделов, которыми он руководит]} (или просто id — тогда отдел неизвестен).
    → [{'id', 'name', 'role' ('head' | 'sv' | 'operator'), 'title', 'department' ('szov' | 'op'), 'department_label',
        'groups': [названия]}] — по отделу (СЗоВ, ОП), руководитель, потом СВ, потом операторы, по ФИО.
    """
    if not isinstance(heads, dict):
        heads = {int(value): [] for value in heads or () if value is not None}
    by_user = {}
    for item in memberships or ():
        by_user.setdefault(int(item['user_id']), []).append(item)
    people = []
    for user in users or ():
        user_id = int(user['id'])
        if user_id in heads:
            led = [_code(code) for code in heads[user_id] if _code(code) in AUDIENCE_DEPARTMENTS]
            if led:
                entry = _entry(user, 'head', HEAD_TITLE, led[0], [])
                entry['department_label'] = ' и '.join(DEPARTMENT_LABELS.get(code, code) for code in led)
                people.append(entry)
            continue
        role = _code(user.get('role'))
        mine = sorted(by_user.get(user_id, []), key=lambda item: (str(item.get('group_name') or ''), item['group_id']))
        own_department = _code(user.get('department_code'))
        if role in SV_ROLES:
            led = [item for item in mine if item['kind'] == 'sv']
            if own_department in AUDIENCE_DEPARTMENTS:
                department = own_department
            elif led:
                department = _code(led[0].get('department_code'))
            else:
                continue
            people.append(_entry(user, 'sv', SV_TITLE, department, led))
        elif role == OPERATOR_ROLE:
            groups = [item for item in mine if item['kind'] == 'operator']
            if not groups:
                continue
            title = MODEL_TITLES.get(_code(groups[0].get('model')), OPERATOR_TITLE)
            people.append(_entry(user, 'operator', title, _code(groups[0].get('department_code')), groups))
    order = {code: index for index, code in enumerate(AUDIENCE_DEPARTMENTS)}
    people.sort(key=lambda item: (order.get(item['department'], 99), ROLE_ORDER.get(item['role'], 9), item['name'].lower(),
                                  item['id']))
    return people


def _entry(user, role, title, department, groups):
    names = []
    for item in groups:
        name = str(item.get('group_name') or '').strip()
        if name and name not in names:
            names.append(name)
    return {
        'id': int(user['id']),
        'name': str(user.get('name') or '').strip(),
        'role': role,
        'title': title,
        'department': department,
        'department_label': DEPARTMENT_LABELS.get(department, department),
        'groups': names,
    }


def summarize(people, hidden):
    """Числа над списком: сколько людей по правилу, скольким покажется, скрыто, СВ и операторов среди видящих."""
    hidden = {int(value) for value in hidden or ()}
    shown = [person for person in people if person['id'] not in hidden]
    return {
        'total': len(people),
        'shown': len(shown),
        'hidden': len(people) - len(shown),
        'heads': len([person for person in shown if person['role'] == 'head']),
        'sv': len([person for person in shown if person['role'] == 'sv']),
        'operators': len([person for person in shown if person['role'] == 'operator']),
        'by_department': {code: len([p for p in shown if p['department'] == code]) for code in AUDIENCE_DEPARTMENTS},
    }


# ── Человек не в списке: почему и запись «вручную» (владелец 15.12.2026: «почему у супервайзера … его нету?» → «да
# сделай»: при поиске вкладка пишет причину и даёт включить итоги вручную) ─────────────────────────────────────────

ROLE_LABELS = {
    'operator': 'Оператор', 'sv': 'Супервайзер', 'supervisor': 'Супервайзер', 'trainee': 'Стажёр', 'trainer': 'Тренер',
    'admin': 'Админ', 'super_admin': 'Суперадмин', 'hr_manager': 'HR-менеджер',
    'accounting_manager': 'Менеджер бухгалтерии', 'marketing_manager': 'Менеджер маркетинга',
}
FIRED_STATUSES = frozenset({'fired', 'dismissal'})


def short_department(name):
    """«СЗоВ — Служба заботы о водителях» → «СЗоВ»: в строке причины хватает короткого названия."""
    text = str(name or '').strip()
    return text.split(' — ')[0].strip() if ' — ' in text else text


def _quoted(names):
    names = [short_department(name) for name in names if str(name or '').strip()]
    return ', '.join(f'«{name}»' for name in names)


def role_title(role):
    code = _code(role)
    return ROLE_LABELS.get(code, str(role or '').strip() or 'Без роли')


def explain(user, memberships, headed):
    """Почему правило не берёт человека — строка для вкладки; None — правило его берёт.

    user — {'role', 'status', 'department_code', 'department_name'}; memberships — его группы на сегодня в любых
    отделах (queries.load_explain_inputs); headed — названия отделов, которыми он руководит."""
    role = _code(user.get('role'))
    if _code(user.get('status')) in FIRED_STATUSES:
        return 'Уволен'
    if headed:
        return f'Глава отдела {_quoted(headed)} — итоги руководителей только у СЗоВ и ОП'
    if role not in SV_ROLES and role != OPERATOR_ROLE:
        return f'{role_title(role)} — итоги только супервайзерам и операторам'
    kind = 'sv' if role in SV_ROLES else 'operator'
    mine = [item for item in memberships or () if item.get('kind') == kind]
    inside = [item for item in mine if _code(item.get('department_code')) in AUDIENCE_DEPARTMENTS]
    if kind == 'sv':
        if _code(user.get('department_code')) in AUDIENCE_DEPARTMENTS or inside:
            return None
        department = short_department(user.get('department_name')) or 'не указан'
        if mine:
            groups = ', '.join(f"«{item['group_name']}» ({short_department(item['department_name']) or 'без отдела'})"
                               for item in mine)
            return f'Отдел «{department}», ведёт {groups} — итоги только СЗоВ и ОП'
        return f'Отдел «{department}», групп СЗоВ и ОП сейчас не ведёт'
    if inside:
        return None
    if mine:
        groups = ', '.join(f"«{item['group_name']}» ({short_department(item['department_name']) or 'без отдела'})"
                           for item in mine)
        return f'В группе {groups} — итоги только СЗоВ и ОП'
    return 'Сейчас не состоит ни в одной группе'


def manual_entry(user, memberships, reason):
    """Строка списка для включённого вручную: отдел — из карточки, если это СЗоВ или ОП, иначе отдел его групп
    (у ОП звонки — из «Касаний»); 'other' — ни то ни другое."""
    role = _code(user.get('role'))
    kind = 'sv' if role in SV_ROLES else 'operator'
    mine = [item for item in memberships or () if item.get('kind') == kind]
    own = _code(user.get('department_code'))
    codes = [own] + [_code(item.get('department_code')) for item in mine]
    department = next((code for code in codes if code in AUDIENCE_DEPARTMENTS), 'other')
    if role in SV_ROLES:
        title = SV_TITLE
    elif role == OPERATOR_ROLE:
        title = MODEL_TITLES.get(_code(mine[0].get('model')), OPERATOR_TITLE) if mine else OPERATOR_TITLE
    else:
        title = role_title(role)
    names = []
    for item in mine:
        name = str(item.get('group_name') or '').strip()
        if name and name not in names:
            names.append(name)
    return {
        'id': int(user['id']),
        'name': str(user.get('name') or '').strip(),
        'role': 'sv' if role in SV_ROLES else 'operator',
        'title': title,
        'department': department,
        'department_label': DEPARTMENT_LABELS.get(department, short_department(user.get('department_name')) or 'Другие'),
        'groups': names,
        'manual': True,
        'reason': reason,
    }
