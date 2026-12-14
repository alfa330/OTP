"""«Итоги года»: кому показываются — правило без базы (владелец 14.12.2026).

«Они должны отображаться у супервайзеров СЗоВ и ОП, так же для их операторов в группах; тренерам, стажёрам и
руководителям это не нужно; Тез КЦ и остальным не нужно подключать».

* Супервайзер — роль «Супервайзер» и отдел в карточке СЗоВ или ОП, либо сейчас ведёт группу этих отделов.
* Оператор — роль «Оператор» и сейчас состоит в группе СЗоВ или ОП (чат-менеджеры и верификаторы — тоже
  операторы своих групп).
* Не попадают: стажёры и тренеры (по роли), руководители — главы отделов (departments.head_user_id), даже с ролью
  «Супервайзер», админы и остальные роли; люди Тез КЦ и других отделов; оператор без группы; уволенные.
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


def _code(value):
    return str(value or '').strip().lower()


def build_audience(users, memberships, heads):
    """Кому из людей положены итоги.

    users       — [{'id', 'name', 'role', 'department_code'}] — действующие сотрудники;
    memberships — [{'user_id', 'kind' ('operator' | 'sv'), 'group_id', 'group_name', 'model', 'department_code'}] —
                  членство на сегодня в группах отделов AUDIENCE_DEPARTMENTS;
    heads       — id глав отделов.
    → [{'id', 'name', 'role' ('sv' | 'operator'), 'title', 'department' ('szov' | 'op'), 'department_label',
        'groups': [названия]}] — по отделу (СЗоВ, ОП), СВ раньше операторов, по ФИО.
    """
    heads = {int(value) for value in heads or () if value is not None}
    by_user = {}
    for item in memberships or ():
        by_user.setdefault(int(item['user_id']), []).append(item)
    people = []
    for user in users or ():
        user_id = int(user['id'])
        if user_id in heads:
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
    people.sort(key=lambda item: (order.get(item['department'], 99), item['role'] != 'sv', item['name'].lower(), item['id']))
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
        'sv': len([person for person in shown if person['role'] == 'sv']),
        'operators': len([person for person in shown if person['role'] == 'operator']),
        'by_department': {code: len([p for p in shown if p['department'] == code]) for code in AUDIENCE_DEPARTMENTS},
    }
